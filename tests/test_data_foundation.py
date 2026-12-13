"""Schema versions, automatic pre-upgrade backups, backup/restore, upgrade from v0.1.0.

Anything that needs a fresh `backend.config` (DATA_DIR, secret) runs in a subprocess.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile

import pytest
from pathlib import Path

from backend import config, database
from tests.conftest import login

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures"


def _env(data_dir: Path, **extra) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("JWT_SECRET", "DATABASE_PATH", "ADMIN_PASSWORD")}
    env.update(DATA_DIR=str(data_dir), HLS_DIR=str(data_dir / "hls"), LOG_LEVEL="WARNING", PORT="1", **extra)
    return env


def _py(data_dir: Path, code: str, **extra) -> str:
    r = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=_env(data_dir, **extra), capture_output=True, text=True, timeout=120
    )
    assert r.returncode == 0, r.stderr
    lines = r.stdout.strip().splitlines()
    return lines[-1] if lines else ""


def _cli(data_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "backend.cli", *args],
        cwd=ROOT,
        env=_env(data_dir),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _user_version(db: Path) -> int:
    con = sqlite3.connect(db)
    try:
        return con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def _backups(data_dir: Path) -> list[Path]:
    return sorted((data_dir / "backups").glob("pre-upgrade-*")) if (data_dir / "backups").exists() else []


BOOT = "import asyncio; from backend.database import init_db; asyncio.run(init_db())"


def test_fresh_db_is_latest_and_not_backed_up(tmp_path):
    _py(tmp_path, BOOT)
    assert _user_version(tmp_path / "tunerdeck.db") == database.LATEST_SCHEMA >= 1
    assert _backups(tmp_path) == []


def test_upgrade_from_v0_1_0(tmp_path):
    shutil.copy(FIXTURES / "v0.1.0.db", tmp_path / "tunerdeck.db")
    shutil.copy(FIXTURES / "v0.1.0.jwt_secret", tmp_path / ".jwt_secret")
    cols = {r[1] for r in sqlite3.connect(tmp_path / "tunerdeck.db").execute("PRAGMA table_info(users)")}
    assert "playlist_key" not in cols and _user_version(tmp_path / "tunerdeck.db") == 0

    script = """
import asyncio, json, httpx
from backend.database import init_db
from backend.main import app, bootstrap_admin
async def main():
    await init_db(); await bootstrap_admin()
    out = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "oldadminpw1"})
        out["admin"] = r.status_code
        r = await c.post("/api/auth/login", json={"username": "viewer1", "password": "viewerpw12"})
        out["viewer"] = r.status_code
        out["favorites"] = r.json()["user"]["favorites"]
        out["playlist"] = (await c.get("/api/playlists/info")).status_code
    print(json.dumps(out))
