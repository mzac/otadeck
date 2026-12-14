from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config
from backend.auth import require_admin, require_permission
from backend.database import get_db
from backend.deps import get_settings
from backend.hdhomerun.client import cloud_discover
from backend.models import User
from backend.permissions import DEVICE_INFO, Principal
from backend.settings_store import (
    MAX_DEVICES,
    AppSettings,
    bump_guest_epoch,
    load_settings,
    parse_endpoint,
    save_settings,
)
from backend.deps import get_streams
from backend.hdhomerun.streams import StreamManager

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingsUpdate(BaseModel):
    # One address per device: "host" or "host:port".
    hdhomerun_hosts: list[str] | None = Field(default=None, max_length=MAX_DEVICES)
    # Older single-device form: host (+ port) replaces the list with one device.
    hdhomerun_host: str | None = Field(default=None, max_length=255)
    hdhomerun_port: int | None = Field(default=None, ge=1, le=65535)
    max_streams: int | None = Field(default=None, ge=1, le=config.STREAM_LIMIT_CEILING)
    default_quality: str | None = None
    guest_access: bool | None = None
    guest_tuners: int | None = Field(default=None, ge=1, le=config.STREAM_LIMIT_CEILING)
    require_2fa_admins: bool | None = None


@router.get("")
async def read_settings(
    settings: AppSettings = Depends(get_settings), user: Principal = Depends(require_permission(DEVICE_INFO))
):
    data = settings.as_dict()
    if not user.is_admin:  # device addresses and guest settings are for admins
        data = {k: v for k, v in data.items() if not k.startswith(("hdhomerun_", "guest_", "require_"))}
    return {**data, "version": config.VERSION}


@router.put("")
async def update_settings(
    body: SettingsUpdate,
    db: AsyncSession = Depends(get_db),
    manager: StreamManager = Depends(get_streams),
    admin: Principal = Depends(require_admin),
):
    updates = body.model_dump(exclude_none=True)
    if updates.get("require_2fa_admins") and not (await load_settings(db)).require_2fa_admins:
        me = admin.user
        # (an SSO / Home Assistant session leaves the second factor to the provider, so it is never gated)
        if me is not None and not admin.sso and not admin.ha_id and not me.totp_enabled:
            raise HTTPException(status_code=409, detail="Set up two-factor on your own account first, then require it.")
    if "hdhomerun_host" in updates:
        updates["hdhomerun_host"] = updates["hdhomerun_host"].strip()
    for entry in [
        *updates.get("hdhomerun_hosts", []),
        *([updates["hdhomerun_host"]] if updates.get("hdhomerun_host") else []),
    ]:
        if entry.strip() and parse_endpoint(entry) is None:
            raise HTTPException(status_code=422, detail=f"'{entry}' is not a valid address (use host or host:port)")
    was_on = (await load_settings(db)).guest_access
    saved = await save_settings(db, updates)
    if was_on and not saved.guest_access:
        # Guest sessions carry the old epoch, so they're rejected at their next request; their streams stop now.
        await bump_guest_epoch(db)
        await db.commit()
        await manager.stop_guests()
    return {**saved.as_dict(), "version": config.VERSION}


@router.get("/discover")
async def discover_devices(_admin: Principal = Depends(require_admin)):
    """Find HDHomeRun devices on this network via SiliconDust's discovery service."""
    return {"devices": await cloud_discover()}
