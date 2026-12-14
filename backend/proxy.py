"""Trusted reverse proxies.

X-Forwarded-For / X-Forwarded-Proto are only honoured when the TCP peer is
listed in TRUSTED_PROXIES; otherwise any client could spoof its IP and dodge
the per-IP login throttle. Matching and header parsing are uvicorn's
ProxyHeadersMiddleware (exact IPs and CIDRs; the right-most untrusted address
in X-Forwarded-For is the client).

This module is the single source of truth. A bare `uvicorn backend.main:app` would otherwise wrap the app in
its own proxy-header middleware that trusts 127.0.0.1 (FORWARDED_ALLOW_IPS) before we ever see the request, so
`install` also makes uvicorn use the TRUSTED_PROXIES list instead (empty list: never trust X-Forwarded-*).
"""

from __future__ import annotations

import ipaddress
import logging

from fastapi import FastAPI
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

logger = logging.getLogger("tunerdeck")

# Where the TCP peer is kept before X-Forwarded-For rewrites scope["client"]. Home Assistant sign-in must look at
# the real connection (the Supervisor's ingress proxy), never at an address a client or another proxy claims.
PEER_KEY = "tunerdeck.tcp_peer"


class TrustedProxyHeaders:
    """uvicorn's ProxyHeadersMiddleware that first records the real TCP peer in the scope (see `tcp_peer`)."""

    def __init__(self, app, trusted_hosts=None):
        self.inner = ProxyHeadersMiddleware(app, trusted_hosts=trusted_hosts or [])

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket") and PEER_KEY not in scope:
            scope[PEER_KEY] = scope.get("client")
        await self.inner(scope, receive, send)


def tcp_peer(scope) -> str | None:
    """The address of the connection itself (ignores X-Forwarded-For, even from trusted proxies)."""
    client = scope.get(PEER_KEY, scope.get("client"))
    return client[0] if client else None


def parse_trusted_proxies(raw: str) -> list[str]:
    """Split a comma-separated list, dropping blanks and warning about bad entries."""
    entries: list[str] = []
    for item in (raw or "").split(","):
        item = item.strip()
        if not item:
            continue
        if item != "*":
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError:
                logger.warning("TRUSTED_PROXIES: ignoring %r (not an IP address or CIDR)", item)
                continue
        entries.append(item)
    return entries


def _use_for_uvicorn(trusted: list[str]) -> None:
    """Make the middleware uvicorn adds itself (unless --no-proxy-headers) trust exactly `trusted`."""
    import uvicorn.config

    def factory(app, trusted_hosts=None):  # uvicorn passes its own --forwarded-allow-ips; ignore it
        return TrustedProxyHeaders(app, trusted_hosts=trusted)

    uvicorn.config.ProxyHeadersMiddleware = factory


def install(app: FastAPI, raw: str) -> list[str]:
    """Honour proxy headers from the given proxies only (none when the list is empty)."""
    trusted = parse_trusted_proxies(raw)
    _use_for_uvicorn(trusted)
    if trusted:
        app.add_middleware(TrustedProxyHeaders, trusted_hosts=trusted)
        logger.info("Trusting X-Forwarded-* from: %s", ", ".join(trusted))
    return trusted
