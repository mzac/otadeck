"""Live updates: a server-sent-events stream of who is watching what (counts only)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from backend.auth import require_permission
from backend.database import AsyncSessionLocal
from backend.deps import get_device
from backend.hdhomerun.client import DeviceError
from backend.hdhomerun.pool import DevicePool
from backend.hdhomerun.streams import StreamManager
from backend.permissions import DEVICE_INFO, Principal
from backend.settings_store import load_settings

router = APIRouter(prefix="/api/events", tags=["events"])

HEARTBEAT_SECONDS = 15.0
DEBOUNCE_SECONDS = 0.3
MAX_CONNECTIONS_PER_PRINCIPAL = 6  # a few tabs/devices; more is a runaway client
SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"}

Snapshot = Callable[[], Awaitable[dict]]


def format_event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def build_snapshot(manager: StreamManager, request: Request, principal: Principal) -> dict:
    """Counts only: channel -> viewers, tuners in use, the limit and (for those who may see devices) free tuners."""
    async with AsyncSessionLocal() as db:
        settings = await load_settings(db)
    pool = DevicePool.of(get_device(request, settings))
    limit = settings.max_streams
    free = None
    try:
        total = await pool.tuner_total()
        if total > 0:
            limit = min(limit, total)
        if principal.can(DEVICE_INFO):
            free = await pool.tuners_free()
    except (DeviceError, ValueError):
        pass
    return {
        "channels": manager.channel_viewers(),
        "tuners_in_use": manager.tuners_in_use(),
        "limit": limit,
        "tuners_free": free,
    }


async def event_stream(
    manager: StreamManager,
    snapshot: Snapshot,
    heartbeat: float | None = None,
    debounce: float | None = None,
) -> AsyncIterator[str]:
    """First a `streams` event, then one per change (debounced) and a comment heartbeat while quiet."""
    heartbeat = HEARTBEAT_SECONDS if heartbeat is None else heartbeat
    debounce = DEBOUNCE_SECONDS if debounce is None else debounce
    changed = asyncio.Event()
    manager.watchers.add(changed)
    try:
        yield "retry: 3000\n\n" + format_event("streams", await snapshot())
        while True:
            try:
                await asyncio.wait_for(changed.wait(), heartbeat)
            except asyncio.TimeoutError:
                yield ": heartbeat\n\n"
                continue
            await asyncio.sleep(debounce)
            changed.clear()
            yield format_event("streams", await snapshot())
    finally:
        manager.watchers.discard(changed)


@router.get("")
async def events(request: Request, principal: Principal = Depends(require_permission())):
    manager: StreamManager = request.app.state.streams
    key = principal.username
    if manager.watcher_counts.get(key, 0) >= MAX_CONNECTIONS_PER_PRINCIPAL:
        raise HTTPException(status_code=429, detail="Too many open live-update connections")
    manager.watcher_counts[key] = manager.watcher_counts.get(key, 0) + 1
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            left = manager.watcher_counts.get(key, 1) - 1
            if left > 0:
                manager.watcher_counts[key] = left
            else:
                manager.watcher_counts.pop(key, None)

    async def stream() -> AsyncIterator[str]:
        try:
            async for chunk in event_stream(manager, lambda: build_snapshot(manager, request, principal)):
                yield chunk
        finally:
            release()

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers=SSE_HEADERS, background=BackgroundTask(release)
    )
