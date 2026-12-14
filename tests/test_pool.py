"""Several HDHomeRuns as one tuner pool."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3

import httpx
import pytest

from backend import config, database
from backend.deps import get_device
from backend.hdhomerun.client import DeviceError, HDHomeRunClient
from backend.hdhomerun.pool import DevicePool, merge_guides
from backend.hdhomerun.streams import ChannelSource, StreamManager
from backend.main import app
from backend.settings_store import parse_hosts
from tests.conftest import FAKE_FFMPEG, login

TS = b"T" * 188 * 4


class FakeBox:
    """One HDHomeRun as an httpx transport. `free` tuners are idle; a stream request takes one."""

    def __init__(self, name: str, tuners: int, channels: list[str], host: str):
        self.name, self.tuners, self.host = name, tuners, host
        self.channels = channels
        self.used = 0
        self.down = False
        self.opened: list[str] = []
        self.pending_fw: str | int = 0
        self.scans = 0
        self.installs = 0
        self.transport = httpx.MockTransport(self.handle)
        self.client = HDHomeRunClient(host=host, transport=self.transport)

    @property
    def free(self) -> int:
        return self.tuners - self.used

    def handle(self, req: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        path = req.url.path
        if path == "/discover.json":
            return httpx.Response(
                200,
                json={
                    "FriendlyName": self.name,
                    "ModelNumber": "HDFX-4K",
                    "FirmwareVersion": "2025",
                    "DeviceID": self.name.upper(),
                    "DeviceAuth": f"SECRET-{self.name}",
                    "TunerCount": self.tuners,
                    "UpgradeAvailable": self.pending_fw,
                },
            )
        if path == "/lineup.json":
            return httpx.Response(
                200,
                json=[
                    {"GuideNumber": n, "GuideName": f"{self.name}-{n}", "HD": 1, "URL": f"http://{self.host}/auto/v{n}"}
                    for n in self.channels
                ],
            )
        if path == "/status.json":
            return httpx.Response(
                200,
                json=[{"Resource": f"tuner{i}", **({"VctNumber": "1.1", "Frequency": 1} if i < self.used else {})}
                      for i in range(self.tuners)],
            )  # fmt: skip
        if path == "/lineup_status.json":
            return httpx.Response(200, json={"ScanInProgress": 0, "Source": "Antenna"})
        if path == "/lineup.post":
            self.scans += 1
            return httpx.Response(200)
        if path == "/system.post":
            self.installs += 1
            return httpx.Response(200)
        if path.startswith("/auto/"):
            self.opened.append(path)
            if self.free <= 0:
                return httpx.Response(503, headers={"X-HDHomeRun-Error": "805 All Tuners In Use"})
            return httpx.Response(200, stream=_Stream(self))
        return httpx.Response(404)


class _Stream(httpx.AsyncByteStream):
    def __init__(self, box: FakeBox):
        self.box, self.closed = box, False
        box.used += 1

    async def __aiter__(self):
        while not self.closed:
            yield TS
            await asyncio.sleep(0.01)

    async def aclose(self) -> None:
        if not self.closed:
            self.closed = True
            self.box.used -= 1


def _later(pool: DevicePool) -> None:
    """Pretend a few seconds passed: devices get probed again."""
    pool._down_until.clear()
    pool._probed.clear()


def two_boxes() -> tuple[FakeBox, FakeBox]:
    a = FakeBox("alpha", 2, ["2.1", "3.1", "5.1", "6.1"], "a")
    b = FakeBox("beta", 4, ["5.1", "6.1", "7.1", "8.1", "9.1"], "b")
    return a, b


def pool_of(*boxes: FakeBox) -> DevicePool:
    return DevicePool([b.client for b in boxes])


@pytest.fixture
def boxes():
    a, b = two_boxes()
    pool = pool_of(a, b)
    app.dependency_overrides[get_device] = lambda: pool
    yield a, b, pool
    app.dependency_overrides.pop(get_device, None)


@pytest.fixture
def routed_manager(client, boxes):
    """The app's stream manager, with upstream requests routed to the right fake box by host."""
    a, b, _pool = boxes
    by_host = {"a": a, "b": b}
    app.state.streams.transport = httpx.MockTransport(lambda req: by_host[req.url.host].handle(req))
    app.state.streams.max_transcodes = 0  # six HLS encoders at once
    return app.state.streams


