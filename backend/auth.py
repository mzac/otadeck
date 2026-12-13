"""Password hashing, JWT cookies and FastAPI auth dependencies."""

from __future__ import annotations

import hashlib
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from fastapi import Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config
from backend.database import get_db
from backend.models import User

JWT_ALGORITHM = "HS256"
COOKIE_NAME = "td_session"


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


def create_access_token(user: User) -> str:
    payload: dict[str, Any] = {
        "sub": user.username,
        "pv": password_version(user.hashed_password),
        "exp": datetime.now(UTC) + timedelta(hours=config.JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, config.JWT_SECRET, algorithms=[JWT_ALGORITHM])


def set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        max_age=int(timedelta(hours=config.JWT_EXPIRE_HOURS).total_seconds()),
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")


# ── Login throttling ──────────────────────────────────────────────────────────
# Simple in-memory sliding window per client IP. Good enough for a single
# replica home deployment; keeps casual brute-forcing slow.

_LOGIN_WINDOW_SECONDS = 60
_LOGIN_MAX_FAILURES = 10
_failures: dict[str, deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def check_login_allowed(request: Request) -> None:
    q = _failures[_client_ip(request)]
    now = time.monotonic()
    while q and now - q[0] > _LOGIN_WINDOW_SECONDS:
        q.popleft()
    if len(q) >= _LOGIN_MAX_FAILURES:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed logins — wait a minute and try again",
        )


def record_login_failure(request: Request) -> None:
    _failures[_client_ip(request)].append(time.monotonic())


def reset_login_failures(request: Request) -> None:
    _failures.pop(_client_ip(request), None)


# ── Dependencies ──────────────────────────────────────────────────────────────


async def get_current_user(
    td_session: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> User:
    unauthorized = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    if not td_session:
        raise unauthorized
    try:
        claims = decode_token(td_session)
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
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin required")
    return user
