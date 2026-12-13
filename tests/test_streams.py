from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from backend.deps import get_device
from backend.hdhomerun.client import HDHomeRunClient
from backend.hdhomerun.streams import (
    StreamLimitError,
    StreamManager,
    build_ffmpeg_cmd,
    explain_ffmpeg_error,
    is_device_refusal,
    is_safe_segment_name,
    probe_device_error,
)
from backend.main import app
from tests.conftest import FAKE_FFMPEG, login

LINEUP = [
    {"GuideNumber": "2.1", "GuideName": "ONE", "URL": "http://hdhr/auto/v2.1"},
    {"GuideNumber": "4.1", "GuideName": "TWO", "URL": "http://hdhr/auto/v4.1"},
    {"GuideNumber": "5.1", "GuideName": "THREE", "URL": "http://hdhr/auto/v5.1"},
    {"GuideNumber": "6.1", "GuideName": "BUSY", "URL": "http://hdhr/auto/busy"},
    {"GuideNumber": "9.1", "GuideName": "PAY", "URL": "http://hdhr/auto/v9.1", "DRM": 1},
]


class StubDevice(HDHomeRunClient):
    async def discover(self, use_cache: bool = True) -> dict:
        return {"TunerCount": 3}

    async def lineup(self, use_cache: bool = True) -> list[dict]:
        return LINEUP


@pytest.fixture
def stub_device():
    app.dependency_overrides[get_device] = lambda: StubDevice(host="hdhr")
    yield
    app.dependency_overrides.pop(get_device, None)


# ── pure functions ───────────────────────────────────────────────────────────


def test_ffmpeg_cmd_profiles(tmp_path: Path):
    cmd = build_ffmpeg_cmd("ffmpeg", "http://h/auto/v5.1", tmp_path, "low")
    joined = " ".join(cmd)
    assert cmd[0] == "ffmpeg"
    assert "http://h/auto/v5.1" in cmd
    assert r"min(ih\,360)" in joined
    assert "800k" in cmd
    assert cmd[-1] == str(tmp_path / "%v.m3u8")
    assert cmd[cmd.index("-master_pl_name") + 1] == "master.m3u8"
    assert cmd[cmd.index("-var_stream_map") + 1] == "v:0,a:0,ccgroup:cc,name:index"
    assert "instreamid:CC1" in cmd[cmd.index("-cc_stream_map") + 1]
    assert "libx264" in cmd and "aac" in cmd and "hls" in cmd
    # unknown quality falls back to medium
    assert r"min(ih\,540)" in " ".join(build_ffmpeg_cmd("ffmpeg", "u", tmp_path, "ultra"))


def test_explain_errors():
    assert "refused" in explain_ffmpeg_error(["Server returned 5XX Server Error reply"], 1)
    assert "not available" in explain_ffmpeg_error(["Server returned 404 Not Found"], 1)
    assert "exit 1" in explain_ffmpeg_error([], 1)


@pytest.mark.parametrize(
    "name,ok",
    [
        ("index.m3u8", True),
        ("master.m3u8", True),
        ("seg_00001.ts", True),
        ("../x.ts", False),
        ("seg_..ts", False),
        ("seg_1/../../a.ts", False),
        ("other.m3u8", False),
    ],
)
def test_segment_names(name, ok):
    assert is_safe_segment_name(name) is ok


# ── manager ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_manager_limit_and_stop(tmp_path):
    m = StreamManager(hls_root=tmp_path, ffmpeg=str(FAKE_FFMPEG))
    kw = dict(username="u", channel_name="c", quality="low", limit=2)
    a = await m.start(channel="1", source_url="http://h/1", **kw)
    await m.start(channel="2", source_url="http://h/2", **kw)
    with pytest.raises(StreamLimitError):
        await m.start(channel="3", source_url="http://h/3", **kw)
    assert await m.wait_for_playlist(a, timeout=5)
    await m.stop(a.id)
    assert not a.out_dir.exists()
    await m.start(channel="3", source_url="http://h/3", **kw)
    assert m.active_count() == 2
    await m.shutdown()
    assert m.sessions == {}


@pytest.mark.asyncio
async def test_manager_reaps_idle(tmp_path):
    m = StreamManager(hls_root=tmp_path, ffmpeg=str(FAKE_FFMPEG), idle_timeout=0)
    s = await m.start(username="u", channel="1", channel_name="c", source_url="http://h/1", quality="low", limit=4)
    await asyncio.sleep(0.05)
    assert await m.reap_idle() == [s.id]
    assert m.sessions == {}


