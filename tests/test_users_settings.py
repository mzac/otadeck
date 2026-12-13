from __future__ import annotations

import pytest

from backend import config
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _make_viewer(client) -> None:
    await login(client)
    r = await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    assert r.status_code == 201
    client.cookies.clear()
    await login(client, "kid", "cartoons")


async def test_viewer_cannot_admin(client):
    await _make_viewer(client)
    assert (await client.get("/api/users")).status_code == 403
    assert (await client.put("/api/settings", json={"max_streams": 1})).status_code == 403
    assert (await client.post("/api/tv/scan")).status_code == 403
    # but can read settings (for the UI) and its own streams
    assert (await client.get("/api/settings")).status_code == 200


async def test_duplicate_and_invalid_users(client):
    await login(client)
    assert (await client.post("/api/users", json={"username": "admin", "password": "whatever"})).status_code == 409
    assert (await client.post("/api/users", json={"username": "bad name", "password": "whatever"})).status_code == 422
    assert (
        await client.post("/api/users", json={"username": "x", "password": "whatever", "role": "root"})
    ).status_code == 422


async def test_last_admin_protected(client):
    await login(client)
    me = (await client.get("/api/auth/me")).json()
    r = await client.put(f"/api/users/{me['id']}", json={"role": "viewer"})
    assert r.status_code == 400
    assert (await client.delete(f"/api/users/{me['id']}")).status_code == 400


async def test_disabled_user_cannot_login(client):
    await login(client)
    u = (await client.post("/api/users", json={"username": "bob", "password": "bobpass"})).json()
    await client.put(f"/api/users/{u['id']}", json={"is_active": False})
    client.cookies.clear()
    assert (await login(client, "bob", "bobpass")).status_code == 403


async def test_settings_save_and_clamp(client):
    await login(client)
    r = await client.put("/api/settings", json={"hdhomerun_host": " 10.0.0.5 ", "default_quality": "high"})
    assert r.status_code == 200
    body = r.json()
    assert body["hdhomerun_host"] == "10.0.0.5"
    assert body["default_quality"] == "high"
    assert (await client.put("/api/settings", json={"max_streams": 99})).status_code == 422


async def test_env_override_locks_field(client, monkeypatch):
    monkeypatch.setattr(config, "ENV_HDHOMERUN_HOST", "192.168.1.50")
    await login(client)
    await client.put("/api/settings", json={"hdhomerun_host": "ignored"})
    body = (await client.get("/api/settings")).json()
    assert body["hdhomerun_host"] == "192.168.1.50"
    assert "hdhomerun_host" in body["locked"]


async def test_unconfigured_device(client):
    await login(client)
    assert (await client.get("/api/tv/device")).json() == {"configured": False}
    assert (await client.get("/api/tv/channels")).status_code == 502
