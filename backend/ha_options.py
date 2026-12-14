"""Home Assistant app options (/data/options.json), parsed without importing the rest of the backend.

`config` calls this at import time: the options become defaults for the matching environment variables, so a value
that is really set in the environment still wins and everything downstream (locked Settings fields, limits, links)
treats the two the same way.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import MutableMapping
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("tunerdeck")

QUALITIES = ("low", "medium", "high")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
MAX_TUNERS_CEILING = 32


@dataclass
class HaOptions:
    hdhomerun_host: str | None = None  # comma-separated list, as HDHOMERUN_HOST
    max_tuners: int | None = None
    default_quality: str | None = None
    ha_admins: list[str] = field(default_factory=list)  # lower-case Home Assistant usernames
    public_url: str | None = None
    log_level: str | None = None


def options_path(environ: MutableMapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    return Path(env.get("HA_OPTIONS_PATH") or Path(env.get("DATA_DIR", "/data")) / "options.json")


def is_ha_mode(environ: MutableMapping[str, str] | None = None) -> bool:
    """Running as a Home Assistant app: an options file exists, or the Supervisor/HA_ADDON markers are set."""
    env = os.environ if environ is None else environ
    return bool(env.get("HA_ADDON") or env.get("SUPERVISOR_TOKEN")) or options_path(env).is_file()


def _text(value) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def parse_options(raw) -> HaOptions:
    """Tolerant parse: a missing or invalid value is ignored (with a warning), never fatal."""
    opts = HaOptions()
    if not isinstance(raw, dict):
        return opts

    host = raw.get("hdhomerun_host")
    if isinstance(host, list):
        host = ",".join(str(h) for h in host)
    if isinstance(host, str):
        hosts = [h.strip() for h in host.split(",") if h.strip()]
        opts.hdhomerun_host = ",".join(hosts) or None
    elif host not in (None, ""):
        logger.warning("Home Assistant option hdhomerun_host ignored: expected text")

    cap = raw.get("max_tuners")
    if cap not in (None, "", 0):
        try:
            n = int(cap) if not isinstance(cap, bool) else -1
        except (TypeError, ValueError):
            n = -1
        if 1 <= n <= MAX_TUNERS_CEILING:
            opts.max_tuners = n
        else:
            logger.warning("Home Assistant option max_tuners ignored: %r (use 1-%d)", cap, MAX_TUNERS_CEILING)

    quality = _text(raw.get("default_quality"))
    if quality:
        if quality.lower() in QUALITIES:
            opts.default_quality = quality.lower()
        else:
            logger.warning("Home Assistant option default_quality ignored: %r", quality)

    admins = raw.get("ha_admins")
    if isinstance(admins, str):
        admins = admins.split(",")
    if isinstance(admins, list):
        opts.ha_admins = sorted({str(a).strip().lower() for a in admins if str(a).strip()})
    elif admins not in (None, ""):
        logger.warning("Home Assistant option ha_admins ignored: expected a list of usernames")

    url = _text(raw.get("public_url"))
    if url:
        if url.lower().startswith(("http://", "https://")):
            opts.public_url = url.rstrip("/")
        else:
            logger.warning("Home Assistant option public_url ignored: must start with http:// or https://")

    level = _text(raw.get("log_level"))
    if level:
        level = level.upper()
        if level == "WARN":
            level = "WARNING"
        if level in LOG_LEVELS:
            opts.log_level = level
        else:
            logger.warning("Home Assistant option log_level ignored: %r", level)
    return opts


def load_options(path: Path) -> HaOptions:
    try:
        return parse_options(json.loads(path.read_text()))
    except FileNotFoundError:
        return HaOptions()
    except (OSError, ValueError) as exc:
        logger.warning("Could not read Home Assistant options %s: %s", path, exc)
        return HaOptions()


def apply_to_environ(opts: HaOptions, environ: MutableMapping[str, str]) -> None:
    """Fill the matching environment variables unless they are already set (the environment always wins)."""
    wanted = {
        "HDHOMERUN_HOST": opts.hdhomerun_host,
        "MAX_STREAMS": str(opts.max_tuners) if opts.max_tuners else None,
        "DEFAULT_QUALITY": opts.default_quality,
        "PUBLIC_URL": opts.public_url,
        "LOG_LEVEL": opts.log_level,
    }
    for name, value in wanted.items():
        if value and not environ.get(name, "").strip():
            environ[name] = value