# ── lineup, devices ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_lineup_merge_union_and_devices_per_channel():
    a, b = two_boxes()
    pool = pool_of(a, b)
    lineup = await pool.lineup()
    assert [c["GuideNumber"] for c in lineup] == ["2.1", "3.1", "5.1", "6.1", "7.1", "8.1", "9.1"]
    five = next(c for c in lineup if c["GuideNumber"] == "5.1")
    assert five["GuideName"] == "alpha-5.1"  # first device wins
    assert [s[0] for s in five["_sources"]] == ["a", "b"]
    assert [s[0] for s in next(c for c in lineup if c["GuideNumber"] == "7.1")["_sources"]] == ["b"]
    assert await pool.tuner_total() == 6


@pytest.mark.asyncio
async def test_lineup_sorted_by_number_across_devices():
    a = FakeBox("alpha", 2, ["13.1", "2.1", "10.1"], "a")
    b = FakeBox("beta", 2, ["9.1", "2.10", "2.2"], "b")
    assert [c["GuideNumber"] for c in await pool_of(a, b).lineup()] == ["2.1", "2.2", "2.10", "9.1", "10.1", "13.1"]


@pytest.mark.asyncio
async def test_offline_device_keeps_channels_but_unavailable_and_recovers():
    a, b = two_boxes()
    pool = pool_of(a, b)
    await pool.lineup()
    a.down = True
    _later(pool)
    lineup = {c["GuideNumber"]: c for c in await pool.lineup()}
    assert lineup["2.1"]["_available"] is False  # only on the dead one
    assert lineup["5.1"]["_available"] is True
    assert pool.get("a") in pool.clients
    assert [d.online for d in await pool.snapshot()] == [False, True]
    assert await pool.tuner_total() == 4
    a.down = False
    _later(pool)  # (a real pool retries after a few seconds)
    assert {c["GuideNumber"]: c["_available"] for c in await pool.lineup()}["2.1"] is True


@pytest.mark.asyncio
async def test_all_devices_down_raises():
    a, b = two_boxes()
    a.down = b.down = True
    with pytest.raises(DeviceError):
        await pool_of(a, b).lineup()
    with pytest.raises(DeviceError):
        await DevicePool([]).lineup()


@pytest.mark.asyncio
async def test_candidates_prefer_most_free_tuners_then_list_order():
    a, b = two_boxes()
    pool = pool_of(a, b)
    five = await pool.find_channel("5.1")
    assert [d for d, _u in await pool.candidates(five)] == ["b", "a"]  # b has 4 free, a has 2
    b.used = 3
    assert [d for d, _u in await pool.candidates(five)] == ["a", "b"]  # a 2 free, b 1
    b.used = 2
    assert [d for d, _u in await pool.candidates(five)] == ["a", "b"]  # tie: list order
    assert [d for d, _u in await pool.candidates(five, reserved={"a": 1})] == ["b", "a"]
    a.down = True
    pool._down_until["a"] = 10**12
    pool._probed.clear()
    assert [d for d, _u in await pool.candidates(await pool.find_channel("5.1"))] == ["b"]


