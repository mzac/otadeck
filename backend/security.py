"""HTTP-level protections for every request (see docs/security.md).

* **Cross-site requests**: a state-changing API request (POST/PUT/PATCH/DELETE) is refused when the browser says
  it comes from another site. The session cookie is SameSite=Lax, which already keeps it off cross-site POSTs;
  this also covers *same-site* attackers (another app on the same host name or IP, on a different port), which
  SameSite can't tell apart. Decided by `Sec-Fetch-Site` (sent by every current browser); older browsers fall back
  to comparing `Origin` with the Host. Requests without either header (curl, scripts, tests) are not browsers and
  carry no ambient cookie risk, so they pass.
* **Request size**: bodies over `MAX_BODY_BYTES` (`MAX_IMPORT_BYTES` for config import) are refused with 413
  before they are read into memory.
* **Response headers**: API answers are `Cache-Control: no-store` unless the route chose otherwise (sessions,
  tickets, recovery codes and settings must never sit in a shared cache); every answer gets
  `X-Content-Type-Options: nosniff` and `Referrer-Policy: same-origin`.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from starlette.exceptions import HTTPException

from backend import config
from backend.homeassistant import from_ingress_proxy
from backend.proxy import tcp_peer

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MAX_BODY_BYTES = 1024 * 1024  # 1 MiB: every JSON body TunerDeck takes is tiny
MAX_IMPORT_BYTES = 10 * 1024 * 1024  # config import (users + settings): generous for thousands of users
_IMPORT_PREFIX = "/api/system/config/import"
_FIXED_HEADERS = ((b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"same-origin"))


class _TooLarge(HTTPException):
    """Raised from receive(): FastAPI passes HTTPExceptions through its body parsing, so the client gets 413."""

    def __init__(self):
        super().__init__(status_code=413, detail="Request too large")


def body_limit(path: str) -> int:
    return MAX_IMPORT_BYTES if path.startswith(_IMPORT_PREFIX) else MAX_BODY_BYTES


def is_cross_site(headers: dict[str, str], ingress: bool = False) -> bool:
    """True when a browser tells us the request was made by a page of another origin."""
    fetch_site = headers.get("sec-fetch-site", "").strip().lower()
    if fetch_site:
        return fetch_site not in ("same-origin", "none")
    origin = headers.get("origin", "").strip()
    if not origin or ingress:  # no browser hint, or Home Assistant's proxy (its Host is not the page's host)
        return False
    if origin == "null":
        return True
    allowed = {headers.get("host", "").strip().lower()}
    allowed.update(h.strip().lower() for h in headers.get("x-forwarded-host", "").split(",") if h.strip())
    if config.PUBLIC_URL:
        allowed.add(urlsplit(config.PUBLIC_URL).netloc.lower())
    return urlsplit(origin).netloc.lower() not in allowed


async def _send_json(send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
                *_FIXED_HEADERS,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET")
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        is_api = path.startswith("/api/")

        if method in UNSAFE_METHODS and is_api and is_cross_site(headers, from_ingress_proxy(tcp_peer(scope))):
            return await _send_json(send, 403, "Cross-site request refused")

        limit = body_limit(path)
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > limit:
            return await _send_json(send, 413, "Request too large")

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _TooLarge()
            return message

        started = False

        async def send_with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                present = {k.lower() for k, _v in message.get("headers", [])}
                extra = [h for h in _FIXED_HEADERS if h[0] not in present]
                if is_api and b"cache-control" not in present:
                    extra.append((b"cache-control", b"no-store"))
                if extra:
                    message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        try:
            await self.app(scope, limited_receive, send_with_headers)
        except _TooLarge:
            if started:
                raise
            await _send_json(send, 413, "Request too large")
