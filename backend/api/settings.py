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
from backend.permissions import WATCH, Principal
from backend.settings_store import MAX_DEVICES, AppSettings, parse_endpoint, save_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


class SettingsUpdate(BaseModel):
    # One address per device: "host" or "host:port".
    hdhomerun_hosts: list[str] | None = Field(default=None, max_length=MAX_DEVICES)
    # Older single-device form: host (+ port) replaces the list with one device.
    hdhomerun_host: str | None = Field(default=None, max_length=255)
    hdhomerun_port: int | None = Field(default=None, ge=1, le=65535)
    max_streams: int | None = Field(default=None, ge=1, le=config.STREAM_LIMIT_CEILING)
    default_quality: str | None = None


@router.get("")
async def read_settings(
    settings: AppSettings = Depends(get_settings), user: Principal = Depends(require_permission(WATCH))
):
    data = settings.as_dict()
    if not user.is_admin:  # device addresses are for admins
        data = {k: v for k, v in data.items() if not k.startswith("hdhomerun_")}
    return {**data, "version": config.VERSION}


@router.put("")
async def update_settings(
    body: SettingsUpdate,
    db: AsyncSession = Depends(get_db),
    _admin: Principal = Depends(require_admin),
):
    updates = body.model_dump(exclude_none=True)
    if "hdhomerun_host" in updates:
        updates["hdhomerun_host"] = updates["hdhomerun_host"].strip()
    for entry in [
        *updates.get("hdhomerun_hosts", []),
        *([updates["hdhomerun_host"]] if updates.get("hdhomerun_host") else []),
    ]:
        if entry.strip() and parse_endpoint(entry) is None:
            raise HTTPException(status_code=422, detail=f"'{entry}' is not a valid address (use host or host:port)")
    saved = await save_settings(db, updates)
    return {**saved.as_dict(), "version": config.VERSION}


@router.get("/discover")
async def discover_devices(_admin: Principal = Depends(require_admin)):
    """Find HDHomeRun devices on this network via SiliconDust's discovery service."""
    return {"devices": await cloud_discover()}