@pytest.mark.asyncio
async def test_guide_merge_by_guide_number():
    one = [{"GuideNumber": "5.1", "GuideName": "A5", "Guide": [{"StartTime": 2, "Title": "x"}, {"StartTime": 1}]}]
    two = [
        {"GuideNumber": "5.1", "GuideName": "B5", "Guide": [{"StartTime": 2, "Title": "dup"}, {"StartTime": 3}]},
        {"GuideNumber": "7.1", "GuideName": "B7", "Guide": [{"StartTime": 1}]},
    ]
    merged = merge_guides([one, two])
    assert [c["GuideNumber"] for c in merged] == ["5.1", "7.1"]
    assert merged[0]["GuideName"] == "A5"
    assert [p["StartTime"] for p in merged[0]["Guide"]] == [1, 2, 3]
    assert merged[0]["Guide"][1]["Title"] == "x"


class _GuideBox(FakeBox):
    def __init__(self, *a, guide=None, **kw):
        super().__init__(*a, **kw)
        self.client.guide = self._guide  # type: ignore[method-assign]
        self._g = guide

    async def _guide(self, start=None):
        if self._g is None:
            return {"guide": [], "unavailable": True, "reason": "no auth"}
        return {"guide": self._g}


@pytest.mark.asyncio
async def test_pool_guide_skips_device_without_guide():
    g = [{"GuideNumber": "5.1", "Guide": [{"StartTime": 1}]}]
    a = _GuideBox("alpha", 2, ["5.1"], "a", guide=None)
    b = _GuideBox("beta", 2, ["5.1"], "b", guide=g)
    assert (await pool_of(a, b).guide())["guide"][0]["GuideNumber"] == "5.1"
    r = await pool_of(a, _GuideBox("c", 1, [], "c", guide=None)).guide()
    assert r["unavailable"] is True


# ── fall-through between devices (ChannelSource) ─────────────────────────────


@pytest.mark.asyncio
async def test_source_falls_through_on_503_then_reports_busy():
    a, b = two_boxes()
    a.used = a.tuners  # full: answers 503
    src = ChannelSource(
        "5.1", "http://a/auto/v5.1", candidates=[("a", "http://a/auto/v5.1"), ("b", "http://b/auto/v5.1")],
        transport=httpx.MockTransport(lambda r: (a if r.url.host == "a" else b).handle(r)), retry_delays=(),
    )  # fmt: skip
    src.start()
    await asyncio.wait_for(src.opened.wait(), 2)
    assert src.device_id == "b" and a.opened == ["/auto/v5.1"] and b.opened == ["/auto/v5.1"]
    src.close()
    await src.wait_closed()

    b.used = b.tuners  # now both full
    src = ChannelSource(
        "5.1", "http://a/auto/v5.1", candidates=[("a", "http://a/auto/v5.1"), ("b", "http://b/auto/v5.1")],
        transport=httpx.MockTransport(lambda r: (a if r.url.host == "a" else b).handle(r)), retry_delays=(),
    )  # fmt: skip
    src.start()
    await src.wait_closed()
    assert "tuners" in (src.error or "").lower() and not src.opened.is_set()


@pytest.mark.asyncio
async def test_source_falls_through_on_connection_error():
    a, b = two_boxes()
    a.down = True
    src = ChannelSource(
        "5.1", "http://a/auto/v5.1", candidates=[("a", "http://a/auto/v5.1"), ("b", "http://b/auto/v5.1")],
        transport=httpx.MockTransport(lambda r: (a if r.url.host == "a" else b).handle(r)),
    )  # fmt: skip
    src.start()
    await asyncio.wait_for(src.opened.wait(), 2)
    assert src.device_id == "b"
    src.close()
    await src.wait_closed()
    b.down = True
    a.down = True
    src = ChannelSource(
        "5.1", "http://a/auto/v5.1", candidates=[("a", "http://a/auto/v5.1"), ("b", "http://b/auto/v5.1")],
        transport=httpx.MockTransport(lambda r: (a if r.url.host == "a" else b).handle(r)),
    )  # fmt: skip
    src.start()
    await src.wait_closed()
    assert src.error == "Could not reach the HDHomeRun."


