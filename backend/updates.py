"""Is a newer OTADeck release out on GitHub? Cached, and never raises."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

import httpx

from backend import config

logger = logging.getLogger(__name__)

CHECK_INTERVAL = 6 * 3600
_SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)")


def parse_version(value: str) -> tuple[int, int, int] | None:
    """'v0.2.1' / '0.2.1' / '0.2.1-rc1' → (0, 2, 1); 'dev' → None."""
    m = _SEMVER.match(value.strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def is_newer(latest: str, current: str) -> bool:
    lv, cv = parse_version(latest), parse_version(current)
    return lv is not None and cv is not None and lv > cv


@dataclass
class UpdateChecker:
    repo: str = config.UPDATE_CHECK_REPO
    enabled: bool = config.UPDATE_CHECK
    transport: httpx.AsyncBaseTransport | None = None
    _latest: dict | None = None
    _checked_at: float = field(default=0.0)

    async def latest_release(self) -> dict | None:
        if not self.enabled:
            return None
        if self._checked_at and time.monotonic() - self._checked_at < CHECK_INTERVAL:
            return self._latest
        self._checked_at = time.monotonic()  # also rate-limits retries after a failure
        try:
            async with httpx.AsyncClient(timeout=6.0, transport=self.transport, follow_redirects=True) as client:
                resp = await client.get(
                    f"https://api.github.com/repos/{self.repo}/releases/latest",
                    headers={"Accept": "application/vnd.github+json", "User-Agent": "OTADeck"},
                )
            if resp.status_code != 200:
                return self._latest
            data = resp.json()
            self._latest = {
                "version": str(data.get("tag_name", "")),
                "name": data.get("name") or data.get("tag_name"),
                "url": data.get("html_url"),
                "published_at": data.get("published_at"),
            }
        except (httpx.HTTPError, ValueError) as exc:
            logger.debug("Release check failed: %s", exc)
        return self._latest

    async def status(self, current: str) -> dict:
        latest = await self.latest_release()
        return {
            "version": current,
            "release_build": parse_version(current) is not None,
            "check_enabled": self.enabled,
            "latest": latest,
            "update_available": bool(latest and is_newer(latest["version"], current)),
        }
