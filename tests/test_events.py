"""Live updates (SSE): auth, counts-only payloads, change events, heartbeat, cleanup, connection cap."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.api import events as events_api
from backend.main import app
from tests.conftest import login
from tests.test_streams import join_kw, make_manager
from tests.test_users_settings import _make_viewer

pytestmark = pytest.mark.asyncio


def parse(chunk: str) -> dict:
    line = next(ln for ln in chunk.splitlines() if ln.startswith("data: "))
    return json.loads(line[6:])


async def test_events_require_login(client):
    assert (await client.get("/api/events")).status_code == 401


async def test_event_on_start_and_stop_with_counts(tmp_path, upstream):
    m = make_manager(tmp_path, upstream)

    async def snap():
        return {"channels": m.channel_viewers(), "tuners_in_use": m.tuners_in_use()}

    stream = events_api.event_stream(m, snap, heartbeat=5, debounce=0.05)
    first = await stream.__anext__()
    assert first.startswith("retry: 3000") and "event: streams" in first
    assert parse(first) == {"channels": {}, "tuners_in_use": 0}

    nxt = asyncio.ensure_future(stream.__anext__())
    a = await m.start(**join_kw(username="amy"))
    assert parse(await asyncio.wait_for(nxt, 3))["channels"] == {"1": 1}

    nxt = asyncio.ensure_future(stream.__anext__())
    b = await m.start(**join_kw(username="bob"))
    data = parse(await asyncio.wait_for(nxt, 3))
    assert data["channels"] == {"1": 2} and data["tuners_in_use"] == 1

    nxt = asyncio.ensure_future(stream.__anext__())
    await m.stop(a.id, immediate=True)
    assert parse(await asyncio.wait_for(nxt, 3))["channels"] == {"1": 1}
    nxt = asyncio.ensure_future(stream.__anext__())
    await m.stop(b.id, immediate=True)
    assert parse(await asyncio.wait_for(nxt, 3))["channels"] == {}
    await stream.aclose()
    await m.shutdown()


async def test_payload_has_counts_only(tmp_path, upstream, client):
    m = make_manager(tmp_path, upstream)
    await m.start(**join_kw(username="secret-user"))
    request = SimpleNamespace(app=app)
    principal = SimpleNamespace(can=lambda perm: False)
    snap = await events_api.build_snapshot(m, request, principal)
    assert set(snap) == {"channels", "tuners_in_use", "limit", "tuners_free"}
    text = json.dumps(snap)
    assert "secret-user" not in text and snap["channels"] == {"1": 1} and snap["tuners_free"] is None
    await m.shutdown()


async def test_heartbeat_when_quiet(tmp_path, upstream):
    m = make_manager(tmp_path, upstream)

    async def snap():
        return {}

    stream = events_api.event_stream(m, snap, heartbeat=0.05, debounce=0.01)
    await stream.__anext__()
    assert await asyncio.wait_for(stream.__anext__(), 2) == ": heartbeat\n\n"
    await stream.aclose()
    await m.shutdown()


async def test_disconnect_cleans_up(tmp_path, upstream):
    m = make_manager(tmp_path, upstream)

    async def snap():
        return {}

    stream = events_api.event_stream(m, snap)
    await stream.__anext__()
    assert len(m.watchers) == 1
    await stream.aclose()
    assert m.watchers == set()
    await m.shutdown()


async def test_connection_cap_per_principal(client):
    await _make_viewer(client)
    key = (await client.get("/api/auth/me")).json()["username"]
    app.state.streams.watcher_counts[key] = events_api.MAX_CONNECTIONS_PER_PRINCIPAL
    r = await client.get("/api/events")
    assert r.status_code == 429


async def test_headers_for_proxies():
    assert events_api.SSE_HEADERS["X-Accel-Buffering"] == "no"
    assert "no-cache" in events_api.SSE_HEADERS["Cache-Control"]