# ── API ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_api_channels_and_streams_limit(client, boxes, routed_manager):
    await login(client)
    a, b, _ = boxes
    chans = (await client.get("/api/tv/channels")).json()["channels"]
    assert [c["GuideNumber"] for c in chans] == ["2.1", "3.1", "5.1", "6.1", "7.1", "8.1", "9.1"]
    assert next(c for c in chans if c["GuideNumber"] == "5.1")["devices"] == ["a", "b"]
    assert "SECRET" not in json.dumps(chans)
    listing = (await client.get("/api/streams")).json()
    assert listing["limit"] == 6 and listing["tuners_free"] == 6
    assert [(d["id"], d["online"], d["tuners"], d["in_use"]) for d in listing["devices"]] == [
        ("a", True, 2, 0),
        ("b", True, 4, 0),
    ]
    await client.put("/api/settings", json={"max_streams": 3})
    assert (await client.get("/api/streams")).json()["limit"] == 3


@pytest.mark.asyncio
async def test_api_allocation_across_devices_and_sharing(client, boxes, routed_manager):
    await login(client)
    a, b, _ = boxes
    s = {}
    for ch in ("2.1", "3.1"):  # only on a
        r = await client.post("/api/streams", json={"channel": ch})
        assert r.status_code == 201 and r.json()["device"] == {"id": "a", "name": "alpha"}
        s[ch] = r.json()
    r = await client.post("/api/streams", json={"channel": "5.1"})  # a is full
    assert r.json()["device"]["id"] == "b"
    again = await client.post("/api/streams", json={"channel": "5.1"})  # shared, same source
    assert again.json()["device"]["id"] == "b"
    assert b.opened.count("/auto/v5.1") == 1 and a.opened.count("/auto/v5.1") == 0
    for ch in ("6.1", "7.1", "8.1"):
        assert (await client.post("/api/streams", json={"channel": ch})).status_code == 201
    assert b.used == 4 and a.used == 2
    r = await client.post("/api/streams", json={"channel": "9.1"})  # 6 sources = the limit
    assert r.status_code == 429 and "All 6 tuners are in use" in r.json()["detail"]
    listing = (await client.get("/api/streams")).json()
    assert (listing["tuners_in_use"], listing["limit"]) == (6, 6)
    assert {d["id"]: d["in_use"] for d in listing["devices"]} == {"a": 2, "b": 4}
    assert {x["channel"]: x["device"]["id"] for x in listing["streams"]}["5.1"] == "b"
    # admin Stop frees the right device's tuner
    assert (await client.post("/api/streams/channel/2.1/stop")).json()["stopped"] == 1
    await asyncio.sleep(0.1)
    assert a.used == 1


@pytest.mark.asyncio
async def test_api_falls_through_to_next_device_when_first_is_busy(client, boxes, routed_manager):
    await login(client)
    a, b, _ = boxes
    a.used = 1  # a TV took one of a's tuners
    b.used = 4 - 1
    # status says a has 1 free, b has 1 free -> a first (list order); a refuses -> b
    a.tuners_busy = True
    orig = a.handle

    def refuse_streams(req):
        if req.url.path.startswith("/auto/"):
            return httpx.Response(503, headers={"X-HDHomeRun-Error": "805 All Tuners In Use"})
        return orig(req)

    a.handle = refuse_streams  # type: ignore[method-assign]
    app.state.streams.transport = httpx.MockTransport(lambda req: (a if req.url.host == "a" else b).handle(req))
    r = await client.post("/api/streams", json={"channel": "6.1"})
    assert r.status_code == 201
    await asyncio.sleep(0.3)
    assert (await client.get("/api/streams")).json()["streams"][0]["device"]["id"] == "b"


