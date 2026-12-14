from __future__ import annotations

import asyncio
import xml.etree.ElementTree as ET

import pytest

from backend.api import playlists as playlists_api
from backend.deps import get_device
from backend.main import app
from tests.conftest import login
from tests.test_streams import LINEUP, StubDevice

pytestmark = pytest.mark.asyncio

GUIDE = [
    {
        "GuideNumber": "2.1",
        "GuideName": "ONE",
        "ImageURL": "https://img/one.png",
        "Guide": [{"StartTime": 1800000000, "EndTime": 1800001800, "Title": 'News & "Weather"', "Filter": ["New"]}],
    }
]


class GuideDevice(StubDevice):
    async def guide(self, start: int | None = None) -> dict:
        return {"guide": GUIDE}


@pytest.fixture
def device():
    app.dependency_overrides[get_device] = lambda: GuideDevice(host="hdhr")
    yield
    app.dependency_overrides.pop(get_device, None)


async def _key(client) -> str:
    await login(client)
    r = await client.post("/api/playlists/key")
    assert r.status_code == 200
    return r.json()["key"]


async def test_key_lifecycle(client):
    await login(client)
    assert (await client.get("/api/playlists")).json() == {"enabled": False}
    key1 = (await client.post("/api/playlists/key")).json()["key"]
    info = (await client.get("/api/playlists")).json()
    assert info["enabled"] and info["links"]["channels"].endswith(f"/m3u/{key1}/channels.m3u")
    key2 = (await client.post("/api/playlists/key")).json()["key"]
    assert key2 != key1 and len(key2) >= 32
    await client.delete("/api/playlists/key")
    assert (await client.get("/api/playlists")).json() == {"enabled": False}


async def test_playlist_requires_valid_key(client, device):
    key = await _key(client)
    client.cookies.clear()  # external players have no cookie
    assert (await client.get(f"/m3u/{key}/channels.m3u")).status_code == 200
    assert (await client.get("/m3u/wrong/channels.m3u")).status_code == 404
    assert (await client.get(f"/m3u/{'x' * 43}/channels.m3u")).status_code == 404


async def test_regenerated_key_revokes_old_links(client, device):
    old = await _key(client)
    await client.post("/api/playlists/key")
    assert (await client.get(f"/m3u/{old}/channels.m3u")).status_code == 404


async def test_disabled_user_key_stops_working(client, device):
    await login(client)
    u = (await client.post("/api/users", json={"username": "kid", "password": "cartoons"})).json()
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    key = (await client.post("/api/playlists/key")).json()["key"]
    client.cookies.clear()
    await login(client)
    await client.put(f"/api/users/{u['id']}", json={"is_active": False})
    assert (await client.get(f"/m3u/{key}/channels.m3u")).status_code == 404


async def test_m3u_contents(client, device):
    key = await _key(client)
    await client.put("/api/auth/preferences", json={"favorites": ["5.1", "2.1"]})
    text = (await client.get(f"/m3u/{key}/channels.m3u")).text
    assert text.startswith("#EXTM3U url-tvg=")
    assert f"/m3u/{key}/guide.xml" in text.splitlines()[0]
    assert 'tvg-id="2.1"' in text and 'tvg-logo="https://img/one.png"' in text
    assert 'tvg-id="9.1"' not in text  # DRM channel left out
    assert f"/m3u/{key}/stream/2.1.ts\n" in text
    assert 'group-title="Favorites"' in text

    fav = (await client.get(f"/m3u/{key}/favorites.m3u")).text
    ids = [line.split('tvg-id="')[1].split('"')[0] for line in fav.splitlines() if line.startswith("#EXTINF")]
    assert ids == ["5.1", "2.1"]  # favourites, in the user's order

    low = (await client.get(f"/m3u/{key}/channels.m3u?quality=low")).text
    assert "/stream/2.1.ts?quality=low" in low
    assert (await client.get(f"/m3u/{key}/channels.m3u?quality=ultra")).status_code == 422


async def test_public_url_override(client, device, monkeypatch):
    monkeypatch.setattr(playlists_api.config, "PUBLIC_URL", "https://tv.example.com")
    key = await _key(client)
    text = (await client.get(f"/m3u/{key}/channels.m3u")).text
    assert f"https://tv.example.com/m3u/{key}/stream/2.1.ts" in text


async def test_xmltv(client, device):
    key = await _key(client)
    r = await client.get(f"/m3u/{key}/guide.xml")
    assert r.headers["content-type"].startswith("application/xml")
    tv = ET.fromstring(r.content)
    assert tv.find("channel").get("id") == "2.1"
    prog = tv.find("programme")
    assert prog.get("channel") == "2.1"
    assert prog.get("start") == "20270115080000 +0000"
    assert prog.find("title").text == 'News & "Weather"'  # escaped correctly, parses back
    assert prog.find("new") is not None


