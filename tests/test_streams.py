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
async def test_admin_stop_tells_the_viewer_why(client, stub_device):
    """A stream an admin stopped reports why (410 + ended), so the viewer's player shows it and doesn't restart."""
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    own = (await client.post("/api/streams", json={"channel": "5.1"})).json()
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    a = (await client.post("/api/streams", json={"channel": "2.1"})).json()
    b = (await client.post("/api/streams", json={"channel": "4.1"})).json()
    client.cookies.clear()
    await login(client)
    assert (await client.delete(f"/api/streams/{a['id']}")).status_code == 204  # one stream, from Active streams
    assert (await client.post("/api/streams/channel/4.1/stop")).status_code == 200  # a whole channel
    assert (await client.delete(f"/api/streams/{own['id']}")).status_code == 204  # the admin's own: no note
    assert (await client.get("/api/streams")).json()["ended"] == []
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    ended = (await client.get("/api/streams")).json()["ended"]
    assert sorted(e["id"] for e in ended) == sorted([a["id"], b["id"]])
    assert all(e["reason"] == "An admin stopped this stream." for e in ended)
    r = await client.get(a["playlist"])
    assert r.status_code == 410 and "admin stopped" in r.json()["detail"]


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


# ── hardening: linger, release, budget, wording ──────────────────────────────


@pytest.mark.asyncio
async def test_join_vs_linger_race_never_fails(tmp_path):
    """Join right around the moment the linger fires: the joiner must never land on a closing source."""
    import random

    rng = random.Random(7)
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    m.linger = 0.02
    failures = []
    for i in range(60):
        first = await m.start(**join_kw("1", "low", f"a{i}"))
        await m.stop(first.id)  # the encoder (and so the channel) now lingers
        await asyncio.sleep(rng.uniform(0.0, 0.04))  # straddle the linger deadline
        v = await m.start(**join_kw("1", "low", f"b{i}"))
        await asyncio.sleep(rng.uniform(0.0, 0.03))
        if v.error is not None or v.encoder is None or v.encoder.dead or not v.encoder.source.live:
            failures.append((i, v.error))
        await m.stop(v.id, immediate=True)
    assert failures == []
    await m.shutdown()


@pytest.mark.asyncio
async def test_fresh_source_survives_a_slow_ffmpeg_spawn(tmp_path):
    """A brand-new source must not linger-close while its first encoder is still being spawned."""
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    m.linger = 0.05
    real = asyncio.create_subprocess_exec

    async def slow_spawn(*a, **kw):
        await asyncio.sleep(0.2)  # longer than the linger
        return await real(*a, **kw)

    import backend.hdhomerun.streams as streams_mod

    streams_mod.asyncio.create_subprocess_exec = slow_spawn
    try:
        v = await m.start(**join_kw("1", "low"))
    finally:
        streams_mod.asyncio.create_subprocess_exec = real
    assert v.error is None and v.encoder.source.live and m.tuners_in_use() == 1
    await m.shutdown()


