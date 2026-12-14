"""Live streams with tuner sharing: one HDHomeRun connection per channel, any number of viewers.

The HDHomeRun gives every HTTP connection its own tuner, even for the same
channel, so OTADeck opens exactly ONE connection per channel in use and
fans the MPEG-TS out to everybody who watches it.

    HDHomeRun ──one GET──▶ ChannelSource ──┬─▶ HlsEncoder(low)    ─▶ HLS dir ─▶ viewers
                                           ├─▶ HlsEncoder(medium) ─▶ HLS dir ─▶ viewers
                                           ├─▶ direct passthrough viewer (external app)
                                           └─▶ ffmpeg for a transcoded external-app viewer

* ChannelSource  — one per channel in use (this is what occupies a tuner).
* HlsEncoder     — one ffmpeg per (channel, quality), fed from the source.
* Viewer         — what a browser tile / external-app connection owns.

Why HLS (and not fMP4-over-WebSocket)? iPhone Safari has no Media Source
Extensions, so HLS is the only thing that plays live video on every browser.

An encoder outlives its last viewer by one short linger (LINGER_SECONDS), so a
page reload or quick re-tune doesn't churn a tuner; the source closes as soon as
its last subscriber (encoder or direct viewer) is gone, so a channel is held for
one linger, not two. Admin "Stop channel" and stop_user skip the linger. Viewers
nobody is fetching (tab closed, phone locked) are reaped after STREAM_IDLE_TIMEOUT
seconds.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

PLAYLIST_NAME = "index.m3u8"  # variant playlist (what ffmpeg rolls)
MASTER_NAME = "master.m3u8"  # declares CLOSED-CAPTIONS for native HLS (iPhone); what clients load
SEGMENT_SECONDS = 2
# Segments kept on disk per encoder: 30 × 2 s = 60 s, so a paused viewer can
# resume where they left off. ~15 MB per encoder at medium quality.
HLS_WINDOW_SEGMENTS = 30
# Every viewer of a channel plays this far behind the server clock (3 segments + 1 s of slack), so all browsers
# aim at the same moment. Segments carry EXT-X-PROGRAM-DATE-TIME from the server clock.
TARGET_LATENCY_SECONDS = 3 * SEGMENT_SECONDS + 1

TS_PACKET = 188
# How long an unused encoder stays open (and with it the channel's source) before it is closed.
LINGER_SECONDS = 5.0
# Chunks a subscriber may have queued before it is dropped (~16 MB of video, several seconds).
SUBSCRIBER_QUEUE = 512


@dataclass(frozen=True)
class QualityProfile:
    name: str
    max_height: int
    video_bitrate: str
    max_fps: int = 30


QUALITY_PROFILES: dict[str, QualityProfile] = {
    "low": QualityProfile("low", 360, "800k"),
    "medium": QualityProfile("medium", 540, "1800k"),
    "high": QualityProfile("high", 720, "3500k"),
}


class StreamLimitError(Exception):
    """All tuners OTADeck may use are in use, or the transcode budget is full."""


SLOW_VIEWER = "Your connection was too slow to keep up with the stream."
SLOW_TRANSCODE = "The server is too busy to transcode this channel right now."
GUEST_PREEMPTED = "A family member needed this tuner."
GUEST_ENDED = "Guest access was turned off."
ADMIN_STOPPED = "An admin stopped this stream."
GUEST_NO_TUNER = (
    "No tuner is free for guests right now: one is kept free for signed-in users. Try a channel that's already playing."
)
ENDED_TTL = 300.0  # seconds a viewer's "why it ended" note is kept
TUNERS_BUSY = "All {limit} tuners are in use — join a channel that's already playing or stop one"
TRANSCODES_BUSY = "The server is busy — try a lower quality or a channel that's already playing"
# Audio codecs ffmpeg can identify but not decode (ATSC 3.0): such channels play video-only.
UNDECODABLE_AUDIO = {"ac4": "AC-4"}


_LANG_CODE = re.compile(r"^[a-z]{2,3}$")


def _audio_maps(audio: bool, plan: list[dict] | None, lang: str | None) -> list[str]:
    maps: list[str] = []
    if not audio:
        return maps + ["-an"]
    if plan:
        for track in plan:
            maps += ["-map", f"0:a:{track['index']}?"]
        return maps
    code = (lang or "").strip().lower()
    if _LANG_CODE.match(code):
        # No trailing "?": ffmpeg reads it as part of the language value. When the language is absent ffmpeg
        # exits ("matches no streams") and the caller retries with the next spelling, then with no language.
        return ["-map", f"0:a:m:language:{code}"]
    return maps + ["-map", "0:a:0?"]


def _var_stream_map(audio: bool, plan: list[dict] | None) -> str:
    if not audio:
        return "v:0,ccgroup:cc,name:index"
    if not plan or len(plan) < 2:
        return "v:0,a:0,ccgroup:cc,name:index"  # one track: muxed with the video, as always
    parts = ["v:0,agroup:aud,ccgroup:cc,name:index"]
    for n, track in enumerate(plan):
        lang = track.get("lang") or ""
        parts.append(
            f"a:{n},agroup:aud,name:a{n}" + (f",language:{lang}" if lang else "") + (",default:yes" if n == 0 else "")
        )
    return " ".join(parts)


def build_ffmpeg_cmd(
    ffmpeg: str,
    out_dir: Path | None,
    quality: str,
    preset: str = "veryfast",
    output: str = "hls",
    audio: bool = True,
    threads: int = 2,
    audio_plan: list[dict] | None = None,
    audio_lang: str | None = None,
) -> list[str]:
    """Build the ffmpeg argv for one encoder. Pure function — unit tested.

    The MPEG-TS source is read from stdin (fed from the shared ChannelSource).

    output="hls"    → HLS playlist + segments in out_dir (browser player)
    output="mpegts" → one continuous MPEG-TS on stdout (external players)

    audio_plan: the decodable source audio tracks to encode, as {"index": n-th audio stream of the source, "lang": ...};
    two or more become separate HLS audio renditions. Empty/None = the first audio stream, muxed into the video.
    audio_lang: (mpegts output) pick the track with this language instead of the first one.
    """
    q = QUALITY_PROFILES.get(quality, QUALITY_PROFILES["medium"])
    bitrate_k = int(q.video_bitrate.rstrip("k"))
    gop = q.max_fps * SEGMENT_SECONDS
    vf = ",".join(
        [
            # Broadcast TV is usually 1080i/480i: deinterlace only interlaced frames.
            "yadif=mode=send_frame:parity=auto:deint=interlaced",
            # Downscale only — never upscale SD channels.
            rf"scale=w=-2:h=min(ih\,{q.max_height})",
            f"fps={q.max_fps}",
            "format=yuv420p",
        ]
    )
    encode = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "level+info",  # info carries the source format; level tags let us keep errors apart
        "-nostats",
        "-nostdin",
        "-fflags",
        "+genpts+discardcorrupt",
        "-analyzeduration",
        "2000000",
        "-probesize",
        "2000000",
        "-f",
        "mpegts",
        "-i",
        "pipe:0",
        "-map",
        "0:v:0",
        *_audio_maps(audio, audio_plan, audio_lang),
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-threads",
        str(max(1, threads)),
        "-preset",
        preset,
        "-tune",
        "zerolatency",
        "-profile:v",
        "main",
        "-level:v",
        "4.0",
        "-b:v",
        q.video_bitrate,
        "-maxrate",
        q.video_bitrate,
        "-bufsize",
        f"{bitrate_k * 2}k",
        "-g",
        str(gop),
        "-keyint_min",
        str(gop),
        "-sc_threshold",
        "0",
        *(["-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000"] if audio else []),
    ]
    if output == "mpegts":
        return encode + ["-f", "mpegts", "-muxdelay", "0", "pipe:1"]
    assert out_dir is not None
    multi_audio = audio and len(audio_plan or []) > 1
    return encode + [
        "-f",
        "hls",
        "-hls_time",
        str(SEGMENT_SECONDS),
        "-hls_list_size",
        str(HLS_WINDOW_SEGMENTS),
        "-hls_flags",
        "delete_segments+independent_segments+omit_endlist+temp_file+program_date_time",
        "-hls_segment_type",
        "mpegts",
        "-hls_segment_filename",
        str(out_dir / ("seg_%v_%05d.ts" if multi_audio else "seg_%05d.ts")),
        # Master playlist declaring CEA-608 (CC1) so Safari/iOS native HLS offers captions.
        # name:index makes %v expand to "index" → the variant stays index.m3u8.
        "-master_pl_name",
        MASTER_NAME,
        "-var_stream_map",
        # a:0 only when the source has audio; _watch_loop retries with audio=False.
        _var_stream_map(audio, audio_plan),
        "-cc_stream_map",
        "ccgroup:cc,instreamid:CC1,language:en",
        str(out_dir / "%v.m3u8"),
    ]


# X-HDHomeRun-Error codes returned with HTTP 5xx by the tuner.
HDHOMERUN_ERRORS = {
    "801": "The HDHomeRun doesn't know this channel. Try a channel scan in Settings.",
    "805": "All tuners are in use (a TV or another app may be using them). Stop a stream and try again.",
    "806": "The tuner couldn't lock onto this channel. The signal may be too weak right now.",
    "807": "The tuner got no video from this channel. The signal may be too weak right now.",
    "811": "This channel is copy-protected (DRM) and can't be streamed.",
}


# Codes that won't change by trying again a moment later.
PERMANENT_ERRORS = {"801", "811"}


_LEVEL_TAG = re.compile(r"\[(info|verbose|debug|trace|warning|error|fatal|panic)\]\s?")
_QUIET_LEVELS = {"info", "verbose", "debug", "trace", "warning"}
_VIDEO_RE = re.compile(r"Stream #0:\d+.*?: Video: (\w+)(.*)")
_AUDIO_RE = re.compile(r"Stream #0:\d+.*?: Audio: (\w+)(.*)")
_STREAM_LANG_RE = re.compile(r"Stream #0:\d+(?:\[[^\]]*\])?\((\w+)\)")
_SIZE_RE = re.compile(r"[\s,](\d{2,5})x(\d{2,5})[\s,\[]")
_FPS_RE = re.compile(r"([\d.]+) fps")
_CHANNELS = {"mono": 1, "stereo": 2, "quad": 4}

CODEC_LABELS = {"mpeg2video": "MPEG-2", "h264": "H.264", "hevc": "HEVC", "mpeg4": "MPEG-4", "vc1": "VC-1"}


def split_log_level(line: str) -> tuple[str | None, str]:
    """Split an ffmpeg `-loglevel level+...` line into (level, text without the tag)."""
    m = _LEVEL_TAG.search(line)
    if not m:
        return None, line
    return m.group(1), (line[: m.start()] + line[m.end() :]).strip()


def is_output_boundary(line: str) -> bool:
    """True once ffmpeg starts describing its OUTPUT ("Output #0, hls" or "Stream #0:0 -> #0:0" mapping lines)."""
    return (
        line.startswith("Output #")
        or line.startswith("Stream mapping")
        or bool(re.match(r"Stream #\d+:\d+.* -> #", line))
    )


def parse_source_line(line: str, info: dict | None = None) -> dict | None:
    """Fold one ffmpeg input "Stream #0:x ... Video/Audio: ..." line into a source-format dict.

    Returns the updated dict, or None when the line is not a (first) video/audio stream line."""
    if "Stream #0:" not in line:
        return None
    info = dict(info or {})
    m = _VIDEO_RE.search(line)
    if m and "codec" not in info:
        rest = m.group(2)
        size = _SIZE_RE.search(rest + " ")
        if not size:
            return None
        fps = _FPS_RE.search(rest)
        info.update(
            codec=m.group(1),
            width=int(size.group(1)),
            height=int(size.group(2)),
            fps=float(fps.group(1)) if fps else None,
            # "top first"/"bottom first" in the pixel format means interlaced; "progressive" or nothing means not.
            interlaced=bool(re.search(r"(top|bottom) first|tff|bff", rest)),
        )
        return info
    m = _AUDIO_RE.search(line)
    if m:
        lang = _STREAM_LANG_RE.search(line)
        tracks = list(info.get("audio_tracks", []))
        tracks.append(
            {
                "index": len(tracks),
                "codec": m.group(1),
                "lang": lang.group(1).lower() if lang and lang.group(1).lower() != "und" else "",
                "descriptive": "visual impaired" in m.group(2) or "descriptions" in m.group(2),
            }
        )
        info["audio_tracks"] = tracks
    if m and "audio_codec" not in info:
        layout = re.search(r"Hz,\s*([^,]+)", m.group(2))
        name = layout.group(1).strip() if layout else ""
        count = _CHANNELS.get(name)
        if count is None:
            dot = re.match(r"(\d+)\.(\d)", name)
            if dot:
                count = int(dot.group(1)) + int(dot.group(2))
            else:
                ch = re.match(r"(\d+) channels", name)
                count = int(ch.group(1)) if ch else None
        info.update(audio_codec=m.group(1), audio_channels=count)
        return info
    if m:
        return info
    return None


# ISO 639-2 (b and t) → ISO 639-1, and the name the player shows. Unknown codes are shown as-is.
_LANGUAGES = {
    "en": ("English", ("eng",)),
    "fr": ("Français", ("fre", "fra")),
    "es": ("Español", ("spa",)),
    "de": ("Deutsch", ("ger", "deu")),
    "it": ("Italiano", ("ita",)),
    "pt": ("Português", ("por",)),
    "zh": ("中文", ("chi", "zho")),
    "ja": ("日本語", ("jpn",)),
    "ko": ("한국어", ("kor",)),
    "ru": ("Русский", ("rus",)),
    "vi": ("Tiếng Việt", ("vie",)),
    "tl": ("Tagalog", ("tgl", "fil")),
    "ar": ("العربية", ("ara",)),
    "pl": ("Polski", ("pol",)),
    "nl": ("Nederlands", ("dut", "nld")),
}
_LANG_BY_CODE = {code: two for two, (_, codes) in _LANGUAGES.items() for code in (*codes, two)}


def language_aliases(code: str) -> list[str]:
    """All ISO 639 spellings a broadcast may use for this language ("fr" → fre, fra, fr)."""
    two = _LANG_BY_CODE.get(code)
    return [*_LANGUAGES[two][1], two] if two else [code]


def language_name(code: str) -> str:
    two = _LANG_BY_CODE.get(code.lower())
    return _LANGUAGES[two][0] if two else code.upper()


def audio_track_label(track: dict, n: int) -> str:
    if track.get("descriptive"):
        return "Audio description"
    return language_name(track["lang"]) if track.get("lang") else f"Audio {n + 1}"


def plan_audio(source: dict | None) -> list[dict]:
    """The decodable audio tracks of the source, in source order (AC-4 and other undecodable ones are skipped)."""
    return [t for t in (source or {}).get("audio_tracks", []) if t["codec"] not in UNDECODABLE_AUDIO]


def source_label(source: dict | None) -> str | None:
    """Short resolution label, e.g. "1080i", "720p", "4K"."""
    if not source or not source.get("height"):
        return None
    if source["height"] >= 2160:
        return "4K"
    return f"{source['height']}{'i' if source.get('interlaced') else 'p'}"


def explain_ffmpeg_error(lines: list[str], returncode: int | None) -> str:
    """Turn ffmpeg stderr into a message a viewer can understand."""
    if lines:
        return f"Stream failed: {lines[-1][:200]}"
    return f"Stream ended unexpectedly (ffmpeg exit {returncode})."


def source_public(source: dict | None) -> dict | None:
    if not source or "codec" not in source:
        return None
    return {
        "codec": source["codec"],
        "codec_label": CODEC_LABELS.get(source["codec"], source["codec"].upper()),
        "width": source["width"],
        "height": source["height"],
        "fps": source.get("fps"),
        "interlaced": source["interlaced"],
        "label": source_label(source),
        "audio_codec": source.get("audio_codec"),
        "audio_channels": source.get("audio_channels"),
    }


# ── ChannelSource: the one upstream connection per channel ───────────────────


class Subscription:
    """One consumer of a ChannelSource: a bounded queue of MPEG-TS chunks.

    get() returns bytes until the stream ends, then None (check .error).
    """

    def __init__(self, source: ChannelSource, maxsize: int, slow_error: str = SLOW_VIEWER):
        self.source = source
        self.slow_error = slow_error  # what the consumer is told if it falls behind
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize)
        self.error: str | None = None
        self.ended = False
        self.dropped = asyncio.Event()  # set when the source cut this subscriber off (error + queue discarded)

    def offer(self, chunk: bytes) -> bool:
        try:
            self.queue.put_nowait(chunk)
            return True
        except asyncio.QueueFull:
            return False

    def end(self, error: str | None = None, discard: bool = False) -> None:
        """No more data will arrive. Queued chunks are still delivered unless discard."""
        if self.ended:
            return
        self.ended = True
        self.error = self.error or error
        if discard:
            if error:
                self.dropped.set()
            while not self.queue.empty():
                self.queue.get_nowait()
        try:
            self.queue.put_nowait(None)
        except asyncio.QueueFull:
            self.queue.get_nowait()
            self.queue.put_nowait(None)

    async def get(self) -> bytes | None:
        if self.ended and self.queue.empty():
            return None
        return await self.queue.get()

    def close(self) -> None:
        """Consumer is done: leave the source (and wake anybody blocked in get())."""
        self.source.unsubscribe(self)
        self.end(discard=True)


class ChannelSource:
    """One streaming GET to the tuner for one channel, fanned out to subscribers.

    A subscriber that falls too far behind is dropped on its own; the reader
    never waits for anybody. With no subscribers left, the source closes after
    `linger` seconds (a page reload or quick re-tune re-uses it).
    """

    def __init__(
        self,
        channel: str,
        url: str,
        *,
        candidates: list[tuple[str, str]] | None = None,
        retry_delays: tuple[float, ...] = (1.5, 3.0),
        linger: float = LINGER_SECONDS,
        unsub_linger: float | None = None,
        queue_size: int = SUBSCRIBER_QUEUE,
        transport: httpx.AsyncBaseTransport | None = None,
        on_closed=None,
    ):
        self.channel = channel
        self.url = url
        # Devices that can serve the channel, best first: [(device id, URL)]. A refusal or a connection error
        # moves on to the next one. `device_id` is the device being (or last) tried.
        self.candidates = candidates or [("", url)]
        self.device_id = self.candidates[0][0]
        self.retry_delays = retry_delays
        self.linger = linger  # grace for a source nobody has subscribed to yet
        # Grace after the LAST subscriber leaves (default: same). The manager uses 0: its encoders already linger.
        self.unsub_linger = linger if unsub_linger is None else unsub_linger
        self.queue_size = queue_size
        self.transport = transport
        self.on_closed = on_closed
        self.subscribers: set[Subscription] = set()
        self.opened = asyncio.Event()
        self.error: str | None = None
        self.ended = False  # the upstream connection is gone (for any reason)
        self.closing = False
        self.attempts = 0
        self.started_at = time.time()
        self._task: asyncio.Task | None = None
        self._linger_task: asyncio.Task | None = None

    @property
    def live(self) -> bool:
        return not self.ended and not self.closing

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())
        self._arm_linger()  # closed again if nobody subscribes

    def subscribe(self, maxsize: int | None = None, slow_error: str = SLOW_VIEWER) -> Subscription:
        sub = Subscription(self, maxsize or self.queue_size, slow_error)
        if self.ended or self.closing:
            sub.end(self.error or "This channel is no longer streaming.")
            return sub
        self.subscribers.add(sub)
        self._cancel_linger()
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        self.subscribers.discard(sub)
        if not self.subscribers:
            self._on_empty()

    def close(self) -> None:
        if self.closing:
            return
        self.closing = True
        self._cancel_linger()
        if self._task and self._task is not asyncio.current_task():
            self._task.cancel()
        self._finish()

    async def wait_closed(self) -> None:
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)

    # ── internals ──

    def _on_empty(self) -> None:
        """The last subscriber is gone: close now, or after the (shorter) unsubscribe linger."""
        if self.closing or self.ended:
            return
        if self.unsub_linger <= 0:
            logger.info("Closing unused source %s", self.channel)
            self.close()
        else:
            self._arm_linger(self.unsub_linger)

    def _arm_linger(self, delay: float | None = None) -> None:
        if self.closing or self.ended or (self._linger_task and not self._linger_task.done()):
            return
        self._linger_task = asyncio.create_task(self._linger(self.linger if delay is None else delay))

    def _cancel_linger(self) -> None:
        if self._linger_task and self._linger_task is not asyncio.current_task():
            self._linger_task.cancel()
        self._linger_task = None

    async def _linger(self, delay: float) -> None:
        await asyncio.sleep(delay)
        if not self.subscribers:
            logger.info("Closing idle source %s", self.channel)
            self._linger_task = None
            self.close()

    def _finish(self) -> None:
        self.ended = True
        for sub in list(self.subscribers):
            sub.end(self.error)
        self.subscribers.clear()
        if self.on_closed:
            self.on_closed(self)
            self.on_closed = None

    def _fanout(self, chunk: bytes) -> None:
        for sub in list(self.subscribers):
            if not sub.offer(chunk):
                logger.warning("Dropping slow subscriber of channel %s: %s", self.channel, sub.slow_error)
                self.subscribers.discard(sub)
                sub.end(sub.slow_error, discard=True)
        if not self.subscribers and not self.closing:
            self._on_empty()

    async def _run(self) -> None:
        try:
            await self._read()
        except asyncio.CancelledError:
            raise
        except Exception:  # never leave subscribers hanging
            logger.exception("Source %s crashed", self.channel)
            self.error = self.error or "The stream failed unexpectedly."
        finally:
            self._cancel_linger()
            self._finish()

    async def _read(self) -> None:
        timeout = httpx.Timeout(15.0, connect=5.0)
        async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as client:
            while True:
                self.attempts += 1
                busy: str | None = None  # a refusal that may pass (tuner still being released): retry the round
                failure: str | None = None
                for device_id, url in self.candidates:
                    self.device_id = device_id
                    try:
                        async with client.stream("GET", url) as resp:
                            if resp.status_code >= 400:
                                message, permanent = describe_refusal(resp)
                                logger.warning(
                                    "Source %s refused by %s: %s", self.channel, device_id or "tuner", message
                                )
                                if permanent:
                                    failure = failure or message
                                else:
                                    busy = busy or message
                                continue  # the next device carrying the channel may have a free tuner
                            self.opened.set()
                            logger.info("Source %s open (%d subscribers)", self.channel, len(self.subscribers))
                            await self._pump(resp)
                            return
                    except httpx.TimeoutException:
                        if self.opened.is_set():
                            self.error = "The tuner stopped sending video."
                            return
                        failure = failure or "Could not reach the HDHomeRun."
                    except (httpx.HTTPError, OSError) as exc:
                        logger.warning("Source %s failed: %s", self.channel, exc)
                        if self.opened.is_set():
                            self.error = "The connection to the HDHomeRun was lost."
                            return
                        failure = failure or "Could not reach the HDHomeRun."
                used = self.attempts - 1
                if busy is not None and used < len(self.retry_delays):
                    logger.info("Source %s: tuners busy, retrying in %.1fs", self.channel, self.retry_delays[used])
                    await asyncio.sleep(self.retry_delays[used])
                    continue
                self.error = busy or failure
                return

    async def _pump(self, resp: httpx.Response) -> None:
        buf = bytearray()
        async for data in resp.aiter_bytes():
            buf += data
            n = len(buf) // TS_PACKET * TS_PACKET
            if n:
                chunk = bytes(buf[:n])
                del buf[:n]
                self._fanout(chunk)
                if self.closing:
                    return
        self.error = "The HDHomeRun stopped sending video."


def describe_refusal(resp: httpx.Response) -> tuple[str, bool]:
    """(viewer-friendly message, retrying won't help) for an HTTP error from the tuner."""
    header = resp.headers.get("X-HDHomeRun-Error", "")
    code = header.split(" ", 1)[0]
    if code in HDHOMERUN_ERRORS:
        return HDHOMERUN_ERRORS[code], code in PERMANENT_ERRORS
    if resp.status_code == 404:
        return "This channel is not available right now.", True
    return f"The HDHomeRun refused the stream ({header or f'HTTP {resp.status_code}'}).", False


async def pump_to_stdin(sub: Subscription, proc: asyncio.subprocess.Process) -> None:
    """Feed a subscription into a process's stdin until either side ends."""
    stdin = proc.stdin
    assert stdin is not None
    try:
        while True:
            chunk = await sub.get()
            if chunk is None:
                break
            stdin.write(chunk)
            await stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass  # ffmpeg exited; the caller sees that through proc.wait()
    finally:
        try:
            stdin.close()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


async def terminate(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or proc.returncode is not None:
        return
    try:
        proc.terminate()
        await asyncio.wait_for(proc.wait(), timeout=3)
    except (ProcessLookupError, asyncio.TimeoutError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


# ── HlsEncoder: one ffmpeg per (channel, quality) ────────────────────────────


class HlsEncoder:
    def __init__(
        self,
        channel: str,
        quality: str,
        source: ChannelSource,
        out_dir: Path,
        ffmpeg: str,
        preset: str,
        linger: float = LINGER_SECONDS,
        on_closed=None,
        threads: int = 2,
        audio_codec: str = "",
    ):
        self.id = uuid.uuid4().hex
        self.channel = channel
        self.quality = quality
        self.source = source
        self.out_dir = out_dir
        self.ffmpeg = ffmpeg
        self.preset = preset
        self.threads = threads
        self.linger = linger
        self.on_closed = on_closed
        self.viewers: set[str] = set()
        self.proc: asyncio.subprocess.Process | None = None
        self.error: str | None = None
        self.closing = False
        self.has_audio = True  # cleared when the source has no (usable) audio
        # Name of an audio codec we can't decode (ATSC 3.0 "AC-4"): the channel plays video-only.
        self.audio_unsupported: str | None = None
        known = UNDECODABLE_AUDIO.get(audio_codec.lower().replace("-", ""))
        if known:  # the lineup says so: skip the failed first attempt
            self.has_audio = False
            self.audio_unsupported = known
        # Audio tracks encoded as HLS renditions (2+ only); [] = the first track, muxed into the video.
        self.audio_plan: list[dict] = []
        self._replan = False  # set when the source turned out to carry other tracks than the command maps
        self.attempts = 0
        self.stderr_tail: deque[str] = deque(maxlen=20)
        self.source_info: dict | None = None  # source format learned from ffmpeg's input description
        self._sub: Subscription | None = None
        self._feeder: asyncio.Task | None = None
        self._task: asyncio.Task | None = None
        self._linger_task: asyncio.Task | None = None

    @property
    def playlist_path(self) -> Path:
        # The variant appears after the master, so its existence means both are ready.
        return self.out_dir / PLAYLIST_NAME

    @property
    def master_path(self) -> Path:
        return self.out_dir / MASTER_NAME

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    @property
    def dead(self) -> bool:
        return self.closing or self.error is not None

    @property
    def ready(self) -> bool:
        return self.playlist_path.exists() and self.master_path.exists()

    async def start(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        try:
            await self._spawn()
        except FileNotFoundError as exc:
            shutil.rmtree(self.out_dir, ignore_errors=True)
            raise RuntimeError("ffmpeg is not installed") from exc
        self._task = asyncio.create_task(self._watch())
        self._arm_linger()

    def add_viewer(self, vid: str) -> None:
        self.viewers.add(vid)
        if self._linger_task and self._linger_task is not asyncio.current_task():
            self._linger_task.cancel()
        self._linger_task = None

    def remove_viewer(self, vid: str) -> bool:
        """Returns True when that was the last viewer (the caller may close at once instead of lingering)."""
        self.viewers.discard(vid)
        if not self.viewers:
            self._arm_linger()
            return True
        return False

    async def close(self) -> None:
        if self.closing:
            return
        self.closing = True
        if self.on_closed:
            self.on_closed(self)
            self.on_closed = None
        if self._linger_task and self._linger_task is not asyncio.current_task():
            self._linger_task.cancel()
        if self._sub:
            self._sub.close()
        if self._task and self._task is not asyncio.current_task():
            self._task.cancel()
        if self._feeder:
            self._feeder.cancel()
        await terminate(self.proc)
        shutil.rmtree(self.out_dir, ignore_errors=True)
        logger.info("Closed encoder %s/%s", self.channel, self.quality)

    # ── internals ──

    def _arm_linger(self) -> None:
        if self.closing or self.viewers or (self._linger_task and not self._linger_task.done()):
            return
        self._linger_task = asyncio.create_task(self._linger())

    async def _linger(self) -> None:
        await asyncio.sleep(self.linger)
        if not self.viewers:
            self._linger_task = None
            await self.close()

    async def _spawn(self) -> None:
        self.attempts += 1
        self.stderr_tail.clear()
        cmd = build_ffmpeg_cmd(
            self.ffmpeg,
            self.out_dir,
            self.quality,
            self.preset,
            audio=self.has_audio,
            threads=self.threads,
            audio_plan=self.audio_plan,
        )
        if self.source_info:
            self.source_info.pop("audio_tracks", None)  # read again from this run's input description
        # Subscribe BEFORE the awaited spawn: the source can't linger-close under us while ffmpeg starts.
        sub = self.source.subscribe(slow_error=SLOW_TRANSCODE)
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
            )
        except BaseException:
            sub.close()
            raise
        self._sub = sub
        self._feeder = asyncio.create_task(pump_to_stdin(sub, self.proc))

    async def _watch(self) -> None:
        try:
            await self._watch_loop()
        except asyncio.CancelledError:
            raise
        except Exception:  # never leave an encoder stuck in "starting"
            logger.exception("Encoder %s/%s crashed", self.channel, self.quality)
            self.error = self.error or "Stream failed unexpectedly."

    async def _read_stderr(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stderr is not None
        reading_input = True  # input Stream lines come before "Output #"; later ones are our own transcode
        while True:
            line = await proc.stderr.readline()
            if not line:
                return
            level, text = split_log_level(line.decode(errors="replace").strip())
            if not text:
                continue
            if level == "info" and reading_input and is_output_boundary(text):
                reading_input = False
                if self._wants_other_tracks():
                    self._replan = True
                    proc.kill()  # restart with every audio track mapped (not terminate: ffmpeg would flush playlists first)
            if level == "info" and reading_input:
                found = parse_source_line(text, self.source_info)
                if found is not None:
                    self.source_info = found
            if level not in _QUIET_LEVELS:
                self.stderr_tail.append(text)
            logger.debug("ffmpeg[%s/%s]: %s", self.channel, self.quality, text)

    def _wants_other_tracks(self) -> bool:
        """The source has two or more decodable audio tracks (or its only usable one isn't the first): remap."""
        if not self.has_audio:
            return False
        wanted = plan_audio(self.source_info)
        current = [t["index"] for t in self.audio_plan] or [0]
        return bool(wanted) and [t["index"] for t in wanted] != current and (len(wanted) > 1 or wanted[0]["index"] != 0)

    def _apply_plan(self) -> None:
        wanted = plan_audio(self.source_info)
        self.audio_plan = wanted if len(wanted) > 1 else [{**wanted[0]}] if wanted else []
        for f in self.out_dir.glob("*.m3u8"):  # the aborted run's playlists must not look ready
            f.unlink(missing_ok=True)

    async def _watch_loop(self) -> None:
        while True:
            proc, sub, feeder = self.proc, self._sub, self._feeder
            assert proc is not None and sub is not None and feeder is not None
            stderr_task = asyncio.create_task(self._read_stderr(proc))
            waiter = asyncio.create_task(proc.wait())
            cut = asyncio.create_task(sub.dropped.wait())
            try:
                await asyncio.wait({waiter, feeder, cut}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                cut.cancel()  # also when this task is cancelled, or it is destroyed while pending
            if self.closing:
                return
            if not waiter.done() and sub.error:
                # The upstream ended (refused, tuner lost) or we were too slow: ffmpeg only sees EOF.
                self.error = sub.error
                await terminate(proc)
                return
            rc = await proc.wait()
            await asyncio.gather(stderr_task, return_exceptions=True)
            feeder.cancel()
            if self.closing:
                sub.close()
                return
            if sub.error:
                sub.close()
                self.error = sub.error
                return
            lines = list(self.stderr_tail)
            retry_reason = None
            if self._replan:
                self._replan = False
                self._apply_plan()
                logger.info(
                    "Encoder %s/%s: %d audio tracks, restarting", self.channel, self.quality, len(self.audio_plan)
                )
                try:
                    await self._spawn()
                except OSError as exc:
                    sub.close()
                    self.error = f"Could not start ffmpeg: {exc}"
                    return
                sub.close()
                continue
            if self.has_audio and not self.audio_plan:
                codec = (self.source_info or {}).get("audio_codec")
                if "Unable to map stream at a:0" in " ".join(lines):
                    retry_reason = "no audio stream"  # video-only source: the HLS variant map can't include audio
                elif codec in UNDECODABLE_AUDIO:
                    self.audio_unsupported = UNDECODABLE_AUDIO[codec]
                    retry_reason = f"audio {self.audio_unsupported} can't be decoded"
                elif any("no decoder found" in ln or "Decoder (codec" in ln for ln in lines) and codec:
                    self.audio_unsupported = codec.upper()
                    retry_reason = f"audio {codec} can't be decoded"
            if retry_reason:
                self.has_audio = False
                logger.info("Encoder %s/%s: %s, retrying video-only", self.channel, self.quality, retry_reason)
                try:
                    await self._spawn()  # subscribes anew first, so the source never sees zero subscribers
                except OSError as exc:
                    sub.close()
                    self.error = f"Could not start ffmpeg: {exc}"
                    return
                sub.close()
                continue
            sub.close()
            if rc in (0, -15, 255):
                self.error = "Stream ended."
            else:
                self.error = explain_ffmpeg_error(lines, rc)
            logger.warning("Encoder %s/%s ended: %s", self.channel, self.quality, self.error)
            return


# ── Viewer ───────────────────────────────────────────────────────────────────


@dataclass
class Viewer:
    id: str
    username: str
    channel: str
    channel_name: str
    quality: str
    # "hls" = browser tile; "direct" = external player via an M3U link
    kind: str = "hls"
    started_at: float = field(default_factory=time.time)
    last_access: float = field(default_factory=time.monotonic)
    requested_quality: str | None = None  # set when the encoder budget put the viewer on another quality
    audio_unsupported: str | None = None  # direct viewers: codec we can't decode (hint from the lineup)
    encoder: HlsEncoder | None = None  # hls viewers
    sub: Subscription | None = None  # direct viewers: their subscription to the shared source
    proc: asyncio.subprocess.Process | None = None  # transcoded direct viewers: their own ffmpeg
    fail: str | None = None
    guest: bool = False  # a guest session: its tuner yields to signed-in users
    guest_ip: str = ""
    # Set when a direct viewer is stopped (admin Stop, reaper, revocation, shutdown).
    cancel: asyncio.Event = field(default_factory=asyncio.Event)

    def touch(self) -> None:
        self.last_access = time.monotonic()

    @property
    def error(self) -> str | None:
        if self.fail:
            return self.fail
        if self.encoder is not None:
            return self.encoder.error
        if self.sub is not None:
            return self.sub.error
        return None

    @property
    def running(self) -> bool:
        if self.encoder is not None:
            return self.encoder.running
        return self.error is None and not self.cancel.is_set()


class StreamManager:
    def __init__(
        self,
        hls_root: Path,
        ffmpeg: str = "ffmpeg",
        idle_timeout: int = 30,
        preset: str = "veryfast",
        transport: httpx.AsyncBaseTransport | None = None,
        max_transcodes: int | None = None,
        threads: int = 2,
    ):
        self.hls_root = hls_root
        self.ffmpeg = ffmpeg
        self.idle_timeout = idle_timeout
        self.preset = preset
        self.transport = transport  # tests: fake upstream
        # Concurrent ffmpeg transcodes: None = auto (one per tuner, i.e. the current tuner limit), 0 = unlimited.
        self.max_transcodes = max_transcodes
        self.threads = threads  # x264 threads per transcode
        self.viewers: dict[str, Viewer] = {}
        self.sources: dict[str, ChannelSource] = {}
        self.encoders: dict[tuple[str, str], HlsEncoder] = {}
        # When the tuner refuses at startup (often a tuner still being released
        # after a channel change), wait and try again before giving up.
        self.retry_delays: tuple[float, ...] = (1.5, 3.0)
        self.linger = LINGER_SECONDS
        self.queue_size = SUBSCRIBER_QUEUE
        self._lock = asyncio.Lock()
        self._reaper: asyncio.Task | None = None
        # Viewers ended on purpose for their owner to be told why: id -> (owner, reason, when). Short-lived.
        self.ended: dict[str, tuple[str, str, float]] = {}
        # Open live-update (SSE) connections: each waits on its own event, set whenever viewers start/stop/join/leave.
        self.watchers: set[asyncio.Event] = set()
        self.watcher_counts: dict[str, int] = {}

    def notify(self) -> None:
        for ev in self.watchers:
            ev.set()

    def channel_viewers(self) -> dict[str, int]:
        """Channel number -> how many viewers it has right now (counts only, no names)."""
        counts: dict[str, int] = {}
        for v in self.viewers.values():
            counts[v.channel] = counts.get(v.channel, 0) + 1
        return counts

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def start_reaper(self) -> None:
        shutil.rmtree(self.hls_root, ignore_errors=True)
        self.hls_root.mkdir(parents=True, exist_ok=True)
        if self._reaper is None:
            self._reaper = asyncio.create_task(self._reap_loop())

    async def shutdown(self) -> None:
        if self._reaper:
            self._reaper.cancel()
            self._reaper = None
        for vid in list(self.viewers):
            await self.stop(vid)
        for enc in list(self.encoders.values()):
            await enc.close()
        for src in list(self.sources.values()):
            src.close()
            await src.wait_closed()

    async def _reap_loop(self) -> None:
        while True:
            await asyncio.sleep(5)
            try:
                await self.reap_idle()
            except Exception:  # never let the reaper die
                logger.exception("Stream reaper error")

    async def reap_idle(self) -> list[str]:
        now = time.monotonic()
        stale = [v.id for v in self.viewers.values() if now - v.last_access > self.idle_timeout]
        for vid in stale:
            logger.info("Reaping idle viewer %s", vid)
            await self.stop(vid)
        return stale

    # ── queries ───────────────────────────────────────────────────────────────

    def tuners_in_use(self) -> int:
        return sum(1 for s in self.sources.values() if s.live)

    def device_usage(self) -> dict[str, int]:
        """Tuners OTADeck holds per device id."""
        out: dict[str, int] = {}
        for s in self.sources.values():
            if s.live:
                out[s.device_id] = out.get(s.device_id, 0) + 1
        return out

    def pending_by_device(self) -> dict[str, int]:
        """Sources still connecting, per device: the device doesn't count their tuner yet."""
        out: dict[str, int] = {}
        for s in self.sources.values():
            if s.live and not s.opened.is_set():
                out[s.device_id] = out.get(s.device_id, 0) + 1
        return out

    def device_of(self, viewer: Viewer) -> str | None:
        source = viewer.encoder.source if viewer.encoder is not None else viewer.sub.source if viewer.sub else None
        return source.device_id if source is not None and source.device_id else None

    def active_count(self) -> int:
        return self.tuners_in_use()

    def viewer_count(self) -> int:
        return len(self.viewers)

    def get(self, vid: str) -> Viewer | None:
        return self.viewers.get(vid)

    def shared_with(self, viewer: Viewer) -> int:
        return sum(1 for v in self.viewers.values() if v.channel == viewer.channel and v.id != viewer.id)

    def source_info(self, viewer: Viewer) -> dict | None:
        """Source format of the viewer's channel (from any encoder of it)."""
        if viewer.encoder is not None and viewer.encoder.source_info:
            return source_public(viewer.encoder.source_info)
        for (channel, _q), enc in self.encoders.items():
            if channel == viewer.channel and enc.source_info:
                return source_public(enc.source_info)
        return None

    def audio_unsupported(self, viewer: Viewer) -> str | None:
        """Name of the audio codec we can't decode ("AC-4"), as soon as it is known; None if the audio is fine."""
        if viewer.encoder is not None and viewer.encoder.audio_unsupported:
            return viewer.encoder.audio_unsupported
        if viewer.audio_unsupported:
            return viewer.audio_unsupported
        info = self.source_info(viewer)
        return UNDECODABLE_AUDIO.get((info or {}).get("audio_codec") or "")

    def label(self, viewer: Viewer) -> str:
        """Who a viewer is for admins: the account name, or "Guest (ip)"."""
        return (
            f"Guest ({viewer.guest_ip})"
            if viewer.guest and viewer.guest_ip
            else "Guest" if viewer.guest else viewer.username
        )

    def public(self, viewer: Viewer) -> dict:
        return {
            "id": viewer.id,
            "username": self.label(viewer),
            "guest": viewer.guest,
            "channel": viewer.channel,
            "channel_name": viewer.channel_name,
            "quality": viewer.quality,  # the quality actually served (may differ from the requested one)
            "requested_quality": viewer.requested_quality,
            "audio_unsupported": self.audio_unsupported(viewer),
            "started_at": int(viewer.started_at),
            "running": viewer.running,
            "error": viewer.error,
            "kind": viewer.kind,
            "shared_with": self.shared_with(viewer),
            "device_id": self.device_of(viewer),
            "source": self.source_info(viewer),
            "playlist": f"/api/streams/{viewer.id}/{MASTER_NAME}" if viewer.kind == "hls" else None,
        }

    # ── joining ───────────────────────────────────────────────────────────────

    def _on_source_closed(self, source: ChannelSource) -> None:
        if self.sources.get(source.channel) is source:
            del self.sources[source.channel]
        self.notify()

    def _on_encoder_closed(self, enc: HlsEncoder) -> None:
        key = (enc.channel, enc.quality)
        if self.encoders.get(key) is enc:
            del self.encoders[key]
        self.notify()

    def _source_idle(self, source: ChannelSource) -> bool:
        """True when nobody uses the source any more (only lingering encoders/subscribers keep it open)."""
        encoders = [e for e in self.encoders.values() if e.source is source]
        if any(e.viewers for e in encoders):
            return False
        consumers = {e._sub for e in encoders if e._sub}
        return not (set(source.subscribers) - consumers)  # else a direct viewer still uses it

    def busy_by_device(self) -> dict[str, int]:
        """Tuners per device held by sources somebody is using (idle lingering ones can be given up on demand)."""
        out: dict[str, int] = {}
        for s in self.sources.values():
            if s.live and not self._source_idle(s):
                out[s.device_id] = out.get(s.device_id, 0) + 1
        return out

    def _evict_idle(self) -> bool:
        """Free a tuner held only by lingering (unused) encoders/sources. True if one was freed."""
        for source in self.sources.values():
            if not source.live:
                continue
            if not self._source_idle(source):
                continue
            encoders = [e for e in self.encoders.values() if e.source is source]
            for enc in encoders:
                asyncio.create_task(enc.close())
            source.close()
            return True
        return False

    def transcodes_in_use(self) -> int:
        """ffmpeg transcodes counting against MAX_TRANSCODES: HLS encoders + transcoded M3U streams."""
        encoders = sum(1 for e in self.encoders.values() if not e.dead)
        direct = sum(1 for v in self.viewers.values() if v.kind == "direct" and v.quality != "source")
        return encoders + direct

    def transcode_budget(self, limit: int) -> int:
        """Effective MAX_TRANSCODES: auto follows the tuner limit, so every tuner can be watched in a browser."""
        return limit if self.max_transcodes is None else self.max_transcodes

    def _budget_full(self, limit: int) -> bool:
        budget = self.transcode_budget(limit)
        return budget > 0 and self.transcodes_in_use() >= budget

    def _alt_encoder(self, channel: str, quality: str) -> HlsEncoder | None:
        """A running encoder of this channel at another quality, the closest to the one wanted."""
        want = QUALITY_PROFILES[quality].max_height
        alts = [
            e
            for (c, _q), e in self.encoders.items()
            if c == channel and not e.dead and e.source.live and e.quality in QUALITY_PROFILES
        ]
        if not alts:
            return None
        return min(
            alts,
            key=lambda e: (abs(QUALITY_PROFILES[e.quality].max_height - want), -QUALITY_PROFILES[e.quality].max_height),
        )

    async def _free_transcode_slot(self) -> bool:
        """Close an encoder nobody is watching (only lingering) to make room. True if one was closed."""
        for enc in list(self.encoders.values()):
            if not enc.viewers and not enc.dead:
                await enc.close()
                return True
        return False

    # ── guests ────────────────────────────────────────────────────────────────

    def guest_channels(self) -> set[str]:
        """Distinct channels guests are watching right now."""
        return {v.channel for v in self.viewers.values() if v.guest}

    def _guest_only_sources(self) -> list[ChannelSource]:
        """Live sources every viewer of which is a guest (at least one), most recently started first."""
        out = []
        for source in self.sources.values():
            if not source.live:
                continue
            viewers = [v for v in self.viewers.values() if v.channel == source.channel]
            if viewers and all(v.guest for v in viewers):
                out.append(source)
        return sorted(out, key=lambda s: s.started_at, reverse=True)

    def remember_ended(self, viewer: Viewer, reason: str) -> None:
        now = time.monotonic()
        for vid in [k for k, (_o, _r, t) in self.ended.items() if now - t > ENDED_TTL]:
            del self.ended[vid]
        self.ended[viewer.id] = (viewer.username, reason, now)

    def ended_for(self, username: str) -> list[dict]:
        now = time.monotonic()
        return [
            {"id": vid, "reason": reason}
            for vid, (owner, reason, t) in self.ended.items()
            if owner == username and now - t <= ENDED_TTL
        ]

    async def _stop_guest_source(self, source: ChannelSource, reason: str) -> None:
        for v in [v for v in self.viewers.values() if v.channel == source.channel]:
            self.remember_ended(v, reason)
        await self.stop_channel(source.channel)

    async def _preempt_guests(self) -> bool:
        """Stop the guests' most recently started guest-only channel (a signed-in user needs the room). True if one."""
        victims = self._guest_only_sources()
        if not victims:
            return False
        logger.info("A signed-in user needs room: stopping guests on ch %s", victims[0].channel)
        await self._stop_guest_source(victims[0], GUEST_PREEMPTED)
        return True

    async def _make_room(self, channel: str, limit: int, guest: bool, guest_tuners: int) -> None:
        """Before a *new* source is opened: guests may take a tuner only within their cap and while one stays free
        for signed-in users; a signed-in user who finds every tuner busy takes the tuner of the guests'
        most recently started channel (never one a signed-in user also watches)."""
        source = self.sources.get(channel)
        if source is not None and source.live:
            return  # joining a channel that already plays costs nothing
        if guest:
            if len(self.guest_channels() - {channel}) >= max(1, guest_tuners):
                n = max(1, guest_tuners)
                raise StreamLimitError(
                    f"Guests can watch {n} channel{'s' if n != 1 else ''} at a time. Close one to switch, or sign in."
                )
            while self.tuners_in_use() >= limit - 1:
                if not self._evict_idle():
                    raise StreamLimitError(GUEST_NO_TUNER)
            return
        if self.tuners_in_use() >= limit and not self._evict_idle():
            await self._preempt_guests()

    def _source_for(
        self, channel: str, url: str, limit: int, candidates: list[tuple[str, str]] | None = None
    ) -> ChannelSource:
        source = self.sources.get(channel)
        if source is not None and source.live:
            return source
        if self.tuners_in_use() >= limit and not self._evict_idle():
            raise StreamLimitError(TUNERS_BUSY.format(limit=limit))
        source = ChannelSource(
            channel,
            url,
            candidates=candidates,
            retry_delays=self.retry_delays,
            linger=self.linger,
            unsub_linger=0.0,  # encoders linger already; the source follows its last subscriber at once
            queue_size=self.queue_size,
            transport=self.transport,
            on_closed=self._on_source_closed,
        )
        self.sources[channel] = source
        source.start()
        return source

    async def start(
        self,
        *,
        username: str,
        channel: str,
        channel_name: str,
        source_url: str,
        quality: str,
        limit: int,
        audio_codec: str = "",
        candidates: list[tuple[str, str]] | None = None,
        guest: bool = False,
        guest_ip: str = "",
        guest_tuners: int = 1,
    ) -> Viewer:
        """A browser tile joins a channel (HLS). Shares the channel's source and (channel, quality)'s encoder.

        When the transcode budget is full and the channel has an encoder at another quality, the viewer joins
        that one (viewer.quality says which); with none to join the call fails with StreamLimitError."""
        quality = requested = quality if quality in QUALITY_PROFILES else "medium"
        async with self._lock:
            enc = self.encoders.get((channel, quality))
            if enc is not None and enc.dead:
                self.encoders.pop((channel, quality), None)
                asyncio.create_task(enc.close())
                enc = None
            if enc is None and self._budget_full(limit):
                enc = self._alt_encoder(channel, quality)
                if enc is not None:
                    quality = enc.quality
                    logger.info("Transcode budget full: viewer of ch %s joins the %s encoder", channel, quality)
                elif not await self._free_transcode_slot() and not (not guest and await self._preempt_guests()):
                    src = self.sources.get(channel)
                    if (src is None or not src.live) and self.tuners_in_use() >= limit:
                        raise StreamLimitError(TUNERS_BUSY.format(limit=limit))  # the real reason, not the CPU budget
                    logger.warning("Transcode budget (%d) full: refusing a new encoder", self.transcode_budget(limit))
                    raise StreamLimitError(TRANSCODES_BUSY)
            await self._make_room(channel, limit, guest, guest_tuners)
            source = self._source_for(channel, source_url, limit, candidates)
            key = (channel, quality)
            if enc is not None and enc.source is not source:
                self.encoders.pop(key, None)
                asyncio.create_task(enc.close())
                enc = None
            if enc is None:
                enc = HlsEncoder(
                    channel,
                    quality,
                    source,
                    self.hls_root / uuid.uuid4().hex,
                    self.ffmpeg,
                    self.preset,
                    linger=self.linger,
                    on_closed=self._on_encoder_closed,
                    threads=self.threads,
                    audio_codec=audio_codec,
                )
                await enc.start()
                self.encoders[key] = enc
            viewer = Viewer(
                id=uuid.uuid4().hex,
                username=username,
                channel=channel,
                channel_name=channel_name,
                quality=quality,
                requested_quality=requested if requested != quality else None,
                encoder=enc,
                guest=guest,
                guest_ip=guest_ip,
            )
            enc.add_viewer(viewer.id)
            self.viewers[viewer.id] = viewer
            self.notify()
            logger.info("Viewer %s: %s joined ch %s (%s)", viewer.id[:8], username, channel, quality)
            return viewer

    async def start_direct(
        self,
        *,
        username: str,
        channel: str,
        channel_name: str,
        source_url: str,
        quality: str,
        limit: int,
        audio_codec: str = "",
        candidates: list[tuple[str, str]] | None = None,
    ) -> Viewer:
        """An external player (M3U link) joins a channel.

        The caller reads viewer.sub (the shared source's bytes: passthrough, or
        feeding its own ffmpeg when quality != "source"), touches the viewer as
        data flows, and calls stop() when the player goes away.
        """
        transcoded = quality != "source"
        async with self._lock:
            if transcoded and self._budget_full(limit) and not await self._free_transcode_slot():
                logger.warning("Transcode budget (%d) full: refusing a transcoded stream", self.transcode_budget(limit))
                raise StreamLimitError(TRANSCODES_BUSY)
            await self._make_room(channel, limit, False, 1)
            source = self._source_for(channel, source_url, limit, candidates)
            viewer = Viewer(
                id=uuid.uuid4().hex,
                username=username,
                channel=channel,
                channel_name=channel_name,
                quality=quality,
                kind="direct",
                sub=source.subscribe(slow_error=SLOW_TRANSCODE if transcoded else SLOW_VIEWER),
                audio_unsupported=UNDECODABLE_AUDIO.get(audio_codec.lower().replace("-", "")) if transcoded else None,
            )
            self.viewers[viewer.id] = viewer
            self.notify()
            logger.info("Direct viewer %s: %s joined ch %s (%s)", viewer.id[:8], username, channel, quality)
            return viewer

    # ── leaving ───────────────────────────────────────────────────────────────

    async def stop(self, vid: str, immediate: bool = False) -> bool:
        """Remove a viewer. Its encoder lingers (a reload re-uses it) unless `immediate`: then it closes at once."""
        viewer = self.viewers.pop(vid, None)
        if viewer is None:
            return False
        self.notify()
        viewer.cancel.set()
        if viewer.sub is not None:
            viewer.sub.close()
        if viewer.proc is not None and viewer.proc.returncode is None:
            try:
                viewer.proc.terminate()
            except ProcessLookupError:
                pass
        if viewer.encoder is not None:
            last = viewer.encoder.remove_viewer(vid)
            if last and immediate:
                await viewer.encoder.close()  # also releases the source (and so the tuner) when it was the last user
        logger.info("Viewer %s left ch %s", vid[:8], viewer.channel)
        return True

    async def stop_user(self, username: str, kind: str | None = None) -> int:
        """Stop a user's viewers (all, or only one kind). Returns how many were stopped."""
        ids = [v.id for v in self.viewers.values() if v.username == username and kind in (None, v.kind)]
        return sum([await self.stop(vid, immediate=True) for vid in ids])

    async def stop_guests(self, reason: str = GUEST_ENDED) -> int:
        """Stop every guest's streams (guest access turned off)."""
        ids = [v.id for v in self.viewers.values() if v.guest]
        for vid in ids:
            self.remember_ended(self.viewers[vid], reason)
        return sum([await self.stop(vid, immediate=True) for vid in ids])

    async def stop_channel(self, channel: str, by: str | None = None) -> int:
        """Stop every viewer of a channel (admin). Viewers other than `by` are told why, so they don't restart."""
        ids = [v.id for v in self.viewers.values() if v.channel == channel]
        if by is not None:
            for vid in ids:
                if self.viewers[vid].username != by:
                    self.remember_ended(self.viewers[vid], ADMIN_STOPPED)
        stopped = sum([await self.stop(vid, immediate=True) for vid in ids])
        # Encoders still lingering for this channel would hold the tuner: release it now.
        for (ch, _q), enc in list(self.encoders.items()):
            if ch == channel:
                await enc.close()
        source = self.sources.get(channel)
        if source is not None:
            source.close()
        return stopped

    async def wait_for_playlist(self, viewer: Viewer, timeout: float = 30.0) -> bool:
        # 30 s covers tuner lock + ffmpeg start + the retry budget (1.5 s + 3 s sleeps).
        """Wait until the viewer's encoder has written its first playlist (or failed)."""
        enc = viewer.encoder
        if enc is None:
            return False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if enc.ready:
                return True
            if enc.error is not None:
                return False
            viewer.touch()
            await asyncio.sleep(0.25)
        return enc.ready


def label_master(master: str, audio_plan: list[dict] | None = None) -> str:
    """Give the master playlist friendly names: CC1 "English", audio renditions "English"/"Français"/"Audio description".

    ffmpeg writes NAME from the instream id ("CC1") / "audio_1", and has no option to change it,
    so the master playlist is adjusted when it is served."""
    master = master.replace('NAME="CC1"', 'NAME="English"')
    if not audio_plan:
        return master

    def fix(m: re.Match) -> str:
        line = m.group(0)
        uri = re.search(r'URI="a(\d+)\.m3u8"', line)
        if not uri or int(uri.group(1)) >= len(audio_plan):
            return line
        n = int(uri.group(1))
        track = audio_plan[n]
        line = re.sub(r'NAME="[^"]*"', f'NAME="{audio_track_label(track, n)}"', line)
        two = _LANG_BY_CODE.get(track.get("lang") or "")
        if two:
            line = re.sub(r'LANGUAGE="[^"]*"', f'LANGUAGE="{two}"', line)
        if track.get("descriptive"):
            line = line.replace(",URI=", ',CHARACTERISTICS="public.accessibility.describes-video",URI=')
        return line

    return re.sub(r"^#EXT-X-MEDIA:TYPE=AUDIO.*$", fix, master, flags=re.M)


label_captions = label_master  # old name


def is_safe_segment_name(name: str) -> bool:
    """Only serve files ffmpeg wrote: seg_00001.ts, master.m3u8 or index.m3u8."""
    if name in (MASTER_NAME, PLAYLIST_NAME) or re.fullmatch(r"a\d{1,2}\.m3u8", name):
        return True
    # seg_00001.ts (one track) or seg_index_00001.ts / seg_a1_00001.ts (audio renditions)
    return re.fullmatch(r"seg_(?:(?:index|a\d{1,2})_)?\d+\.ts", name) is not None