@pytest.mark.asyncio
async def test_manager_reports_busy_tuner(tmp_path):
    m = StreamManager(hls_root=tmp_path, ffmpeg=str(FAKE_FFMPEG))
    m.retry_delays = (0.05, 0.05)
    s = await m.start(username="u", channel="1", channel_name="c", source_url="http://h/busy", quality="low", limit=4)
    assert await m.wait_for_playlist(s, timeout=5) is False
    assert s.attempts == 3  # first try + 2 retries
    assert "refused" in (s.error or "")
    # failed sessions don't count against the limit
    await m.start(username="u", channel="2", channel_name="c", source_url="http://h/2", quality="low", limit=1)
    await m.shutdown()


# ── HTTP API ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_stream_api_flow(client, stub_device):
    await login(client)
    r = await client.post("/api/streams", json={"channel": "2.1"})
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["quality"] == "medium"

    pl = await client.get(s["playlist"])
    assert pl.status_code == 200
    assert pl.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    assert s["playlist"].endswith("/master.m3u8")
    assert "index.m3u8" in pl.text  # master points at the variant
    variant = await client.get(f"/api/streams/{s['id']}/index.m3u8")
    assert variant.status_code == 200 and "seg_00000.ts" in variant.text
    assert (await client.get(f"/api/streams/{s['id']}/other.m3u8")).status_code == 404
    seg = await client.get(f"/api/streams/{s['id']}/seg_00000.ts")
    assert seg.status_code == 200 and seg.content == b"segment"

    listing = (await client.get("/api/streams")).json()
    assert listing["active"] == 1 and listing["limit"] == 3  # capped by TunerCount

    assert (await client.delete(f"/api/streams/{s['id']}")).status_code == 204
    assert (await client.get(s["playlist"])).status_code == 404


@pytest.mark.asyncio
async def test_stream_api_rejects(client, stub_device):
    await login(client)
    assert (await client.post("/api/streams", json={"channel": "99.9"})).status_code == 404
    assert (await client.post("/api/streams", json={"channel": "9.1"})).status_code == 422  # DRM
    for ch in ("2.1", "4.1", "5.1"):
        assert (await client.post("/api/streams", json={"channel": ch})).status_code == 201
    r = await client.post("/api/streams", json={"channel": "2.1"})
    assert r.status_code == 429


@pytest.mark.asyncio
async def test_streams_are_private(client, stub_device):
    await login(client)
    await client.post("/api/users", json={"username": "other", "password": "otherpw"})
    s = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    client.cookies.clear()
    await login(client, "other", "otherpw")
    assert (await client.get(s["playlist"])).status_code == 404
    assert (await client.delete(f"/api/streams/{s['id']}")).status_code == 404
    assert (await client.get("/api/streams")).json()["streams"] == []


@pytest.mark.asyncio
async def test_viewer_sees_and_stops_only_own_streams(client, stub_device):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    admin_stream = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    mine = (await client.post("/api/streams", json={"channel": "4.1"})).json()
    listing = (await client.get("/api/streams")).json()
    assert [s["id"] for s in listing["streams"]] == [mine["id"]]
    assert all(s["username"] == "kid" for s in listing["streams"])
    assert (await client.delete(f"/api/streams/{admin_stream['id']}")).status_code == 404
    assert (await client.delete(f"/api/streams/{mine['id']}")).status_code == 204
    assert (await client.get("/api/streams")).json()["streams"] == []
    client.cookies.clear()
    await login(client)
    assert [s["id"] for s in (await client.get("/api/streams")).json()["streams"]] == [admin_stream["id"]]


@pytest.mark.asyncio
async def test_manager_retries_transient_refusal(tmp_path):
    m = StreamManager(hls_root=tmp_path, ffmpeg=str(FAKE_FFMPEG))
    m.retry_delays = (0.05, 0.05)
    s = await m.start(username="u", channel="1", channel_name="c", source_url="http://h/flaky", quality="low", limit=4)
    assert await m.wait_for_playlist(s, timeout=5) is True
    assert s.attempts == 2 and s.error is None
    await m.shutdown()


