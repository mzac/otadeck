"""Start/stop live streams and serve their HLS playlists and segments."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from backend.auth import get_current_user
from backend.deps import get_device, get_settings, get_streams
from backend.hdhomerun.client import DeviceError, HDHomeRunClient
from backend.hdhomerun.streams import (
    MASTER_NAME,
    PLAYLIST_NAME,
    StreamLimitError,
    StreamManager,
    StreamSession,
    is_safe_segment_name,
)
from backend.models import User
from backend.settings_store import AppSettings

router = APIRouter(prefix="/api/streams", tags=["streams"])

_NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}


class StartStreamRequest(BaseModel):
    channel: str
    quality: str | None = None


def _owned(manager: StreamManager, sid: str, user: User) -> StreamSession:
    session = manager.get(sid)
    if session is None or (session.username != user.username and not user.is_admin):
        raise HTTPException(status_code=404, detail="Stream not found")
    return session


async def _effective_limit(settings: AppSettings, dev: HDHomeRunClient) -> int:
    limit = settings.max_streams
    try:
        tuner_count = int((await dev.discover()).get("TunerCount") or 0)
        if tuner_count > 0:
            limit = min(limit, tuner_count)
    except (DeviceError, ValueError):
        pass
    return limit


@router.get("")
async def list_streams(
    manager: StreamManager = Depends(get_streams),
    settings: AppSettings = Depends(get_settings),
    dev: HDHomeRunClient = Depends(get_device),
    user: User = Depends(get_current_user),
):
    visible = [s.public() for s in manager.sessions.values() if user.is_admin or s.username == user.username]
    return {"active": manager.active_count(), "limit": await _effective_limit(settings, dev), "streams": visible}


@router.post("", status_code=status.HTTP_201_CREATED)
async def start_stream(
    body: StartStreamRequest,
    manager: StreamManager = Depends(get_streams),
    settings: AppSettings = Depends(get_settings),
    dev: HDHomeRunClient = Depends(get_device),
    user: User = Depends(get_current_user),
):
    try:
        channel = await dev.find_channel(body.channel)
    except DeviceError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    if channel is None or not channel.get("URL"):
        raise HTTPException(status_code=404, detail=f"Channel {body.channel} not found")
    if channel.get("DRM"):
        raise HTTPException(status_code=422, detail="This channel is copy-protected (DRM) and can't be streamed")

    try:
        session = await manager.start(
            username=user.username,
            channel=str(channel["GuideNumber"]),
            channel_name=str(channel.get("GuideName", "")),
            source_url=str(channel["URL"]),
            quality=body.quality or settings.default_quality,
            limit=await _effective_limit(settings, dev),
        )
    except StreamLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return session.public()


@router.delete("/{sid}", status_code=status.HTTP_204_NO_CONTENT)
async def stop_stream(sid: str, manager: StreamManager = Depends(get_streams), user: User = Depends(get_current_user)):
    _owned(manager, sid, user)
    await manager.stop(sid)


@router.post("/{sid}/stop", status_code=status.HTTP_204_NO_CONTENT)
async def stop_stream_beacon(
    sid: str, manager: StreamManager = Depends(get_streams), user: User = Depends(get_current_user)
):
    """Same as DELETE — for navigator.sendBeacon() when a tab closes."""
    if manager.get(sid) is not None:
        _owned(manager, sid, user)
        await manager.stop(sid)


@router.post("/{sid}/keepalive", status_code=status.HTTP_204_NO_CONTENT)
async def keepalive_stream(
    sid: str, manager: StreamManager = Depends(get_streams), user: User = Depends(get_current_user)
):
    """Keep a paused stream from being reaped (the player pings while paused)."""
    _owned(manager, sid, user).touch()


@router.get("/{sid}/{name}")
async def stream_file(
    sid: str, name: str, manager: StreamManager = Depends(get_streams), user: User = Depends(get_current_user)
):
    if not is_safe_segment_name(name):
        raise HTTPException(status_code=404, detail="Not found")
    session = _owned(manager, sid, user)
    session.touch()
    if session.error is not None and not session.running:
        # Gone for good (tuner lost, ffmpeg died) — tell the player why.
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=session.error)

    if name in (MASTER_NAME, PLAYLIST_NAME):
        if not await manager.wait_for_playlist(session):
            raise HTTPException(status_code=502, detail=session.error or "Stream did not start in time")
        return Response(
            content=(session.out_dir / name).read_bytes(),
            media_type="application/vnd.apple.mpegurl",
            headers=_NO_CACHE,
        )

    path = session.out_dir / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Segment expired")
    return FileResponse(path, media_type="video/mp2t", headers=_NO_CACHE)
