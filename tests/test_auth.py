from __future__ import annotations

import pytest

from backend.auth import cookie_name
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def test_requires_login(client):
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.get("/api/tv/channels")).status_code == 401
    assert (await client.get("/api/streams")).status_code == 401


async def test_default_admin_must_change_password(client):
    r = await login(client)
    assert r.status_code == 200
    assert r.json()["user"]["must_change_password"] is True
    assert cookie_name() in r.cookies and cookie_name().startswith("td_session_")

    r = await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "longer-pass"})
    assert r.status_code == 200
    me = (await client.get("/api/auth/me")).json()
    assert me["must_change_password"] is False


async def test_wrong_password(client):
    r = await login(client, password="nope")
    assert r.status_code == 401


async def test_login_throttle(client):
    for _ in range(10):
        await login(client, password="bad")
    r = await login(client)  # even the right password is refused while throttled
    assert r.status_code == 429


async def test_short_password_rejected(client):
    await login(client)
    r = await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "123"})
    assert r.status_code == 422


async def test_favorites_roundtrip(client):
    await login(client)
    r = await client.put("/api/auth/preferences", json={"favorites": ["5.1", "2.1"]})
    assert r.json()["favorites"] == ["5.1", "2.1"]
    assert (await client.get("/api/auth/me")).json()["favorites"] == ["5.1", "2.1"]


async def test_logout(client):
    await login(client)
    await client.post("/api/auth/logout")
    client.cookies.clear()
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_login_page_shows_default_credentials_until_changed(client):
    hint = (await client.get("/api/auth/setup")).json()
    assert hint["default_login"] == {"username": "admin", "password": "admin"}

    await login(client)
    await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "my-new-pass"})
    client.cookies.clear()
    assert (await client.get("/api/auth/setup")).json()["default_login"] is None


async def test_overlong_password_rejected(client):
    await login(client)
    r = await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "x" * 80})
    assert r.status_code == 422


async def test_password_change_signs_out_other_sessions(client):
    import httpx

    async with httpx.AsyncClient(transport=client._transport, base_url="http://test") as b:
        assert (await login(client)).status_code == 200
        assert (await login(b)).status_code == 200
        r = await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "longer-pass"})
        assert r.status_code == 200
        assert (await client.get("/api/auth/me")).status_code == 200
        assert (await b.get("/api/auth/me")).status_code == 401


async def test_admin_reset_invalidates_viewer_session(client):
    import httpx

    await login(client)
    await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "longer-pass"})
    r = await client.post("/api/users", json={"username": "v", "password": "viewer-pass", "role": "viewer"})
    assert r.status_code in (200, 201)
    uid = r.json()["id"]
    async with httpx.AsyncClient(transport=client._transport, base_url="http://test") as v:
        assert (await login(v, "v", "viewer-pass")).status_code == 200
        assert (await v.get("/api/auth/me")).status_code == 200
        r = await client.put(f"/api/users/{uid}", json={"password": "other-pass1"})
        assert r.status_code == 200
        assert (await v.get("/api/auth/me")).status_code == 401
    # admin resetting their own password keeps their session
    me = (await client.get("/api/auth/me")).json()
    r = await client.put(f"/api/users/{me['id']}", json={"password": "again-pass1"})
    assert r.status_code == 200
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_token_without_pv_is_accepted(client):
    from datetime import UTC, datetime, timedelta

    import jwt

    from backend import config

    token = jwt.encode(
        {"sub": "admin", "exp": datetime.now(UTC) + timedelta(hours=1)}, config.JWT_SECRET, algorithm="HS256"
    )
    client.cookies.set("td_session", token)
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_login_throttle_per_username(client, monkeypatch):
    from backend import auth as auth_mod

    for _ in range(10):
        auth_mod._failures.clear()  # simulate attempts from many IPs
        assert (await login(client, password="bad")).status_code == 401
    auth_mod._failures.clear()
    assert (await login(client)).status_code == 429  # correct password, same username
    assert (await login(client, "Admin")).status_code == 429  # case-insensitive
    assert (await login(client, "other", "x")).status_code == 401  # other usernames unaffected

    real = auth_mod.time.monotonic
    monkeypatch.setattr(auth_mod.time, "monotonic", lambda: real() + 61)
    assert (await login(client)).status_code == 200


async def test_login_throttle_username_dict_capped(client, monkeypatch):
    from backend import auth as auth_mod

    monkeypatch.setattr(auth_mod, "_MAX_TRACKED_USERS", 20)
    for i in range(auth_mod._MAX_TRACKED_USERS + 50):
        auth_mod._failures.clear()
        await login(client, f"u{i}", "x")
    assert len(auth_mod._user_failures) <= auth_mod._MAX_TRACKED_USERS


async def test_cookie_name_is_per_instance(monkeypatch):
    """Two OTADecks on one host (cookies ignore ports) must not share a cookie."""
    from backend import config

    first = cookie_name()
    monkeypatch.setattr(config, "JWT_SECRET", "a-different-instance-secret-long-enough")
    assert cookie_name() != first and cookie_name().startswith("td_session_")


async def test_other_instance_cookie_does_not_sign_out(client):
    await login(client)
    client.cookies.set("td_session_deadbeef", "not-our-token")
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_logout_clears_both_cookie_names(client):
    await login(client)
    r = await client.post("/api/auth/logout")
    cleared = " ".join(r.headers.get_list("set-cookie"))
    assert cookie_name() in cleared and "td_session=" in cleared


async def _seed_prefs(value: str):
    from sqlalchemy import select

    from backend.database import AsyncSessionLocal
    from backend.models import User

    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        user.preferences = value
        await db.commit()


async def _stored_prefs() -> dict:
    import json

    from sqlalchemy import select

    from backend.database import AsyncSessionLocal
    from backend.models import User

    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        return json.loads(user.preferences)


async def test_preferences_partial_update(client):
    await login(client)
    await _seed_prefs('{"favorites": ["5.1"], "other": 1}')
    r = await client.put("/api/auth/preferences", json={"favorites": ["2.1"]})
    assert r.status_code == 200 and r.json()["favorites"] == ["2.1"]
    assert await _stored_prefs() == {"favorites": ["2.1"], "other": 1}
    r = await client.put("/api/auth/preferences", json={})
    assert r.status_code == 200 and r.json()["favorites"] == ["2.1"]
    assert await _stored_prefs() == {"favorites": ["2.1"], "other": 1}


async def test_preferences_validation(client):
    await login(client)
    assert (await client.put("/api/auth/preferences", json={"bogus": 1})).status_code == 422
    assert (await client.put("/api/auth/preferences", json={"favorites": None})).status_code == 422
    assert (await client.put("/api/auth/preferences", json={"favorites": ["1.1"] * 501})).status_code == 422
    assert (await client.put("/api/auth/preferences", json={"favorites": ["1.1"] * 500})).status_code == 200