@pytest.mark.asyncio
async def test_api_offline_device(client, boxes, routed_manager):
    await login(client)
    a, b, pool = boxes
    await client.get("/api/tv/channels")
    a.down = True
    _later(pool)
    chans = {c["GuideNumber"]: c for c in (await client.get("/api/tv/channels")).json()["channels"]}
    assert chans["2.1"]["available"] is False and chans["5.1"]["available"] is True
    r = await client.post("/api/streams", json={"channel": "2.1"})
    assert r.status_code == 503 and "alpha" in r.json()["detail"]
    assert (await client.post("/api/streams", json={"channel": "5.1"})).status_code == 201
    listing = (await client.get("/api/streams")).json()
    assert listing["limit"] == 4
    assert [(d["id"], d["online"]) for d in listing["devices"]] == [("a", False), ("b", True)]
    a.down = False
    _later(pool)
    assert (await client.post("/api/streams", json={"channel": "2.1"})).status_code == 201


@pytest.mark.asyncio
async def test_api_device_status_and_per_device_admin_endpoints(client, boxes):
    a, b, _ = boxes
    await login(client)
    b.pending_fw = "20261212"
    info = (await client.get("/api/tv/device")).json()
    assert info["configured"] and info["online"] and info["firmware_update"] == "20261212"
    by_id = {d["id"]: d for d in info["devices"]}
    assert by_id["a"]["firmware_update"] is None and by_id["b"]["firmware_update"] == "20261212"
    assert by_id["b"]["TunerCount"] == 4 and by_id["a"]["name"] == "alpha"
    assert "SECRET" not in json.dumps(info) and "DeviceAuth" not in json.dumps(info)

    # old single-device routes refuse to guess with two devices
    assert (await client.post("/api/tv/scan")).status_code == 400
    assert (await client.post("/api/tv/firmware/install")).status_code == 400
    assert (await client.post("/api/tv/devices/nope/scan")).status_code == 404

    assert (await client.post("/api/tv/devices/a/scan")).json() == {"ok": True}
    assert (a.scans, b.scans) == (1, 0)
    assert (await client.post("/api/tv/devices/a/firmware/install")).status_code == 409  # none waiting there
    assert (await client.post("/api/tv/devices/b/firmware/install")).json() == {"ok": True}
    assert (a.installs, b.installs) == (0, 1)
    assert (await client.get("/api/tv/devices/b/lineup_status")).json()["Source"] == "Antenna"

    await client.post("/api/users", json={"username": "kid", "password": "cartoons"})
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    assert (await client.post("/api/tv/devices/b/scan")).status_code == 403
    assert (await client.post("/api/tv/devices/b/firmware/install")).status_code == 403


@pytest.mark.asyncio
async def test_single_device_old_endpoints_still_work(client):
    a = FakeBox("alpha", 2, ["2.1"], "a")
    app.dependency_overrides[get_device] = lambda: DevicePool([a.client])
    try:
        await login(client)
        assert (await client.post("/api/tv/scan")).json() == {"ok": True}
        assert (await client.get("/api/tv/lineup_status")).status_code == 200
        info = (await client.get("/api/tv/device")).json()
        assert info["FriendlyName"] == "alpha" and len(info["devices"]) == 1
    finally:
        app.dependency_overrides.pop(get_device, None)


@pytest.mark.asyncio
async def test_diagnostics_lists_all_devices_without_secrets(client, boxes):
    await login(client)
    r = await client.get("/api/system/diagnostics")
    body = r.json()
    assert [d["online"] for d in body["devices"]] == [True, True]
    assert body["device"]["TunerCount"] == 2
    for secret in ("SECRET", "ALPHA", "BETA", '"a"', "alpha"):
        assert secret not in r.text.replace('"a"', "")


@pytest.mark.asyncio
async def test_tuners_endpoint_merges_devices_tagged(client, boxes):
    await login(client)
    a, b, _ = boxes
    tuners = (await client.get("/api/tv/tuners")).json()["tuners"]
    assert [(t["device"], t["number"]) for t in tuners] == [("a", 0), ("a", 1), ("b", 0), ("b", 1), ("b", 2), ("b", 3)]
    only_b = (await client.get("/api/tv/tuners?device=b")).json()["tuners"]
    assert {t["device"] for t in only_b} == {"b"}


