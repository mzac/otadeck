"""Guest access: "Watch as guest" sessions, their permissions, tuner caps and yielding to signed-in users."""

from __future__ import annotations

import time

import httpx
import jwt
import pytest

from backend import auth as auth_mod
from backend import config
from backend.main import app
from tests.conftest import login
from tests.test_pool import boxes, routed_manager  # noqa: F401  (fixtures: two fake HDHomeRuns, 6 tuners)

pytestmark = pytest.mark.asyncio


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _enable(admin, tuners: int = 1, max_streams: int | None = None):
    body = {"guest_access": True, "guest_tuners": tuners}
    if max_streams:
        body["max_streams"] = max_streams
    r = await admin.put("/api/settings", json=body)
    assert r.status_code == 200 and r.json()["guest_access"] is True
    return r


async def _guest(client=None) -> httpx.AsyncClient:
    c = client or _new_client()
    r = await c.post("/api/auth/guest")
    assert r.status_code == 200, r.text
    return c


async def _viewer(admin, name="vic") -> httpx.AsyncClient:
    await admin.post("/api/users", json={"username": name, "password": "pass-1234", "role": "viewer"})
    c = _new_client()
    assert (await login(c, name, "pass-1234")).status_code == 200
    return c


async def test_guest_login_only_when_enabled(client):
    assert (await client.get("/api/auth/setup")).json()["guest_access"] is False
    assert (await client.post("/api/auth/guest")).status_code == 403
    await login(client)
    await _enable(client)
    assert (await client.get("/api/auth/setup")).json()["guest_access"] is True
    g = await _guest()
    me = (await g.get("/api/auth/me")).json()
    assert me["kind"] == "guest" and me["username"] == "Guest" and me["permissions"] == ["preferences", "watch"]
    assert (await g.post("/api/auth/logout")).status_code == 200
    await g.aclose()


async def test_guest_session_cookie_claims(client):
    await login(client)
    await _enable(client)
    g = await _guest()
    token = g.cookies[auth_mod.cookie_name()]
    claims = auth_mod.decode_token(token)
    assert claims["kind"] == "guest" and claims["gid"] and claims["ge"] == 0
    assert 11.9 * 3600 < claims["exp"] - time.time() <= 12 * 3600
    await g.aclose()


async def test_guest_permissions(client, routed_manager):
    await login(client)
    await _enable(client)
    g = await _guest()
    for method, path in (
        ("GET", "/api/playlists"),
        ("POST", "/api/playlists/key"),
        ("GET", "/api/users"),
        ("GET", "/api/settings"),
        ("PUT", "/api/settings"),
        ("GET", "/api/tv/device"),
        ("GET", "/api/tv/tuners"),
        ("GET", "/api/tv/devices"),
        ("GET", "/api/system/version"),
        ("GET", "/api/system/diagnostics"),
        ("PUT", "/api/auth/preferences"),
        ("PUT", "/api/auth/password"),
        ("POST", "/api/auth/view-as"),
    ):
        r = await g.request(method, path, json={})
        assert r.status_code == 403, (method, path, r.status_code)
    chans = await g.get("/api/tv/channels")
    assert chans.status_code == 200 and "devices" not in chans.json()["channels"][0]
    assert "SECRET" not in chans.text and '"alpha"' not in chans.text
    assert (await g.get("/api/tv/guide")).status_code == 200
    listing = (await g.get("/api/streams")).json()
    assert listing["devices"] == [] and listing["tuners_free"] is None
    r = await g.post("/api/streams", json={"channel": "2.1"})
    assert r.status_code == 201 and r.json()["device"] is None
    await g.aclose()


async def test_guest_tuner_cap_and_one_stays_free(client, routed_manager):
    await login(client)
    await _enable(client, tuners=1, max_streams=3)
    g = await _guest()
    assert (await g.post("/api/streams", json={"channel": "2.1"})).status_code == 201
    r = await g.post("/api/streams", json={"channel": "3.1"})  # cap 1 reached
    assert r.status_code == 429 and "1 channel at a time" in r.json()["detail"]
    # joining a channel that is already playing is free
    assert (await g.post("/api/streams", json={"channel": "2.1"})).status_code == 201
    # a second guest, and the family keeps a tuner: raise the cap to 5, limit 3 -> two guest tuners, one stays free
    await client.put("/api/settings", json={"guest_tuners": 5})
    assert (await g.post("/api/streams", json={"channel": "3.1"})).status_code == 201
    r = await g.post("/api/streams", json={"channel": "5.1"})
    assert r.status_code == 429 and "kept free" in r.json()["detail"]
    # the family can still start one
    assert (await client.post("/api/streams", json={"channel": "6.1"})).status_code == 201
    await g.aclose()


