from __future__ import annotations

import httpx
import pytest

from backend.api.tv import get_device
from backend.hdhomerun.client import HDHomeRunClient
from backend.main import app
from tests.conftest import login
from tests.test_users_settings import _make_viewer

pytestmark = pytest.mark.asyncio

STATUS = [
    {"Resource": "tuner0", "VctNumber": "5.1", "SignalStrengthPercent": 90, "SignalQualityPercent": 75,
     "SymbolQualityPercent": 100, "NetworkRate": 9_000_000},
    {"Resource": "tuner1"},
    {"Resource": "ip", "ExternalIP": "1.2.3.4"},
]  # fmt: skip


@pytest.fixture
def device():
    dev = HDHomeRunClient(host="hdhr", transport=httpx.MockTransport(lambda req: httpx.Response(200, json=STATUS)))
    app.dependency_overrides[get_device] = lambda: dev
    yield
    app.dependency_overrides.pop(get_device, None)


async def test_tuners_requires_login(client, device):
    assert (await client.get("/api/tv/tuners")).status_code == 401


async def test_viewer_can_read_tuners_for_stats_overlay(client, device):
    await _make_viewer(client)
    r = await client.get("/api/tv/tuners")
    assert r.status_code == 200
    tuners = r.json()["tuners"]
    assert [t["number"] for t in tuners] == [0, 1]  # "ip" entry is not a tuner
    assert tuners[0]["VctNumber"] == "5.1"
    assert tuners[0]["SignalQualityPercent"] == 75
    assert tuners[0]["NetworkRate"] == 9_000_000
    assert "DeviceAuth" not in r.text


async def test_admin_tuners(client, device):
    await login(client)
    assert (await client.get("/api/tv/tuners")).status_code == 200
