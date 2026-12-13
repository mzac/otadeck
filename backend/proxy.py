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
        return ProxyHeadersMiddleware(app, trusted_hosts=trusted)

    uvicorn.config.ProxyHeadersMiddleware = factory


def install(app: FastAPI, raw: str) -> list[str]:
    """Honour proxy headers from the given proxies only (none when the list is empty)."""
    trusted = parse_trusted_proxies(raw)
    _use_for_uvicorn(trusted)
    if trusted:
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=trusted)
        logger.info("Trusting X-Forwarded-* from: %s", ", ".join(trusted))
    return trusted
