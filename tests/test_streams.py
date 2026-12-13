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
    assert cmd[-1] == str(tmp_path / "index.m3u8")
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
    assert "seg_00000.ts" in pl.text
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
