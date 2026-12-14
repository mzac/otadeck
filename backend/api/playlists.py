"""M3U playlists, XMLTV guide and stream links for external players.

VLC, Kodi, TiviMate, Jellyfin, Channels… can't sign in with a cookie, so each
user can create a personal *playlist key*. It appears in the URLs:

    /m3u/{key}/channels.m3u          every watchable channel
    /m3u/{key}/favorites.m3u         the user's favourites
    /m3u/{key}/guide.xml             XMLTV guide (referenced from the M3U)
    /m3u/{key}/stream/{channel}.ts   one live channel as MPEG-TS

Streams go through OTADeck: they share one tuner per channel with every other
viewer, show up under Active streams, work through a reverse proxy, and stop when the key is
revoked. `?quality=source` (default) passes the original broadcast through with
no CPU cost; `low|medium|high` transcodes to H.264/AAC for phones or remote use.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import shutil
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from xml.etree import ElementTree as ET

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config
from backend.api.streams import _effective_limit, allocate, find_playable
from backend.auth import require_permission
from backend.database import get_db
from backend.deps import get_pool, get_settings, get_streams
from backend.hdhomerun.client import DeviceError
from backend.hdhomerun.pool import DevicePool
from backend.hdhomerun.streams import (
    QUALITY_PROFILES,
    StreamLimitError,
    StreamManager,
    Viewer,
    build_ffmpeg_cmd,
    explain_ffmpeg_error,
    language_aliases,
    pump_to_stdin,
)
from backend.models import User
from backend.permissions import PLAYLISTS, Principal
from backend.settings_store import AppSettings

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/playlists", tags=["playlists"])
public_router = APIRouter(prefix="/m3u", tags=["playlists"])

STREAM_QUALITIES = ("source", *QUALITY_PROFILES.keys())
_CHUNK = 188 * 1024  # whole MPEG-TS packets
_FIRST_BYTES_TIMEOUT = 25.0


# ── helpers ──────────────────────────────────────────────────────────────────


def base_url(request: Request) -> str:
    return config.PUBLIC_URL or str(request.base_url).rstrip("/")


def _favorites(user: User) -> list[str]:
    try:
        return list(json.loads(user.preferences or "{}").get("favorites", []))
    except ValueError:
        return []


def _links(request: Request, key: str) -> dict:
    root = f"{base_url(request)}/m3u/{key}"
    return {
        "channels": f"{root}/channels.m3u",
        "favorites": f"{root}/favorites.m3u",
        "guide": f"{root}/guide.xml",
        "stream_base": f"{root}/stream",
    }


async def user_for_key(key: str, db: AsyncSession = Depends(get_db)) -> User:
    # Keys are 32 random bytes; anything else can't match, so skip the query.
    if len(key) < 32:
        raise HTTPException(status_code=404, detail="Not found")
    user = (await db.execute(select(User).where(User.playlist_key == key))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=404, detail="Not found")
    return user


user_for_key.key_auth = True  # type: ignore[attr-defined]  # authorised by the secret key, not a session


# ── key management (signed-in user) ──────────────────────────────────────────


@api_router.get("")
async def playlist_info(request: Request, principal: Principal = Depends(require_permission(PLAYLISTS))):
    user = principal.user
    if not user.playlist_key:
        return {"enabled": False}
    return {"enabled": True, "key": user.playlist_key, "links": _links(request, user.playlist_key)}


@api_router.post("/key")
async def create_key(
    request: Request,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(require_permission(PLAYLISTS)),
    manager: StreamManager = Depends(get_streams),
):
    """Create or regenerate the key. Regenerating revokes every old link."""
    user = principal.user
    user.playlist_key = secrets.token_urlsafe(32)
    await db.commit()
    await manager.stop_user(user.username, "direct")
    return {"enabled": True, "key": user.playlist_key, "links": _links(request, user.playlist_key)}


@api_router.delete("/key")
async def delete_key(
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(require_permission(PLAYLISTS)),
    manager: StreamManager = Depends(get_streams),
):
    user = principal.user
    user.playlist_key = None
    await db.commit()
    await manager.stop_user(user.username, "direct")
    return {"enabled": False}


# ── M3U ──────────────────────────────────────────────────────────────────────


def _m3u_attr(value: str) -> str:
    return value.replace('"', "'").replace("\n", " ")


def _check_audio(audio: str | None) -> None:
    if audio is not None and not re.fullmatch(r"[A-Za-z]{2,3}", audio):
        raise HTTPException(status_code=422, detail="audio must be a language code such as en, fre or spa")


async def _m3u(
    request: Request,
    key: str,
    user: User,
    pool: DevicePool,
    quality: str,
    favorites_only: bool,
    audio: str | None = None,
) -> Response:
    if quality not in STREAM_QUALITIES:
        raise HTTPException(status_code=422, detail=f"quality must be one of {', '.join(STREAM_QUALITIES)}")
    _check_audio(audio)
    try:
        lineup = await pool.lineup()
    except DeviceError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    logos = {g.get("GuideNumber"): g.get("ImageURL") for g in (await pool.guide()).get("guide", [])}
    favs = _favorites(user)
    channels = [c for c in lineup if c.get("URL") and not c.get("DRM")]
    if favorites_only:
        order = {num: i for i, num in enumerate(favs)}
        channels = sorted(
            (c for c in channels if str(c.get("GuideNumber")) in order), key=lambda c: order[str(c["GuideNumber"])]
        )

    links = _links(request, key)
    suffix = "" if quality == "source" else f"?quality={quality}" + (f"&audio={audio}" if audio else "")
    lines = [f'#EXTM3U url-tvg="{links["guide"]}" x-tvg-url="{links["guide"]}"']
    for ch in channels:
        num = str(ch["GuideNumber"])
        name = _m3u_attr(str(ch.get("GuideName") or num))
        attrs = [f'tvg-id="{num}"', f'tvg-chno="{num}"', f'tvg-name="{name}"']
        if logos.get(num):
            attrs.append(f'tvg-logo="{_m3u_attr(logos[num])}"')
        attrs.append(f'group-title="{"Favorites" if num in favs else "OTADeck"}"')
        lines.append(f"#EXTINF:-1 {' '.join(attrs)},{name}")
        lines.append(f"{links['stream_base']}/{num}.ts{suffix}")
    filename = "otadeck-favorites.m3u" if favorites_only else "otadeck.m3u"
    return Response(
        "\n".join(lines) + "\n",
        media_type="audio/x-mpegurl",
        headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "no-store"},
    )


@public_router.get("/{key}/channels.m3u", include_in_schema=False)
async def m3u_all(
    request: Request,
    key: str,
    quality: str = "source",
    audio: str | None = None,
    user: User = Depends(user_for_key),
    pool: DevicePool = Depends(get_pool),
):
    return await _m3u(request, key, user, pool, quality, favorites_only=False, audio=audio)


@public_router.get("/{key}/favorites.m3u", include_in_schema=False)
async def m3u_favorites(
    request: Request,
    key: str,
    quality: str = "source",
    audio: str | None = None,
    user: User = Depends(user_for_key),
    pool: DevicePool = Depends(get_pool),
):
    return await _m3u(request, key, user, pool, quality, favorites_only=True, audio=audio)


# ── XMLTV ────────────────────────────────────────────────────────────────────


def _xmltv_time(unix: int) -> str:
    return datetime.fromtimestamp(unix, UTC).strftime("%Y%m%d%H%M%S +0000")


def build_xmltv(guide: list[dict]) -> bytes:
    """SiliconDust guide JSON → XMLTV. Channel ids match the M3U tvg-id."""
    tv = ET.Element("tv", {"generator-info-name": "OTADeck"})
    for ch in guide:
        num = str(ch.get("GuideNumber", ""))
        el = ET.SubElement(tv, "channel", {"id": num})
        ET.SubElement(el, "display-name").text = str(ch.get("GuideName") or num)
        ET.SubElement(el, "display-name").text = num
        if ch.get("ImageURL"):
            ET.SubElement(el, "icon", {"src": ch["ImageURL"]})
    for ch in guide:
        num = str(ch.get("GuideNumber", ""))
        for p in ch.get("Guide") or []:
            if not p.get("StartTime") or not p.get("EndTime"):
                continue
            prog = ET.SubElement(
                tv,
                "programme",
                {"start": _xmltv_time(p["StartTime"]), "stop": _xmltv_time(p["EndTime"]), "channel": num},
            )
            ET.SubElement(prog, "title").text = str(p.get("Title") or "")
            if p.get("EpisodeTitle"):
                ET.SubElement(prog, "sub-title").text = str(p["EpisodeTitle"])
            if p.get("Synopsis"):
                ET.SubElement(prog, "desc").text = str(p["Synopsis"])
            if p.get("ImageURL"):
                ET.SubElement(prog, "icon", {"src": p["ImageURL"]})
            if p.get("OriginalAirdate"):
                ET.SubElement(prog, "date").text = datetime.fromtimestamp(p["OriginalAirdate"], UTC).strftime("%Y%m%d")
            if "New" in (p.get("Filter") or []):
                ET.SubElement(prog, "new")
    return ET.tostring(tv, encoding="UTF-8", xml_declaration=True)


@public_router.get("/{key}/guide.xml", include_in_schema=False)
async def xmltv(key: str, _user: User = Depends(user_for_key), pool: DevicePool = Depends(get_pool)):
    guide = await pool.guide_range(hours=24)
    return Response(build_xmltv(guide), media_type="application/xml", headers={"Cache-Control": "private, max-age=600"})


# ── stream ───────────────────────────────────────────────────────────────────


async def _passthrough(viewer: Viewer) -> AsyncIterator[bytes]:
    """Original broadcast, straight from the channel's shared tuner connection — no ffmpeg, no CPU."""
    assert viewer.sub is not None
    while True:
        chunk = await viewer.sub.get()
        if chunk is None:
            return  # stopped, or the source ended (viewer.error says why)
        viewer.touch()
        yield chunk


