from __future__ import annotations

import httpx
import pytest

from backend.api.system import get_update_checker
from backend.api.tv import firmware_update
from backend.deps import get_device
from backend.hdhomerun.client import HDHomeRunClient
from backend.main import app
from backend.updates import UpdateChecker, is_newer, parse_version
from tests.conftest import login


def test_version_parsing():
    assert parse_version("v0.2.1") == (0, 2, 1)
    assert parse_version("0.10.0-rc1") == (0, 10, 0)
    assert parse_version("dev") is None
    assert is_newer("v0.2.0", "v0.1.9") and is_newer("v0.10.0", "0.9.0")
    assert not is_newer("v0.1.0", "v0.1.0")
    assert not is_newer("v0.2.0", "dev")  # dev builds never nag


def test_firmware_update_normalised():
    assert firmware_update({"UpgradeAvailable": "20261212"}) == "20261212"
    assert firmware_update({"UpgradeAvailable": 1}) == "available"
    assert firmware_update({"UpgradeAvailable": 0}) is None
    assert firmware_update({}) is None


def _github(tag: str | None, calls: list | None = None) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(req.url.path)
        if tag is None:
            return httpx.Response(503)
        return httpx.Response(200, json={"tag_name": tag, "html_url": f"https://github.com/x/releases/{tag}"})

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_update_checker():
    calls: list = []
    c = UpdateChecker(repo="mzac/tunerdeck", enabled=True, transport=_github("v0.2.0", calls))
    s = await c.status("v0.1.0")
    assert s["update_available"] and s["latest"]["version"] == "v0.2.0"
    await c.status("v0.1.0")
    assert calls == ["/repos/mzac/tunerdeck/releases/latest"]  # cached
    assert (await c.status("v0.2.0"))["update_available"] is False


@pytest.mark.asyncio
async def test_update_checker_soft_failures():
    down = UpdateChecker(enabled=True, transport=_github(None))
    assert (await down.status("v0.1.0")) == {
        "version": "v0.1.0",
        "release_build": True,
        "check_enabled": True,
        "latest": None,
        "update_available": False,
    }
    off = UpdateChecker(enabled=False, transport=_github("v9.9.9"))
    assert (await off.status("v0.1.0"))["latest"] is None


@pytest.mark.asyncio
async def test_version_endpoint(client):
    app.dependency_overrides[get_update_checker] = lambda: UpdateChecker(enabled=True, transport=_github("v99.0.0"))
    try:
        assert (await client.get("/api/system/version")).status_code == 401
        await login(client)
        body = (await client.get("/api/system/version")).json()
        assert body["latest"]["version"] == "v99.0.0" and "version" in body
    finally:
        app.dependency_overrides.pop(get_update_checker, None)


class FirmwareDevice(HDHomeRunClient):
    pending: str | int = "20261212"
    installed = False

    async def discover(self, use_cache: bool = True) -> dict:
        return {"FriendlyName": "T", "FirmwareVersion": "20261204", "UpgradeAvailable": self.pending, "TunerCount": 4}

    async def install_firmware(self) -> None:
        FirmwareDevice.installed = True


@pytest.mark.asyncio
async def test_firmware_endpoints(client):
    dev = FirmwareDevice(host="hdhr")
    app.dependency_overrides[get_device] = lambda: dev
    try:
        await login(client)
        info = (await client.get("/api/tv/device")).json()
        assert info["firmware_update"] == "20261212" and info["FirmwareVersion"] == "20261204"

        await client.post("/api/users", json={"username": "kid", "password": "cartoons"})
        client.cookies.clear()
        await login(client, "kid", "cartoons")
        assert (await client.post("/api/tv/firmware/install")).status_code == 403

        client.cookies.clear()
        await login(client)
        assert (await client.post("/api/tv/firmware/install")).json() == {"ok": True}
        assert FirmwareDevice.installed

        dev.pending = 0
        assert (await client.post("/api/tv/firmware/install")).status_code == 409
    finally:
        app.dependency_overrides.pop(get_device, None)
