from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

# Configure the app for tests *before* anything imports backend.config.
_TMP = Path(tempfile.mkdtemp(prefix="tunerdeck-test-"))
os.environ.update(
    {
        "DATA_DIR": str(_TMP),
        "DATABASE_PATH": str(_TMP / "test.db"),
        "HLS_DIR": str(_TMP / "hls"),
        "JWT_SECRET": "test-secret-that-is-long-enough-for-hs256",
        "LOG_LEVEL": "WARNING",
    }
)
for var in ("HDHOMERUN_HOST", "HDHOMERUN_PORT", "MAX_STREAMS", "DEFAULT_QUALITY", "ADMIN_PASSWORD"):
    os.environ.pop(var, None)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import pytest_asyncio  # noqa: E402

from backend import auth as auth_mod  # noqa: E402
from backend.database import Base, engine  # noqa: E402
from backend.hdhomerun.streams import StreamManager  # noqa: E402
from backend.main import app, bootstrap_admin  # noqa: E402
from tests.fake_upstream import FakeUpstream  # noqa: E402

FAKE_FFMPEG = Path(__file__).parent / "fake_ffmpeg.sh"


@pytest.fixture
def upstream() -> FakeUpstream:
    return FakeUpstream()


@pytest_asyncio.fixture
async def client(tmp_path, upstream):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await bootstrap_admin()
    auth_mod._failures.clear()
    auth_mod._user_failures.clear()
    auth_mod._guest_logins.clear()
    app.state.pool = None
    app.state.streams = StreamManager(
        hls_root=tmp_path / "hls", ffmpeg=str(FAKE_FFMPEG), idle_timeout=30, transport=upstream.transport
    )
    app.state.streams.linger = 0.3
    app.state.streams.retry_delays = (0.05, 0.05)
    app.state.streams.hls_root.mkdir(parents=True)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await app.state.streams.shutdown()


async def login(c: httpx.AsyncClient, username: str = "admin", password: str = "admin") -> httpx.Response:
    return await c.post("/api/auth/login", json={"username": username, "password": password})


@pytest.fixture
def anyio_backend():
    return "asyncio"
