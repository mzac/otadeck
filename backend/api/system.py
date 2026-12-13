from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from backend import backup as backup_mod
from backend import config
from backend.api.streams import _effective_limit
from backend.auth import get_current_user, require_admin
from backend.deps import get_device, get_settings, get_streams
from backend.hdhomerun.client import DeviceError, HDHomeRunClient
from backend.hdhomerun.streams import StreamManager
from backend.models import User
from backend.settings_store import AppSettings
from backend.updates import UpdateChecker

router = APIRouter(prefix="/api/system", tags=["system"])


def get_update_checker(request: Request) -> UpdateChecker:
    checker = getattr(request.app.state, "updates", None)
    if checker is None:
        checker = request.app.state.updates = UpdateChecker()
    return checker


@router.get("/version")
async def version(checker: UpdateChecker = Depends(get_update_checker), _user: User = Depends(get_current_user)):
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


def _scrub(text: object, host: str) -> str:
    """Error text for a bug report, without the device's address."""
    out = str(text)
    if host:
        out = out.replace(host, "device")
    return out[:200]


@router.get("/diagnostics")
async def diagnostics(
    settings: AppSettings = Depends(get_settings),
    dev: HDHomeRunClient = Depends(get_device),
    manager: StreamManager = Depends(get_streams),
    _admin: User = Depends(require_admin),
):
    """Support snapshot for bug reports. No addresses, credentials or user names; never raises."""
    host = dev.host or ""
    device: dict = {"configured": bool(host), "online": False}
    guide: dict = {"available": False, "reason": "No device configured"}
    if host:
        try:
            info = await dev.discover()
            device.update(
                online=True,
                **{k: info.get(k) for k in ("ModelNumber", "FirmwareVersion", "TunerCount")},
            )
        except DeviceError as exc:
            device["error"] = _scrub(exc, host)
        except Exception as exc:  # noqa: BLE001 - diagnostics must never raise
            device["error"] = _scrub(type(exc).__name__, host)
        try:
            result = await dev.guide()
            if result.get("unavailable"):
                guide = {"available": False, "reason": _scrub(result.get("reason", "unavailable"), host)}
            else:
                guide = {"available": True, "reason": None}
        except Exception as exc:  # noqa: BLE001
            guide = {"available": False, "reason": _scrub(type(exc).__name__, host)}
    try:
        limit = await _effective_limit(settings, dev)
    except Exception:  # noqa: BLE001
        limit = settings.max_streams
    return {
        "version": config.VERSION,
        "ffmpeg": await _ffmpeg_info(),
        "data_dir_writable": _writable(config.DATA_DIR),
        "hls_dir_writable": _writable(config.HLS_DIR),
        "device": device,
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
async def download_backup(_admin: User = Depends(require_admin)):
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