async def test_user_preempts_guest_only_source(client, routed_manager):
    await login(client)
    await _enable(client, tuners=3, max_streams=3)
    g = await _guest()
    s1 = (await g.post("/api/streams", json={"channel": "2.1"})).json()
    s2 = (await g.post("/api/streams", json={"channel": "3.1"})).json()  # most recent guest-only source
    vic = await _viewer(client)
    assert (await vic.post("/api/streams", json={"channel": "5.1"})).status_code == 201  # tuner 3 of 3
    assert (await vic.post("/api/streams", json={"channel": "6.1"})).status_code == 201  # preempts guest 3.1
    listing = (await g.get("/api/streams")).json()
    assert [s["id"] for s in listing["streams"]] == [s1["id"]]
    assert listing["ended"] == [{"id": s2["id"], "reason": "A family member needed this tuner."}]
    r = await g.get(s2["playlist"])
    assert r.status_code == 410 and "family member" in r.json()["detail"]
    # all tuners now belong to guest (2.1) + vic: a second user finds guest 2.1 only
    amy = await _viewer(client, "amy")
    assert (await amy.post("/api/streams", json={"channel": "7.1"})).status_code == 201
    assert (await g.get("/api/streams")).json()["streams"] == []
    for c in (g, vic, amy):
        await c.aclose()


async def test_shared_source_with_user_is_never_preempted(client, routed_manager):
    await login(client)
    await _enable(client, tuners=3, max_streams=2)
    g = await _guest()
    vic = await _viewer(client)
    assert (await g.post("/api/streams", json={"channel": "2.1"})).status_code == 201
    assert (await vic.post("/api/streams", json={"channel": "2.1"})).status_code == 201  # shared
    assert (await vic.post("/api/streams", json={"channel": "3.1"})).status_code == 201  # 2 of 2
    r = await client.post("/api/streams", json={"channel": "5.1"})
    assert r.status_code == 429 and "All 2 tuners are in use" in r.json()["detail"]
    assert len((await g.get("/api/streams")).json()["streams"]) == 1
    await g.aclose()
    await vic.aclose()


async def test_disabling_ends_guest_sessions_and_streams(client, routed_manager):
    await login(client)
    await _enable(client)
    g = await _guest()
    assert (await g.post("/api/streams", json={"channel": "2.1"})).status_code == 201
    assert len(app.state.streams.viewers) == 1
    r = await client.put("/api/settings", json={"guest_access": False})
    assert r.status_code == 200
    assert app.state.streams.viewers == {}
    assert (await g.get("/api/auth/me")).status_code == 401
    # turning it back on does not revive the old session
    await _enable(client)
    assert (await g.get("/api/auth/me")).status_code == 401
    g2 = await _guest()
    assert (await g2.get("/api/auth/me")).status_code == 200
    await g.aclose()
    await g2.aclose()


async def test_guest_login_rate_limit(client, monkeypatch):
    monkeypatch.setattr(config, "GUEST_LOGINS_PER_HOUR", 3)
    await login(client)
    await _enable(client)
    for _ in range(3):
        assert (await client.post("/api/auth/guest")).status_code == 200
    r = await client.post("/api/auth/guest")
    assert r.status_code == 429


async def test_admin_sees_guest_with_ip(client, routed_manager):
    await login(client)
    await _enable(client)
    g = await _guest()
    await g.post("/api/streams", json={"channel": "2.1"})
    streams = (await client.get("/api/streams")).json()["streams"]
    assert streams[0]["username"].startswith("Guest (") and streams[0]["guest"] is True
    await g.aclose()


async def test_forged_guest_token_rejected(client):
    await login(client)
    await _enable(client)
    c = _new_client()
    bad = jwt.encode(
        {"kind": "guest", "gid": "x", "ge": 0}, "wrong-secret-wrong-secret-wrong-secret", algorithm="HS256"
    )
    c.cookies.set(auth_mod.cookie_name(), bad)
    assert (await c.get("/api/auth/me")).status_code == 401
    await c.aclose()


async def test_user_preempts_guest_when_transcode_budget_is_full(client, routed_manager):
    routed_manager.max_transcodes = 2
    await login(client)
    await _enable(client, tuners=2)
    g = await _guest()
    vic = await _viewer(client)
    assert (await g.post("/api/streams", json={"channel": "2.1"})).status_code == 201
    assert (await vic.post("/api/streams", json={"channel": "3.1"})).status_code == 201  # 2 of 2 encoders
    assert (await vic.post("/api/streams", json={"channel": "5.1"})).status_code == 201  # the guest's encoder goes
    assert (await g.get("/api/streams")).json()["ended"][0]["reason"].startswith("A family member")
    # a guest never takes a transcode slot from anyone else
    assert (await g.post("/api/streams", json={"channel": "6.1"})).status_code == 429
    await g.aclose()
    await vic.aclose()


async def test_me_returns_guest_tile_limit_only_for_guests(client):
    await login(client)
    assert "guest_tile_limit" not in (await client.get("/api/auth/me")).json()
    await _enable(client, tuners=2)
    g = await _guest()
    assert (await g.get("/api/auth/me")).json()["guest_tile_limit"] == 2
    await client.put("/api/settings", json={"guest_tuners": 3})
    assert (await g.get("/api/auth/me")).json()["guest_tile_limit"] == 3
    await client.put("/api/settings", json={"guest_tuners": 9})
    assert (await g.get("/api/auth/me")).json()["guest_tile_limit"] == 4
    v = await _viewer(client)
    assert "guest_tile_limit" not in (await v.get("/api/auth/me")).json()
    await client.post("/api/auth/view-as", json={"role": "guest"})
    assert (await client.get("/api/auth/me")).json()["guest_tile_limit"] == 4