@pytest.mark.asyncio
async def test_probe_translates_hdhomerun_error_codes():
    def handler(req: httpx.Request) -> httpx.Response:
        code = req.url.path.rsplit("/", 1)[-1]
        return httpx.Response(503, headers={"X-HDHomeRun-Error": f"{code} Something"})

    t = httpx.MockTransport(handler)
    busy = await probe_device_error("http://h/auto/805", t)
    assert "in use" in busy.message and not busy.permanent and not busy.ok
    assert "signal" in (await probe_device_error("http://h/auto/807", t)).message
    drm = await probe_device_error("http://h/auto/811", t)
    assert "copy-protected" in drm.message and drm.permanent
    assert "999 Something" in (await probe_device_error("http://h/auto/999", t)).message
    ok = httpx.MockTransport(lambda r: httpx.Response(200, content=b"ts"))
    assert (await probe_device_error("http://h/auto/v5.1", ok)).ok


@pytest.mark.asyncio
async def test_probe_never_raises():
    def boom(req):
        raise ValueError("weird")

    res = await probe_device_error("http://h/auto/v5.1", httpx.MockTransport(boom))
    assert res.ok is False and res.message is None


def test_refusal_detection_is_specific():
    assert is_device_refusal(["Error opening input files: Server returned 5XX Server Error reply"])
    assert not is_device_refusal(["Stream #0:1503: invalid data, packet size 1503"])


@pytest.mark.asyncio
async def test_stop_during_retry_leaves_no_ffmpeg(tmp_path):
    m = StreamManager(hls_root=tmp_path, ffmpeg=str(FAKE_FFMPEG))
    m.retry_delays = (0.3, 0.3)
    s = await m.start(username="u", channel="1", channel_name="c", source_url="http://h/busy", quality="low", limit=4)
    await asyncio.sleep(0.15)  # first attempt has failed; watcher is sleeping before the retry
    await m.stop(s.id)
    await asyncio.sleep(0.5)  # past the retry delay
    assert s.attempts == 1  # no respawn after stop
    assert s.proc is None or s.proc.returncode is not None


def test_hls_cmd_without_audio_omits_audio_from_variant_map(tmp_path):
    cmd = build_ffmpeg_cmd("ffmpeg", "u", tmp_path, "low", audio=False)
    assert cmd[cmd.index("-var_stream_map") + 1] == "v:0,ccgroup:cc,name:index"
    cmd = build_ffmpeg_cmd("ffmpeg", "u", tmp_path, "low")
    assert cmd[cmd.index("-var_stream_map") + 1].startswith("v:0,a:0,")


# ── source format parsing ─────────────────────────────────────────────────────

from backend.hdhomerun.streams import StreamSession, parse_source_line, source_label, split_log_level  # noqa: E402

LINES = {
    "1080i": (
        "Stream #0:0[0x31]: Video: mpeg2video (Main) ([2][0][0][0] / 0x0002), yuv420p(tv, top first), "
        "1920x1080 [SAR 1:1 DAR 16:9], 29.97 fps, 29.97 tbr, 90k tbn",
        "Stream #0:1[0x34](eng): Audio: ac3 ([129][0][0][0] / 0x0081), 48000 Hz, 5.1(side), fltp, 384 kb/s",
    ),
    "720p": (
        "Stream #0:0[0x31]: Video: h264 (High) ([27][0][0][0] / 0x001B), yuv420p(tv, bt709, progressive), "
        "1280x720 [SAR 1:1 DAR 16:9], 59.94 fps, 59.94 tbr, 90k tbn",
        "Stream #0:1[0x34]: Audio: aac (LC) ([15][0][0][0] / 0x000F), 48000 Hz, stereo, fltp, 128 kb/s",
    ),
    "480i": (
        "Stream #0:0[0x31]: Video: mpeg2video (Main), yuv420p(tv, bottom first), "
        "720x480 [SAR 8:9 DAR 4:3], 29.97 fps, 29.97 tbr, 90k tbn",
        "Stream #0:1[0x34]: Audio: ac3, 48000 Hz, stereo, fltp, 192 kb/s",
    ),
    "4K": (
        "Stream #0:0[0x31]: Video: hevc (Main 10) (hev1 / 0x31766568), yuv420p10le(tv, bt2020nc/bt2020/smpte2084), "
        "3840x2160 [SAR 1:1 DAR 16:9], 59.94 fps, 59.94 tbr, 90k tbn",
        "Stream #0:1[0x34]: Audio: eac3, 48000 Hz, 5.1(side), fltp",
    ),
}


def _parse(label):
    info = None
    for line in LINES[label]:
        info = parse_source_line(line, info) or info
    return info