_AUDIO_FAILURE = re.compile(r"Unable to map stream at a:0|no decoder found for:? ?(\w+)|Decoder \(codec (\w+)\)")


def _audio_failure(tail: list[str]) -> str | None:
    """Codec name (or "audio") when ffmpeg's last lines say the audio could not be mapped/decoded."""
    for line in tail:
        m = _AUDIO_FAILURE.search(line)
        if m:
            return (m.group(1) or m.group(2) or "audio").upper()
    return None


async def _transcoded(
    viewer: Viewer, ffmpeg: str, preset: str, threads: int = 2, audio_lang: str | None = None
) -> AsyncIterator[bytes]:
    """H.264/AAC MPEG-TS from this viewer's own ffmpeg (fed from the shared source) — plays on anything.

    If ffmpeg dies before sending anything because of the audio (and the lineup gave no AudioCodec hint),
    it is retried once without audio, like the HLS path."""
    assert viewer.sub is not None
    # Each ISO spelling of the wanted language in turn, then the default track.
    langs: list[str | None] = [*language_aliases(audio_lang.lower())] if audio_lang else []
    langs.append(None)
    while True:
        lang = langs[0]
        cmd = build_ffmpeg_cmd(
            ffmpeg,
            None,
            viewer.quality,
            preset,
            output="mpegts",
            threads=threads,
            audio=not viewer.audio_unsupported,
            audio_lang=lang,
        )
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        viewer.proc = proc  # lets stop() kill it
        tail: list[str] = []

        async def drain_stderr() -> None:
            assert proc.stderr is not None
            async for line in proc.stderr:
                tail.append(line.decode(errors="replace").strip())
                del tail[:-10]

        drain = asyncio.create_task(drain_stderr())
        feeder = asyncio.create_task(pump_to_stdin(viewer.sub, proc))
        sent = False
        retry = False
        try:
            assert proc.stdout is not None
            while not viewer.cancel.is_set():
                chunk = await proc.stdout.read(_CHUNK)
                if not chunk:
                    break
                sent = True
                viewer.touch()
                yield chunk
            # stdout ended without a stop request: ffmpeg failed or the tuner went away.
            if not viewer.cancel.is_set() and not viewer.sub.error:
                rc = await proc.wait()
                await asyncio.gather(drain, return_exceptions=True)
                if rc not in (0, -15) and not sent and lang and any("matches no streams" in t for t in tail):
                    langs.pop(0)  # that language isn't on this channel: try the next spelling / the default track
                    retry = True
                    continue
                failed_audio = _audio_failure(tail) if rc not in (0, -15) and not sent else None
                if failed_audio and not viewer.audio_unsupported:
                    viewer.audio_unsupported = failed_audio
                    logger.info("Direct %s: audio %s failed, retrying video-only", viewer.channel, failed_audio)
                    retry = True
                elif rc not in (0, -15):
                    viewer.fail = explain_ffmpeg_error(tail, rc)
        finally:
            feeder.cancel()
            drain.cancel()
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        if not retry:
            return