# ── streams ──────────────────────────────────────────────────────────────────


async def test_passthrough_stream(client, device, upstream):
    upstream.max_chunks = 8
    key = await _key(client)
    r = await client.get(f"/m3u/{key}/stream/2.1.ts")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp2t"
    assert r.content == upstream.chunk * 8  # the upstream bytes, untouched
    await asyncio.sleep(0.05)
    assert app.state.streams.viewers == {}  # viewer gone when the body ends


async def test_passthrough_shares_the_browsers_tuner(client, device, upstream):
    key = await _key(client)
    app.state.streams.idle_timeout = 30
    hls = await app.state.streams.start(
        username="admin", channel="2.1", channel_name="", source_url="http://hdhr/auto/v2.1", quality="low", limit=3
    )
    assert await app.state.streams.wait_for_playlist(hls, timeout=5)
    get = asyncio.create_task(client.get(f"/m3u/{key}/stream/2.1.ts"))
    await asyncio.sleep(0.3)
    m = app.state.streams
    assert len(m.viewers) == 2 and m.tuners_in_use() == 1 and upstream.count("/auto/v2.1") == 1
    listing = (await client.get("/api/streams")).json()
    assert sorted(s["kind"] for s in listing["streams"]) == ["direct", "hls"]
    assert all(s["shared_with"] == 1 for s in listing["streams"])
    upstream.max_chunks = 1  # the tuner stream ends: so does the passthrough response
    r = await asyncio.wait_for(get, 5)
    assert r.status_code == 200 and len(r.content) >= len(upstream.chunk)
    assert r.content[: len(upstream.chunk)] == upstream.chunk


async def test_refused_stream_explains_why(client, device, upstream):
    upstream.refusals["/auto/v2.1"] = "805 All Tuners In Use"
    key = await _key(client)
    r = await client.get(f"/m3u/{key}/stream/2.1.ts")
    assert r.status_code == 503
    assert "in use" in r.json()["detail"]
    assert app.state.streams.viewers == {}


async def test_copy_protected_refusal_is_explained(client, device, upstream):
    upstream.refusals["/auto/v2.1"] = "811 Protected"
    key = await _key(client)
    r = await client.get(f"/m3u/{key}/stream/2.1.ts")
    assert r.status_code == 503 and "copy-protected" in r.json()["detail"]
    assert upstream.count("/auto/v2.1") == 1


async def test_transcoded_stream(client, device):
    key = await _key(client)
    r = await client.get(f"/m3u/{key}/stream/2.1.ts?quality=low")
    assert r.status_code == 200
    assert r.content == b"G" * 4096
    await asyncio.sleep(0.05)
    assert app.state.streams.viewers == {}


async def test_transcoded_audio_language_picks_the_track(client, device, monkeypatch, tmp_path):
    args = tmp_path / "args.txt"
    monkeypatch.setenv("FAKE_ARGS_FILE", str(args))
    monkeypatch.setenv("FAKE_LANGS", "fre")
    key = await _key(client)
    r = await client.get(f"/m3u/{key}/stream/2.1.ts?quality=low&audio=fre")
    assert r.status_code == 200
    assert "-map 0:a:m:language:fre " in args.read_text() + " "
    assert (await client.get(f"/m3u/{key}/stream/2.1.ts?quality=low&audio=../x")).status_code == 422
    m3u = (await client.get(f"/m3u/{key}/channels.m3u?quality=low&audio=fre")).text
    assert "/stream/2.1.ts?quality=low&audio=fre" in m3u


async def test_transcoded_audio_language_missing_falls_back(client, device, monkeypatch, tmp_path):
    args = tmp_path / "args.txt"
    monkeypatch.setenv("FAKE_ARGS_FILE", str(args))
    monkeypatch.setenv("FAKE_LANGS", "")  # the channel has no French at all
    key = await _key(client)
    r = await client.get(f"/m3u/{key}/stream/2.1.ts?quality=low&audio=fr")
    assert r.status_code == 200 and r.content
    tried = args.read_text().splitlines()
    assert any("language:fre" in t for t in tried) and "language:" not in tried[-1]


async def test_transcoded_retries_without_audio_when_ffmpeg_fails_on_it(client, device, monkeypatch):
    monkeypatch.setenv("FAKE_AC4", "1")
    key = await _key(client)  # the lineup has no AudioCodec hint for this channel
    r = await client.get(f"/m3u/{key}/stream/2.1.ts?quality=low")
    assert r.status_code == 200
    assert r.content == b"G" * 4096


