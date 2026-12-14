"""Single sign-on routes: the browser round trip (public) and the admin settings."""

from __future__ import annotations

import logging
import re
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config, oidc
from backend.auth import create_access_token, require_admin, set_auth_cookie
from backend.database import get_db
from backend.permissions import Principal

logger = logging.getLogger("tunerdeck.audit")

router = APIRouter(tags=["sso"])

_CHANNEL = re.compile(r"^[A-Za-z0-9._-]{1,16}$")


def _fail(message: str) -> RedirectResponse:
    resp = RedirectResponse(f"/login?sso_error={quote(message)}", status_code=302)
    resp.delete_cookie(oidc.STATE_COOKIE, path="/api/auth/oidc")
    return resp


@router.get("/api/auth/oidc/login")
async def sso_login(request: Request, ch: str = "", db: AsyncSession = Depends(get_db)):
    """Send the browser to the provider (authorization code + PKCE)."""
    s = await oidc.load_oidc(db)
    if not s.enabled:
        return _fail("Single sign-on isn't set up.")
    try:
        url, cookie = await oidc.start_login(s, request, ch if _CHANNEL.match(ch) else "")
    except oidc.OidcError as exc:
        return _fail(str(exc))
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(
        oidc.STATE_COOKIE,
        cookie,
        max_age=oidc.STATE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=config.COOKIE_SECURE,
        path="/api/auth/oidc",
    )
    return resp


@router.get(oidc.CALLBACK_PATH)
async def sso_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
    db: AsyncSession = Depends(get_db),
):
    s = await oidc.load_oidc(db)
    if not s.enabled:
        return _fail("Single sign-on isn't set up.")
    if error:
        msg = "You cancelled the sign-in." if error == "access_denied" else "The provider couldn't sign you in"
        detail = "" if error == "access_denied" else f" ({error_description[:120] or error[:60]})"
        return _fail(msg + detail)
    if not code:
        return _fail("The provider's answer had no sign-in code. Please try again.")
    try:
        claims, saved = await oidc.finish_login(s, request, code, state, request.cookies.get(oidc.STATE_COOKIE))
        user = await oidc.resolve_user(db, s, claims)
    except oidc.OidcError as exc:
        logger.info("audit: single sign-on refused: %s", exc)
        return _fail(str(exc))
    logger.info("audit: %s signed in with single sign-on", user.username)
    ch = saved.get("ch") or ""
    resp = RedirectResponse(f"/?ch={quote(ch)}" if _CHANNEL.match(ch) else "/", status_code=302)
    resp.delete_cookie(oidc.STATE_COOKIE, path="/api/auth/oidc")
    set_auth_cookie(resp, create_access_token(user, sso=True))
    return resp


class OidcUpdate(BaseModel):
    issuer: str | None = Field(default=None, max_length=512)
    client_id: str | None = Field(default=None, max_length=256)
    client_secret: str | None = Field(default=None, max_length=1024)  # write-only; empty keeps the old one
    scopes: str | None = Field(default=None, max_length=512)
    button_label: str | None = Field(default=None, max_length=40)
    auto_create: bool | None = None
    default_role: str | None = None
    admin_groups: str | None = Field(default=None, max_length=2000)
    allowed_groups: str | None = Field(default=None, max_length=2000)
    username_claim: str | None = Field(default=None, max_length=100)
    groups_claim: str | None = Field(default=None, max_length=100)
    link_users: bool | None = None
    hide_password: bool | None = None


async def _settings_out(db: AsyncSession, request: Request) -> dict:
    s = await oidc.load_oidc(db)
    return {
        **s.as_public(),
        "redirect_uri": oidc.redirect_uri(request),
        "can_hide_password": await oidc.can_hide_password(db),
        "local_login": config.LOCAL_LOGIN,
    }


@router.get("/api/settings/oidc")
async def read_oidc(request: Request, db: AsyncSession = Depends(get_db), _admin: Principal = Depends(require_admin)):
    return await _settings_out(db, request)


@router.put("/api/settings/oidc")
async def update_oidc(
    body: OidcUpdate, request: Request, db: AsyncSession = Depends(get_db), _admin: Principal = Depends(require_admin)
):
    from fastapi import HTTPException

    updates = body.model_dump(exclude_none=True)
    if updates.get("issuer") and not re.match(r"^https?://[^\s/]+", updates["issuer"]):
        raise HTTPException(status_code=422, detail="The issuer must be a web address starting with https://")
    if "default_role" in updates and updates["default_role"] not in oidc.ROLES:
        raise HTTPException(status_code=422, detail="The default role must be viewer or admin")
    if "issuer" in updates:
        updates["issuer"] = updates["issuer"].strip().rstrip("/")
    await oidc.save_oidc(db, updates)
    oidc.clear_caches()
    return await _settings_out(db, request)
