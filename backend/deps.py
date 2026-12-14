"""Shared FastAPI dependencies: settings, device pool, stream manager."""

from __future__ import annotations

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_db
from backend.hdhomerun.client import HDHomeRunClient
from backend.hdhomerun.pool import DevicePool
from backend.hdhomerun.streams import StreamManager
from backend.settings_store import AppSettings, load_settings


async def get_settings(db: AsyncSession = Depends(get_db)) -> AppSettings:
    return await load_settings(db)


def get_device(request: Request, settings: AppSettings = Depends(get_settings)) -> DevicePool | HDHomeRunClient:
    """The configured devices as one pool. Pool and per-device clients (with their caches) are reused
    until the device list changes. (Tests override this with a single client; see get_pool.)"""
    endpoints = settings.endpoints()
    current: DevicePool | None = getattr(request.app.state, "pool", None)
    if current is None or [(c.host, c.port) for c in current.clients] != endpoints:
        known = {(c.host, c.port): c for c in (current.clients if current else [])}
        current = DevicePool([known.get(ep) or HDHomeRunClient(host=ep[0], port=ep[1]) for ep in endpoints])
        request.app.state.pool = current
    return current


def get_pool(dev: DevicePool | HDHomeRunClient = Depends(get_device)) -> DevicePool:
    return DevicePool.of(dev)


def get_streams(request: Request) -> StreamManager:
    return request.app.state.streams