@pytest.mark.asyncio
async def test_single_linger_per_channel(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    m.linger = 0.4
    v = await m.start(**join_kw())
    assert await m.wait_for_playlist(v, timeout=5)
    t0 = time.monotonic()
    await m.stop(v.id)
    await asyncio.sleep(0.2)
    assert m.sources and m.encoders and up.active == 1  # still inside the linger
    assert await eventually(lambda: not m.sources and not m.encoders and up.active == 0, timeout=1.5)
    # encoder + source closed together after ONE linger, not two back to back
    assert time.monotonic() - t0 < 0.4 * 1.8
    await m.shutdown()


@pytest.mark.asyncio
async def test_direct_viewer_leaving_releases_the_source_at_once(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    m.linger = 30
    v = await m.start_direct(**join_kw("1", "source"))
    await m.stop(v.id)
    assert await eventually(lambda: up.active == 0 and not m.sources, timeout=1)
    await m.shutdown()


@pytest.mark.asyncio
async def test_stop_channel_and_stop_user_release_immediately(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    m.linger = 30  # a linger would be visible
    a = await m.start(**join_kw("1", "low", "alice"))
    await m.start(**join_kw("2", "low", "bob"))
    assert await m.wait_for_playlist(a, timeout=5)
    t0 = time.monotonic()
    assert await m.stop_channel("1") == 1
    assert "1" not in m.sources and not any(k[0] == "1" for k in m.encoders)
    assert await eventually(lambda: up.active == 1, timeout=1)
    assert await m.stop_user("bob") == 1
    assert m.sources == {} and m.encoders == {}
    assert await eventually(lambda: up.active == 0, timeout=1)
    assert time.monotonic() - t0 < 2
    await m.shutdown()


@pytest.mark.asyncio
async def test_stop_channel_also_drops_a_lingering_encoder(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    m.linger = 30
    v = await m.start(**join_kw("1", "low"))
    await m.stop(v.id)  # encoder lingers with no viewers
    assert await m.stop_channel("1") == 0
    assert m.sources == {} and m.encoders == {}
    await m.shutdown()


@pytest.mark.asyncio
async def test_slow_encoder_is_told_the_server_is_busy(tmp_path, caplog):
    up = FakeUpstream()
    up.interval = 0.001
    m = make_manager(tmp_path, up)
    m.queue_size = 2
    v = await m.start_direct(**join_kw(quality="low"))  # transcoded external viewer, never read
    with caplog.at_level("WARNING"):
        assert await eventually(lambda: v.error is not None)
    assert v.error == "The server is too busy to transcode this channel right now."
    assert "too slow" not in v.error
    assert any("too busy" in r.getMessage() for r in caplog.records)
    await m.shutdown()


@pytest.mark.asyncio
async def test_budget_second_quality_joins_existing_encoder(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up, max_transcodes=1)
    a = await m.start(**join_kw("1", "low", "alice"))
    b = await m.start(**join_kw("1", "high", "bob"))
    assert b.encoder is a.encoder and len(m.encoders) == 1
    assert b.quality == "low" and b.requested_quality == "high"  # the quality actually served
    assert m.public(b)["quality"] == "low" and m.public(a)["requested_quality"] is None
    with pytest.raises(StreamLimitError, match="The server is busy"):
        await m.start(**join_kw("2", "low", "carol"))
    assert "2" not in m.sources  # nothing was opened for the refused viewer
    await m.shutdown()


@pytest.mark.asyncio
async def test_budget_unlimited_and_default(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up, max_transcodes=0)
    for i, q in enumerate(("low", "medium", "high")):
        await m.start(**join_kw("1", q, f"u{i}"))
    assert len(m.encoders) == 3
    assert StreamManager(hls_root=tmp_path).max_transcodes is None  # auto: follows the tuner limit
    await m.shutdown()


@pytest.mark.asyncio
async def test_budget_auto_follows_the_tuner_limit(tmp_path):
    """Default (auto): one transcode per tuner, so 6 tuners = 6 channels in browsers, not a fixed 4."""
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    assert m.transcode_budget(6) == 6 and m.transcode_budget(2) == 2
    for ch in ("1", "2", "3", "4", "5", "6"):
        v = await m.start(**join_kw(ch, "low", f"u{ch}", limit=6))
        assert v.error is None
    assert len(m.encoders) == 6
    # A 7th encoder (another quality of a playing channel) would exceed one-per-tuner: joins the existing one.
    w = await m.start(**join_kw("1", "high", "x", limit=6))
    assert w.quality == "low" and len(m.encoders) == 6
    await m.shutdown()


@pytest.mark.asyncio
async def test_budget_explicit_value_still_caps(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up, max_transcodes=2)
    assert m.transcode_budget(8) == 2
    await m.start(**join_kw("1", "low", "a", limit=8))
    await m.start(**join_kw("2", "low", "b", limit=8))
    with pytest.raises(StreamLimitError, match="The server is busy"):
        await m.start(**join_kw("3", "low", "c", limit=8))
    await m.shutdown()


@pytest.mark.asyncio
async def test_budget_counts_transcoded_m3u_streams(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up, max_transcodes=1)
    d = await m.start_direct(**join_kw("1", "medium", "alice"))  # transcoded external viewer
    assert m.transcodes_in_use() == 1
    with pytest.raises(StreamLimitError, match="The server is busy"):
        await m.start(**join_kw("2", "low", "bob"))
    with pytest.raises(StreamLimitError, match="The server is busy"):
        await m.start_direct(**join_kw("2", "low", "bob"))
    await m.start_direct(**join_kw("1", "source", "bob"))  # passthrough costs no transcode
    await m.stop(d.id)
    v = await m.start(**join_kw("2", "low", "bob"))
    assert m.transcodes_in_use() == 1
    with pytest.raises(StreamLimitError):
        await m.start_direct(**join_kw("1", "low", "carol"))
    assert v.encoder is not None
    await m.shutdown()


@pytest.mark.asyncio
async def test_budget_evicts_an_idle_lingering_encoder(tmp_path):
    up = FakeUpstream()
    m = make_manager(tmp_path, up, max_transcodes=1)
    m.linger = 30
    a = await m.start(**join_kw("1", "low"))
    await m.stop(a.id)  # lingers, holds the only transcode slot
    b = await m.start(**join_kw("2", "low"))
    assert b.error is None and list(m.encoders) == [("2", "low")]
    await m.shutdown()


def test_ffmpeg_threads_and_video_only():
    cmd = build_ffmpeg_cmd("ffmpeg", None, "low", output="mpegts", threads=3)
    assert cmd[cmd.index("-threads") + 1] == "3" and cmd.index("-threads") > cmd.index("libx264")
    assert cmd[cmd.index("-threads") + 1] == "3"
    assert "format=yuv420p" in " ".join(cmd)  # 10-bit HEVC comes out 8-bit
    silent = build_ffmpeg_cmd("ffmpeg", None, "low", output="mpegts", audio=False)
    assert "-an" in silent and "aac" not in silent and "0:a:0?" not in silent


@pytest.mark.asyncio
async def test_ac4_channel_plays_video_only_after_one_retry(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_AC4", "1")
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    v = await m.start(**join_kw("1", "low"))
    assert await m.wait_for_playlist(v, timeout=5)
    assert v.error is None and v.encoder.running and v.encoder.attempts == 2
    assert m.public(v)["audio_unsupported"] == "AC-4"
    assert m.public(v)["source"]["audio_codec"] == "ac4"
    assert m.tuners_in_use() == 1  # the retry never dropped the tuner
    await m.shutdown()


@pytest.mark.asyncio
async def test_lineup_ac4_hint_skips_the_failed_attempt(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_AC4", "1")
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    v = await m.start(**{**join_kw("1", "low"), "audio_codec": "AC4"})
    assert await m.wait_for_playlist(v, timeout=5)
    assert v.encoder.attempts == 1 and m.public(v)["audio_unsupported"] == "AC-4"
    await m.shutdown()


@pytest.mark.asyncio
async def test_api_busy_budget_is_429_and_reports_actual_quality(client, stub_device):
    await login(client)
    app.state.streams.max_transcodes = 1
    r = await client.post("/api/streams", json={"channel": "2.1", "quality": "low"})
    assert r.status_code == 201
    r = await client.post("/api/streams", json={"channel": "2.1", "quality": "high"})
    assert r.status_code == 201 and r.json()["quality"] == "low" and r.json()["requested_quality"] == "high"
    r = await client.post("/api/streams", json={"channel": "4.1", "quality": "low"})
    assert r.status_code == 429 and "try a lower quality or a channel that's already playing" in r.json()["detail"]


@pytest.mark.asyncio
async def test_streams_report_tuners_free_from_device_status(client, stub_device):
    await login(client)

    class WithStatus(StubDevice):
        async def tuners(self):
            return [
                {"number": 0, "Resource": "tuner0", "VctNumber": "2.1", "Frequency": 1},  # a TV
                {"number": 1, "Resource": "tuner1"},
                {"number": 2, "Resource": "tuner2"},
            ]

    app.dependency_overrides[get_device] = lambda: WithStatus(host="hdhr")
    assert (await client.get("/api/streams")).json()["tuners_free"] == 2

    class Down(StubDevice):
        async def tuners(self):
            from backend.hdhomerun.client import DeviceError

            raise DeviceError("down")

    app.dependency_overrides[get_device] = lambda: Down(host="hdhr")
    assert (await client.get("/api/streams")).json()["tuners_free"] is None


@pytest.mark.asyncio
async def test_cancelled_watch_loop_leaves_no_pending_cut_task(tmp_path):
    """Cancelling the encoder's watch task must cancel its 'cut' (sub.dropped.wait) task too."""
    up = FakeUpstream()
    m = make_manager(tmp_path, up)
    v = await m.start(**join_kw())
    enc = v.encoder
    assert enc is not None and enc._task is not None
    await asyncio.sleep(0.1)
    enc._task.cancel()
    await asyncio.gather(enc._task, return_exceptions=True)
    await asyncio.sleep(0)
    leftover = [
        t for t in asyncio.all_tasks() if not t.done() and getattr(t.get_coro(), "__qualname__", "") == "Event.wait"
    ]
    assert leftover == []
    await m.shutdown()


# ── second audio (SAP) ───────────────────────────────────────────────────────

from backend.hdhomerun.streams import audio_track_label, label_master, plan_audio  # noqa: E402

TWO_AUDIO = [
    "Stream #0:0[0x31]: Video: mpeg2video (Main), yuv420p(tv, top first), 1920x1080 [SAR 1:1 DAR 16:9], 29.97 fps",
    "Stream #0:1[0x34](eng): Audio: ac3, 48000 Hz, 5.1(side), fltp, 384 kb/s",
    "Stream #0:2[0x35](fre): Audio: ac3, 48000 Hz, stereo, fltp, 192 kb/s",
    "Stream #0:3[0x36](spa): Audio: ac4, 48000 Hz, stereo, fltp (visual impaired)",
]


def _parse_lines(lines):
    info = None
    for ln in lines:
        info = parse_source_line(ln, info) or info
    return info


def test_parse_collects_audio_tracks_with_language():
    info = _parse_lines(TWO_AUDIO)
    assert info["audio_codec"] == "ac3" and info["height"] == 1080
    assert [(t["index"], t["codec"], t["lang"], t["descriptive"]) for t in info["audio_tracks"]] == [
        (0, "ac3", "eng", False),
        (1, "ac3", "fre", False),
        (2, "ac4", "spa", True),
    ]
    assert [t["index"] for t in plan_audio(info)] == [0, 1]  # AC-4 is skipped


def test_hls_cmd_maps_every_audio_track_as_renditions(tmp_path: Path):
    plan = plan_audio(_parse_lines(TWO_AUDIO))
    cmd = build_ffmpeg_cmd("ffmpeg", tmp_path, "low", audio_plan=plan)
    maps = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-map"]
    assert maps == ["0:v:0", "0:a:0?", "0:a:1?"]
    vmap = cmd[cmd.index("-var_stream_map") + 1]
    assert (
        vmap
        == "v:0,agroup:aud,ccgroup:cc,name:index a:0,agroup:aud,name:a0,language:eng,default:yes a:1,agroup:aud,name:a1,language:fre"
    )
    assert cmd[cmd.index("-hls_segment_filename") + 1].endswith("seg_%v_%05d.ts")
    # one track keeps today's muxed layout
    one = build_ffmpeg_cmd("ffmpeg", tmp_path, "low", audio_plan=plan[:1])
    assert one[one.index("-var_stream_map") + 1].startswith("v:0,a:0,")
    assert one[one.index("-hls_segment_filename") + 1].endswith("seg_%05d.ts")
    # video-only (AC-4) still wins over any plan
    assert "agroup" not in " ".join(build_ffmpeg_cmd("ffmpeg", tmp_path, "low", audio=False, audio_plan=plan))


def test_direct_cmd_picks_audio_language():
    cmd = build_ffmpeg_cmd("ffmpeg", None, "low", output="mpegts", audio_lang="fre")
    maps = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-map"]
    # exactly one language map, no "?" (ffmpeg takes it as part of the value) and no second default track
    assert maps == ["0:v:0", "0:a:m:language:fre"]
    plain = build_ffmpeg_cmd("ffmpeg", None, "low", output="mpegts")
    assert [plain[i + 1] for i, a in enumerate(plain) if a == "-map"] == ["0:v:0", "0:a:0?"]


def test_label_master_names_tracks():
    master = (
        '#EXTM3U\n#EXT-X-MEDIA:TYPE=CLOSED-CAPTIONS,GROUP-ID="cc",NAME="CC1",LANGUAGE="en",INSTREAM-ID="CC1"\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="group_aud",NAME="audio_1",DEFAULT=YES,LANGUAGE="eng",URI="a0.m3u8"\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="group_aud",NAME="audio_2",DEFAULT=NO,LANGUAGE="fre",URI="a1.m3u8"\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="group_aud",NAME="audio_3",DEFAULT=NO,LANGUAGE="spa",URI="a2.m3u8"\n'
    )
    plan = [
        {"index": 0, "lang": "eng", "descriptive": False},
        {"index": 1, "lang": "fre", "descriptive": False},
        {"index": 2, "lang": "spa", "descriptive": True},
    ]
    out = label_master(master, plan)
    assert 'NAME="English",DEFAULT=YES,LANGUAGE="en"' in out
    assert 'NAME="Français",DEFAULT=NO,LANGUAGE="fr"' in out
    assert (
        'NAME="Audio description",DEFAULT=NO,LANGUAGE="es",CHARACTERISTICS="public.accessibility.describes-video"'
        in out
    )
    assert 'NAME="English",LANGUAGE="en",INSTREAM-ID="CC1"' in out
    assert label_master(master).count("audio_") == 3  # no plan: untouched
    assert audio_track_label({"lang": ""}, 1) == "Audio 2" and audio_track_label({"lang": "xyz"}, 0) == "XYZ"


@pytest.mark.parametrize("name", ["a0.m3u8", "a1.m3u8", "seg_index_00004.ts", "seg_a1_00004.ts", "seg_00004.ts"])
def test_audio_rendition_files_are_served(name):
    assert is_safe_segment_name(name)


@pytest.mark.asyncio
async def test_encoder_restarts_to_map_all_audio_tracks(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_TWO_AUDIO", "1")
    m = make_manager(tmp_path, FakeUpstream())
    v = await m.start(**join_kw("1", "low"))
    assert await m.wait_for_playlist(v, timeout=8)
    enc = v.encoder
    assert [t["lang"] for t in enc.audio_plan] == ["eng", "fre"]
    master = enc.master_path.read_text()
    assert master.count("TYPE=AUDIO") == 2
    await m.shutdown()


@pytest.mark.asyncio
async def test_one_track_channel_is_unchanged(tmp_path):
    m = make_manager(tmp_path, FakeUpstream())
    v = await m.start(**join_kw("1", "low"))
    assert await m.wait_for_playlist(v, timeout=5)
    assert v.encoder.audio_plan == [] and "TYPE=AUDIO" not in v.encoder.master_path.read_text()
    assert v.encoder.attempts == 1
    await m.shutdown()


def test_hls_segments_carry_program_date_time(tmp_path: Path):
    from backend.hdhomerun.streams import HLS_WINDOW_SEGMENTS, SEGMENT_SECONDS, TARGET_LATENCY_SECONDS

    for audio_plan in (None, [{"index": 0, "lang": "eng"}, {"index": 1, "lang": "fre"}]):
        cmd = build_ffmpeg_cmd("ffmpeg", tmp_path, "low", audio_plan=audio_plan)
        assert "program_date_time" in cmd[cmd.index("-hls_flags") + 1].split("+")
    # the shared playback target is 3 segments plus a second, and fits well inside the playlist window
    assert TARGET_LATENCY_SECONDS == 3 * SEGMENT_SECONDS + 1
    assert TARGET_LATENCY_SECONDS < HLS_WINDOW_SEGMENTS * SEGMENT_SECONDS


def test_label_master_leaves_media_lines_and_pdt_alone():
    media = "#EXTM3U\n#EXT-X-PROGRAM-DATE-TIME:2026-01-01T00:00:00.000+0000\n#EXTINF:2.0,\nseg_00001.ts\n"
    assert label_master(media, [{"lang": "eng"}, {"lang": "fre"}]) == media


@pytest.mark.asyncio
async def test_time_endpoint(client):
    from backend.hdhomerun.streams import TARGET_LATENCY_SECONDS

    anon = await client.get("/api/time")
    assert anon.status_code == 401
    await login(client)
    before = time.time() * 1000
    r = await client.get("/api/time")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert before - 1 <= body["now_ms"] <= time.time() * 1000 + 1
    assert body["target_latency_s"] == TARGET_LATENCY_SECONDS == 7
