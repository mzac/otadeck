from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
from pathlib import Path

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from backend import backup as backup_mod
from backend import config, configio
from backend.api.streams import _effective_limit
from backend.auth import require_admin, require_permission
from backend.database import get_db
from backend.deps import get_pool, get_settings, get_streams
from backend.hdhomerun.client import DeviceError
from backend.hdhomerun.pool import DevicePool
from backend.hdhomerun.streams import TARGET_LATENCY_SECONDS, StreamManager
from backend.models import User
from backend.permissions import DEVICE_INFO, WATCH, Principal
from backend.settings_store import AppSettings
from backend.updates import UpdateChecker

router = APIRouter(prefix="/api/system", tags=["system"])
time_router = APIRouter(prefix="/api", tags=["system"])


@time_router.get("/time")
async def server_time(_user: Principal = Depends(require_permission(WATCH))):
    """Server clock for synced playback: clients measure their offset from it (NTP style) and aim at now - target."""
    return JSONResponse(
        {"now_ms": time.time() * 1000, "target_latency_s": TARGET_LATENCY_SECONDS},
        headers={"Cache-Control": "no-store"},
    )


def get_update_checker(request: Request) -> UpdateChecker:
    checker = getattr(request.app.state, "updates", None)
    if checker is None:
        checker = request.app.state.updates = UpdateChecker()
    return checker


@router.get("/version")
async def version(
    checker: UpdateChecker = Depends(get_update_checker), _user: Principal = Depends(require_permission(DEVICE_INFO))
):
    """Running version, and the latest GitHub release when the check is on."""
    return await checker.status(config.VERSION)


_FFMPEG_TTL = 300
_ffmpeg_cache: dict[str, tuple[float, dict]] = {}


async def _ffmpeg_info() -> dict:
    """{found, version} from `ffmpeg -version` (3 s timeout), cached for a few minutes."""
    key = config.FFMPEG_PATH
    hit = _ffmpeg_cache.get(key)
    if hit and time.monotonic() - hit[0] < _FFMPEG_TTL:
        return hit[1]
    info: dict = {"found": False, "version": None}
    exe = shutil.which(key) or key
    try:
        proc = await asyncio.create_subprocess_exec(
            exe, "-version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=3)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        lines = out.decode(errors="replace").splitlines()
        info = {"found": proc.returncode == 0, "version": lines[0].strip() if lines else None}
    except (OSError, asyncio.TimeoutError, ValueError):
        pass
    _ffmpeg_cache[key] = (time.monotonic(), info)
    return info


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=path):
            pass
        return True
    except OSError:
        return False


def _scrub(text: object, *hosts: str) -> str:
    """Error text for a bug report, without the devices' addresses."""
    out = str(text)
    for host in hosts:
        if host:
            out = out.replace(host, "device")
    return out[:200]


@router.get("/diagnostics")
async def diagnostics(
    settings: AppSettings = Depends(get_settings),
    pool: DevicePool = Depends(get_pool),
    manager: StreamManager = Depends(get_streams),
    _admin: Principal = Depends(require_admin),
):
    """Support snapshot for bug reports. No addresses, credentials or user names; never raises."""
    hosts = [c.host for c in pool.clients if c.host]
    devices: list[dict] = []
    guide: dict = {"available": False, "reason": "No device configured"}
    for n, client in enumerate(c for c in pool.clients if c.host):
        device: dict = {"index": n + 1, "online": False}
        try:
            info = await client.discover()
            device.update(
                online=True,
                **{k: info.get(k) for k in ("ModelNumber", "FirmwareVersion", "TunerCount")},
            )
        except DeviceError as exc:
            device["error"] = _scrub(exc, client.host)
        except Exception as exc:  # noqa: BLE001 - diagnostics must never raise
            device["error"] = _scrub(type(exc).__name__, client.host)
        devices.append(device)
    if hosts:
        try:
            result = await pool.guide()
            if result.get("unavailable"):
                guide = {"available": False, "reason": _scrub(result.get("reason", "unavailable"), *hosts)}
            else:
                guide = {"available": True, "reason": None}
        except Exception as exc:  # noqa: BLE001
            guide = {"available": False, "reason": _scrub(type(exc).__name__, *hosts)}
    try:
        limit = await _effective_limit(settings, pool)
    except Exception:  # noqa: BLE001
        limit = settings.max_streams
    return {
        "version": config.VERSION,
        "ffmpeg": await _ffmpeg_info(),
        "data_dir_writable": _writable(config.DATA_DIR),
        "hls_dir_writable": _writable(config.HLS_DIR),
        # First device's fields stay at the top (single-device reports look as before).
        "device": {"configured": bool(hosts), **(devices[0] if devices else {"online": False})},
        "devices": devices,
        "guide": guide,
        "streams": {
            "active": manager.tuners_in_use(),
            "tuners_in_use": manager.tuners_in_use(),
            "viewers": manager.viewer_count(),
            "limit": limit,
        },
        "locked": settings.locked,
        "public_url_set": bool(config.PUBLIC_URL),
        "cookie_secure": config.COOKIE_SECURE,
    }


@router.get("/backup")
async def download_backup(_admin: Principal = Depends(require_admin)):
    """Zip with the database and the login secret (admin only)."""
    tmp = Path(tempfile.mkdtemp(prefix="tunerdeck-backup-"))
    name = backup_mod.default_name()
    await asyncio.to_thread(backup_mod.create_backup, tmp / name)
    return FileResponse(
        tmp / name,
        media_type="application/zip",
        filename=name,
        headers={"Cache-Control": "no-store"},
        background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True),
    )


logger = logging.getLogger("tunerdeck.audit")


@router.get("/config/export")
async def export_config(
    include_password_hashes: bool = False,
    db: AsyncSession = Depends(get_db),
    admin: Principal = Depends(require_admin),
):
    """Settings and users as a versioned JSON file. Password hashes only when asked; secrets never."""
    data = await configio.export_config(db, include_password_hashes)
    logger.info("audit: %s exported the config (password hashes: %s)", admin.username, include_password_hashes)
    return Response(
        json.dumps(data, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{configio.export_filename()}"',
            "Cache-Control": "no-store",
        },
    )


class ImportRequest(BaseModel):
    config: dict
    mode: str = "merge"
    overwrite_users: bool = False


@router.post("/config/import/preview")
async def import_preview(
    body: ImportRequest, db: AsyncSession = Depends(get_db), admin: Principal = Depends(require_admin)
):
    try:
        plan = await configio.make_plan(db, body.config, body.mode, body.overwrite_users, admin.user.id)
    except configio.ConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return plan.preview()


@router.post("/config/import")
async def import_apply(
    body: ImportRequest,
    db: AsyncSession = Depends(get_db),
    admin: Principal = Depends(require_admin),
    manager: StreamManager = Depends(get_streams),
):
    """Apply an import after saving an automatic backup. New users without a hash get a one-time password
    in the response (shown once)."""
    try:
        result = await configio.apply_import(db, body.config, body.mode, body.overwrite_users, admin.user.id)
    except configio.ConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    logger.info(
        "audit: %s imported a config (%s): +%d ~%d -%d users",
        admin.username,
        body.mode,
        len(result.added),
        len(result.updated),
        len(result.removed),
    )
    for name in result.removed:
        await manager.stop_user(name)
    if result.guests_disabled:
        await manager.stop_guests()
    return {
        "backup": result.backup,
        "added": result.added,
        "updated": result.updated,
        "removed": result.removed,
        "settings_changed": result.settings_changed,
        "new_passwords": result.new_passwords,
    }
