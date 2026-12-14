from __future__ import annotations

import httpx
import pytest

from backend import config
from backend.api import system as system_api
from backend.deps import get_device
from backend.hdhomerun.client import HDHomeRunClient
from backend.main import app
from tests.conftest import login
from tests.test_users_settings import _make_viewer

pytestmark = pytest.mark.asyncio

AUTH = "SECRET-DEVICE-AUTH-123"


def _device(handler, host="10.9.8.7") -> HDHomeRunClient:
    return HDHomeRunClient(host=host, transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    system_api._ffmpeg_cache.clear()
    monkeypatch.setattr(config, "FFMPEG_PATH", "echo")
    yield
    app.dependency_overrides.pop(get_device, None)
    system_api._ffmpeg_cache.clear()


def _online(req: httpx.Request) -> httpx.Response:
    if req.url.path == "/discover.json":
        return httpx.Response(
            200,
            json={
                "DeviceAuth": AUTH,
                "DeviceID": "ABCD1234",
                "ModelNumber": "HDFX-4K",
                "FirmwareVersion": "2025",
                "TunerCount": 4,
            },
        )
    return httpx.Response(200, json=[])


async def test_viewer_forbidden(client):
    await _make_viewer(client)
    assert (await client.get("/api/system/diagnostics")).status_code == 403


async def test_admin_gets_diagnostics_without_secrets(client):
    await login(client)
    await client.post("/api/users", json={"username": "kidviewer", "password": "cartoons", "role": "viewer"})
    key = (await client.post("/api/playlists/key")).json()["key"]
    app.dependency_overrides[get_device] = lambda: _device(_online)
    r = await client.get("/api/system/diagnostics")
    assert r.status_code == 200
    body = r.json()
    assert key and key not in r.text
    assert body["device"]["online"] is True and body["device"]["ModelNumber"] == "HDFX-4K"
    assert body["device"]["TunerCount"] == 4
    assert body["guide"]["available"] is True
    assert body["streams"]["active"] == 0
    for forbidden in (AUTH, "ABCD1234", "10.9.8.7", "kidviewer", "admin", "playlist_key"):
        assert forbidden not in r.text.replace('"admin"', "")


async def test_unreachable_device_is_soft(client):
    await login(client)

    def boom(req):
        raise httpx.ConnectError("nope")

    app.dependency_overrides[get_device] = lambda: _device(boom)
    r = await client.get("/api/system/diagnostics")
    assert r.status_code == 200
    body = r.json()
    assert body["device"]["configured"] is True and body["device"]["online"] is False
    assert "10.9.8.7" not in r.text
    assert body["guide"]["available"] is False


async def test_missing_ffmpeg(client, monkeypatch):
    await login(client)
    monkeypatch.setattr(config, "FFMPEG_PATH", "/nonexistent/ffmpeg-bogus")
    r = await client.get("/api/system/diagnostics")
    assert r.status_code == 200
    assert r.json()["ffmpeg"]["found"] is False
