from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.auth import (
    check_login_allowed,
    clear_auth_cookie,
    create_access_token,
    get_current_user,
    hash_password,
    record_login_failure,
    reset_login_failures,
    set_auth_cookie,
    verify_password,
)
from backend.database import get_db
from backend.models import Setting, User

router = APIRouter(prefix="/api/auth", tags=["auth"])

MIN_PASSWORD_LENGTH = 6

# Settings key holding the username of the first-run admin while it still has
# the well-known default password. Deleted as soon as that password changes.
DEFAULT_LOGIN_KEY = "default_login_user"
DEFAULT_PASSWORD = "admin"


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH)


class PreferencesRequest(BaseModel):
    """Account-level preferences (stored on the server, follow the user to every device).

    Partial update: only keys present in the request change. To add a preference, add an optional
    field here (default None) and document it in docs/architecture.md. Unknown keys are rejected."""

    model_config = ConfigDict(extra="forbid")

    favorites: list[str] | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def no_explicit_null(self):
        for key in self.model_fields_set:
            if getattr(self, key) is None:
                raise ValueError(f"{key} must not be null")
        return self


def load_preferences(user: User) -> dict:
    try:
        prefs = json.loads(user.preferences) if user.preferences else {}
    except ValueError:
        return {}
    return prefs if isinstance(prefs, dict) else {}


def user_out(user: User) -> dict:
    prefs = load_preferences(user)
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "is_admin": user.is_admin,
        "must_change_password": user.must_change_password,
        "favorites": prefs.get("favorites", []),
    }


@router.post("/login")
async def login(body: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    check_login_allowed(request, body.username)
    user = (await db.execute(select(User).where(User.username == body.username.strip()))).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.hashed_password):
        record_login_failure(request, body.username)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account disabled")
    reset_login_failures(request, body.username)
    set_auth_cookie(response, create_access_token(user))
    return {"user": user_out(user)}


@router.get("/setup")
async def setup_hint(db: AsyncSession = Depends(get_db)):
    """Public. On a fresh install, tell the login page the default credentials.

    Only ever reveals the documented default (admin/admin), and only until the
    admin picks a new password. Never reveals ADMIN_PASSWORD.
    """
    row = await db.get(Setting, DEFAULT_LOGIN_KEY)
    if row is None or not row.value:
        return {"default_login": None}
    user = (await db.execute(select(User).where(User.username == row.value))).scalar_one_or_none()
    if user is None or not user.must_change_password:
        return {"default_login": None}
    return {"default_login": {"username": user.username, "password": DEFAULT_PASSWORD}}


async def clear_default_login(db: AsyncSession, user: User) -> None:
    row = await db.get(Setting, DEFAULT_LOGIN_KEY)
    if row is not None and row.value == user.username:
        await db.delete(row)


@router.post("/logout")
async def logout(response: Response):
    clear_auth_cookie(response)
    return {"ok": True}


@router.get("/me")
async def me(user: User = Depends(get_current_user)):
    return user_out(user)


@router.put("/password")
async def change_password(
    body: ChangePasswordRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not verify_password(body.current_password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    user.hashed_password = hash_password(body.new_password)
    user.must_change_password = False
    await clear_default_login(db, user)
    await db.commit()
    set_auth_cookie(response, create_access_token(user))  # other sessions are signed out
    return {"ok": True}


@router.put("/preferences")
async def save_preferences(
    body: PreferencesRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    prefs = load_preferences(user)
    prefs.update(body.model_dump(exclude_unset=True))
    user.preferences = json.dumps(prefs)
    await db.commit()
    return user_out(user)
