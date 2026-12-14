"""Runtime configuration, read once from environment variables.

Everything has a sensible default so `docker run` with no env vars works.
Device settings (host, max streams, quality) can also be changed from the
admin UI; an environment variable, when set, always wins and locks the
corresponding field in the UI.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from backend import ha_options


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# ── Home Assistant app ────────────────────────────────────────────────────────
# Options from /data/options.json become defaults for the matching environment variables (the environment wins),
# so they are also locked in Settings like any env-pinned value. Read once: the app restarts on option changes.
HA_MODE = ha_options.is_ha_mode()
HA_OPTIONS = ha_options.load_options(ha_options.options_path()) if HA_MODE else ha_options.HaOptions()
ha_options.apply_to_environ(HA_OPTIONS, os.environ)
# Home Assistant usernames that become OTADeck admins.
HA_ADMINS: list[str] = HA_OPTIONS.ha_admins
# The Supervisor's ingress proxy: the only peer whose X-Remote-User-* / X-Ingress-Path headers are believed.
HA_INGRESS_PEERS: tuple[str, ...] = tuple(
    p.strip() for p in os.getenv("HA_INGRESS_PEER", "172.30.32.2").split(",") if p.strip()
)

# TUNERDECK_VERSION: legacy name, for upgrades from 0.1.0
VERSION = os.getenv("OTADECK_VERSION") or os.getenv("TUNERDECK_VERSION") or "dev"

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
DATABASE_PATH = os.getenv("DATABASE_PATH", str(DATA_DIR / "otadeck.db"))
# Legacy database file name (before the rename to OTADeck); database.py renames it on first start.
LEGACY_DB_NAME = "tunerdeck.db"

# HLS segments are written here — tmpfs/emptyDir is ideal.
HLS_DIR = Path(os.getenv("HLS_DIR", "/tmp/otadeck-hls"))

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# ── Auth ──────────────────────────────────────────────────────────────────────
JWT_EXPIRE_HOURS = _int("SESSION_HOURS", 24 * 7)
COOKIE_SECURE = _bool("COOKIE_SECURE", False)
# Guest sessions ("Watch as guest") end after this many hours, whatever SESSION_HOURS says.
GUEST_SESSION_HOURS = 12
# "Watch as guest" sign-ins allowed per client IP per hour.
GUEST_LOGINS_PER_HOUR = 10
# Reverse proxies (IPs/CIDRs, comma-separated) whose X-Forwarded-For is believed.
# Empty = trust none, so clients can't spoof their IP for the login throttle.
TRUSTED_PROXIES = os.getenv("TRUSTED_PROXIES", "")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
# When set, the first-run admin gets this password and no forced change.
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")


def _load_jwt_secret() -> str:
    """JWT_SECRET env var, else a random secret persisted in DATA_DIR.

    Persisting means sessions survive restarts without the user having to
    generate a secret by hand — one less thing to configure.
    """
    env = os.getenv("JWT_SECRET", "")
    if env:
        return env
    path = DATA_DIR / ".jwt_secret"
    try:
        if path.exists():
            return path.read_text().strip()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        value = secrets.token_hex(32)
        path.write_text(value)
        path.chmod(0o600)
        return value
    except OSError:
        # Read-only filesystem etc. — fall back to an ephemeral secret.
        return secrets.token_hex(32)


JWT_SECRET = _load_jwt_secret()

# ── Device / streaming (env overrides — None means "use DB / default") ───────
ENV_HDHOMERUN_HOST: str | None = os.getenv("HDHOMERUN_HOST") or None
ENV_HDHOMERUN_PORT: int | None = int(os.environ["HDHOMERUN_PORT"]) if os.getenv("HDHOMERUN_PORT") else None
ENV_MAX_STREAMS: int | None = int(os.environ["MAX_STREAMS"]) if os.getenv("MAX_STREAMS") else None
ENV_DEFAULT_QUALITY: str | None = os.getenv("DEFAULT_QUALITY") or None
# Pins "Watch as guest" on or off (locks the switch in Settings → Users). Unset = the admin decides.
ENV_GUEST_ACCESS: bool | None = _bool("GUEST_ACCESS") if os.getenv("GUEST_ACCESS", "").strip() else None

# Hard ceiling for the optional "Max tuners OTADeck may use" cap. It is also the default, i.e. no cap: the
# real limit is the total tuner count of the reachable HDHomeRun devices. (The UI shows at most 4 tiles at once.)
STREAM_LIMIT_CEILING = 32

# Most ffmpeg transcodes (shared HLS encoders + transcoded M3U streams) running at once.
# 0 = unlimited. Each one uses roughly one CPU core and ~150-250 MB of RAM.
# Concurrent ffmpeg transcodes. Unset or "auto" = one per tuner (follows the tuner limit); 0 = unlimited.
_mt = os.getenv("MAX_TRANSCODES", "").strip().lower()
MAX_TRANSCODES: int | None = None if _mt in ("", "auto") else max(0, int(_mt))
# Threads per x264 encode, so one transcode can't take every core.
FFMPEG_THREADS = max(1, _int("FFMPEG_THREADS", 2))

# Seconds without a playlist request before a stream is considered abandoned.
STREAM_IDLE_TIMEOUT = _int("STREAM_IDLE_TIMEOUT", 30)

FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")

# Base URL written into M3U playlists, e.g. https://tv.example.com — needed only
# when the address players use differs from the one you open OTADeck on.
PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")

# SiliconDust cloud guide endpoint — overridable for testing / the fake device.
GUIDE_URL = os.getenv("GUIDE_URL", "https://api.hdhomerun.com/api/guide")
GUIDE_CACHE_SECONDS = _int("GUIDE_CACHE_SECONDS", 900)

# Check GitHub for a newer OTADeck release (shown to admins). Set to false
# to keep the server from contacting GitHub.
UPDATE_CHECK = _bool("UPDATE_CHECK", True)
UPDATE_CHECK_REPO = os.getenv("UPDATE_CHECK_REPO", "mzac/otadeck")

# ── Single sign-on (OpenID Connect) ───────────────────────────────────────────
# Env values pin the matching field in Settings → Sign-in (locked in the UI). Unset or empty = the admin decides.
_OIDC_ENV = {
    "issuer": "OIDC_ISSUER",
    "client_id": "OIDC_CLIENT_ID",
    "client_secret": "OIDC_CLIENT_SECRET",
    "scopes": "OIDC_SCOPES",
    "button_label": "OIDC_BUTTON_LABEL",
    "auto_create": "OIDC_AUTO_CREATE",
    "default_role": "OIDC_DEFAULT_ROLE",
    "admin_groups": "OIDC_ADMIN_GROUPS",
    "allowed_groups": "OIDC_ALLOWED_GROUPS",
    "username_claim": "OIDC_USERNAME_CLAIM",
    "groups_claim": "OIDC_GROUPS_CLAIM",
}
ENV_OIDC: dict[str, str] = {k: v for k, name in _OIDC_ENV.items() if (v := os.getenv(name, "").strip())}
# Break-glass: always show the password form on the sign-in page, even if an admin chose to hide it.
LOCAL_LOGIN = _bool("LOCAL_LOGIN")
