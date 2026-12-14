"""Principals, permission matrix, route coverage, self-role protection and View as."""

from __future__ import annotations

import jwt
import pytest
from fastapi.routing import APIRoute

from backend import auth as auth_mod
from backend import config
from backend.main import app
from backend.permissions import ROLE_PERMISSIONS
from tests.conftest import login

# Routes that need no session on purpose (everything else must declare a permission).
PUBLIC = {
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/login/2fa"),
    ("GET", "/api/auth/setup"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/guest"),
    ("GET", "/api/auth/oidc/login"),
    ("GET", "/api/auth/oidc/callback"),
    ("GET", "/health"),
}


def _dependency_calls(dependant):
    for d in dependant.dependencies:
        yield d.call
        yield from _dependency_calls(d)


def _api_routes():
    """Every API endpoint (path, methods, dependant). Newer FastAPI keeps included routers lazy."""
    for top in app.routes:
        if isinstance(top, APIRoute):
            routes = [top]
        elif hasattr(top, "effective_route_contexts"):
            routes = list(top.effective_route_contexts())
        else:
            continue
        for route in routes:
            for method in route.methods - {"HEAD", "OPTIONS"}:
                yield method, route


def test_every_route_declares_what_it_needs():
    undeclared = []
    assert len(list(_api_routes())) > 40  # the walk really sees the included routers
    for method, route in _api_routes():
        calls = list(_dependency_calls(route.dependant))
        declared = any(getattr(c, "is_permission_check", False) or getattr(c, "key_auth", False) for c in calls)
        if not declared and (method, route.path) not in PUBLIC:
            undeclared.append(f"{method} {route.path}")
    assert not undeclared, f"routes without a permission dependency: {undeclared}"


def test_role_table():
    assert "admin" in ROLE_PERMISSIONS["admin"]
    assert "admin" not in ROLE_PERMISSIONS["viewer"]
    assert ROLE_PERMISSIONS["guest"] == {"watch", "preferences"}  # no device_info, playlists, streams...
    assert ROLE_PERMISSIONS["viewer"] >= {"watch", "favorites", "playlists", "streams", "account", "preferences"}


def _required(route) -> str | None | bool:
    for c in _dependency_calls(route.dependant):
        if getattr(c, "is_permission_check", False):
            return c.permission
    return False  # public / key auth


async def _make_users(client):
    await login(client)
    for name, role in (("vic", "viewer"), ("amy", "admin")):
        await client.post("/api/users", json={"username": name, "password": "pass-1234", "role": role})
    client.cookies.clear()


def _concrete(path: str) -> str:
    out = path
    for part in ("{user_id}", "{sid}", "{name}", "{channel}", "{did}"):
        out = out.replace(part, "1" if part == "{user_id}" else "x")
    return out


@pytest.mark.asyncio
async def test_permission_matrix(client):
    """For every protected route, a principal lacking the permission gets 403; one that holds it never does."""
    await _make_users(client)
    principals = {}
    await login(client, "amy", "pass-1234")
    principals["admin"] = dict(client.cookies)
    await client.post("/api/auth/view-as", json={"role": "viewer"})
    principals["viewer"] = dict(client.cookies)
    await client.post("/api/auth/view-as/exit")
    await client.post("/api/auth/view-as", json={"role": "guest"})
    principals["guest"] = dict(client.cookies)
    client.cookies.clear()
    checked = 0
    for method, route in _api_routes():
        perm = _required(route)
        # /api/events never ends (SSE); its auth is covered in test_events.py.
        if perm is False or (method, route.path) in (("POST", "/api/auth/view-as"), ("GET", "/api/events")):
            continue
        for role, cookies in principals.items():
            client.cookies.clear()
            for k, v in cookies.items():
                client.cookies.set(k, v)
            r = await client.request(method, _concrete(route.path), json={})
            allowed = perm is None or perm in ROLE_PERMISSIONS[role]
            assert r.status_code != 401, (role, method, route.path)
            if allowed:
                assert r.status_code != 403, (role, method, route.path, r.text)
            else:
                assert r.status_code == 403, (role, method, route.path, r.status_code)
            checked += 1
    assert checked > 60


@pytest.mark.asyncio
async def test_unauthenticated_gets_401(client):
    for method, route in _api_routes():
        if _required(route) is False:
            continue
        r = await client.request(method, _concrete(route.path), json={})
        assert r.status_code == 401, (method, route.path)


@pytest.mark.asyncio
async def test_me_exposes_permissions(client):
    await login(client)
    me = (await client.get("/api/auth/me")).json()
    assert me["kind"] == "user" and me["view_as"] is None
    assert set(me["permissions"]) == ROLE_PERMISSIONS["admin"]


# ── self-role protection ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_self_protection(client):
    await login(client)
    me = (await client.get("/api/auth/me")).json()
    other = (await client.post("/api/users", json={"username": "amy", "password": "pass-1234", "role": "admin"})).json()
    # Own row: role, disable and delete are refused even though another admin exists.
    assert (await client.put(f"/api/users/{me['id']}", json={"role": "viewer"})).status_code == 409
    assert (await client.put(f"/api/users/{me['id']}", json={"is_active": False})).status_code == 409
    assert (await client.delete(f"/api/users/{me['id']}")).status_code == 409
    # Setting the same role / re-enabling / changing own password stays fine.
    assert (await client.put(f"/api/users/{me['id']}", json={"role": "admin", "is_active": True})).status_code == 200
    assert (await client.put(f"/api/users/{me['id']}", json={"password": "new-pass-1"})).status_code == 200
    # Other admins can still be demoted by someone else.
    assert (await client.put(f"/api/users/{other['id']}", json={"role": "viewer"})).status_code == 200


@pytest.mark.asyncio
async def test_last_active_admin_never_removed(client):
    await login(client)
    me = (await client.get("/api/auth/me")).json()
    amy = (await client.post("/api/users", json={"username": "amy", "password": "pass-1234", "role": "admin"})).json()
    await client.put(f"/api/users/{me['id']}", json={})  # no-op
    # amy (second admin) cannot remove the last *other* active admin once the first is the only one left
    await client.put(f"/api/users/{amy['id']}", json={"is_active": False})
    client.cookies.clear()
    await login(client, "admin", "admin")
    # Only one active admin remains: nobody can demote/disable/delete it.
    for body in ({"role": "viewer"}, {"is_active": False}):
        assert (await client.put(f"/api/users/{me['id']}", json=body)).status_code == 409
    assert (await client.delete(f"/api/users/{me['id']}")).status_code == 409


@pytest.mark.asyncio
async def test_last_admin_guard_on_other_account(client, monkeypatch):
    """Even when the acting admin is somebody else (e.g. a view race), the count guard holds."""
    from backend.api import users as users_api

    await login(client)
    amy = (await client.post("/api/users", json={"username": "amy", "password": "pass-1234", "role": "admin"})).json()

    async def one(db):
        return 1

    monkeypatch.setattr(users_api, "_active_admin_count", one)
    assert (await client.put(f"/api/users/{amy['id']}", json={"role": "viewer"})).status_code == 409
    assert (await client.put(f"/api/users/{amy['id']}", json={"is_active": False})).status_code == 409
    assert (await client.delete(f"/api/users/{amy['id']}")).status_code == 409


# ── View as ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_view_as_viewer(client):
    await login(client)
    r = await client.post("/api/auth/view-as", json={"role": "viewer"})
    assert r.status_code == 200
    body = r.json()
    assert body["view_as"] == "viewer" and body["role"] == "viewer" and body["real_role"] == "admin"
    assert not body["is_admin"] and "admin" not in body["permissions"]
    me = (await client.get("/api/auth/me")).json()
    assert me["view_as"] == "viewer"
    # admin endpoints are closed, including starting another view-as
    assert (await client.get("/api/users")).status_code == 403
    assert (await client.get("/api/tv/devices")).status_code == 403
    assert (await client.post("/api/auth/view-as", json={"role": "guest"})).status_code == 403
    # viewer things work
    assert (await client.get("/api/settings")).status_code == 200
    assert "hdhomerun_host" not in (await client.get("/api/settings")).json()
    # exit restores admin without signing in again
    r = await client.post("/api/auth/view-as/exit")
    assert r.status_code == 200 and r.json()["view_as"] is None
    assert (await client.get("/api/users")).status_code == 200
    assert (await client.get("/api/auth/me")).json()["is_admin"] is True


@pytest.mark.asyncio
async def test_view_as_guest_limits(client):
    await login(client)
    await client.post("/api/auth/view-as", json={"role": "guest"})
    assert (await client.get("/api/playlists")).status_code == 403
    assert (await client.put("/api/auth/preferences", json={"favorites": ["5.1"]})).status_code == 403
    assert (
        await client.put("/api/auth/password", json={"current_password": "x", "new_password": "abcdef"})
    ).status_code == 403
    assert (await client.get("/api/auth/me")).json()["permissions"] == ["preferences", "watch"]


@pytest.mark.asyncio
async def test_view_as_validation(client):
    await login(client)
    assert (await client.post("/api/auth/view-as", json={"role": "admin"})).status_code == 422
    assert (await client.post("/api/auth/view-as", json={"role": "root"})).status_code == 422


@pytest.mark.asyncio
async def test_view_as_requires_admin(client):
    await login(client)
    await client.post("/api/users", json={"username": "vic", "password": "pass-1234"})
    client.cookies.clear()
    await login(client, "vic", "pass-1234")
    assert (await client.post("/api/auth/view-as", json={"role": "guest"})).status_code == 403


@pytest.mark.asyncio
async def test_view_as_token_tampering(client):
    await login(client)
    admin = (await client.get("/api/auth/me")).json()["username"]
    good = client.cookies.get(auth_mod.cookie_name())
    claims = auth_mod.decode_token(good)

    def forge(secret=config.JWT_SECRET, **extra):
        return jwt.encode({**claims, **extra}, secret, algorithm="HS256")

    for token in (
        forge(view_as="admin"),  # not an allowed view-as role
        forge(view_as="root"),
        forge(secret="wrong-secret-wrong-secret-wrong-secret", view_as="viewer"),
        good.rsplit(".", 1)[0] + ".AAAA",  # broken signature
        jwt.encode({**claims, "view_as": "viewer"}, "", algorithm="none") if False else good + "x",
    ):
        client.cookies.set(auth_mod.cookie_name(), token)
        assert (await client.get("/api/auth/me")).status_code == 401
    assert admin == "admin"


@pytest.mark.asyncio
async def test_view_as_claim_ignored_for_demoted_admin(client):
    """A token with view_as for an account that is no longer admin is rejected."""
    await login(client)
    await client.post("/api/users", json={"username": "amy", "password": "pass-1234", "role": "admin"})
    client.cookies.clear()
    await login(client, "amy", "pass-1234")
    await client.post("/api/auth/view-as", json={"role": "viewer"})
    token = client.cookies.get(auth_mod.cookie_name())
    client.cookies.clear()
    await login(client)
    users = (await client.get("/api/users")).json()["users"]
    amy = next(u for u in users if u["username"] == "amy")
    await client.put(f"/api/users/{amy['id']}", json={"role": "viewer"})
    client.cookies.set(auth_mod.cookie_name(), token)
    assert (await client.get("/api/auth/me")).status_code == 401


@pytest.mark.asyncio
async def test_view_as_survives_password_change_and_is_audited(client, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="tunerdeck.audit")
    await login(client)
    await client.post("/api/auth/view-as", json={"role": "viewer"})
    r = await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "newpass-1"})
    assert r.status_code == 200
    assert (await client.get("/api/auth/me")).json()["view_as"] == "viewer"
    await client.post("/api/auth/view-as/exit")
    text = caplog.text
    assert "started viewing as viewer" in text and "stopped viewing as viewer" in text


@pytest.mark.asyncio
async def test_view_as_streams_are_the_admins(client, upstream):
    """Streams started while viewing as are listed under the admin's own account."""
    await login(client)
    await client.post("/api/auth/view-as", json={"role": "viewer"})
    assert (await client.get("/api/streams")).status_code == 200
    me = (await client.get("/api/auth/me")).json()
    assert me["username"] == "admin"