# ── settings ─────────────────────────────────────────────────────────────────


def test_parse_hosts_list():
    assert parse_hosts("10.0.0.5, 10.0.0.6:5004 ,,bad host,10.0.0.5") == ["10.0.0.5", "10.0.0.6:5004"]
    assert parse_hosts(["a", "http://b:81/"]) == ["a", "b:81"]
    assert parse_hosts("") == [] and parse_hosts(None) == []


@pytest.mark.asyncio
async def test_settings_list_save_env_and_validation(client, monkeypatch):
    await login(client)
    r = await client.put("/api/settings", json={"hdhomerun_hosts": ["10.0.0.5", " 10.0.0.6:5004 "]})
    body = r.json()
    assert body["hdhomerun_hosts"] == ["10.0.0.5", "10.0.0.6:5004"]
    assert body["hdhomerun_host"] == "10.0.0.5" and body["hdhomerun_port"] == 80
    assert (await client.put("/api/settings", json={"hdhomerun_hosts": ["not a host!"]})).status_code == 422
    # single-device clients: host (+ port) means a one-device list
    body = (await client.put("/api/settings", json={"hdhomerun_host": "10.0.0.9", "hdhomerun_port": 5004})).json()
    assert body["hdhomerun_hosts"] == ["10.0.0.9:5004"] and body["hdhomerun_port"] == 5004

    monkeypatch.setattr(config, "ENV_HDHOMERUN_HOST", "192.168.1.50, 192.168.1.51:5004")
    await client.put("/api/settings", json={"hdhomerun_hosts": ["ignored"]})
    body = (await client.get("/api/settings")).json()
    assert body["hdhomerun_hosts"] == ["192.168.1.50", "192.168.1.51:5004"]
    assert {"hdhomerun_hosts", "hdhomerun_host"} <= set(body["locked"])
    # the app builds one client per device from it
    assert [(c.host, c.port) for c in (await _pool_via_deps(client)).clients] == [
        ("192.168.1.50", 80),
        ("192.168.1.51", 5004),
    ]


async def _pool_via_deps(client) -> DevicePool:
    await client.get("/api/tv/device")  # builds app.state.pool from the settings
    return app.state.pool


@pytest.mark.asyncio
async def test_pool_and_clients_reused_until_list_changes(client):
    await login(client)
    await client.put("/api/settings", json={"hdhomerun_hosts": ["10.0.0.5", "10.0.0.6"]})
    await client.get("/api/tv/devices")
    pool1 = app.state.pool
    first = pool1.clients[0]
    await client.get("/api/tv/devices")
    assert app.state.pool is pool1
    await client.put("/api/settings", json={"hdhomerun_hosts": ["10.0.0.5", "10.0.0.7"]})
    await client.get("/api/tv/devices")
    assert app.state.pool is not pool1 and app.state.pool.clients[0] is first  # cache kept for the same device


