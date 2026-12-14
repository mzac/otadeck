"""Running as a Home Assistant app: Ingress prefix handling and "signed in by Home Assistant".

Home Assistant serves the UI through its Ingress proxy under a path prefix (X-Ingress-Path) and tells us who is
looking with X-Remote-User-* headers. Both are believed ONLY in Home Assistant mode and only from the Supervisor's
ingress proxy (config.HA_INGRESS_PEERS); everywhere else they are ignored entirely.
"""

from __future__ import annotations

import contextvars
import logging
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config
from backend.proxy import tcp_peer
from backend.models import OidcIdentity, User

logger = logging.getLogger("tunerdeck.audit")

ISSUER = "home-assistant"  # the oidc_identities issuer that links a Home Assistant user id to a TunerDeck user
_PREFIX = re.compile(r"^/[A-Za-z0-9._~/-]*$")
_REDIRECTS = (301, 302, 303, 307, 308)

# The Ingress prefix of the request being handled ("" = none); lets cookie helpers work without the request.
current_prefix: contextvars.ContextVar[str] = contextvars.ContextVar("ingress_prefix", default="")


def from_ingress_proxy(peer: str | None) -> bool:
    return bool(config.HA_MODE and peer and peer in config.HA_INGRESS_PEERS)


def clean_prefix(raw: str | None) -> str:
    """A safe path prefix ("/api/hassio_ingress/<token>", no trailing slash) or ""."""
    value = (raw or "").strip().rstrip("/")
    return value if value and _PREFIX.match(value) and ".." not in value and "//" not in value else ""


def ingress_prefix(request: Request) -> str:
    if not from_ingress_proxy(tcp_peer(request.scope)):
        return ""
    return clean_prefix(request.headers.get("x-ingress-path"))


@dataclass(frozen=True)
class HaIdentity:
    id: str
    username: str
    display_name: str


def identity(request: Request) -> HaIdentity | None:
    """The Home Assistant user behind a trusted Ingress request, else None. Decided by the TCP peer itself:
    X-Forwarded-For (even from a trusted proxy) can never make a request look like it came from the Supervisor."""
    if not from_ingress_proxy(tcp_peer(request.scope)):
        return None
    uid = request.headers.get("x-remote-user-id", "").strip()
    if not uid or len(uid) > 128:
        return None
    name = request.headers.get("x-remote-user-name", "").strip()[:64]
    return HaIdentity(uid, name, request.headers.get("x-remote-user-display-name", "").strip()[:128])


async def _active_admins(db: AsyncSession) -> int:
    return (
        await db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))
        or 0
    )


async def sign_in(db: AsyncSession, who: HaIdentity) -> User | None:
    """The TunerDeck user linked to this Home Assistant user (created on first visit); None if it is disabled.

    Role follows `ha_admins` on every call: listed -> admin, otherwise viewer; the last active admin is never demoted.
    """
    from backend.auth import hash_password  # (auth imports this module lazily; avoid the import cycle)
    from backend.oidc import _unique_username, clean_username

    wants_admin = who.username.lower() in config.HA_ADMINS
    identity_row = (
        await db.execute(select(OidcIdentity).where(OidcIdentity.issuer == ISSUER, OidcIdentity.subject == who.id))
    ).scalar_one_or_none()
    user = await db.get(User, identity_row.user_id) if identity_row else None
    if identity_row is not None and user is None:
        await db.delete(identity_row)  # orphan of a deleted user
        await db.flush()
    created = user is None
    if created:
        user = User(
            username=await _unique_username(db, clean_username(who.username or who.display_name, who.id)),
            hashed_password=hash_password(secrets.token_urlsafe(32)),  # nobody knows it: Home Assistant signs them in
            role="admin" if wants_admin else "viewer",
        )
        db.add(user)
        await db.flush()
        db.add(OidcIdentity(issuer=ISSUER, subject=who.id, user_id=user.id))
        logger.info("audit: created %s from Home Assistant user %s", user.username, who.username or who.id)
    elif not user.is_active:
        return None
    else:
        target = "admin" if wants_admin else "viewer"
        if target != user.role:
            if user.role == "admin" and await _active_admins(db) <= 1:
                logger.warning(
                    "home assistant: kept %s as admin (the last active admin is never demoted)", user.username
                )
            else:
                logger.info("audit: %s is now %s (from ha_admins)", user.username, target)
                user.role = target
    if created or db.dirty:
        await db.commit()
    return user


class IngressMiddleware:
    """Remembers the Ingress prefix for the request and keeps redirects under it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not config.HA_MODE:
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        prefix = clean_prefix(headers.get("x-ingress-path")) if from_ingress_proxy(tcp_peer(scope)) else ""
        token = current_prefix.set(prefix)

        async def send_wrapped(message):
            if prefix and message["type"] == "http.response.start" and message.get("status") in _REDIRECTS:
                message = dict(message)
                message["headers"] = [
                    (
                        (k, _prefixed(v.decode("latin-1"), prefix, headers.get("host", "")).encode("latin-1"))
                        if k.lower() == b"location"
                        else (k, v)
                    )
                    for k, v in message.get("headers", [])
                ]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapped)
        finally:
            current_prefix.reset(token)


def _prefixed(location: str, prefix: str, host: str) -> str:
    """Put the Ingress prefix in front of a redirect to this app (relative or same-host absolute)."""
    parts = urlsplit(location)
    if parts.netloc and parts.netloc != host:
        return location  # somewhere else (e.g. a single sign-on provider)
    if not parts.path.startswith("/") or parts.path.startswith("//") or parts.path.startswith(prefix + "/"):
        return location
    return urlunsplit((parts.scheme, parts.netloc, prefix + parts.path, parts.query, parts.fragment))


def render_index(html: str, prefix: str) -> str:
    """index.html with <base href> so its relative assets and the SPA find the right root ("/" or the prefix)."""
    tag = f'<base href="{prefix}/">'
    return html.replace("<head>", "<head>\n    " + tag, 1) if "<head>" in html else tag + html
