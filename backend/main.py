from __future__ import annotations

import logging
import os
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import config
from backend import homeassistant as ha
from backend import proxy as proxy_mod
from backend.security import SecurityMiddleware
from backend.api import auth as auth_api
from backend.api import oidc as oidc_api
from backend.api import playlists as playlists_api
from backend.api.auth import DEFAULT_LOGIN_KEY
from backend.api import settings as settings_api
from backend.api import events as events_api
from backend.api import streams as streams_api
from backend.api import system as system_api
from backend.api import tv as tv_api
from backend.api import twofactor as twofactor_api
from backend.api import users as users_api
from backend.auth import hash_password
from backend.database import AsyncSessionLocal, LEGACY_DB_RENAMED, init_db
from backend.hdhomerun.streams import StreamManager
from backend.models import Setting, User

logging.basicConfig(level=config.LOG_LEVEL, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for _noisy in ("aiosqlite", "sqlalchemy", "httpx", "httpcore"):
    # At DEBUG (and for SQLAlchemy already at INFO) these log every SQL statement with its parameters
    # (playlist keys, password hashes); httpx logs request URLs, which carry the DeviceAuth token.
    # They stay quiet whatever LOG_LEVEL is.
    logging.getLogger(_noisy).setLevel(max(logging.WARNING, logging.getLogger().level))
logger = logging.getLogger("otadeck")
if LEGACY_DB_RENAMED:
    logger.info(
        "Renamed the old database %s to %s (OTADeck was called TunerDeck before)",
        config.LEGACY_DB_NAME,
        Path(config.DATABASE_PATH).name,
    )


class _RedactPlaylistKeys(logging.Filter):
    """Keep secrets in URLs out of the access log: playlist keys (they grant access) and the single sign-on
    callback's `code`/`state`."""

    _pattern = re.compile(r"(/m3u/)[^/\s?]+")
    _query = re.compile(r"([?&](?:code|state|session_state)=)[^&\s]+")

    def redact(self, text: str) -> str:
        return self._query.sub(r"\1***", self._pattern.sub(r"\1***", text))

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.redact(a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactPlaylistKeys())

STATIC_DIR = Path(os.getenv("STATIC_DIR", Path(__file__).parent.parent / "static"))


async def bootstrap_admin() -> None:
    """Create the first admin account on an empty database."""
    async with AsyncSessionLocal() as db:
        if await db.scalar(select(func.count()).select_from(User)):
            return
        password = config.ADMIN_PASSWORD or "admin"
        db.add(
            User(
                username=config.ADMIN_USERNAME,
                hashed_password=hash_password(password),
                role="admin",
                must_change_password=not config.ADMIN_PASSWORD,
            )
        )
        if not config.ADMIN_PASSWORD:
            # Lets the login page show the first-run credentials until changed.
            db.add(Setting(key=DEFAULT_LOGIN_KEY, value=config.ADMIN_USERNAME))
        await db.commit()
        if config.ADMIN_PASSWORD:
            logger.info("Created admin account '%s' from ADMIN_PASSWORD", config.ADMIN_USERNAME)
        else:
            logger.warning(
                "Created default account %s/admin — you'll be asked to change it on first login", config.ADMIN_USERNAME
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await bootstrap_admin()
    ffmpeg = shutil.which(config.FFMPEG_PATH) or config.FFMPEG_PATH
    app.state.streams = StreamManager(
        hls_root=config.HLS_DIR,
        ffmpeg=ffmpeg,
        idle_timeout=config.STREAM_IDLE_TIMEOUT,
        preset=os.getenv("FFMPEG_PRESET", "veryfast"),
        max_transcodes=config.MAX_TRANSCODES,
        threads=config.FFMPEG_THREADS,
    )
    app.state.streams.start_reaper()
    if config.HA_MODE:
        logger.info("Home Assistant app mode (admins: %s)", ", ".join(config.HA_ADMINS) or "none listed")
    logger.info("OTADeck %s started", config.VERSION)
    yield
    await app.state.streams.shutdown()
    logger.info("OTADeck stopped")


app = FastAPI(
    title="OTADeck",
    version=config.VERSION,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

proxy_mod.install(app, config.TRUSTED_PROXIES)
app.add_middleware(ha.IngressMiddleware)
app.add_middleware(SecurityMiddleware)  # outermost: cross-site check, body size limit, security headers

for r in (
    auth_api.router,
    twofactor_api.router,
    oidc_api.router,
    users_api.router,
    settings_api.router,
    tv_api.router,
    streams_api.router,
    events_api.router,
    playlists_api.api_router,
    playlists_api.public_router,
    system_api.router,
    system_api.time_router,
):
    app.include_router(r)


@app.get("/health", tags=["health"])
async def health():
    """Liveness/readiness probe. Does not touch the HDHomeRun."""
    return {"status": "ok", "version": config.VERSION}


if (STATIC_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.exception_handler(StarletteHTTPException)
async def spa_fallback(request: Request, exc: StarletteHTTPException):
    """Serve the React app for unknown non-API paths; JSON errors for the API."""
    if exc.status_code == 404 and not request.url.path.startswith(("/api/", "/m3u/")):
        candidate = (STATIC_DIR / request.url.path.lstrip("/")).resolve()
        if candidate.is_file() and STATIC_DIR.resolve() in candidate.parents:
            return FileResponse(candidate)
        index = STATIC_DIR / "index.html"
        if index.exists():
            return HTMLResponse(
                ha.render_index(index.read_text(encoding="utf-8"), ha.current_prefix.get()),
                headers={"Cache-Control": "no-cache"},
            )
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))
