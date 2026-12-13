"""Live stream sessions: one ffmpeg process per watched tile, output as HLS.

Why HLS (and not fMP4-over-WebSocket like UHLD)?
    iPhone Safari has no Media Source Extensions, so the only thing that plays
    live video on every browser — Safari/iOS natively, Chrome/Firefox/Edge/
    Opera via hls.js — is HLS. It is also plain HTTP, so it passes through any
    reverse proxy or Kubernetes ingress without WebSocket configuration.

Pipeline per session:
    HDHomeRun (MPEG-TS, MPEG-2/AC-3, often 1080i)
      → ffmpeg: deinterlace, scale, H.264 + AAC
      → HLS playlist + 2 s .ts segments in HLS_DIR/<session-id>/
      → served by FastAPI to the authenticated owner

Sessions nobody is fetching (tab closed, phone locked) are reaped after
STREAM_IDLE_TIMEOUT seconds so tuners are released.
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
# Segments kept on disk per stream: 30 × 2 s = 60 s, so a paused viewer can
# resume where they left off. ~15 MB per stream at medium quality.
HLS_WINDOW_SEGMENTS = 30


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
    """All stream slots (or tuners) are in use."""


def build_ffmpeg_cmd(
    ffmpeg: str,
    source_url: str,
    out_dir: Path | None,
    quality: str,
    preset: str = "veryfast",
    output: str = "hls",
    audio: bool = True,
) -> list[str]:
    """Build the ffmpeg argv for one session. Pure function — unit tested.

    output="hls"    → HLS playlist + segments in out_dir (browser player)
    output="mpegts" → one continuous MPEG-TS on stdout (external players)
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
        "-i",
        source_url,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        vf,
        "-c:v",
        "libx264",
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
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ac",
        "2",
        "-ar",
        "48000",
    ]
    if output == "mpegts":
        return encode + ["-f", "mpegts", "-muxdelay", "0", "pipe:1"]
    assert out_dir is not None
    return encode + [
        "-f",
        "hls",
        "-hls_time",
        str(SEGMENT_SECONDS),
        "-hls_list_size",
        str(HLS_WINDOW_SEGMENTS),
        "-hls_flags",
        "delete_segments+independent_segments+omit_endlist+temp_file",
        "-hls_segment_type",
        "mpegts",
        "-hls_segment_filename",
        str(out_dir / "seg_%05d.ts"),
        # Master playlist declaring CEA-608 (CC1) so Safari/iOS native HLS offers captions.
        # name:index makes %v expand to "index" → the variant stays index.m3u8.
        "-master_pl_name",
        MASTER_NAME,
        "-var_stream_map",
        # a:0 only when the source has audio; _watch_loop retries with audio=False.
        "v:0,a:0,ccgroup:cc,name:index" if audio else "v:0,ccgroup:cc,name:index",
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

# ffmpeg's wording for an HTTP 5xx answer (it hides the exact code).
_REFUSAL_PHRASES = ("Server returned 5XX", "Server returned 503", "503 Service Unavailable")

PROBE_TIMEOUT = 3.0


def is_device_refusal(lines: list[str]) -> bool:
    """Did the tuner answer ffmpeg's request with an HTTP 5xx?"""
    text = " ".join(lines)
    return any(p in text for p in _REFUSAL_PHRASES)


@dataclass(frozen=True)
class ProbeResult:
    ok: bool  # the tuner accepts the stream right now
    message: str | None = None  # viewer-friendly reason when it doesn't
    permanent: bool = False  # retrying won't help (unknown channel, DRM)


async def probe_device_error(url: str, transport: httpx.AsyncBaseTransport | None = None) -> ProbeResult:
    """Ask the HDHomeRun directly why it refuses a stream (ffmpeg hides the code).

    Never raises: any problem probing just means "no extra information".
    """
    try:
        async with httpx.AsyncClient(timeout=PROBE_TIMEOUT, transport=transport) as client:
            async with client.stream("GET", url) as resp:
                if resp.status_code < 400:
                    return ProbeResult(ok=True)
                header = resp.headers.get("X-HDHomeRun-Error", "")
                code = header.split(" ", 1)[0]
                message = HDHOMERUN_ERRORS.get(code) or (
                    f"The HDHomeRun refused the stream ({header or f'HTTP {resp.status_code}'})."
                )
                return ProbeResult(ok=False, message=message, permanent=code in PERMANENT_ERRORS)
    except Exception as exc:  # noqa: BLE001 — diagnostics must fail softly
        logger.debug("Probe of %s failed: %s", url, exc)
        return ProbeResult(ok=False)


_LEVEL_TAG = re.compile(r"\[(info|verbose|debug|trace|warning|error|fatal|panic)\]\s?")
_QUIET_LEVELS = {"info", "verbose", "debug", "trace", "warning"}
_VIDEO_RE = re.compile(r"Stream #0:\d+.*?: Video: (\w+)(.*)")
_AUDIO_RE = re.compile(r"Stream #0:\d+.*?: Audio: (\w+)(.*)")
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
    return None


def source_label(source: dict | None) -> str | None:
    """Short resolution label, e.g. "1080i", "720p", "4K"."""
    if not source or not source.get("height"):
        return None
    if source["height"] >= 2160:
        return "4K"
    return f"{source['height']}{'i' if source.get('interlaced') else 'p'}"


def explain_ffmpeg_error(lines: list[str], returncode: int | None) -> str:
    """Turn ffmpeg stderr into a message a viewer can understand."""
    text = " ".join(lines)
    if is_device_refusal(lines):
        return "The HDHomeRun refused the stream. All tuners may be in use by another app or TV."
    if "404" in text or "Not Found" in text:
        return "This channel is not available right now."
    if "Connection refused" in text or "timed out" in text.lower():
        return "Could not reach the HDHomeRun."
    if lines:
        return f"Stream failed: {lines[-1][:200]}"
    return f"Stream ended unexpectedly (ffmpeg exit {returncode})."


@dataclass
class StreamSession:
    id: str
    username: str
    channel: str
    channel_name: str
    quality: str
    source_url: str
    out_dir: Path
    # "hls" = browser tile; "direct" = external player via an M3U link
    kind: str = "hls"
    started_at: float = field(default_factory=time.time)
    last_access: float = field(default_factory=time.monotonic)
    proc: asyncio.subprocess.Process | None = None
    error: str | None = None
    attempts: int = 0
    # One extra immediate attempt when the probe finds the tuner free again.
    bonus_retry_used: bool = False
    # Cleared when the source turns out to have no audio (var_stream_map can't map a:0).
    has_audio: bool = True
    stderr_tail: deque[str] = field(default_factory=lambda: deque(maxlen=20))
    # Source format learned from ffmpeg's input description (None until known).
    source: dict | None = None
    _tasks: list[asyncio.Task] = field(default_factory=list)
    # Set when a direct stream is stopped (admin Stop, reaper, shutdown).
    cancel: asyncio.Event = field(default_factory=asyncio.Event)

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

    def touch(self) -> None:
        self.last_access = time.monotonic()

    def source_public(self) -> dict | None:
        src = self.source
        if not src or "codec" not in src:
            return None
        return {
            "codec": src["codec"],
            "codec_label": CODEC_LABELS.get(src["codec"], src["codec"].upper()),
            "width": src["width"],
            "height": src["height"],
            "fps": src.get("fps"),
            "interlaced": src["interlaced"],
            "label": source_label(src),
            "audio_codec": src.get("audio_codec"),
            "audio_channels": src.get("audio_channels"),
        }

    def public(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "channel": self.channel,
            "channel_name": self.channel_name,
            "quality": self.quality,
            "started_at": int(self.started_at),
            "running": self.running,
            "error": self.error,
            "kind": self.kind,
            "source": self.source_public(),
            "playlist": f"/api/streams/{self.id}/{MASTER_NAME}" if self.kind == "hls" else None,
        }


class StreamManager:
    def __init__(self, hls_root: Path, ffmpeg: str = "ffmpeg", idle_timeout: int = 30, preset: str = "veryfast"):
        self.hls_root = hls_root
        self.ffmpeg = ffmpeg
        self.idle_timeout = idle_timeout
        self.preset = preset
        self.sessions: dict[str, StreamSession] = {}
        # When the tuner refuses at startup (often a tuner still being released
        # after a channel change), wait and try again before giving up.
        self.retry_delays: tuple[float, ...] = (1.5, 3.0)
        self._lock = asyncio.Lock()
        self._reaper: asyncio.Task | None = None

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
        for sid in list(self.sessions):
            await self.stop(sid)

    async def _reap_loop(self) -> None:
        while True:
            await asyncio.sleep(5)
            try:
                await self.reap_idle()
            except Exception:  # never let the reaper die
                logger.exception("Stream reaper error")

    async def reap_idle(self) -> list[str]:
        now = time.monotonic()
        stale = [s.id for s in self.sessions.values() if now - s.last_access > self.idle_timeout]
        for sid in stale:
            logger.info("Reaping idle stream %s", sid)
            await self.stop(sid)
        return stale

    # ── public API ────────────────────────────────────────────────────────────

    def active_count(self) -> int:
        return sum(1 for s in self.sessions.values() if s.running or s.error is None)

    async def start(
        self,
        *,
        username: str,
        channel: str,
        channel_name: str,
        source_url: str,
        quality: str,
        limit: int,
    ) -> StreamSession:
        async with self._lock:
            # Failed sessions don't hold a tuner — clean them up first.
            for s in [s for s in self.sessions.values() if s.error is not None]:
                await self._stop_locked(s.id)
            if self.active_count() >= limit:
                raise StreamLimitError(f"Stream limit reached ({limit}). Close a stream to start another.")

            sid = uuid.uuid4().hex
            out_dir = self.hls_root / sid
            out_dir.mkdir(parents=True, exist_ok=True)
            session = StreamSession(
                id=sid,
                username=username,
                channel=channel,
                channel_name=channel_name,
                quality=quality if quality in QUALITY_PROFILES else "medium",
                source_url=source_url,
                out_dir=out_dir,
            )
            try:
                await self._spawn(session)
            except FileNotFoundError as exc:
                shutil.rmtree(out_dir, ignore_errors=True)
                raise RuntimeError("ffmpeg is not installed") from exc
            session._tasks.append(asyncio.create_task(self._watch(session)))
            self.sessions[sid] = session
            logger.info("Started stream %s: %s ch %s (%s)", sid, username, channel, session.quality)
            return session

    async def start_direct(
        self,
        *,
        username: str,
        channel: str,
        channel_name: str,
        source_url: str,
        quality: str,
        limit: int,
    ) -> StreamSession:
        """Reserve a stream slot for an external player (M3U link).

        The caller pumps the bytes and calls stop() when the player goes away;
        it must touch() the session as data flows so the reaper leaves it be.
        quality "source" = passthrough (no ffmpeg); otherwise the caller
        attaches an ffmpeg process to session.proc so stop() can kill it.
        """
        async with self._lock:
            for s in [s for s in self.sessions.values() if s.error is not None]:
                await self._stop_locked(s.id)
            if self.active_count() >= limit:
                raise StreamLimitError(f"Stream limit reached ({limit}). Close a stream to start another.")
            sid = uuid.uuid4().hex
            session = StreamSession(
                id=sid,
                username=username,
                channel=channel,
                channel_name=channel_name,
                quality=quality,
                source_url=source_url,
                out_dir=self.hls_root / sid,  # never created for direct streams
                kind="direct",
            )
            self.sessions[sid] = session
            logger.info("Started direct stream %s: %s ch %s (%s)", sid, username, channel, quality)
            return session

    async def stop(self, sid: str) -> bool:
        async with self._lock:
            return await self._stop_locked(sid)

    async def stop_user(self, username: str, kind: str | None = None) -> int:
        """Stop a user's sessions (all, or only one kind). Returns how many were stopped."""
        async with self._lock:
            ids = [s.id for s in self.sessions.values() if s.username == username and kind in (None, s.kind)]
            return sum([await self._stop_locked(sid) for sid in ids])

    def get(self, sid: str) -> StreamSession | None:
        return self.sessions.get(sid)

    async def wait_for_playlist(self, session: StreamSession, timeout: float = 30.0) -> bool:
        # 30 s covers tuner lock + ffmpeg start + the retry budget
        # (1.5 s + 3 s sleeps, up to 4 attempts, 3 s probes).
        """Wait until ffmpeg has written the first playlist (or failed)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if session.playlist_path.exists() and session.master_path.exists():
                return True
            if session.error is not None:
                return False
            session.touch()
            await asyncio.sleep(0.25)
        return session.playlist_path.exists() and session.master_path.exists()

    # ── internals ─────────────────────────────────────────────────────────────

    async def _spawn(self, session: StreamSession) -> None:
        session.attempts += 1
        session.stderr_tail.clear()
        cmd = build_ffmpeg_cmd(
            self.ffmpeg, session.source_url, session.out_dir, session.quality, self.preset, audio=session.has_audio
        )
        session.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )

    async def _respawn(self, session: StreamSession) -> bool:
        """Start ffmpeg again for a session — under the lock, so a concurrent
        stop() either removes the session first (we don't spawn) or runs after
        and terminates the new process. No orphaned ffmpeg can hold a tuner."""
        async with self._lock:
            if session.id not in self.sessions:
                return False
            try:
                await self._spawn(session)
            except OSError as exc:
                session.error = f"Could not start ffmpeg: {exc}"
                logger.error("Stream %s: respawn failed: %s", session.id, exc)
                return False
            return True

    async def _watch(self, session: StreamSession) -> None:
        try:
            await self._watch_loop(session)
        except asyncio.CancelledError:
            raise
        except Exception:  # never leave a session stuck in "starting"
            logger.exception("Stream %s watcher crashed", session.id)
            if session.error is None:
                session.error = "Stream failed unexpectedly."

    async def _watch_loop(self, session: StreamSession) -> None:
        while True:
            proc = session.proc
            assert proc is not None and proc.stderr is not None
            reading_input = True  # input Stream lines come before "Output #"; later ones are our own transcode
            while True:
                line = await proc.stderr.readline()
                if not line:
                    break
                level, text = split_log_level(line.decode(errors="replace").strip())
                if text:
                    if level == "info" and reading_input and is_output_boundary(text):
                        reading_input = False
                    if level == "info" and reading_input:
                        found = parse_source_line(text, session.source)
                        if found is not None:
                            session.source = found
                    if level not in _QUIET_LEVELS:
                        session.stderr_tail.append(text)
                    logger.debug("ffmpeg[%s]: %s", session.id[:8], text)
            rc = await proc.wait()
            if session.id not in self.sessions:
                return  # stopped on purpose
            if rc in (0, -15, 255):
                session.error = session.error or "Stream ended."
                return

            lines = list(session.stderr_tail)
            if session.has_audio and any("Unable to map stream at a:0" in ln for ln in lines):
                # Video-only source: the HLS variant map can't include audio.
                session.has_audio = False
                logger.info("Stream %s: no audio stream, retrying video-only", session.id)
                if not await self._respawn(session):
                    return
                continue
            message = explain_ffmpeg_error(lines, rc)
            # Only refusals while starting are retried; a stream that was
            # already playing and then died is reported straight away.
            if is_device_refusal(lines) and not session.playlist_path.exists():
                probe = await probe_device_error(session.source_url)
                if session.id not in self.sessions:
                    return
                retries_used = session.attempts - 1
                if not probe.permanent and retries_used < len(self.retry_delays):
                    delay = 0.0 if probe.ok else self.retry_delays[retries_used]
                elif probe.ok and not session.bonus_retry_used:
                    session.bonus_retry_used = True
                    delay = 0.0
                else:
                    delay = None
                if delay is not None:
                    logger.info("Stream %s: tuner refused, retrying in %.1fs", session.id, delay)
                    await asyncio.sleep(delay)
                    if not await self._respawn(session):
                        return
                    continue
                message = probe.message or message
            session.error = message
            logger.warning("Stream %s ended after %d attempt(s): %s", session.id, session.attempts, message)
            return

    async def _stop_locked(self, sid: str) -> bool:
        session = self.sessions.pop(sid, None)
        if session is None:
            return False
        session.cancel.set()
        proc = session.proc
        if proc and proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=3)
            except (ProcessLookupError, asyncio.TimeoutError):
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        for t in session._tasks:
            t.cancel()
        shutil.rmtree(session.out_dir, ignore_errors=True)
        logger.info("Stopped stream %s", sid)
        return True


def is_safe_segment_name(name: str) -> bool:
    """Only serve files ffmpeg wrote: seg_00001.ts, master.m3u8 or index.m3u8."""
    if name in (MASTER_NAME, PLAYLIST_NAME):
        return True
    return name.startswith("seg_") and name.endswith(".ts") and name[4:-3].isdigit() and os.sep not in name
