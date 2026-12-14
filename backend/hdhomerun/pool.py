"""Several HDHomeRuns used as one pool of tuners.

One HDHomeRunClient per device (each keeps its own cache). The pool merges their lineups and guides, picks
which device serves a new channel, and tracks which devices are reachable. A device that goes offline is
skipped for a few seconds (so one dead box never slows the others) and tried again after that.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

from backend.hdhomerun.client import DeviceError, HDHomeRunClient
from backend.settings_store import endpoint_id

# After a failed call a device is not asked again for this many seconds, then probed before it is used.
DOWN_SECONDS = 5.0
# /discover.json answers are reused this long (it doubles as the "is it reachable" probe).
PROBE_SECONDS = 3.0


def device_id(client: HDHomeRunClient) -> str:
    return endpoint_id(client.host, client.port)


def _number_key(num: str) -> tuple:
    m = re.fullmatch(r"(\d+)(?:\.(\d+))?", num)
    return (0, int(m.group(1)), int(m.group(2) or 0), "") if m else (1, 0, 0, num)


@dataclass
class DeviceState:
    id: str
    host: str
    port: int
    online: bool
    name: str
    info: dict | None = None  # /discover.json when online (never leaves the server as-is: it holds DeviceAuth)
    tuners: int | None = None
    free: int | None = None  # idle tuners according to the device (TVs/other apps count as busy)
    error: str | None = None


@dataclass
class DevicePool:
    clients: list[HDHomeRunClient]
    _down_until: dict[str, float] = field(default_factory=dict)  # down devices -> next time to probe
    _probed: dict[str, float] = field(default_factory=dict)
    _last_lineup: dict[str, list[dict]] = field(default_factory=dict)
    _names: dict[str, str] = field(default_factory=dict)
    _errors: dict[str, str] = field(default_factory=dict)

    # ── devices ───────────────────────────────────────────────────────────────

    @classmethod
    def of(cls, source: HDHomeRunClient | DevicePool) -> DevicePool:
        """A pool as-is, or a one-device pool around a single client (tests inject those)."""
        return source if isinstance(source, DevicePool) else cls([source])

    @property
    def configured(self) -> bool:
        return any(c.host for c in self.clients)

    def get(self, did: str) -> HDHomeRunClient | None:
        return next((c for c in self.clients if device_id(c) == did), None)

    def name_of(self, did: str) -> str:
        return self._names.get(did) or did

    def _mark(self, did: str, exc: DeviceError | None) -> None:
        if exc is None:
            self._down_until.pop(did, None)
            self._errors.pop(did, None)
        else:
            self._down_until[did] = time.monotonic() + DOWN_SECONDS
            self._errors[did] = str(exc)

    async def _discover(self, client: HDHomeRunClient) -> dict | None:
        """The device's /discover.json (at most PROBE_SECONDS old), or None when it can't be reached.
        A device marked down is left alone for a few seconds, then probed again."""
        did = device_id(client)
        now = time.monotonic()
        if self._down_until.get(did, 0) > now:
            return None
        fresh = now - self._probed.get(did, -PROBE_SECONDS) >= PROBE_SECONDS
        try:
            info = await client.discover(use_cache=not fresh)
        except DeviceError as exc:
            self._mark(did, exc)
            return None
        if fresh:
            self._probed[did] = now
        self._mark(did, None)
        if info.get("FriendlyName"):
            self._names[did] = str(info["FriendlyName"])
        return info

    async def _up(self, clients: list[HDHomeRunClient]) -> list[HDHomeRunClient]:
        """The clients whose device answers right now."""
        alive = await asyncio.gather(*(self._discover(c) for c in clients))
        return [c for c, info in zip(clients, alive) if info is not None]

    async def snapshot(self, with_free: bool = True) -> list[DeviceState]:
        """Every device with its model/tuner count/online state (one cached /discover.json each)."""

        async def one(client: HDHomeRunClient) -> DeviceState:
            did = device_id(client)
            info = await self._discover(client)
            if info is None:
                return DeviceState(did, client.host, client.port, False, self.name_of(did), error=self._errors.get(did))
            try:
                tuners = int(info.get("TunerCount") or 0) or None
            except (TypeError, ValueError):
                tuners = None
            return DeviceState(
                did,
                client.host,
                client.port,
                True,
                self.name_of(did),
                info,
                tuners,
                await client.tuners_free() if with_free else None,
            )

        return list(await asyncio.gather(*(one(c) for c in self.clients if c.host)))

    async def tuner_total(self) -> int:
        """Tuners on the devices that answer right now."""
        return sum(d.tuners or 0 for d in await self._discoveries())

    async def _discoveries(self) -> list[DeviceState]:
        return [
            DeviceState(d.id, d.host, d.port, d.online, d.name, d.info, d.tuners)
            for d in await self.snapshot(with_free=False)
        ]

    # ── lineup ────────────────────────────────────────────────────────────────

    async def lineup(self) -> list[dict]:
        """Union of the devices' lineups by GuideNumber, in number order (device order with one device).

        The first device carrying a channel supplies its name and flags. Each channel gets `_sources`
        [(device id, stream URL, device reachable)] in device order, and `_available`. A device that is down
        still contributes its last known channels (marked unavailable). Raises DeviceError when no device answers."""
        clients = [c for c in self.clients if c.host]
        if not clients:
            raise DeviceError("No HDHomeRun configured — set it in Settings or HDHOMERUN_HOST")

        async def one(client: HDHomeRunClient) -> tuple[list[dict], bool]:
            did = device_id(client)
            if await self._discover(client) is None:
                return self._last_lineup.get(did, []), False
            try:
                lineup = await client.lineup()
            except DeviceError as exc:
                self._mark(did, exc)
                return self._last_lineup.get(did, []), False
            self._mark(did, None)
            self._last_lineup[did] = lineup
            return lineup, True

        results = await asyncio.gather(*(one(c) for c in clients))
        if not any(ok for _lineup, ok in results):
            errors = [self._errors.get(device_id(c)) for c in clients]
            raise DeviceError(next((e for e in errors if e), "No HDHomeRun is reachable"))
        merged: dict[str, dict] = {}
        for client, (lineup, ok) in zip(clients, results):
            did = device_id(client)
            for ch in lineup:
                num = str(ch.get("GuideNumber"))
                entry = merged.setdefault(num, {**ch, "_sources": [], "_available": False})
                if all(s[0] != did for s in entry["_sources"]):
                    entry["_sources"].append((did, ch.get("URL"), ok))
                    entry["_available"] = entry["_available"] or (ok and bool(ch.get("URL")))
        channels = list(merged.values())
        if len(clients) > 1:
            channels.sort(key=lambda c: _number_key(str(c.get("GuideNumber"))))
        return channels

    async def find_channel(self, guide_number: str) -> dict | None:
        for ch in await self.lineup():
            if str(ch.get("GuideNumber")) == guide_number:
                return ch
        return None

    async def candidates(self, channel: dict, reserved: dict[str, int] | None = None) -> list[tuple[str, str]]:
        """Devices to try for a new stream of `channel`, best first: [(device id, URL)].

        Most free tuners first (as the device itself reports them, minus streams we just started that aren't
        counted yet). On a tie the device carrying fewer channels goes first (so channels only the other device
        has stay playable), then device order. Devices that are down are left out."""
        reserved = reserved or {}
        live = [(did, url) for did, url, ok in channel.get("_sources", []) if ok and url]

        async def free(did: str) -> int | None:
            client = self.get(did)
            if client is None or await self._discover(client) is None:
                return None  # went offline since the lineup was read
            client._cache.pop("tuners_free", None)  # a stale count would send two starts to the same device
            n = await client.tuners_free()
            return (1 if n is None else n) - reserved.get(did, 0)  # unknown: assume something is free

        frees = await asyncio.gather(*(free(did) for did, _ in live))
        carried = [len(self._last_lineup.get(did, [])) for did, _ in live]
        order = sorted((i for i in range(len(live)) if frees[i] is not None), key=lambda i: (-frees[i], carried[i], i))
        return [(live[i][0], str(live[i][1])) for i in order]

    # ── tuners, guide ─────────────────────────────────────────────────────────

    async def tuners(self, only: str | None = None) -> list[dict]:
        """Tuner status of every device (or one), each entry tagged with its device id."""
        clients = [c for c in self.clients if c.host and (only is None or device_id(c) == only)]
        if not clients:
            raise DeviceError("No HDHomeRun configured")

        async def one(client: HDHomeRunClient) -> list[dict] | DeviceError:
            did = device_id(client)
            if self._down_until.get(did, 0) > time.monotonic():
                return DeviceError(self._errors.get(did, "offline"))
            try:
                return [{**t, "device": did} for t in await client.tuners()]
            except DeviceError as exc:
                self._mark(did, exc)
                return exc

        results = await asyncio.gather(*(one(c) for c in clients))
        good = [r for r in results if isinstance(r, list)]
        if not good:
            raise next(r for r in results if isinstance(r, DeviceError))
        return [t for r in good for t in r]

    async def tuners_free(self) -> int | None:
        """Idle tuners summed over the devices that report; None when none does."""
        known = [n for n in await asyncio.gather(*(c.tuners_free() for c in self.clients if c.host)) if n is not None]
        return sum(known) if known else None

    async def guide(self, start: int | None = None) -> dict:
        """Guides of all devices merged by GuideNumber. Never raises."""
        clients = [c for c in self.clients if c.host]
        if len(clients) == 1:
            return await clients[0].guide(start)
        if not clients:
            return {"guide": [], "unavailable": True, "reason": "No HDHomeRun configured"}
        results = await asyncio.gather(*(c.guide(start) for c in await self._up(clients)))
        good = [r for r in results if not r.get("unavailable")]
        if not good:
            return results[0] if results else {"guide": [], "unavailable": True, "reason": "No HDHomeRun is reachable"}
        return {"guide": merge_guides([r.get("guide", []) for r in good])}

    async def guide_range(self, hours: int = 24) -> list[dict]:
        clients = [c for c in self.clients if c.host]
        if len(clients) == 1:
            return await clients[0].guide_range(hours=hours)
        lists = await asyncio.gather(*(c.guide_range(hours=hours) for c in await self._up(clients)))
        return merge_guides(list(lists))


def merge_guides(guides: list[list[dict]]) -> list[dict]:
    """Merge per-device guide lists by GuideNumber: first device's channel info wins, programmes are
    de-duplicated by StartTime."""
    merged: dict[str, dict] = {}
    for guide in guides:
        for ch in guide:
            num = str(ch.get("GuideNumber"))
            entry = merged.get(num)
            if entry is None:
                merged[num] = {**ch, "Guide": list(ch.get("Guide") or [])}
                continue
            seen = {p.get("StartTime") for p in entry["Guide"]}
            entry["Guide"].extend(p for p in ch.get("Guide") or [] if p.get("StartTime") not in seen)
    for ch in merged.values():
        ch["Guide"].sort(key=lambda p: p.get("StartTime", 0))
    return sorted(merged.values(), key=lambda c: _number_key(str(c.get("GuideNumber"))))
