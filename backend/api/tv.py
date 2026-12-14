"""Read-only TV data: device info, channels, tuners, guide."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.auth import require_admin, require_permission
from backend.deps import get_device, get_pool  # noqa: F401 (get_device: tests override it)
from backend.hdhomerun.client import DeviceError, HDHomeRunClient
from backend.hdhomerun.pool import DevicePool, DeviceState
from backend.models import User
from backend.permissions import DEVICE_INFO, WATCH, Principal

router = APIRouter(prefix="/api/tv", tags=["tv"])

# Only these fields leave the server — DeviceAuth is a credential for the
# SiliconDust cloud and stays server-side.
_DEVICE_FIELDS = (
    "FriendlyName",
    "ModelNumber",
    "FirmwareName",
    "FirmwareVersion",
    "DeviceID",
    "TunerCount",
    "BaseURL",
    "UpgradeAvailable",
)
_LINEUP_STATUS_FIELDS = ("ScanInProgress", "ScanPossible", "Progress", "Found", "Source", "SourceList")
_CHANNEL_FIELDS = ("GuideNumber", "GuideName", "HD", "Favorite", "DRM", "VideoCodec", "AudioCodec")


def device_public(d: DeviceState) -> dict:
    """One device for the UI: whitelisted discover fields only (never DeviceAuth)."""
    base = {"id": d.id, "host": d.host, "name": d.name, "online": d.online}
    if d.info is None:
        return {**base, "error": d.error}
    return {
        **base,
        "free": d.free,
        "firmware_update": firmware_update(d.info),
        **{k: d.info[k] for k in _DEVICE_FIELDS if k in d.info},
    }


def firmware_update(info: dict) -> str | None:
    """UpgradeAvailable is a version string ("20261212") on current firmware,
    1/0 on some older models. Normalise to the new version, or None."""
    value = info.get("UpgradeAvailable")
    if value in (None, "", 0, "0", False):
        return None
    return "available" if value in (1, "1", True) else str(value)


def _bad_gateway(exc: DeviceError) -> HTTPException:
    return HTTPException(status_code=502, detail=str(exc))


def _client(pool: DevicePool, did: str | None) -> HDHomeRunClient:
    """The device with this id; with no id, the only device (several: the caller must say which)."""
    clients = [c for c in pool.clients if c.host]
    if did is None:
        if not clients:
            raise _bad_gateway(DeviceError("No HDHomeRun configured"))
        if len(clients) > 1:
            raise HTTPException(status_code=400, detail="Several HDHomeRuns are configured: choose a device")
        return clients[0]
    client = pool.get(did)
    if client is None:
        raise HTTPException(status_code=404, detail="Unknown device")
    return client


def viewer_view(status: dict) -> dict:
    """What a non-admin may know about the HDHomeRun(s): whether TV is available, never addresses, ids or names."""
    devices = [{"online": d["online"]} for d in status.get("devices", [])]
    out = {"configured": status["configured"]}
    if status["configured"]:
        out["online"] = any(d["online"] for d in devices)
        out["devices"] = devices
        if not out["online"]:
            out["error"] = "The HDHomeRun can't be reached right now"
    return out


@router.get("/device")
async def device(pool: DevicePool = Depends(get_pool), user: Principal = Depends(require_permission(DEVICE_INFO))):
    """Status of the pool: the first reachable device's fields at the top (as with a single device),
    `firmware_update` set when any device has one waiting, and `devices` with every device."""
    states = await pool.snapshot()
    if not states:
        return {"configured": False}
    devices = [device_public(d) for d in states]
    first = next((d for d in devices if d["online"]), None)
    if first is None:
        result = {"configured": True, "online": False, "error": devices[0].get("error"), "host": devices[0]["host"],
                  "devices": devices}  # fmt: skip
    else:
        update = next((d["firmware_update"] for d in devices if d.get("firmware_update")), None)
        result = {"configured": True, **first, "firmware_update": update, "devices": devices}
    return result if user.is_admin else viewer_view(result)


@router.get("/devices")
async def devices(pool: DevicePool = Depends(get_pool), _admin: Principal = Depends(require_admin)):
    return {"devices": [device_public(d) for d in await pool.snapshot()]}


@router.get("/channels")
async def channels(pool: DevicePool = Depends(get_pool), user: Principal = Depends(require_permission(WATCH))):
    try:
        lineup = await pool.lineup()
    except DeviceError as exc:
        raise _bad_gateway(exc if user.is_admin else DeviceError("The HDHomeRun can't be reached right now"))
    out = [
        {
            **{k: ch[k] for k in _CHANNEL_FIELDS if k in ch},
            **({"devices": [src[0] for src in ch.get("_sources", [])]} if user.is_admin else {}),
            "available": ch.get("_available", True),
        }
        for ch in lineup
    ]
    return {"channels": out}


@router.get("/tuners")
async def tuners(
    device: str | None = None,
    pool: DevicePool = Depends(get_pool),
    user: Principal = Depends(require_permission(DEVICE_INFO)),
):
    """Tuner status (signal etc.) of every device, each entry tagged with `device` (admins only); ?device=<id> for one."""
    try:
        found = await pool.tuners(device if user.is_admin else None)
        return {"tuners": found if user.is_admin else [{k: v for k, v in t.items() if k != "device"} for t in found]}
    except DeviceError as exc:
        raise _bad_gateway(exc)


@router.get("/guide")
async def guide(
    start: int | None = None,
    pool: DevicePool = Depends(get_pool),
    _user: Principal = Depends(require_permission(WATCH)),
):
    return await pool.guide(start)


async def _lineup_status(dev: HDHomeRunClient) -> dict:
    try:
        status = await dev.lineup_status()
    except DeviceError as exc:
        raise _bad_gateway(exc)
    return {k: status[k] for k in _LINEUP_STATUS_FIELDS if k in status}


async def _install_firmware(dev: HDHomeRunClient) -> dict:
    try:
        info = await dev.discover(use_cache=False)
    except DeviceError as exc:
        raise _bad_gateway(exc)
    if not firmware_update(info):
        raise HTTPException(status_code=409, detail="No firmware update is waiting")
    try:
        await dev.install_firmware()
    except DeviceError as exc:
        raise _bad_gateway(exc)
    return {"ok": True}


async def _scan(dev: HDHomeRunClient) -> dict:
    try:
        await dev.start_scan()
    except DeviceError as exc:
        raise _bad_gateway(exc)
    return {"ok": True}


# Per device (admin). The un-suffixed routes below keep working for a single configured device.


@router.get("/devices/{did}/lineup_status")
async def device_lineup_status(
    did: str, pool: DevicePool = Depends(get_pool), _admin: Principal = Depends(require_admin)
):
    return await _lineup_status(_client(pool, did))


@router.post("/devices/{did}/firmware/install")
async def device_install_firmware(
    did: str, pool: DevicePool = Depends(get_pool), _admin: Principal = Depends(require_admin)
):
    """Install the waiting firmware update on this device; it reboots."""
    return await _install_firmware(_client(pool, did))


@router.post("/devices/{did}/scan")
async def device_scan(did: str, pool: DevicePool = Depends(get_pool), _admin: Principal = Depends(require_admin)):
    return await _scan(_client(pool, did))


@router.get("/lineup_status")
async def lineup_status(pool: DevicePool = Depends(get_pool), _admin: Principal = Depends(require_admin)):
    return await _lineup_status(_client(pool, None))


@router.post("/firmware/install")
async def install_firmware(pool: DevicePool = Depends(get_pool), _admin: Principal = Depends(require_admin)):
    """Single-device setups: install the waiting firmware update; the tuner reboots."""
    return await _install_firmware(_client(pool, None))


@router.post("/scan")
async def scan(pool: DevicePool = Depends(get_pool), _admin: Principal = Depends(require_admin)):
    return await _scan(_client(pool, None))
