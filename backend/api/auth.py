from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import oidc, twofactor
from backend.auth import (
    burn_password_check,
    needs_two_factor_setup,
    password_version,
    check_guest_login_allowed,
    check_login_allowed,
    clear_auth_cookie,
    create_access_token,
    create_guest_token,
    new_guest_id,
    require_admin,
    require_permission,
    hash_password,
    record_login_failure,
    reset_login_failures,
    set_auth_cookie,
    verify_password,
)
from backend.database import get_db
from backend.models import Setting, User
from backend import config
from backend.permissions import ACCOUNT, FAVORITES, VIEW_AS_ROLES, Principal, guest_principal, principal_for
from backend.settings_store import guest_state, load_settings

logger = logging.getLogger("otadeck.audit")

router = APIRouter(prefix="/api/auth", tags=["auth"])

MIN_PASSWORD_LENGTH = 6

# Settings key holding the username of the first-run admin while it still has
# the well-known default password. Deleted as soon as that password changes.
DEFAULT_LOGIN_KEY = "default_login_user"
DEFAULT_PASSWORD = "admin"


class LoginRequest(BaseModel):
    username: str
    password: str


class TwoFactorLoginRequest(BaseModel):
    ticket: str
    code: str


class ViewAsRequest(BaseModel):
    role: str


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


def user_out(
    user: User,
    view_as: str | None = None,
    two_factor_setup_required: bool = False,
    sso: bool = False,
    ha: bool = False,
) -> dict:
    """The signed-in account as the UI sees it. `role`, `is_admin` and `permissions` are the *effective*
    ones (what the server enforces right now); `real_role` is the account's own role."""
    p = principal_for(user, view_as)
    prefs = load_preferences(user)
    return {
        "id": user.id,
        "username": user.username,
        "kind": p.kind,
        "role": p.role,
        "real_role": user.role,
        "is_admin": p.is_admin,
        "view_as": view_as,
        "permissions": sorted(p.permissions),
        "must_change_password": user.must_change_password,
        "two_factor": user.totp_enabled,
        "sso": sso,
        "ha": ha,  # signed in by Home Assistant Ingress (no password, no sign out)
        # An admin must set up two-factor before using the app (the "Require two-factor for admins" setting).
        "two_factor_setup_required": two_factor_setup_required,
        "favorites": prefs.get("favorites", []) if p.can(FAVORITES) else [],
    }


def principal_out(principal: Principal) -> dict:
    """/me for any principal: a guest session has no account, just a name and its permissions."""
    if principal.user is not None:
        return user_out(principal.user, principal.view_as, sso=principal.sso, ha=bool(principal.ha_id))
    return {
        "id": None,
        "username": "Guest",
        "kind": principal.kind,
        "role": principal.role,
        "real_role": principal.role,
        "is_admin": False,
        "view_as": None,
        "permissions": sorted(principal.permissions),
        "must_change_password": False,
        "two_factor": False,
        "sso": False,
        "two_factor_setup_required": False,
        "favorites": [],
    }


@router.post("/login")
async def login(body: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    check_login_allowed(request, body.username)
    user = (await db.execute(select(User).where(User.username == body.username.strip()))).scalar_one_or_none()
    if user is None:
        burn_password_check(body.password)  # an unknown name takes as long as a wrong password
    if user is None or not verify_password(body.password, user.hashed_password):
        record_login_failure(request, body.username)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account disabled")
    if user.totp_enabled:
        # Password is right, but nothing is signed in yet. The failure counters are NOT reset here, so
        # guessing codes can't be made free by repeating the password step.
        return {
            "two_factor_required": True,
            "ticket": twofactor.create_ticket(user, password_version(user.hashed_password)),
        }
    reset_login_failures(request, body.username)
    set_auth_cookie(response, create_access_token(user))
    return {"user": await _signed_in_out(db, user)}


async def _signed_in_out(db: AsyncSession, user: User, view_as: str | None = None) -> dict:
    p = principal_for(user, view_as)
    return user_out(user, view_as, await needs_two_factor_setup(db, p))


@router.post("/login/2fa")
async def login_two_factor(
    body: TwoFactorLoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)
):
    """Second sign-in step: the ticket from /login plus an authenticator code or a recovery code."""
    claims = twofactor.read_ticket(body.ticket)
    if claims is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign-in timed out. Start again")
    username = claims["sub"]
    check_login_allowed(request, username)
    user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    if (
        user is None
        or not user.is_active
        or not user.totp_enabled
        or claims.get("pv") != password_version(user.hashed_password)
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign-in timed out. Start again")
    kind = await twofactor.check_code(db, user, body.code, consume=True)
    if kind is None:
        record_login_failure(request, username)
        twofactor.ticket_failed(claims)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="That code isn't right")
    twofactor.burn_ticket(claims)
    reset_login_failures(request, username)
    if kind == "recovery":
        logger.info("audit: %s signed in with a recovery code", username)
    set_auth_cookie(response, create_access_token(user))
    return {"user": await _signed_in_out(db, user), "recovery_codes_left": len(twofactor.stored_recovery(user))}


