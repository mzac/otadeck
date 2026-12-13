from __future__ import annotations

import httpx
import pytest

from backend.hdhomerun.client import DeviceError, HDHomeRunClient

pytestmark = pytest.mark.asyncio


def make(handler) -> HDHomeRunClient:
    return HDHomeRunClient(host="hdhr", transport=httpx.MockTransport(handler))


async def test_tuners_parsed():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=[{"Resource": "tuner0"}, {"Resource": "tuner1", "VctNumber": "5.1"}, {"Resource": "ip"}]
        )

    tuners = await make(handler).tuners()
    assert [t["number"] for t in tuners] == [0, 1]
    assert tuners[1]["VctNumber"] == "5.1"


async def test_unreachable_device_raises():
    def handler(req):
        raise httpx.ConnectError("boom")

    with pytest.raises(DeviceError):
        await make(handler).discover()


async def test_guide_without_device_auth():
    def handler(req):
        return httpx.Response(200, json={"FriendlyName": "x"})

    res = await make(handler).guide()
    assert res["unavailable"] is True and res["guide"] == []


async def test_guide_fetch_and_cache():
    calls = {"guide": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/discover.json":
            return httpx.Response(200, json={"DeviceAuth": "tok"})
        calls["guide"] += 1
        assert req.url.params["DeviceAuth"] == "tok"
        return httpx.Response(200, json=[{"GuideNumber": "5.1", "GuideName": "N", "Guide": []}])

    c = make(handler)
    assert len((await c.guide())["guide"]) == 1
    await c.guide()
    assert calls["guide"] == 1  # second call served from cache


async def test_guide_outage_is_soft():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/discover.json":
            return httpx.Response(200, json={"DeviceAuth": "tok"})
        return httpx.Response(500)

    res = await make(handler).guide()
    assert res["unavailable"] is True


async def test_scan_uses_device_source():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/lineup_status.json":
            return httpx.Response(200, json={"Source": "Cable"})
        seen["params"] = dict(req.url.params)
        return httpx.Response(200)

    await make(handler).start_scan()
    assert seen["params"] == {"scan": "start", "source": "Cable"}


async def test_lineup_refetched_during_and_after_scan():
    state = {"scan": 1, "lineup_calls": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/lineup_status.json":
            return httpx.Response(200, json={"ScanInProgress": state["scan"]})
        state["lineup_calls"] += 1
        return httpx.Response(200, json=[{"GuideNumber": str(state["lineup_calls"])}])

    c = make(handler)
    assert (await c.lineup())[0]["GuideNumber"] == "1"
    assert (await c.lineup())[0]["GuideNumber"] == "1"  # cached
    await c.lineup_status()  # scan running -> cache dropped
    assert (await c.lineup())[0]["GuideNumber"] == "2"
    state["scan"] = 0
    await c.lineup_status()  # scan finished -> dropped once more
    assert (await c.lineup())[0]["GuideNumber"] == "3"
    await c.lineup_status()  # idle: cache kept
    assert (await c.lineup())[0]["GuideNumber"] == "3"


def _guide_client(seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/discover.json":
            return httpx.Response(200, json={"DeviceAuth": "x"})
        seen.append(int(request.url.params["Start"]) if "Start" in request.url.params else None)
        return httpx.Response(200, json=[])

    return make(handler)


async def test_guide_start_is_clamped():
    import time

    seen: list = []
    c = _guide_client(seen)
    await c.guide(start=1000)
    await c.guide(start=int(time.time()) + 365 * 86400)
    now = time.time()
    assert now - 86400 - 5 <= seen[0] <= now - 86400 + 5
    assert now + 14 * 86400 - 5 <= seen[1] <= now + 14 * 86400 + 5


async def test_cache_is_bounded():
    import time

    c = _guide_client([])
    base = int(time.time())
    for i in range(500):
        await c.guide(start=base + i * 1800 % (14 * 86400))
    assert 0 < len(c._cache) <= 200
