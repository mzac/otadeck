"""Password hashing, JWT cookies and FastAPI auth dependencies."""

from __future__ import annotations

import hashlib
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
from backend.permissions import ADMIN, VIEW_AS_ROLES, Principal, principal_for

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


def password_version(hashed_password: str) -> str:
    """Short fingerprint of the password hash; changing the password changes it."""
    return hashlib.sha256(hashed_password.encode()).hexdigest()[:16]


def create_access_token(user: User, view_as: str | None = None) -> str:
    payload: dict[str, Any] = {
        "sub": user.username,
        "pv": password_version(user.hashed_password),
        "exp": datetime.now(UTC) + timedelta(hours=config.JWT_EXPIRE_HOURS),
    }
    if view_as:
        payload["view_as"] = view_as
    return jwt.encode(payload, config.JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, config.JWT_SECRET, algorithms=[JWT_ALGORITHM])


def set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=cookie_name(),
        value=token,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        max_age=int(timedelta(hours=config.JWT_EXPIRE_HOURS).total_seconds()),
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(cookie_name(), path="/")
    response.delete_cookie(LEGACY_COOKIE_NAME, path="/")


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


def _too_many(q: deque[float], now: float) -> bool:
    while q and now - q[0] > _LOGIN_WINDOW_SECONDS:
        q.popleft()
    return len(q) >= _LOGIN_MAX_FAILURES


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


# ── Dependencies ──────────────────────────────────────────────────────────────


async def _resolve(request: Request, db: AsyncSession) -> tuple[User, str | None]:
    """The signed-in account and the active "view as" role (None when not viewing as)."""
    unauthorized = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    token = request.cookies.get(cookie_name()) or request.cookies.get(LEGACY_COOKIE_NAME)
    if not token:
        raise unauthorized
    try:
        claims = decode_token(token)
    except jwt.PyJWTError:
        raise unauthorized
    username = claims.get("sub")
    if not username:
        raise unauthorized
    user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise unauthorized
    pv = claims.get("pv")  # tokens issued before this claim existed stay valid
    if pv is not None and pv != password_version(user.hashed_password):
        raise unauthorized
    view_as = claims.get("view_as")
    if view_as is not None and (view_as not in VIEW_AS_ROLES or not user.is_admin):
        raise unauthorized  # only a current admin can be viewing as someone else
    return user, view_as


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    """The signed-in account itself, ignoring "view as". Use get_principal / require_permission in routes."""
    return (await _resolve(request, db))[0]


async def get_principal(request: Request, db: AsyncSession = Depends(get_db)) -> Principal:
    user, view_as = await _resolve(request, db)
    return principal_for(user, view_as)


def require_permission(permission: str | None = None):
    """Route dependency: the caller must hold `permission` (None = any signed-in principal).

    Every non-public route declares one of these (tests/test_permissions.py enforces it)."""

    async def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if permission is not None and not principal.can(permission):
            detail = "Admin required" if permission == ADMIN else "Not allowed"
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        return principal

    dependency.permission = permission  # type: ignore[attr-defined]
    dependency.is_permission_check = True  # type: ignore[attr-defined]
    return dependency


require_admin = require_permission(ADMIN)
