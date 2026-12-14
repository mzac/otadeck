"""Account settings: set up, regenerate recovery codes for, and turn off two-factor sign-in (TOTP)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend import twofactor
from backend.auth import (
    check_login_allowed,
    record_login_failure,
    reset_login_failures,
    require_permission,
    verify_password,
)
from backend.database import get_db
from backend.permissions import ACCOUNT, Principal
from backend.settings_store import require_2fa_for_admins

logger = logging.getLogger("tunerdeck.audit")

router = APIRouter(prefix="/api/auth/2fa", tags=["two-factor"])

# These must stay reachable for an admin who is being forced to set up two-factor.
_account = require_permission(ACCOUNT, setup_ok=True)


class CodeRequest(BaseModel):
    code: str


class PasswordCodeRequest(BaseModel):
    password: str
    code: str


async def confirm_code(db: AsyncSession, request: Request, user, code: str, *, password: str | None = None) -> None:
    """Guard for sensitive 2FA actions: optional password plus a current authenticator code, throttled like login."""
    check_login_allowed(request, user.username)
    if password is not None and not verify_password(password, user.hashed_password):
        record_login_failure(request, user.username)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password is incorrect")
    if await twofactor.check_code(db, user, code, consume=False) is None:
        record_login_failure(request, user.username)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That code isn't right")
    reset_login_failures(request, user.username)


@router.get("")
async def status_(db: AsyncSession = Depends(get_db), principal: Principal = Depends(_account)):
    user = principal.user
    return {
        "enabled": user.totp_enabled,
        "recovery_codes_left": len(twofactor.stored_recovery(user)) if user.totp_enabled else 0,
        "required": user.is_admin and await require_2fa_for_admins(db),
    }


@router.post("/setup")
async def start_setup(db: AsyncSession = Depends(get_db), principal: Principal = Depends(_account)):
    """Make a fresh secret (kept as pending until a code confirms it) and return it with its QR code."""
    user = principal.user
    if user.totp_enabled:
        raise HTTPException(status_code=409, detail="Two-factor sign-in is already on")
    secret = twofactor.new_secret()
    user.totp_secret = twofactor.encrypt_secret(secret)
    await db.commit()
    uri = twofactor.otpauth_uri(user.username, secret)
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": twofactor.qr_svg(uri)}


@router.post("/enable")
async def enable(
    body: CodeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(_account),
):
    user = principal.user
    if user.totp_enabled:
        raise HTTPException(status_code=409, detail="Two-factor sign-in is already on")
    check_login_allowed(request, user.username)
    secret = twofactor.decrypt_secret(user.totp_secret)
    if secret is None:
        raise HTTPException(status_code=409, detail="Start the setup first")
    step = twofactor.match_totp(secret, body.code)
    if step is None:
        record_login_failure(request, user.username)
        raise HTTPException(status_code=400, detail="That code isn't right. Check the time on your phone and try again")
    reset_login_failures(request, user.username)
    codes = twofactor.new_recovery_codes()
    user.totp_enabled = True
    user.totp_last_step = step  # the code that turned it on can't be replayed to sign in
    user.recovery_codes = twofactor.encode_recovery(codes)
    await db.commit()
    logger.info("audit: %s turned on two-factor sign-in", user.username)
    return {"enabled": True, "recovery_codes": codes}


@router.post("/recovery-codes")
async def regenerate_codes(
    body: CodeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(_account),
):
    """New set of 10 recovery codes; the old ones stop working."""
    user = principal.user
    if not user.totp_enabled:
        raise HTTPException(status_code=409, detail="Two-factor sign-in is off")
    await confirm_code(db, request, user, body.code)
    codes = twofactor.new_recovery_codes()
    user.recovery_codes = twofactor.encode_recovery(codes)
    await db.commit()
    logger.info("audit: %s regenerated recovery codes", user.username)
    return {"recovery_codes": codes}


@router.post("/disable")
async def disable(
    body: PasswordCodeRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(_account),
):
    user = principal.user
    if not user.totp_enabled:
        raise HTTPException(status_code=409, detail="Two-factor sign-in is off")
    await confirm_code(db, request, user, body.code, password=body.password)
    twofactor.clear_two_factor(user)
    await db.commit()
    logger.info("audit: %s turned off two-factor sign-in", user.username)
    return {"enabled": False}
