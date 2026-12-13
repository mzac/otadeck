"""Thin async client for the HDHomeRun local HTTP API and the SiliconDust guide.

Local device endpoints (all plain HTTP, no auth):
    /discover.json        device info + DeviceAuth token for the guide
    /lineup.json          channel list with per-channel stream URLs
    /lineup_status.json   scan state
    /status.json          live tuner status (signal, channel, client IP)
    /lineup.post?scan=start   start a channel scan

Guide: https://api.hdhomerun.com/api/guide?DeviceAuth=...[&Start=unix]
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import httpx

from backend import config

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(8.0, connect=4.0)


class DeviceError(Exception):
    """The HDHomeRun could not be reached or returned garbage."""


_CACHE_MAX_ENTRIES = 200
_GUIDE_PAST = 86400
_GUIDE_FUTURE = 14 * 86400


@dataclass
class _CacheEntry:
    value: object
    expires: float


@dataclass
class HDHomeRunClient:
    host: str
    port: int = 80
    # Injected in tests (httpx.MockTransport).
    transport: httpx.AsyncBaseTransport | None = None
    _cache: dict[str, _CacheEntry] = field(default_factory=dict)
    _was_scanning: bool = False

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}" if self.port != 80 else f"http://{self.host}"

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=_TIMEOUT, transport=self.transport)

    def _cached(self, key: str) -> object | None:
        entry = self._cache.get(key)
        if entry and entry.expires > time.monotonic():
            return entry.value
        return None

    def _store(self, key: str, value: object, ttl: float) -> None:
        now = time.monotonic()
        for k in [k for k, e in self._cache.items() if e.expires <= now]:
            del self._cache[k]
        self._cache[key] = _CacheEntry(value, now + ttl)
        while len(self._cache) > _CACHE_MAX_ENTRIES:
            del self._cache[next(iter(self._cache))]  # oldest inserted

    async def _get_json(self, path: str) -> object:
        if not self.host:
            raise DeviceError("No HDHomeRun configured — set it in Settings or HDHOMERUN_HOST")
        try:
            async with self._client() as client:
                resp = await client.get(f"{self.base_url}{path}")
                resp.raise_for_status()
                return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise DeviceError(f"HDHomeRun at {self.host} unreachable: {exc}") from exc

    # ── Device ────────────────────────────────────────────────────────────────

    async def discover(self, use_cache: bool = True) -> dict:
        if use_cache and (hit := self._cached("discover")) is not None:
            return hit  # type: ignore[return-value]
        data = await self._get_json("/discover.json")
        if not isinstance(data, dict):
            raise DeviceError("Unexpected /discover.json response")
        self._store("discover", data, 30)
        return data

    async def lineup(self, use_cache: bool = True) -> list[dict]:
        if use_cache and (hit := self._cached("lineup")) is not None:
            return hit  # type: ignore[return-value]
        data = await self._get_json("/lineup.json")
        channels = [c for c in data if isinstance(c, dict)] if isinstance(data, list) else []
        self._store("lineup", channels, 60)
        return channels

    async def find_channel(self, guide_number: str) -> dict | None:
        for ch in await self.lineup():
            if str(ch.get("GuideNumber")) == guide_number:
                return ch
        return None

    async def lineup_status(self) -> dict:
        data = await self._get_json("/lineup_status.json")
        status = data if isinstance(data, dict) else {}
        # The channel list changes during a scan: drop the cached lineup while it
        # runs, and once more when it finishes so the final list is fetched.
        scanning = bool(status.get("ScanInProgress"))
        if scanning or self._was_scanning:
            self._cache.pop("lineup", None)
        self._was_scanning = scanning
        return status

    async def tuners(self) -> list[dict]:
        data = await self._get_json("/status.json")
        out: list[dict] = []
        if not isinstance(data, list):
            return out
        for item in data:
            res = str(item.get("Resource", ""))
            if not res.startswith("tuner"):
                continue
            try:
                num = int(res[5:])
            except ValueError:
                num = len(out)
            out.append({"number": num, **item})
        return out

    async def tuners_free(self) -> int | None:
        """Tuners the device reports as idle (TVs and other apps count as busy), or None if unknown.

        Cached for a few seconds: the header polls this."""
        if (hit := self._cached("tuners_free")) is not None:
            return hit[0]  # type: ignore[index]
        try:
            tuners = await self.tuners()
        except DeviceError:
            tuners = []
        free = sum(1 for t in tuners if set(t) <= {"Resource", "number"}) if tuners else None
        self._store("tuners_free", [free], 3)
        return free

    async def start_scan(self) -> None:
        if not self.host:
            raise DeviceError("No HDHomeRun configured")
        status = await self.lineup_status()
        source = status.get("Source") or (status.get("SourceList") or ["Antenna"])[0]
        try:
            async with self._client() as client:
                resp = await client.post(f"{self.base_url}/lineup.post", params={"scan": "start", "source": source})
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise DeviceError(f"Scan failed: {exc}") from exc
        self._cache.pop("lineup", None)

    async def install_firmware(self) -> None:
        """Same as the device page's "Install and Reboot" button. The tuner
        reboots: every stream, including other apps', stops for about a minute."""
        if not self.host:
            raise DeviceError("No HDHomeRun configured")
        try:
            async with self._client() as client:
                resp = await client.post(f"{self.base_url}/system.post", params={"upgrade": "install"})
                resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise DeviceError(f"Firmware install failed: {exc}") from exc
        self._cache.clear()

    # ── Guide ─────────────────────────────────────────────────────────────────

    async def guide(self, start: int | None = None) -> dict:
        """Return {"guide": [...]} or {"guide": [], "unavailable": True, "reason": ...}.

        Never raises — a cloud outage must not break live TV.
        Responses are cached per 30-minute bucket of `start`.
        """
        if start:
            now = int(time.time())
            start = max(now - _GUIDE_PAST, min(now + _GUIDE_FUTURE, start))
        bucket = (start // 1800) if start else 0
        key = f"guide:{bucket}"
        if (hit := self._cached(key)) is not None:
            return hit  # type: ignore[return-value]

        try:
            info = await self.discover()
        except DeviceError as exc:
            return {"guide": [], "unavailable": True, "reason": str(exc)}
        device_auth = info.get("DeviceAuth")
        if not device_auth:
            return {"guide": [], "unavailable": True, "reason": "Device did not provide a DeviceAuth token"}

        params = {"DeviceAuth": device_auth}
        if start:
            params["Start"] = str(start)
        try:
            async with self._client() as client:
                resp = await client.get(config.GUIDE_URL, params=params)
            if resp.status_code != 200:
                return {"guide": [], "unavailable": True, "reason": f"Guide service returned {resp.status_code}"}
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Guide fetch failed: %s", exc)
            return {"guide": [], "unavailable": True, "reason": "Guide service unreachable"}

        result = {"guide": data if isinstance(data, list) else []}
        self._store(key, result, config.GUIDE_CACHE_SECONDS)
        return result

    async def guide_range(self, hours: int = 24, max_requests: int = 8) -> list[dict]:
        """Guide covering roughly the next `hours`, merged from several calls.

        SiliconDust returns a few hours per request; follow it forward from the
        latest end time. Used for the XMLTV export. Never raises.
        """
        first = await self.guide()
        channels: dict[str, dict] = {}
        for ch in first.get("guide", []):
            channels[str(ch.get("GuideNumber"))] = {**ch, "Guide": list(ch.get("Guide") or [])}
        target = int(time.time()) + hours * 3600
        for _ in range(max_requests - 1):
            ends = [p.get("EndTime", 0) for ch in channels.values() for p in ch["Guide"]]
            latest = max(ends, default=0)
            if not latest or latest >= target:
                break
            more = await self.guide(start=latest - 1800)
            added = 0
            for ch in more.get("guide", []):
                existing = channels.get(str(ch.get("GuideNumber")))
                if existing is None:
                    continue
                seen = {p.get("StartTime") for p in existing["Guide"]}
                fresh = [p for p in ch.get("Guide") or [] if p.get("StartTime") not in seen]
                existing["Guide"].extend(fresh)
                added += len(fresh)
            if not added:
                break
        for ch in channels.values():
            ch["Guide"].sort(key=lambda p: p.get("StartTime", 0))
        return list(channels.values())


async def cloud_discover(transport: httpx.AsyncBaseTransport | None = None) -> list[dict]:
    """Ask SiliconDust which HDHomeRun devices share this public IP.

    Works from inside Docker/Kubernetes where UDP broadcast discovery can't.
    """
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=transport) as client:
            resp = await client.get("https://api.hdhomerun.com/discover")
            resp.raise_for_status()
            data = resp.json()
    except (httpx.HTTPError, ValueError):
        return []
    devices = []
    for d in data if isinstance(data, list) else []:
        if d.get("DeviceID") and d.get("LocalIP"):
            devices.append({"DeviceID": d["DeviceID"], "LocalIP": d["LocalIP"], "BaseURL": d.get("BaseURL")})
    return devices
