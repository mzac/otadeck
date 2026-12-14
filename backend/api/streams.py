"""Start/stop live streams and serve their HLS playlists and segments."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from backend.auth import require_admin, require_permission
from backend.deps import get_pool, get_settings, get_streams
from backend.hdhomerun.client import DeviceError
from backend.hdhomerun.pool import DevicePool
from backend.hdhomerun.streams import (
    ADMIN_STOPPED,
    MASTER_NAME,
    label_master,
    PLAYLIST_NAME,
    StreamLimitError,
    StreamManager,
    Viewer,
    is_safe_segment_name,
)
from backend.models import User
from backend.permissions import DEVICE_INFO, WATCH, Principal
from backend.settings_store import AppSettings

router = APIRouter(prefix="/api/streams", tags=["streams"])

DEVICE_UNREACHABLE = "The HDHomeRun can't be reached right now"
_NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}
# Open tiles one guest session may have (the UI shows at most 4; headroom for a tile switching channel). Stops a
# guest from piling up viewers with a script; tuners are capped separately by "Tuners guests may use".
GUEST_MAX_VIEWERS = 8


class StartStreamRequest(BaseModel):
    channel: str
    quality: str | None = None


def _owned(manager: StreamManager, sid: str, user: Principal) -> Viewer:
    viewer = manager.get(sid)
    if viewer is None or (viewer.username != user.username and not user.is_admin):
        ended = next((e for e in manager.ended_for(user.username) if e["id"] == sid), None)
        if ended is not None:
            raise HTTPException(status_code=410, detail=ended["reason"])
        raise HTTPException(status_code=404, detail="Stream not found")
    return viewer


async def _effective_limit(settings: AppSettings, pool: DevicePool) -> int:
    """Total tuners of the reachable devices, capped by the admin's optional MAX_STREAMS."""
    limit = settings.max_streams
    try:
        total = await pool.tuner_total()
        if total > 0:
            limit = min(limit, total)
    except (DeviceError, ValueError):
        pass
    return limit


def _device_ref(pool: DevicePool, viewer_public: dict, admin: bool) -> dict:
    """Replace the viewer's device id by {id, name} for admins; everyone else learns nothing about devices."""
    did = viewer_public.pop("device_id", None)
    return {**viewer_public, "device": {"id": did, "name": pool.name_of(did)} if did and admin else None}


async def allocate(
    manager: StreamManager, pool: DevicePool, channel: dict, admin: bool = False
) -> list[tuple[str, str]]:
    """Devices to try for a new source of `channel` (best first).

    A device whose tuners OTADeck already fully uses is left out; when that leaves none, the start is refused
    right away (429) instead of letting the device answer "all tuners in use" after the stream began."""
    candidates = await pool.candidates(channel, manager.pending_by_device())
    source = manager.sources.get(str(channel.get("GuideNumber")))
    if not candidates or (source is not None and source.live):
        return candidates  # joining a playing channel needs no new tuner
    busy = manager.busy_by_device()
    states = [d for d in await pool.snapshot(with_free=False) if d.online]
    tuners = {d.id: d.tuners for d in states}
    if all(d.tuners and busy.get(d.id, 0) >= d.tuners for d in states):
        return candidates  # every tuner is used: the general "all N tuners are in use" message applies
    open_ = [(did, url) for did, url in candidates if not (tuners.get(did) and busy.get(did, 0) >= tuners[did])]
    if open_:
        return open_
    name = f"{channel.get('GuideNumber')} {channel.get('GuideName') or ''}".strip()
    where = ", ".join(pool.name_of(did) for did, _u in candidates) if admin else "its HDHomeRun"
    raise HTTPException(status_code=429, detail=f"{name} is only on {where}, and all its tuners are in use")


async def find_playable(pool: DevicePool, number: str, admin: bool = True) -> dict:
    """The merged-lineup entry for a channel number, or an HTTPException the API can return as-is."""
    try:
        channel = await pool.find_channel(number)
    except DeviceError as exc:
        raise HTTPException(status_code=502, detail=str(exc) if admin else DEVICE_UNREACHABLE)
    if channel is None or not channel.get("URL"):
        raise HTTPException(status_code=404, detail=f"Channel {number} not found")
    if channel.get("DRM"):
        raise HTTPException(status_code=422, detail="This channel is copy-protected (DRM) and can't be streamed")
    if not channel.get("_available", True):
        names = ", ".join(pool.name_of(did) for did, _u, _ok in channel.get("_sources", []))
        detail = (
            f"Channel {number} is only on {names}, which can't be reached right now"
            if admin
            else f"Channel {number} is on a tuner that can't be reached right now"
        )
        raise HTTPException(status_code=503, detail=detail)
    return channel