@router.post("/guest")
async def guest_login(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Watch as guest: a signed session with no account and limited permissions, only while the admin allows it."""
    enabled, epoch = await guest_state(db)
    if not enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Guest access is turned off")
    check_guest_login_allowed(request)
    guest_id = new_guest_id()
    set_auth_cookie(response, create_guest_token(guest_id, epoch), hours=config.GUEST_SESSION_HOURS)
    out = principal_out(guest_principal(guest_id))
    out["guest_tile_limit"] = min(4, (await load_settings(db)).guest_tuners)
    return {"user": out}


@router.get("/setup")
async def setup_hint(db: AsyncSession = Depends(get_db)):
    """Public. On a fresh install, tell the login page the default credentials; also whether it should offer
    "Watch as guest".

    Only ever reveals the documented default (admin/admin), and only until the
    admin picks a new password. Never reveals ADMIN_PASSWORD.
    """
    guest_access = (await guest_state(db))[0]
    sso = await oidc.public_info(db)
    row = await db.get(Setting, DEFAULT_LOGIN_KEY)
    if row is None or not row.value:
        return {"default_login": None, "guest_access": guest_access, "sso": sso}
    user = (await db.execute(select(User).where(User.username == row.value))).scalar_one_or_none()
    if user is None or not user.must_change_password:
        return {"default_login": None, "guest_access": guest_access, "sso": sso}
    return {
        "default_login": {"username": user.username, "password": DEFAULT_PASSWORD},
        "guest_access": guest_access,
        "sso": sso,
    }


async def clear_default_login(db: AsyncSession, user: User) -> None:
    row = await db.get(Setting, DEFAULT_LOGIN_KEY)
    if row is not None and row.value == user.username:
        await db.delete(row)


@router.post("/logout")
async def logout(response: Response):
    clear_auth_cookie(response)
    return {"ok": True}


@router.get("/me")
async def me(db: AsyncSession = Depends(get_db), principal: Principal = Depends(require_permission(setup_ok=True))):
    out = principal_out(principal)
    out["two_factor_setup_required"] = await needs_two_factor_setup(db, principal)
    if principal.kind == "guest":
        # How many tiles a guest may open at once (the admin's "Tuners guests may use", 1-4): the UI disables "+" at it.
        out["guest_tile_limit"] = min(4, (await load_settings(db)).guest_tuners)
    return out


@router.post("/view-as")
async def start_view_as(body: ViewAsRequest, response: Response, principal: Principal = Depends(require_admin)):
    """Admins only: from now on the server treats this session as a viewer/guest (admin endpoints answer 403)
    until /view-as/exit. Streams started meanwhile are real streams of the admin's account."""
    if body.role not in VIEW_AS_ROLES:
        raise HTTPException(status_code=422, detail="role must be 'viewer' or 'guest'")
    set_auth_cookie(response, create_access_token(principal.user, body.role, sso=principal.sso, ha=principal.ha_id))
    logger.info("audit: %s started viewing as %s", principal.username, body.role)
    return user_out(principal.user, body.role, sso=principal.sso)


@router.post("/view-as/exit")
async def exit_view_as(response: Response, principal: Principal = Depends(require_permission())):
    """Back to the admin's own session, no new sign-in needed."""
    if principal.view_as:
        set_auth_cookie(response, create_access_token(principal.user, sso=principal.sso, ha=principal.ha_id))
        logger.info("audit: %s stopped viewing as %s", principal.username, principal.view_as)
        return user_out(principal.user, sso=principal.sso)
    return principal_out(principal)


@router.put("/password")
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(require_permission(ACCOUNT, setup_ok=True)),
):
    user = principal.user
    # Throttled like sign-in, so a stolen session can't be used to guess the password.
    check_login_allowed(request, user.username)
    if not verify_password(body.current_password, user.hashed_password):
        record_login_failure(request, user.username)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    reset_login_failures(request, user.username)
    user.hashed_password = hash_password(body.new_password)
    user.must_change_password = False
    await clear_default_login(db, user)
    await db.commit()
    # other sessions are signed out
    set_auth_cookie(response, create_access_token(user, principal.view_as, sso=principal.sso))
    return {"ok": True}


@router.put("/preferences")
async def save_preferences(
    body: PreferencesRequest,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(require_permission(FAVORITES)),
):
    user = principal.user
    prefs = load_preferences(user)
    prefs.update(body.model_dump(exclude_unset=True))
    user.preferences = json.dumps(prefs)
    await db.commit()
    return user_out(user, principal.view_as, sso=principal.sso)