def test_migration_single_host_to_list_on_upgrade(tmp_path):
    """A database from before the device list (single host + port rows) keeps its device after the upgrade."""
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    shutil.copy(Path(__file__).parent / "fixtures" / "v0.1.0.db", tmp_path / "otadeck.db")
    con = sqlite3.connect(tmp_path / "otadeck.db")
    con.executemany(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)",
        [("hdhomerun_host", "192.168.0.38"), ("hdhomerun_port", "8080"), ("max_streams", "2")],
    )
    con.commit()
    con.close()
    code = """
import asyncio, json
from backend.database import init_db, AsyncSessionLocal
from backend.settings_store import load_settings
async def main():
    await init_db()
    async with AsyncSessionLocal() as db:
        s = await load_settings(db)
    print(json.dumps([s.hdhomerun_hosts, s.hdhomerun_host, s.hdhomerun_port, s.max_streams, s.endpoints()]))
asyncio.run(main())
"""
    env = {k: v for k, v in os.environ.items() if k not in ("JWT_SECRET", "DATABASE_PATH", "HDHOMERUN_HOST")}
    env.update(DATA_DIR=str(tmp_path), HLS_DIR=str(tmp_path / "hls"), LOG_LEVEL="WARNING")
    r = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    hosts, host, port, cap, endpoints = json.loads(r.stdout.strip().splitlines()[-1])
    assert hosts == ["192.168.0.38:8080"] and host == "192.168.0.38" and port == 8080 and cap == 2
    assert endpoints == [["192.168.0.38", 8080]]
    rows = dict(sqlite3.connect(tmp_path / "otadeck.db").execute("SELECT key, value FROM settings").fetchall())
    assert "hdhomerun_host" not in rows and "hdhomerun_port" not in rows


@pytest.mark.parametrize("stored,kept", [("4", None), ("8", None), ("2", "2")])
def test_migration_drops_old_default_stream_cap(tmp_path, stored, kept):
    """The old UI saved max_streams=4 (the old ceiling = all tuners); it must not become a hidden cap."""
    from backend.database import _m2_device_list

    con = sqlite3.connect(tmp_path / "x.db")
    con.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
    con.execute("INSERT INTO settings (key, value) VALUES ('hdhomerun_host', '10.0.0.5')")
    con.execute("INSERT INTO settings (key, value) VALUES ('max_streams', ?)", (stored,))

    class Conn:
        def exec_driver_sql(self, sql, params=()):
            return con.execute(sql, params)

    _m2_device_list(Conn())
    row = con.execute("SELECT value FROM settings WHERE key='max_streams'").fetchone()
    assert (row[0] if row else None) == kept


# ── viewers never learn about device addresses or ids ────────────────────────


@pytest.mark.asyncio
async def test_viewer_sees_no_device_addresses_or_ids(client, routed_manager):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons"})
    assert (await client.post("/api/streams", json={"channel": "5.1"})).json()["device"]["name"]  # admin sees it
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    r = await client.post("/api/streams", json={"channel": "2.1"})
    assert r.status_code == 201 and r.json()["device"] is None
    bodies = [
        r.text,
        (await client.get("/api/streams")).text,
        (await client.get("/api/tv/device")).text,
        (await client.get("/api/tv/channels")).text,
        (await client.get("/api/tv/tuners")).text,
        (await client.get("/api/settings")).text,
    ]
    for text in bodies:
        for leak in ('"a"', '"b"', '"alpha"', '"beta"', "SECRET", "hdhomerun_host", '"host"', '"devices": ["'):
            assert leak not in text.replace(": ", ":"), (leak, text[:200])
    assert (await client.get("/api/tv/devices")).status_code == 403
    assert (await client.get("/api/streams")).json()["devices"] == []
    assert (await client.get("/api/tv/device")).json()["online"] is True
    assert "device" not in (await client.get("/api/tv/tuners")).json()["tuners"][0]
    assert "devices" not in (await client.get("/api/tv/channels")).json()["channels"][0]


# ── follow-ups: tie-break, "device fully used" refusal, viewer's own signal ──────────────────────


def _asym_boxes() -> tuple[FakeBox, FakeBox]:
    a = FakeBox("alpha", 4, ["2.1", "4.1", "5.1", "9.1", "11.1"], "a")
    b = FakeBox("beta", 2, ["5.1", "7.1", "9.1"], "b")
    return a, b


@pytest.fixture
def asym(client):
    a, b = _asym_boxes()
    pool = pool_of(a, b)
    app.dependency_overrides[get_device] = lambda: pool
    by_host = {"a": a, "b": b}
    app.state.streams.transport = httpx.MockTransport(lambda req: by_host[req.url.host].handle(req))
    app.state.streams.max_transcodes = 0
    yield a, b, pool
    app.dependency_overrides.pop(get_device, None)