@router.get("")
async def list_streams(
    manager: StreamManager = Depends(get_streams),
    settings: AppSettings = Depends(get_settings),
    pool: DevicePool = Depends(get_pool),
    user: Principal = Depends(require_permission(WATCH)),
):
    # A guest's own tiles only (and "Guest (ip)" for admins, see StreamManager.label).
    visible = [
        _device_ref(pool, manager.public(v), user.is_admin)
        for v in manager.viewers.values()
        if user.is_admin or v.username == user.username
    ]
    in_use = manager.tuners_in_use()
    usage = manager.device_usage()
    states = await pool.snapshot()
    return {
        "limit": await _effective_limit(settings, pool),
        "tuners_in_use": in_use,
        # Idle tuners according to the devices themselves (counts TVs and other apps too); null if unknown.
        "tuners_free": await pool.tuners_free() if user.can(DEVICE_INFO) else None,
        "viewers": manager.viewer_count(),
        "active": in_use,  # compatibility: what "active" meant before tuner sharing
        "devices": (
            []
            if not user.is_admin
            else [
                {
                    "id": d.id,
                    "name": d.name,
                    "host": d.host,
                    "online": d.online,
                    "tuners": d.tuners,
                    "in_use": usage.get(d.id, 0),
                    "free": d.free,
                }
                for d in states
            ]
        ),
        "streams": visible,
        # Streams of yours that were ended on purpose (a family member needed the tuner, guest access turned off).
        "ended": manager.ended_for(user.username),
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def start_stream(
    body: StartStreamRequest,
    manager: StreamManager = Depends(get_streams),
    settings: AppSettings = Depends(get_settings),
    pool: DevicePool = Depends(get_pool),
    user: Principal = Depends(require_permission(WATCH)),
):
    if (
        user.is_guest_session
        and sum(v.username == user.username for v in manager.viewers.values()) >= GUEST_MAX_VIEWERS
    ):
        raise HTTPException(status_code=429, detail="Too many open streams for a guest. Close one first")
    channel = await find_playable(pool, body.channel, user.is_admin)
    try:
        viewer = await manager.start(
            username=user.username,
            channel=str(channel["GuideNumber"]),
            channel_name=str(channel.get("GuideName", "")),
            source_url=str(channel["URL"]),
            quality=body.quality or settings.default_quality,
            limit=await _effective_limit(settings, pool),
            audio_codec=str(channel.get("AudioCodec") or ""),
            candidates=await allocate(manager, pool, channel, user.is_admin),
            guest=user.is_guest_session,
            guest_ip=user.ip,
            guest_tuners=settings.guest_tuners,
        )
    except StreamLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return _device_ref(pool, manager.public(viewer), user.is_admin)


# Viewer-safe tuner fields: no TargetIP (another LAN client's address) or device ids.
_SIGNAL_FIELDS = frozenset(
    {
        "number",
        "VctNumber",
        "VctName",
        "SignalStrengthPercent",
        "SignalQualityPercent",
        "SymbolQualityPercent",
        "NetworkRate",
    }
)


@router.get("/{sid}/signal")
async def stream_signal(
    sid: str,
    manager: StreamManager = Depends(get_streams),
    pool: DevicePool = Depends(get_pool),
    user: Principal = Depends(require_permission(DEVICE_INFO)),
):
    """Tuner status (signal strength/quality) of the tuner serving this viewer's own stream. No device ids or
    addresses: with two devices on the same channel the viewer still gets the device that is serving them."""
    viewer = _owned(manager, sid, user)
    did = manager.device_of(viewer)
    try:
        found = await pool.tuners(did or None)
    except DeviceError as exc:
        raise HTTPException(status_code=502, detail=str(exc) if user.is_admin else DEVICE_UNREACHABLE)
    tuner = next((t for t in found if t.get("VctNumber") == viewer.channel), None)
    return {"tuner": None if tuner is None else {k: v for k, v in tuner.items() if k in _SIGNAL_FIELDS}}


@router.post("/channel/{channel}/stop")
async def stop_channel(
    channel: str, manager: StreamManager = Depends(get_streams), admin: Principal = Depends(require_admin)
):
    """Admin: stop every viewer of a channel (which frees its tuner)."""
    return {"stopped": await manager.stop_channel(channel, by=admin.username)}


@router.delete("/{sid}", status_code=status.HTTP_204_NO_CONTENT)
async def stop_stream(
    sid: str, manager: StreamManager = Depends(get_streams), user: Principal = Depends(require_permission(WATCH))
):
    viewer = _owned(manager, sid, user)
    if viewer.username != user.username:  # an admin stopping someone else's stream: tell them, so it doesn't restart
        manager.remember_ended(viewer, ADMIN_STOPPED)
    await manager.stop(sid)


@router.post("/{sid}/stop", status_code=status.HTTP_204_NO_CONTENT)
async def stop_stream_beacon(
    sid: str, manager: StreamManager = Depends(get_streams), user: Principal = Depends(require_permission(WATCH))
):
    """Same as DELETE — for navigator.sendBeacon() when a tab closes."""
    if manager.get(sid) is not None:
        _owned(manager, sid, user)
        await manager.stop(sid)


@router.post("/{sid}/keepalive", status_code=status.HTTP_204_NO_CONTENT)
async def keepalive_stream(
    sid: str, manager: StreamManager = Depends(get_streams), user: Principal = Depends(require_permission(WATCH))
):
    """Keep a paused stream from being reaped (the player pings while paused)."""
    _owned(manager, sid, user).touch()


@router.get("/{sid}/{name}")
async def stream_file(
    sid: str,
    name: str,
    manager: StreamManager = Depends(get_streams),
    user: Principal = Depends(require_permission(WATCH)),
):
    if not is_safe_segment_name(name):
        raise HTTPException(status_code=404, detail="Not found")
    viewer = _owned(manager, sid, user)
    enc = viewer.encoder
    if enc is None:
        raise HTTPException(status_code=404, detail="Not found")
    viewer.touch()
    if enc.error is not None and not enc.running:
        # Gone for good (tuner lost, ffmpeg died) — tell the player why.
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=enc.error)

    if name.endswith(".m3u8"):
        if not await manager.wait_for_playlist(viewer):
            raise HTTPException(status_code=502, detail=enc.error or "Stream did not start in time")
        try:
            content = (enc.out_dir / name).read_bytes()
        except FileNotFoundError:
            raise HTTPException(status_code=410, detail=enc.error or "Stream ended")
        if name == MASTER_NAME:
            content = label_master(content.decode(), enc.audio_plan).encode()
        return Response(content=content, media_type="application/vnd.apple.mpegurl", headers=_NO_CACHE)

    path = enc.out_dir / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Segment expired")
    return FileResponse(path, media_type="video/mp2t", headers=_NO_CACHE)