asyncio.run(main())
"""
    out = json.loads(_py(tmp_path, script))
    assert out["admin"] == 200 and out["viewer"] == 200
    assert out["favorites"] == ["2.1", "7.1"]

    db = tmp_path / "tunerdeck.db"
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(users)")}
    assert "playlist_key" in cols
    assert _user_version(db) == database.LATEST_SCHEMA
    folders = _backups(tmp_path)
    assert len(folders) == 1 and folders[0].name.startswith("pre-upgrade-0-")
    assert (folders[0] / ".jwt_secret").read_text() == (FIXTURES / "v0.1.0.jwt_secret").read_text()
    assert _user_version(folders[0] / "tunerdeck.db") == 0  # the backup is the pre-migration state

    # Second start: nothing pending, so no new backup.
    _py(tmp_path, BOOT)
    assert len(_backups(tmp_path)) == 1


def test_only_newest_five_backups_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "x.db"))
    con = sqlite3.connect(tmp_path / "x.db")
    con.execute("CREATE TABLE t (a)")
    con.commit()
    con.close()
    made = [database.pre_upgrade_backup(0).name for _ in range(8)]
    left = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert left == sorted(made)[-5:]


def test_prune_orders_by_time_not_schema_number(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "x.db"))
    con = sqlite3.connect(tmp_path / "x.db")
    con.execute("CREATE TABLE t (a)")
    con.commit()
    con.close()
    root = tmp_path / "backups"
    # Older backups at schemas 9, 8, 7, 6, 5 and a newer one at schema 10 (as after restore + re-upgrade).
    for i, n in enumerate([9, 8, 7, 6, 5]):
        (root / f"pre-upgrade-{n}-2026010{i + 1}T000000000000Z").mkdir(parents=True)
    newest = database.pre_upgrade_backup(10)
    left = sorted(p.name for p in root.iterdir())
    assert len(left) == 5
    assert newest.name in left
    assert not any(n.startswith("pre-upgrade-9-") for n in left)  # the oldest went, not the newest
    # Restore-then-upgrade: a lower schema number taken later must also survive.
    latest = database.pre_upgrade_backup(9)
    assert latest.name in {p.name for p in root.iterdir()}
    assert newest.name in {p.name for p in root.iterdir()}


def test_pre_upgrade_db_copy_is_private(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "x.db"))
    sqlite3.connect(tmp_path / "x.db").close()
    folder = database.pre_upgrade_backup(0)
    assert (folder / "tunerdeck.db").stat().st_mode & 0o777 == 0o600


@pytest.mark.asyncio
async def test_backup_endpoint_admin_only(client):
    assert (await login(client)).status_code == 200
    r = await client.get("/api/system/backup")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    assert ".zip" in r.headers["content-disposition"]
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert "tunerdeck.db" in zf.namelist()
    if (Path(config.DATA_DIR) / ".jwt_secret").exists():
        assert ".jwt_secret" in zf.namelist()

    r = await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    assert r.status_code in (200, 201)
    await client.post("/api/auth/logout")
    assert (await login(client, "kid", "cartoons")).status_code == 200
    assert (await client.get("/api/system/backup")).status_code == 403
    await client.post("/api/auth/logout")
    assert (await client.get("/api/system/backup")).status_code == 401


def test_backup_restore_round_trip_keeps_sessions_valid(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    make = """
import asyncio
from sqlalchemy import select
from backend.database import init_db, AsyncSessionLocal
from backend.main import bootstrap_admin
from backend.models import User
from backend import auth
async def main():
    await init_db(); await bootstrap_admin()
    async with AsyncSessionLocal() as db:
        u = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        print(auth.create_access_token(u))
asyncio.run(main())
"""
    token = _py(a, make, ADMIN_PASSWORD="roundtrip-pw1")
    zip_path = tmp_path / "out" / "mine.zip"
    r = _cli(a, "backup", str(zip_path))
    assert r.returncode == 0, r.stdout + r.stderr
    with zipfile.ZipFile(zip_path) as zf:
        assert {"tunerdeck.db", ".jwt_secret"} <= set(zf.namelist())

    # default location: DATA_DIR/backups/
    assert _cli(a, "backup").returncode == 0
    assert list((a / "backups").glob("tunerdeck-backup-*.zip"))

    r = _cli(b, "restore", str(zip_path))
    assert r.returncode == 0, r.stdout + r.stderr
    check = f"""
import asyncio, httpx
from backend.main import app
from backend import auth
print(auth.decode_token({token!r})["sub"])
"""
    assert _py(b, check) == "admin"
    login_script = """
import asyncio, httpx
from backend.database import init_db
from backend.main import app
async def main():
    await init_db()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        print((await c.post("/api/auth/login", json={"username": "admin", "password": "roundtrip-pw1"})).status_code)
asyncio.run(main())
"""
    assert _py(b, login_script) == "200"

    # Restoring again over existing data leaves a safety backup; garbage is refused.
    assert _cli(b, "restore", str(zip_path)).returncode == 0
    assert list((b / "backups").glob("pre-restore-*.zip"))
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"nope")
    assert _cli(b, "restore", str(bad)).returncode == 1
