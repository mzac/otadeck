from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI, Request

from backend import proxy
from backend.auth import _client_ip

pytestmark = pytest.mark.asyncio


def _app(trusted: str) -> FastAPI:
    app = FastAPI()
    proxy.install(app, trusted)

    @app.get("/ip")
    async def ip(request: Request):
        return {"ip": _client_ip(request), "scheme": request.url.scheme}

    return app


async def _get(trusted: str, peer: str, xff: str = "9.9.9.9", proto: str = "https") -> dict:
    transport = httpx.ASGITransport(app=_app(trusted), client=(peer, 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        r = await c.get("/ip", headers={"X-Forwarded-For": xff, "X-Forwarded-Proto": proto})
    return r.json()


async def test_unset_ignores_forwarded_headers():
    assert await _get("", "172.18.0.5") == {"ip": "172.18.0.5", "scheme": "http"}


async def test_listed_peer_is_honoured():
    assert await _get("172.18.0.5", "172.18.0.5") == {"ip": "9.9.9.9", "scheme": "https"}


async def test_unlisted_peer_is_ignored():
    assert (await _get("172.18.0.5", "172.18.0.6"))["ip"] == "172.18.0.6"


@pytest.mark.parametrize("peer,honoured", [("172.20.1.2", True), ("172.15.0.1", False), ("10.0.0.1", False)])
async def test_cidr_matching(peer, honoured):
    got = (await _get("172.16.0.0/12, 192.168.0.0/16", peer))["ip"]
    assert got == ("9.9.9.9" if honoured else peer)


async def test_spoofed_chain_uses_rightmost_untrusted():
    # client forged "1.1.1.1"; the proxy appended the real address
    got = await _get("172.18.0.0/16", "172.18.0.5", xff="1.1.1.1, 8.8.8.8")
    assert got["ip"] == "8.8.8.8"


async def test_parse_drops_blanks_and_garbage():
    assert proxy.parse_trusted_proxies(" 10.0.0.1, ,nope,172.16.0.0/12,::1 ") == ["10.0.0.1", "172.16.0.0/12", "::1"]
    assert proxy.parse_trusted_proxies("") == []