async def test_transcoded_shares_tuner_with_passthrough(client, device, upstream):
    key = await _key(client)
    m = app.state.streams
    d = await m.start_direct(
        username="admin", channel="2.1", channel_name="", source_url="http://hdhr/auto/v2.1", quality="source", limit=3
    )
    r = await client.get(f"/m3u/{key}/stream/2.1.ts?quality=low")
    assert r.status_code == 200 and r.content == b"G" * 4096
    assert upstream.count("/auto/v2.1") == 1  # one tuner for both
    await m.stop(d.id)


async def test_direct_viewer_is_listed_and_counted(tmp_path, upstream):
    from backend.hdhomerun.streams import StreamLimitError, StreamManager

    m = StreamManager(hls_root=tmp_path, transport=upstream.transport)
    s = await m.start_direct(
        username="u", channel="5.1", channel_name="N", source_url="http://hdhr/auto/v5.1", quality="source", limit=1
    )
    assert m.public(s)["kind"] == "direct" and m.public(s)["playlist"] is None
    assert m.tuners_in_use() == 1 and m.viewer_count() == 1
    with pytest.raises(StreamLimitError):
        await m.start_direct(
            username="u", channel="2.1", channel_name="", source_url="http://hdhr/auto/v2.1", quality="source", limit=1
        )
    await m.stop(s.id)
    assert s.cancel.is_set()
    await m.shutdown()


async def test_direct_streams_count_toward_limit(client, device, upstream):
    key = await _key(client)
    m = app.state.streams
    for ch in ("2.1", "4.1", "5.1"):  # StubDevice has 3 tuners
        await m.start(
            username="admin", channel=ch, channel_name="", source_url=f"http://hdhr/auto/v{ch}", quality="low", limit=3
        )
    r = await client.get(f"/m3u/{key}/stream/6.1.ts")  # a 4th channel
    assert r.status_code == 429
    # ...but a channel that is already open is free to join
    upstream.max_chunks = 2
    assert (await client.get(f"/m3u/{key}/stream/2.1.ts")).status_code == 200


async def test_stream_rejects_unknown_and_drm(client, device):
    key = await _key(client)
    assert (await client.get(f"/m3u/{key}/stream/99.9.ts")).status_code == 404
    assert (await client.get(f"/m3u/{key}/stream/9.1.ts")).status_code == 422
    assert (await client.get(f"/m3u/{key}/stream/2.1.ts?quality=8k")).status_code == 422


async def _two_sessions(username: str):
    m = app.state.streams
    direct = await m.start_direct(
        username=username, channel="2.1", channel_name="", source_url="http://hdhr/auto/v2.1", quality="source", limit=9
    )
    hls = await m.start(
        username=username, channel="4.1", channel_name="", source_url="http://hdhr/auto/v4.1", quality="low", limit=9
    )
    return direct, hls


async def _setup_revoke(client):
    await login(client)
    r = await client.post("/api/users", json={"username": "bob", "password": "bobpass123", "role": "viewer"})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    direct, hls = await _two_sessions("bob")
    other_direct, other_hls = await _two_sessions("admin")
    return uid, direct, hls, (other_direct, other_hls)


def _ids(*sessions):
    return {s.id for s in sessions}


async def test_delete_key_stops_only_direct(client):
    _uid, direct, hls, others = await _setup_revoke(client)
    # delete_key acts on the signed-in user, so use admin's sessions
    r = await client.delete("/api/playlists/key")
    assert r.status_code == 200
    sessions = app.state.streams.viewers
    assert others[0].cancel.is_set() and others[0].id not in sessions
    assert others[1].id in sessions
    assert direct.id in sessions and hls.id in sessions and not direct.cancel.is_set()


async def test_regenerate_key_stops_only_direct(client):
    _uid, direct, hls, others = await _setup_revoke(client)
    assert (await client.post("/api/playlists/key")).status_code == 200
    sessions = app.state.streams.viewers
    assert others[0].cancel.is_set() and others[0].id not in sessions
    assert others[1].id in sessions
    assert direct.id in sessions and hls.id in sessions


async def test_disable_user_stops_all_their_streams(client):
    uid, direct, hls, others = await _setup_revoke(client)
    assert (await client.put(f"/api/users/{uid}", json={"role": "admin"})).status_code == 200
    assert direct.id in app.state.streams.viewers  # role change doesn't stop
    assert (await client.put(f"/api/users/{uid}", json={"is_active": False})).status_code == 200
    sessions = app.state.streams.viewers
    assert direct.id not in sessions and hls.id not in sessions and direct.cancel.is_set()
    assert _ids(*others) <= set(sessions)


async def test_delete_user_stops_all_their_streams(client):
    uid, direct, hls, others = await _setup_revoke(client)
    assert (await client.delete(f"/api/users/{uid}")).status_code == 204
    sessions = app.state.streams.viewers
    assert direct.id not in sessions and hls.id not in sessions and direct.cancel.is_set()
    assert _ids(*others) <= set(sessions)