@pytest.mark.asyncio
async def test_tie_prefers_device_with_fewer_channels():
    a, b = _asym_boxes()
    pool = pool_of(a, b)
    five = await pool.find_channel("5.1")
    b.used = 0
    a.used = 2  # a 2 free, b 2 free: tie
    assert [d for d, _u in await pool.candidates(five)] == ["b", "a"]  # b carries 3 channels, a carries 5


@pytest.mark.asyncio
async def test_six_channels_all_play_across_two_devices(client, asym):
    await login(client)
    a, b, _ = asym
    for ch in ("2.1", "4.1", "5.1", "7.1", "9.1", "11.1"):
        r = await client.post("/api/streams", json={"channel": ch})
        assert r.status_code == 201, (ch, r.text)
    assert (a.used, b.used) == (4, 2)


@pytest.mark.asyncio
async def test_beta_only_channel_refused_early_with_clear_message(client):
    a = FakeBox("alpha", 4, ["2.1"], "a")
    b = FakeBox("beta", 1, ["7.1", "8.1"], "b")
    pool = pool_of(a, b)
    app.dependency_overrides[get_device] = lambda: pool
    by_host = {"a": a, "b": b}
    app.state.streams.transport = httpx.MockTransport(lambda req: by_host[req.url.host].handle(req))
    try:
        await login(client)
        await client.post("/api/users", json={"username": "kid", "password": "cartoons"})
        assert (await client.post("/api/streams", json={"channel": "7.1"})).status_code == 201
        r = await client.post("/api/streams", json={"channel": "8.1"})
        assert r.status_code == 429
        assert r.json()["detail"] == "8.1 beta-8.1 is only on beta, and all its tuners are in use"
        assert b.opened == ["/auto/v7.1"]  # the device was never asked
        client.cookies.clear()
        await login(client, "kid", "cartoons")
        r = await client.post("/api/streams", json={"channel": "8.1"})
        assert r.status_code == 429
        assert r.json()["detail"] == "8.1 beta-8.1 is only on its HDHomeRun, and all its tuners are in use"
        assert "beta" not in r.text.replace("beta-8.1", "")
    finally:
        app.dependency_overrides.pop(get_device, None)


@pytest.mark.asyncio
async def test_viewer_signal_is_from_the_serving_device_without_ids(client, asym):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons"})
    a, b, pool = asym
    # Each device reports its own tuner on 9.1 with a different signal
    for box, strength in ((a, 11), (b, 77)):
        orig = box.handle

        def handle(req, orig=orig, strength=strength):
            if req.url.path == "/status.json":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "Resource": "tuner0",
                            "VctNumber": "9.1",
                            "SignalStrengthPercent": strength,
                            "TargetIP": "192.0.2.77",
                        }
                    ],
                )
            return orig(req)

        box.handle = handle
    by_host = {"a": a, "b": b}
    app.state.streams.transport = httpx.MockTransport(lambda req: by_host[req.url.host].handle(req))
    for box in (a, b):
        box.client.transport = httpx.MockTransport(box.handle)
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    sid = (await client.post("/api/streams", json={"channel": "9.1"})).json()["id"]
    served = app.state.streams.device_of(app.state.streams.get(sid))
    want = {"a": 11, "b": 77}[served]
    r = await client.get(f"/api/streams/{sid}/signal")
    assert r.status_code == 200
    assert r.json()["tuner"]["SignalStrengthPercent"] == want
    assert "device" not in r.json()["tuner"] and "TargetIP" not in r.json()["tuner"]
    assert "192.0.2.77" not in r.text
    for leak in ('"a"', '"b"', "alpha", "beta", "SECRET"):
        assert leak not in r.text