@public_router.get("/{key}/stream/{channel}.ts", include_in_schema=False)
async def stream_channel(
    key: str,
    channel: str,
    quality: str = "source",
    audio: str | None = None,
    user: User = Depends(user_for_key),
    manager: StreamManager = Depends(get_streams),
    settings: AppSettings = Depends(get_settings),
    pool: DevicePool = Depends(get_pool),
):
    _check_audio(audio)
    if quality not in STREAM_QUALITIES:
        raise HTTPException(status_code=422, detail=f"quality must be one of {', '.join(STREAM_QUALITIES)}")
    ch = await find_playable(pool, channel)

    try:
        viewer = await manager.start_direct(
            username=user.username,
            channel=str(ch["GuideNumber"]),
            channel_name=str(ch.get("GuideName", "")),
            source_url=str(ch["URL"]),
            quality=quality,
            limit=await _effective_limit(settings, pool),
            audio_codec=str(ch.get("AudioCodec") or ""),
            candidates=await allocate(manager, pool, ch),
        )
    except StreamLimitError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))

    if quality == "source":
        source = _passthrough(viewer)
    else:
        ffmpeg = shutil.which(manager.ffmpeg) or manager.ffmpeg
        source = _transcoded(viewer, ffmpeg, manager.preset, manager.threads, audio)

    # Wait for the first bytes before answering, so a refused tuner becomes a
    # proper HTTP error instead of an empty 200 the player can't explain.
    try:
        first = await asyncio.wait_for(anext(source), timeout=_FIRST_BYTES_TIMEOUT)
    except (StopAsyncIteration, asyncio.TimeoutError, httpx.HTTPError, OSError) as exc:
        await source.aclose()
        timed_out = isinstance(exc, asyncio.TimeoutError)
        detail = viewer.error or (
            "The tuner didn't send any video in time." if timed_out else "Could not start the stream."
        )
        await manager.stop(viewer.id)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)

    async def body() -> AsyncIterator[bytes]:
        try:
            yield first
            async for chunk in source:
                yield chunk
        finally:
            await source.aclose()
            await manager.stop(viewer.id)

    return StreamingResponse(body(), media_type="video/mp2t", headers={"Cache-Control": "no-store"})