def test_parse_source_1080i_mpeg2():
    info = _parse("1080i")
    assert (info["codec"], info["width"], info["height"], info["interlaced"]) == ("mpeg2video", 1920, 1080, True)
    assert info["fps"] == 29.97
    assert (info["audio_codec"], info["audio_channels"]) == ("ac3", 6)
    assert source_label(info) == "1080i"


def test_parse_source_720p_h264():
    info = _parse("720p")
    assert (info["codec"], info["width"], info["height"], info["interlaced"]) == ("h264", 1280, 720, False)
    assert info["audio_channels"] == 2
    assert source_label(info) == "720p"


def test_parse_source_480i_and_4k():
    assert source_label(_parse("480i")) == "480i"
    info = _parse("4K")
    assert (info["codec"], info["height"]) == ("hevc", 2160)
    assert source_label(info) == "4K"


def test_parse_source_ignores_other_lines_and_output():
    assert parse_source_line("Stream #0:0: Video: h264, yuv420p, 1280x720, 30 fps") is not None
    assert parse_source_line("Duration: 00:00:09.85, start: 1.0, bitrate: 8278 kb/s") is None
    first = _parse("720p")
    # A second video stream never overrides the first one.
    assert parse_source_line(LINES["1080i"][0], first) is None


def test_split_log_level():
    assert split_log_level("[tcp @ 0x1] [error] Connection refused") == ("error", "[tcp @ 0x1] Connection refused")
    assert split_log_level("[info]   Stream #0:0: Video") == ("info", "Stream #0:0: Video")
    assert split_log_level("plain") == (None, "plain")


def test_public_includes_source(tmp_path):
    s = StreamSession("i", "u", "3.1", "WCAX", "high", "http://x", tmp_path)
    assert s.public()["source"] is None
    s.source = _parse("1080i")
    src = s.public()["source"]
    assert src["label"] == "1080i" and src["codec_label"] == "MPEG-2" and src["audio_channels"] == 6


def test_ffmpeg_sample_source():
    import shutil
    import subprocess
    from pathlib import Path

    sample = Path("/root/hddev/samples/cc-sample-3.1.ts")
    if not sample.exists() or not shutil.which("ffmpeg"):
        import pytest

        pytest.skip("sample or ffmpeg missing")
    out = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "level+info",
            "-nostats",
            "-i",
            str(sample),
            "-t",
            "1",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    ).stderr
    info = None
    for raw in out.splitlines():
        level, text = split_log_level(raw)
        if level == "info":
            info = parse_source_line(text, info) or info
    assert (info["codec"], info["width"], info["height"], info["interlaced"]) == ("mpeg2video", 1920, 1080, True)
    assert source_label(info) == "1080i"


def test_output_boundary_and_sizeless_input():
    from backend.hdhomerun.streams import is_output_boundary

    inp = "Stream #0:0[0x31]: Video: mpeg2video ([2][0][0][0] / 0x0002), none(tv, top first), 29.97 fps, 29.97 tbr, 90k tbn"
    out = "Stream #0:0: Video: h264, yuv420p(tv, progressive), 640x360 [SAR 1:1 DAR 16:9], q=2-31, 800 kb/s, 30 fps, 90k tbn"
    assert parse_source_line(inp) is None  # no size yet: stay unknown
    assert not is_output_boundary(inp)
    assert is_output_boundary("Output #0, hls, to '/tmp/x/index.m3u8':")
    assert is_output_boundary("Stream #0:0 -> #0:0 (mpeg2video (native) -> h264 (libx264))")
    assert is_output_boundary("Stream mapping:")
    # The drain loop stops parsing at the boundary, so the output line is never offered as the source.
    info = None
    for text in [inp, "Output #0, hls, to 'x':", out]:
        if is_output_boundary(text):
            break
        info = parse_source_line(text, info) or info
    assert info is None


@pytest.mark.asyncio
async def test_keepalive_prevents_reap(client, stub_device):
    await login(client)
    s = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    m = app.state.streams
    m.idle_timeout = 60
    m.sessions[s["id"]].last_access -= 10_000
    assert (await client.post(f"/api/streams/{s['id']}/keepalive")).status_code == 204
    assert await m.reap_idle() == []
    assert (await client.post("/api/streams/nope/keepalive")).status_code == 404
    await client.post("/api/users", json={"username": "other", "password": "otherpw"})
    client.cookies.clear()
    assert (await client.post(f"/api/streams/{s['id']}/keepalive")).status_code == 401
    await login(client, "other", "otherpw")
    assert (await client.post(f"/api/streams/{s['id']}/keepalive")).status_code == 404
