"""Trusted reverse proxies.

X-Forwarded-For / X-Forwarded-Proto are only honoured when the TCP peer is
listed in TRUSTED_PROXIES; otherwise any client could spoof its IP and dodge
the per-IP login throttle. Matching and header parsing are uvicorn's
ProxyHeadersMiddleware (exact IPs and CIDRs; the right-most untrusted address
in X-Forwarded-For is the client).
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


def install(app: FastAPI, raw: str) -> list[str]:
    """Honour proxy headers from the given proxies. Does nothing when the list is empty."""
    trusted = parse_trusted_proxies(raw)
    if trusted:
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=trusted)
        logger.info("Trusting X-Forwarded-* from: %s", ", ".join(trusted))
    return trusted
