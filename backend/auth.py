"""Password hashing, JWT cookies and FastAPI auth dependencies."""

from __future__ import annotations

import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config
from backend.database import get_db
from backend.models import User
from backend.permissions import ADMIN, VIEW_AS_ROLES, Principal, guest_principal, principal_for
from backend.settings_store import guest_state, require_2fa_for_admins

JWT_ALGORITHM = "HS256"
# Cookie name used before per-instance names; still accepted so upgrading doesn't sign anyone out.
LEGACY_COOKIE_NAME = "td_session"


def cookie_name() -> str:
    """Session cookie name, unique per TunerDeck instance.

    Browsers scope cookies by host, not port, so two TunerDecks on one machine
    (e.g. :8080 and :8090) sharing a name would overwrite each other's session.
    Deriving the name from the instance's signing key keeps them apart.
    """
    return "td_session_" + hashlib.sha256(config.JWT_SECRET.encode()).hexdigest()[:8]


# bcrypt only uses the first 72 bytes; bcrypt>=5 refuses longer input.
MAX_PASSWORD_BYTES = 72


def hash_password(password: str) -> str:
    raw = password.encode()
    if len(raw) > MAX_PASSWORD_BYTES:
        raise HTTPException(status_code=422, detail=f"Password is too long (max {MAX_PASSWORD_BYTES} bytes)")
    return bcrypt.hashpw(raw, bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except ValueError:
        return False


_DUMMY_HASH: str | None = None


def burn_password_check(plain: str) -> None:
    """Spend the same bcrypt time as a real check, for a username that doesn't exist (no timing oracle)."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = bcrypt.hashpw(secrets.token_bytes(16), bcrypt.gensalt()).decode()
    verify_password(plain, _DUMMY_HASH)


def password_version(hashed_password: str) -> str:
    """Short fingerprint of the password hash; changing the password changes it."""
    return hashlib.sha256(hashed_password.encode()).hexdigest()[:16]


def create_access_token(user: User, view_as: str | None = None, sso: bool = False, ha: str | None = None) -> str:
    payload: dict[str, Any] = {
        "sub": user.username,
        "pv": password_version(user.hashed_password),
        "exp": datetime.now(UTC) + timedelta(hours=config.JWT_EXPIRE_HOURS),
    }
    if view_as:
        payload["view_as"] = view_as
    if sso:
        payload["sso"] = True  # signed in through the single sign-on provider
    if ha:
        payload["ha"] = ha  # Home Assistant user id: only used to remember "view as" for that Ingress user
    return jwt.encode(payload, config.JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_guest_token(guest_id: str, epoch: int) -> str:
    """Signed guest session: random id, the guest epoch it was issued in, 12 h lifetime."""
    payload: dict[str, Any] = {
        "kind": "guest",
        "sub": f"guest:{guest_id}",
        "gid": guest_id,
        "ge": epoch,
        "exp": datetime.now(UTC) + timedelta(hours=config.GUEST_SESSION_HOURS),
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm=JWT_ALGORITHM)


def new_guest_id() -> str:
    return secrets.token_urlsafe(9)


def decode_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, config.JWT_SECRET, algorithms=[JWT_ALGORITHM])


def _cookie_path() -> str:
    """ "/" normally; the Home Assistant Ingress prefix when the request came through Ingress."""
    from backend.homeassistant import current_prefix

    return current_prefix.get() or "/"


def set_auth_cookie(response: Response, token: str, hours: int | None = None) -> None:
    response.set_cookie(
        key=cookie_name(),
        value=token,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        max_age=int(timedelta(hours=hours or config.JWT_EXPIRE_HOURS).total_seconds()),
        path=_cookie_path(),
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(cookie_name(), path=_cookie_path())
    response.delete_cookie(LEGACY_COOKIE_NAME, path=_cookie_path())


# ── Login throttling ──────────────────────────────────────────────────────────
# Simple in-memory sliding window per client IP. Good enough for a single
# replica home deployment; keeps casual brute-forcing slow.

_LOGIN_WINDOW_SECONDS = 60
_LOGIN_MAX_FAILURES = 10
_failures: dict[str, deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


_MAX_TRACKED_USERS = 1000
_user_failures: dict[str, deque[float]] = {}  # per lowercased username, any IP


def _throttled() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many failed logins — wait a minute and try again",
    )


def _too_many(q: deque[float], now: float, window: float = _LOGIN_WINDOW_SECONDS, limit: int = _LOGIN_MAX_FAILURES):
    while q and now - q[0] > window:
        q.popleft()
    return len(q) >= limit


def _user_key(username: str) -> str:
    return username.strip().lower()


def check_login_allowed(request: Request, username: str = "") -> None:
    now = time.monotonic()
    if _too_many(_failures[_client_ip(request)], now):
        raise _throttled()
    q = _user_failures.get(_user_key(username))
    if q is not None and _too_many(q, now):
        raise _throttled()


def record_login_failure(request: Request, username: str = "") -> None:
    now = time.monotonic()
    _failures[_client_ip(request)].append(now)
    key = _user_key(username)
    if key not in _user_failures and len(_user_failures) >= _MAX_TRACKED_USERS:
        for k in [k for k, q in _user_failures.items() if not q or now - q[-1] > _LOGIN_WINDOW_SECONDS]:
            del _user_failures[k]
        while len(_user_failures) >= _MAX_TRACKED_USERS:  # still full: drop the oldest key
            del _user_failures[next(iter(_user_failures))]
    _user_failures.setdefault(key, deque()).append(now)


def reset_login_failures(request: Request, username: str = "") -> None:
    _failures.pop(_client_ip(request), None)
    _user_failures.pop(_user_key(username), None)


# "Watch as guest" is limited per IP (every attempt counts) so nobody can mint sessions in a loop.
_GUEST_WINDOW_SECONDS = 3600
_guest_logins: dict[str, deque[float]] = {}
_MAX_TRACKED_IPS = 1000


def check_guest_login_allowed(request: Request) -> None:
    """Raise 429 when this IP already started `GUEST_LOGINS_PER_HOUR` guest sessions in the last hour; else count one."""
    now = time.monotonic()
    ip = _client_ip(request)
    if ip not in _guest_logins and len(_guest_logins) >= _MAX_TRACKED_IPS:
        for k in [k for k, q in _guest_logins.items() if not q or now - q[-1] > _GUEST_WINDOW_SECONDS]:
            del _guest_logins[k]
        while len(_guest_logins) >= _MAX_TRACKED_IPS:
            del _guest_logins[next(iter(_guest_logins))]
    q = _guest_logins.setdefault(ip, deque())
    if _too_many(q, now, _GUEST_WINDOW_SECONDS, config.GUEST_LOGINS_PER_HOUR):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many guest sessions from this address — try again later",
        )
    q.append(now)


# ── Dependencies ──────────────────────────────────────────────────────────────


def _unauthorized() -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")


def _claims(request: Request) -> dict[str, Any]:
    token = request.cookies.get(cookie_name()) or request.cookies.get(LEGACY_COOKIE_NAME)
    if not token:
        raise _unauthorized()
    try:
        return decode_token(token)
    except jwt.PyJWTError:
        raise _unauthorized()


async def _resolve_user(claims: dict[str, Any], db: AsyncSession) -> tuple[User, str | None]:
    """The signed-in account and the active "view as" role (None when not viewing as)."""
    username = claims.get("sub")
    if not username:
        raise _unauthorized()
    user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise _unauthorized()
    pv = claims.get("pv")  # tokens issued before this claim existed stay valid
    if pv is not None and pv != password_version(user.hashed_password):
        raise _unauthorized()
    view_as = claims.get("view_as")
    if view_as is not None and (view_as not in VIEW_AS_ROLES or not user.is_admin):
        raise _unauthorized()  # only a current admin can be viewing as someone else
    return user, view_as


async def _resolve_guest(claims: dict[str, Any], request: Request, db: AsyncSession) -> Principal:
    """A guest session is valid only while guest access is on and the session carries the current guest epoch."""
    guest_id = claims.get("gid")
    if not isinstance(guest_id, str) or not guest_id:
        raise _unauthorized()
    enabled, epoch = await guest_state(db)
    if not enabled or claims.get("ge") != epoch:
        raise _unauthorized()
    return guest_principal(guest_id, _client_ip(request))


async def _ha_session(request: Request, db: AsyncSession) -> tuple[User, str | None, str] | None:
    """Home Assistant Ingress sign-in: (user, view_as, HA user id), or None when the request isn't a trusted one.

    The headers (not a cookie) say who it is on every request; a cookie only remembers an admin's "view as"."""
    from backend import homeassistant as ha

    who = ha.identity(request)
    if who is None:
        return None
    user = await ha.sign_in(db, who)
    if user is None:
        raise _unauthorized()  # disabled in TunerDeck
    view_as = None
    try:
        claims = _claims(request)
    except HTTPException:
        claims = {}
    if claims.get("ha") == who.id and claims.get("kind") in (None, "user"):
        view_as = claims.get("view_as")
        if view_as is not None and (view_as not in VIEW_AS_ROLES or not user.is_admin):
            view_as = None
    return user, view_as, who.id


async def _resolve(request: Request, db: AsyncSession) -> tuple[User, str | None]:
    session = await _ha_session(request, db)
    if session:
        return session[0], session[1]
    claims = _claims(request)
    if claims.get("kind") not in (None, "user"):
        raise _unauthorized()  # a guest session has no account; a two-factor ticket is not a session
    return await _resolve_user(claims, db)


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    """The signed-in account itself, ignoring "view as". Use get_principal / require_permission in routes."""
    return (await _resolve(request, db))[0]


async def get_principal(request: Request, db: AsyncSession = Depends(get_db)) -> Principal:
    """Resolve the session by its `kind` claim: signed-in user (default) or guest. Phase 5 adds 'display' here."""
    session = await _ha_session(request, db)
    if session:
        principal = principal_for(session[0], session[1], sso=True)  # Home Assistant did the sign-in: no 2FA prompt
        principal.ha_id = session[2]
        return principal
    claims = _claims(request)
    if claims.get("kind") == "guest":
        return await _resolve_guest(claims, request, db)
    if claims.get("kind") not in (None, "user"):
        raise _unauthorized()
    user, view_as = await _resolve_user(claims, db)
    return principal_for(user, view_as, sso=claims.get("sso") is True)


async def needs_two_factor_setup(db: AsyncSession, principal: Principal) -> bool:
    """True for an admin without two-factor while "Require two-factor for admins" is on (not while viewing as
    someone else; guests never). Such an admin can only reach the pages that set it up."""
    user = principal.user
    if user is None or principal.view_as or principal.sso or not user.is_admin or user.totp_enabled:
        return False  # (an SSO session: the provider is responsible for the second factor)
    return await require_2fa_for_admins(db)


def require_permission(permission: str | None = None, setup_ok: bool = False):
    """Route dependency: the caller must hold `permission` (None = any signed-in principal).

    An admin who still has to set up two-factor (see `needs_two_factor_setup`) is refused everywhere except on
    routes declared with `setup_ok=True` (who-am-I and the two-factor setup itself).

    Every non-public route declares one of these (tests/test_permissions.py enforces it)."""

    async def dependency(
        principal: Principal = Depends(get_principal), db: AsyncSession = Depends(get_db)
    ) -> Principal:
        if not setup_ok and await needs_two_factor_setup(db, principal):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Set up two-factor sign-in first")
        if permission is not None and not principal.can(permission):
            detail = "Admin required" if permission == ADMIN else "Not allowed"
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        return principal

    dependency.permission = permission  # type: ignore[attr-defined]
    dependency.is_permission_check = True  # type: ignore[attr-defined]
    return dependency


require_admin = require_permission(ADMIN)
