"""Effective device/stream settings: env var > database > default."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config
from backend.models import Setting

QUALITIES = ("low", "medium", "high")
MAX_DEVICES = 16

_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def parse_endpoint(entry: str, default_port: int = 80) -> tuple[str, int] | None:
    """ "host", "host:port" -> (host, port); None when it isn't a usable address."""
    entry = entry.strip()
    entry = re.sub(r"^https?://", "", entry).rstrip("/")
    host, sep, port = entry.partition(":")
    if not host or not _HOST_RE.match(host):
        return None
    if not sep:
        return host, default_port
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        return None
    return host, int(port)


def endpoint_id(host: str, port: int) -> str:
    """Stable id of a device: "host", or "host:port" when the port isn't 80."""
    return host if port == 80 else f"{host}:{port}"


def parse_hosts(raw: str | list[str] | None) -> list[str]:
    """A comma-separated string (or list) of host[:port] -> cleaned, de-duplicated entries (invalid ones dropped)."""
    items = raw.split(",") if isinstance(raw, str) else list(raw or [])
    out: list[str] = []
    for item in items:
        ep = parse_endpoint(str(item))
        if ep is None:
            continue
        entry = re.sub(r"^https?://", "", str(item).strip()).rstrip("/")
        if entry not in out:
            out.append(entry)
    return out[:MAX_DEVICES]


def default_port() -> int:
    """Port for entries written without one (HDHOMERUN_PORT, else 80)."""
    return config.ENV_HDHOMERUN_PORT or 80


@dataclass
class AppSettings:
    # Device entries as written, "host" or "host:port".
    hdhomerun_hosts: list[str]
    # The first device's address (compatibility with single-device clients).
    hdhomerun_host: str
    hdhomerun_port: int
    # Optional overall cap on tuners TunerDeck uses (default: no cap).
    max_streams: int
    default_quality: str
    # Names of fields pinned by environment variables (read-only in the UI).
    locked: list[str]

    def as_dict(self) -> dict:
        return asdict(self)

    def endpoints(self) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        for entry in self.hdhomerun_hosts:
            ep = parse_endpoint(entry, default_port())
            if ep and ep not in out:
                out.append(ep)
        return out


_DEFAULTS = {
    "hdhomerun_hosts": [],
    "max_streams": config.STREAM_LIMIT_CEILING,
    "default_quality": "medium",
}


def _clamp_streams(n: int) -> int:
    return max(1, min(config.STREAM_LIMIT_CEILING, n))


def _env_overrides() -> dict:
    env: dict = {}
    if config.ENV_HDHOMERUN_HOST is not None:
        env["hdhomerun_hosts"] = parse_hosts(config.ENV_HDHOMERUN_HOST)
    if config.ENV_HDHOMERUN_PORT is not None:
        env["hdhomerun_port"] = config.ENV_HDHOMERUN_PORT
    if config.ENV_MAX_STREAMS is not None:
        env["max_streams"] = config.ENV_MAX_STREAMS
    if config.ENV_DEFAULT_QUALITY in QUALITIES:
        env["default_quality"] = config.ENV_DEFAULT_QUALITY
    return env


def _stored_hosts(raw: str) -> list[str]:
    try:
        data = json.loads(raw)
    except ValueError:
        return parse_hosts(raw)
    return parse_hosts(data) if isinstance(data, list) else []


async def load_settings(db: AsyncSession) -> AppSettings:
    rows = (await db.execute(select(Setting).where(Setting.key.in_(_DEFAULTS.keys())))).scalars().all()
    stored = {r.key: r.value for r in rows if r.value is not None}
    env = _env_overrides()

    hosts = env["hdhomerun_hosts"] if "hdhomerun_hosts" in env else _stored_hosts(stored.get("hdhomerun_hosts", "[]"))
    try:
        max_streams = int(env.get("max_streams", stored.get("max_streams", _DEFAULTS["max_streams"])))
    except ValueError:
        max_streams = _DEFAULTS["max_streams"]
    quality = env.get("default_quality", stored.get("default_quality", "medium"))
    locked = [k for k in env if k != "hdhomerun_hosts"]
    if "hdhomerun_hosts" in env:
        locked += ["hdhomerun_hosts", "hdhomerun_host"]  # the second is the single-host name older clients know
    settings = AppSettings(
        hdhomerun_hosts=hosts,
        hdhomerun_host="",
        hdhomerun_port=default_port(),
        max_streams=_clamp_streams(max_streams),
        default_quality=quality if quality in QUALITIES else "medium",
        locked=sorted(locked),
    )
    if endpoints := settings.endpoints():
        settings.hdhomerun_host, settings.hdhomerun_port = endpoints[0]
    return settings


async def save_settings(db: AsyncSession, updates: dict) -> AppSettings:
    env = _env_overrides()
    updates = dict(updates)
    # Older clients send one host (+ port): that is a one-device list.
    if "hdhomerun_host" in updates:
        host = str(updates.pop("hdhomerun_host") or "").strip()
        port = updates.pop("hdhomerun_port", None)
        if "hdhomerun_hosts" not in updates:
            entry = host if not port or int(port) == default_port() or ":" in host else f"{host}:{port}"
            updates["hdhomerun_hosts"] = [entry] if host else []
    else:
        updates.pop("hdhomerun_port", None)
    for key, value in updates.items():
        if key not in _DEFAULTS or key in env or value is None:
            continue
        if key == "hdhomerun_hosts":
            value = json.dumps(parse_hosts(value))
        elif key == "max_streams":
            value = _clamp_streams(int(value))
        elif key == "default_quality" and value not in QUALITIES:
            continue
        row = await db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=str(value)))
        else:
            row.value = str(value)
    await db.commit()
    return await load_settings(db)
