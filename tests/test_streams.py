from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from backend.deps import get_device
from backend.hdhomerun.client import HDHomeRunClient
from backend.hdhomerun.streams import (
    ChannelSource,
    StreamLimitError,
    StreamManager,
    build_ffmpeg_cmd,
    explain_ffmpeg_error,
    is_safe_segment_name,
)
from backend.main import app
from tests.conftest import FAKE_FFMPEG, login
from tests.fake_upstream import FakeUpstream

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


async def eventually(cond, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        await asyncio.sleep(0.02)
    return cond()


def make_manager(tmp_path: Path, upstream: FakeUpstream, **kw) -> StreamManager:
    m = StreamManager(hls_root=tmp_path, ffmpeg=str(FAKE_FFMPEG), transport=upstream.transport, **kw)
    m.retry_delays = (0.05, 0.05)
    m.linger = 0.3
    return m


def join_kw(channel: str = "1", quality: str = "low", username: str = "u", limit: int = 4) -> dict:
    return dict(
        username=username,
        channel=channel,
        channel_name="c",
        source_url=f"http://hdhr/auto/v{channel}",
        quality=quality,
        limit=limit,
    )


# ── pure functions ───────────────────────────────────────────────────────────


def test_ffmpeg_cmd_profiles(tmp_path: Path):
    cmd = build_ffmpeg_cmd("ffmpeg", tmp_path, "low")
    joined = " ".join(cmd)
    assert cmd[0] == "ffmpeg"
    # the MPEG-TS source comes in on stdin, fed from the shared channel source
    assert cmd[cmd.index("-i") + 1] == "pipe:0" and cmd[cmd.index("-i") - 1] == "mpegts"
    assert r"min(ih\,360)" in joined
    assert "800k" in cmd
    assert cmd[-1] == str(tmp_path / "%v.m3u8")
    assert cmd[cmd.index("-master_pl_name") + 1] == "master.m3u8"
    assert cmd[cmd.index("-var_stream_map") + 1] == "v:0,a:0,ccgroup:cc,name:index"
    assert "instreamid:CC1" in cmd[cmd.index("-cc_stream_map") + 1]
    assert "libx264" in cmd and "aac" in cmd and "hls" in cmd
    # unknown quality falls back to medium
    assert r"min(ih\,540)" in " ".join(build_ffmpeg_cmd("ffmpeg", tmp_path, "ultra"))


def test_ffmpeg_cmd_mpegts_output():
    cmd = build_ffmpeg_cmd("ffmpeg", None, "high", output="mpegts")
    assert cmd[cmd.index("-i") + 1] == "pipe:0"
    assert cmd[-3:] == ["-muxdelay", "0", "pipe:1"] and "mpegts" in cmd
    assert "3500k" in cmd


def test_explain_errors():
    assert "not good" in explain_ffmpeg_error(["not good"], 1)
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


# ── ChannelSource ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_source_fans_out_whole_packets():
    up = FakeUpstream()
    up.max_chunks = 3
    src = ChannelSource("1", "http://hdhr/auto/v1", transport=up.transport)
    a, b = src.subscribe(), src.subscribe()
    src.start()
    got = []
    while (chunk := await a.get()) is not None:
        assert len(chunk) % 188 == 0
        got.append(chunk)
    assert b"".join(got) == up.chunk * 3
    assert a.error and "stopped sending" in a.error  # upstream EOF ends subscribers with an explanation
    assert up.opened == ["/auto/v1"]
    await src.wait_closed()
    src.close()


@pytest.mark.asyncio
async def test_stalled_subscriber_is_dropped_without_blocking_others():
    up = FakeUpstream()
    up.interval = 0.001
    src = ChannelSource("1", "http://hdhr/auto/v1", transport=up.transport, queue_size=4)
    stalled = src.subscribe()
    healthy = src.subscribe(maxsize=10_000)
    src.start()
    received = 0
    while received < 50:  # keeps flowing long after the stalled queue (4 chunks) filled up
        assert await asyncio.wait_for(healthy.get(), 2) is not None
        received += 1
    assert stalled.ended and "too slow" in (stalled.error or "")
    assert stalled not in src.subscribers and healthy in src.subscribers
    assert await stalled.get() is None
    src.close()
    await src.wait_closed()


@pytest.mark.asyncio
async def test_source_refusal_messages_and_retry():
    up = FakeUpstream()
    up.refusals["/auto/805"] = "805 All Tuners In Use"
    up.refusals["/auto/811"] = "811 Protected"
    s805 = ChannelSource("a", "http://hdhr/auto/805", transport=up.transport, retry_delays=(0.01, 0.01))
    sub = s805.subscribe()
    s805.start()
    assert await sub.get() is None
    assert "in use" in sub.error and up.count("/auto/805") == 3  # first try + 2 retries
    s811 = ChannelSource("b", "http://hdhr/auto/811", transport=up.transport, retry_delays=(0.01, 0.01))
    sub = s811.subscribe()
    s811.start()
    assert await sub.get() is None
    assert "copy-protected" in sub.error and up.count("/auto/811") == 1  # permanent: no retry


@pytest.mark.asyncio
async def test_source_retries_transient_refusal_then_streams():
    up = FakeUpstream()
    up.refusals["/auto/v1"] = "805 All Tuners In Use"
    src = ChannelSource("1", "http://hdhr/auto/v1", transport=up.transport, retry_delays=(0.2, 0.2))
    sub = src.subscribe()
    src.start()
    await asyncio.sleep(0.05)
    del up.refusals["/auto/v1"]  # a tuner got released
    assert await asyncio.wait_for(sub.get(), 2) == up.chunk
    assert up.count("/auto/v1") == 2
    src.close()
    await src.wait_closed()


@pytest.mark.asyncio
async def test_source_lingers_then_closes():
    up = FakeUpstream()
    src = ChannelSource("1", "http://hdhr/auto/v1", transport=up.transport, linger=0.3)
    sub = src.subscribe()
    src.start()
    await asyncio.wait_for(sub.get(), 2)
    sub.close()
    await asyncio.sleep(0.1)
    assert src.live and up.active == 1  # still open inside the linger
    again = src.subscribe()  # a quick re-join cancels the close
    await asyncio.sleep(0.4)
    assert src.live and up.count("/auto/v1") == 1
    again.close()
    assert await eventually(lambda: not src.live and up.active == 0)


# ── manager: sharing ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_same_channel_shares_source_and_encoder(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    a = await m.start(**join_kw("1", "low", "alice"))
    b = await m.start(**join_kw("1", "low", "bob"))
    assert len(m.sources) == 1 and len(m.encoders) == 1 and a.encoder is b.encoder
    assert await m.wait_for_playlist(a, timeout=5) and await m.wait_for_playlist(b, timeout=5)
    assert up.count("/auto/v1") == 1 and m.tuners_in_use() == 1 and m.viewer_count() == 2
    assert m.shared_with(a) == 1
    c = await m.start(**join_kw("1", "high", "carol"))  # other quality: own encoder, same tuner
    assert len(m.sources) == 1 and len(m.encoders) == 2 and c.encoder is not a.encoder
    assert up.count("/auto/v1") == 1
    # both encoders are fed the same upstream bytes through stdin
    assert await m.wait_for_playlist(c, timeout=5)
    assert await eventually(lambda: (a.encoder.out_dir / "stdin.ts").stat().st_size > 0)
    assert a.encoder.source_info["height"] == 1080  # source format learned from the encoder's stderr
    await m.shutdown()
    assert m.viewers == {} and m.sources == {} and m.encoders == {}


@pytest.mark.asyncio
async def test_leaving_viewers_and_linger(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    a = await m.start(**join_kw())
    b = await m.start(**join_kw(username="b"))
    enc = a.encoder
    assert await m.wait_for_playlist(a, timeout=5)
    await m.stop(a.id)
    await asyncio.sleep(0.5)  # past the linger: b still keeps everything alive
    assert enc.running and not enc.closing and b.id in m.viewers and m.tuners_in_use() == 1
    await m.stop(b.id)
    await asyncio.sleep(0.1)
    assert enc.running and "1" in m.sources and up.active == 1  # NOT closed before the linger is over
    assert await eventually(lambda: m.encoders == {} and not enc.running)  # encoder first...
    assert not enc.out_dir.exists()
    assert await eventually(lambda: m.sources == {} and up.active == 0)  # ...then the source
    await m.shutdown()


@pytest.mark.asyncio
async def test_rejoin_within_linger_reuses_encoder_and_source(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    a = await m.start(**join_kw())
    enc = a.encoder
    assert await m.wait_for_playlist(a, timeout=5)
    await m.stop(a.id)
    await asyncio.sleep(0.1)
    b = await m.start(**join_kw())  # page reload
    assert b.encoder is enc and enc.running
    await asyncio.sleep(0.6)  # the original linger would have fired by now
    assert enc.running and m.sources and up.count("/auto/v1") == 1
    await m.shutdown()


@pytest.mark.asyncio
async def test_limit_counts_sources_not_viewers(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    for i in range(5):
        await m.start(**join_kw("1", "low", f"u{i}", limit=1))
    await m.start(**join_kw("1", "high", "x", limit=1))
    with pytest.raises(StreamLimitError) as exc:
        await m.start(**join_kw("2", "low", limit=1))
    assert "All 1 tuners are in use" in str(exc.value)
    with pytest.raises(StreamLimitError):
        await m.start_direct(**join_kw("2", "source", limit=1))
    assert m.tuners_in_use() == 1 and m.viewer_count() == 6
    await m.shutdown()


@pytest.mark.asyncio
async def test_new_channel_evicts_an_idle_lingering_tuner(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    m.linger = 30
    a = await m.start(**join_kw("1", limit=1))
    await m.stop(a.id)  # nobody watches; ch 1 only lingers
    b = await m.start(**join_kw("2", limit=1))  # re-tune must not be blocked by the linger
    assert set(m.sources) == {"2"} or "2" in m.sources
    assert await eventually(lambda: "1" not in m.sources and not any(k[0] == "1" for k in m.encoders))
    assert await m.wait_for_playlist(b, timeout=5)
    await m.shutdown()


@pytest.mark.asyncio
async def test_direct_viewer_attaches_to_open_source(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    hls = await m.start(**join_kw())
    assert await m.wait_for_playlist(hls, timeout=5)
    d = await m.start_direct(**join_kw(quality="source"))
    assert up.count("/auto/v1") == 1 and m.tuners_in_use() == 1
    assert await asyncio.wait_for(d.sub.get(), 2) == up.chunk  # the upstream bytes, untouched
    assert m.shared_with(d) == 1 and m.public(d)["kind"] == "direct"
    assert m.public(d)["source"]["label"] == "1080i"  # format borrowed from the channel's encoder
    await m.stop(d.id)
    assert d.cancel.is_set() and hls.id in m.viewers
    await m.shutdown()


@pytest.mark.asyncio
async def test_refusal_805_viewer_error_says_tuners_in_use(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    v = await m.start(**{**join_kw(), "source_url": "http://hdhr/auto/busy"})
    assert await m.wait_for_playlist(v, timeout=5) is False
    assert "All tuners are in use" in v.error
    assert up.count("/auto/busy") == 3  # first try + 2 retries
    # a failed source doesn't hold a tuner, and the channel can be joined again later
    assert await eventually(lambda: m.tuners_in_use() == 0)
    await m.shutdown()


@pytest.mark.asyncio
async def test_refusal_811_is_not_retried(tmp_path):
    up = FakeUpstream()
    up.refusals["/auto/v1"] = "811 Protected"
    m = make_manager(tmp_path, up)
    v = await m.start(**join_kw())
    assert await m.wait_for_playlist(v, timeout=5) is False
    assert "copy-protected" in v.error and up.count("/auto/v1") == 1
    await m.shutdown()


@pytest.mark.asyncio
async def test_transient_refusal_is_retried(tmp_path):
    up = FakeUpstream()
    up.refusals["/auto/v1"] = "805 All Tuners In Use"
    m = make_manager(tmp_path, up)
    m.retry_delays = (0.3, 0.3)
    v = await m.start(**join_kw())
    await asyncio.sleep(0.1)
    del up.refusals["/auto/v1"]
    assert await m.wait_for_playlist(v, timeout=5) is True and v.error is None
    await m.shutdown()


@pytest.mark.asyncio
async def test_reaper_removes_idle_viewer_but_encoder_stays(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up, idle_timeout=1)
    idle = await m.start(**join_kw(username="idle"))
    active = await m.start(**join_kw(username="active"))
    await asyncio.sleep(1.1)
    active.touch()
    assert await m.reap_idle() == [idle.id]
    await asyncio.sleep(0.5)
    assert active.id in m.viewers and active.encoder.running and m.tuners_in_use() == 1
    await m.shutdown()


@pytest.mark.asyncio
async def test_reaper_removes_last_idle_viewer_then_tuner_is_released(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up, idle_timeout=0)
    v = await m.start(**join_kw())
    await asyncio.sleep(0.05)
    assert await m.reap_idle() == [v.id]
    assert m.viewers == {}
    assert await eventually(lambda: m.sources == {} and m.encoders == {} and up.active == 0)


@pytest.mark.asyncio
async def test_stop_user_and_stop_channel(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    a1 = await m.start(**join_kw("1", "low", "alice"))
    a2 = await m.start_direct(**join_kw("2", "source", "alice"))
    b1 = await m.start(**join_kw("1", "low", "bob"))
    assert await m.stop_user("alice", "direct") == 1 and a2.cancel.is_set()
    assert set(m.viewers) == {a1.id, b1.id}
    assert await m.stop_user("alice") == 1
    assert set(m.viewers) == {b1.id} and b1.encoder.running
    assert await m.stop_channel("1") == 1
    assert m.viewers == {}
    await m.shutdown()


@pytest.mark.asyncio
async def test_slow_encoder_input_is_cut_off_with_an_error(tmp_path):
    up = FakeUpstream()
    up.interval = 0.001
    m = make_manager(tmp_path, up)
    m.queue_size = 2
    v = await m.start_direct(**join_kw(quality="source"))  # never read: the source drops it
    await m.start(**join_kw(username="other"))
    assert await eventually(lambda: v.error is not None)
    assert "too slow" in v.error
    assert m.tuners_in_use() == 1  # the source carries on for the others
    await m.shutdown()


@pytest.mark.asyncio
async def test_ffmpeg_missing_is_reported(tmp_path):
    m = StreamManager(hls_root=tmp_path, ffmpeg="/nonexistent/ffmpeg", transport=FakeUpstream().transport)
    m.linger = 0.1
    with pytest.raises(RuntimeError, match="ffmpeg is not installed"):
        await m.start(**join_kw())
    assert await eventually(lambda: m.sources == {})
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
    assert 'NAME="English"' in pl.text and 'NAME="CC1"' not in pl.text
    assert 'LANGUAGE="en"' in pl.text and 'INSTREAM-ID="CC1"' in pl.text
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
async def test_two_viewers_one_tuner_and_independent_leave(client, stub_device, upstream):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    a = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    admin_cookies = dict(client.cookies)
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    b = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    assert (await client.get(b["playlist"])).status_code == 200
    assert upstream.count("/auto/v2.1") == 1 and a["id"] != b["id"]
    assert len(app.state.streams.encoders) == 1
    # one leaves: the other's playlist keeps working
    client.cookies.clear()
    client.cookies.update(admin_cookies)
    assert (await client.delete(f"/api/streams/{a['id']}")).status_code == 204
    await asyncio.sleep(0.5)  # past the linger
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    assert (await client.get(b["playlist"])).status_code == 200
    assert (await client.get(f"/api/streams/{b['id']}/seg_00000.ts")).status_code == 200
    assert upstream.active == 1


@pytest.mark.asyncio
async def test_stream_api_limit_counts_tuners(client, stub_device):
    await login(client)
    for _ in range(4):  # many viewers on one channel: one tuner
        assert (await client.post("/api/streams", json={"channel": "2.1"})).status_code == 201
    for ch in ("4.1", "5.1"):
        assert (await client.post("/api/streams", json={"channel": ch})).status_code == 201
    r = await client.post("/api/streams", json={"channel": "6.1"})  # StubDevice has 3 tuners
    assert r.status_code == 429 and "All 3 tuners are in use" in r.json()["detail"]
    assert (await client.post("/api/streams", json={"channel": "4.1"})).status_code == 201  # joining is free
    listing = (await client.get("/api/streams")).json()
    assert (listing["tuners_in_use"], listing["viewers"], listing["active"]) == (3, 7, 3)


@pytest.mark.asyncio
async def test_stream_api_rejects(client, stub_device):
    await login(client)
    assert (await client.post("/api/streams", json={"channel": "99.9"})).status_code == 404
    assert (await client.post("/api/streams", json={"channel": "9.1"})).status_code == 422  # DRM
    for ch in ("2.1", "4.1", "5.1"):
        assert (await client.post("/api/streams", json={"channel": ch})).status_code == 201
    r = await client.post("/api/streams", json={"channel": "6.1"})
    assert r.status_code == 429


@pytest.mark.asyncio
async def test_stream_api_refused_tuner_gives_explained_error(client, stub_device):
    await login(client)
    s = (await client.post("/api/streams", json={"channel": "6.1"})).json()  # the fake tuner answers 805
    r = await client.get(s["playlist"])
    assert r.status_code == 502 and "All tuners are in use" in r.json()["detail"]
    r = await client.get(f"/api/streams/{s['id']}/index.m3u8")
    assert r.status_code == 410
    listing = (await client.get("/api/streams")).json()
    assert "All tuners are in use" in listing["streams"][0]["error"]


@pytest.mark.asyncio
async def test_streams_are_private(client, stub_device):
    await login(client)
    await client.post("/api/users", json={"username": "other", "password": "otherpw"})
    s = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    client.cookies.clear()
    await login(client, "other", "otherpw")
    assert (await client.get(s["playlist"])).status_code == 404
    assert (await client.delete(f"/api/streams/{s['id']}")).status_code == 404
    listing = (await client.get("/api/streams")).json()
    assert listing["streams"] == []
    # the counters still show the shared tuner, but no names
    assert listing["tuners_in_use"] == 1 and listing["viewers"] == 1


@pytest.mark.asyncio
async def test_viewer_sees_and_stops_only_own_streams(client, stub_device):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    admin_stream = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    mine = (await client.post("/api/streams", json={"channel": "2.1"})).json()  # same channel as the admin
    listing = (await client.get("/api/streams")).json()
    assert [s["id"] for s in listing["streams"]] == [mine["id"]]
    assert all(s["username"] == "kid" for s in listing["streams"])
    assert listing["streams"][0]["shared_with"] == 1 and listing["viewers"] == 2
    assert (await client.delete(f"/api/streams/{admin_stream['id']}")).status_code == 404
    assert (await client.delete(f"/api/streams/{mine['id']}")).status_code == 204
    assert (await client.get("/api/streams")).json()["streams"] == []
    client.cookies.clear()
    await login(client)
    listing = (await client.get("/api/streams")).json()
    assert [s["id"] for s in listing["streams"]] == [admin_stream["id"]]
    assert listing["streams"][0]["shared_with"] == 0


@pytest.mark.asyncio
async def test_admin_stream_listing_shape(client, stub_device):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    a = (await client.post("/api/streams", json={"channel": "2.1", "quality": "low"})).json()
    await client.get(a["playlist"])  # wait until ffmpeg described the source
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    await client.post("/api/streams", json={"channel": "2.1", "quality": "high"})
    client.cookies.clear()
    await login(client)
    body = (await client.get("/api/streams")).json()
    assert {"limit", "tuners_in_use", "viewers", "active", "streams"} <= set(body)
    assert (body["tuners_in_use"], body["viewers"]) == (1, 2)
    by_user = {s["username"]: s for s in body["streams"]}
    assert set(by_user) == {"admin", "kid"}
    for s in by_user.values():
        assert s["shared_with"] == 1 and s["channel"] == "2.1" and s["kind"] == "hls"
        assert s["source"]["label"] == "1080i" and s["error"] is None
    assert {s["quality"] for s in body["streams"]} == {"low", "high"}


@pytest.mark.asyncio
async def test_admin_stop_channel(client, stub_device, upstream):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    await client.post("/api/streams", json={"channel": "2.1"})
    other = (await client.post("/api/streams", json={"channel": "4.1"})).json()
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    await client.post("/api/streams", json={"channel": "2.1"})
    assert (await client.post("/api/streams/channel/2.1/stop")).status_code == 403  # not an admin
    assert len(app.state.streams.viewers) == 3
    client.cookies.clear()
    await login(client)
    r = await client.post("/api/streams/channel/2.1/stop")
    assert r.status_code == 200 and r.json() == {"stopped": 2}
    assert [v.id for v in app.state.streams.viewers.values()] == [other["id"]]
    assert (await client.post("/api/streams/channel/7.7/stop")).json() == {"stopped": 0}


@pytest.mark.asyncio
async def test_stop_beacon_removes_only_that_viewer(client, stub_device):
    await login(client)
    a = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    b = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    assert (await client.post(f"/api/streams/{a['id']}/stop")).status_code == 204
    assert set(app.state.streams.viewers) == {b["id"]}
    assert (await client.post(f"/api/streams/{a['id']}/stop")).status_code == 204  # already gone: fine


@pytest.mark.asyncio
async def test_hls_cmd_without_audio_omits_audio_from_variant_map(tmp_path):
    cmd = build_ffmpeg_cmd("ffmpeg", tmp_path, "low", audio=False)
    assert cmd[cmd.index("-var_stream_map") + 1] == "v:0,ccgroup:cc,name:index"
    cmd = build_ffmpeg_cmd("ffmpeg", tmp_path, "low")
    assert cmd[cmd.index("-var_stream_map") + 1].startswith("v:0,a:0,")


# ── source format parsing ─────────────────────────────────────────────────────

from backend.hdhomerun.streams import parse_source_line, source_public, source_label, split_log_level  # noqa: E402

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


def test_public_includes_source():
    assert source_public(None) is None
    src = source_public(_parse("1080i"))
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
    m.viewers[s["id"]].last_access -= 10_000
    assert (await client.post(f"/api/streams/{s['id']}/keepalive")).status_code == 204
    assert await m.reap_idle() == []
    assert (await client.post("/api/streams/nope/keepalive")).status_code == 404
    await client.post("/api/users", json={"username": "other", "password": "otherpw"})
    client.cookies.clear()
    assert (await client.post(f"/api/streams/{s['id']}/keepalive")).status_code == 401
    await login(client, "other", "otherpw")
    assert (await client.post(f"/api/streams/{s['id']}/keepalive")).status_code == 404
