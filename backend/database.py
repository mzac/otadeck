from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
from datetime import datetime, timezone
from collections.abc import AsyncGenerator
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from backend import config

logger = logging.getLogger(__name__)


def migrate_legacy_db(db_path: Path, legacy_name: str = config.LEGACY_DB_NAME) -> bool:
    """Upgrade from TunerDeck: rename tunerdeck.db (and -wal/-shm) next to `db_path` to its new name.

    Only when the new file doesn't exist yet and the old one does. Returns True when it renamed."""
    legacy = db_path.with_name(legacy_name)
    if db_path.exists() or legacy == db_path or not legacy.exists():
        return False
    for suffix in ("", "-wal", "-shm"):
        old = Path(str(legacy) + suffix)
        if old.exists():
            old.rename(Path(str(db_path) + suffix))
    logger.info("Renamed the old database %s to %s (OTADeck was called TunerDeck before)", legacy, db_path)
    return True


Path(config.DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
migrate_legacy_db(Path(config.DATABASE_PATH))

DATABASE_URL = f"sqlite+aiosqlite:///{config.DATABASE_PATH}"

engine = create_async_engine(DATABASE_URL, echo=False, future=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def _m1_playlist_key(conn) -> None:
    """users.playlist_key (per-user playlist links)."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)").fetchall()}
    if "playlist_key" not in cols:
        conn.exec_driver_sql("ALTER TABLE users ADD COLUMN playlist_key VARCHAR(64)")
    conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_playlist_key ON users (playlist_key)")


def _m2_device_list(conn) -> None:
    """Settings hdhomerun_host + hdhomerun_port -> hdhomerun_hosts (a JSON list of "host[:port]")."""
    import json

    rows = dict(
        conn.exec_driver_sql(
            "SELECT key, value FROM settings WHERE key IN ('hdhomerun_host', 'hdhomerun_port', 'hdhomerun_hosts')"
        ).fetchall()
    )
    host = (rows.get("hdhomerun_host") or "").strip()
    port = (rows.get("hdhomerun_port") or "").strip()
    if host and "hdhomerun_hosts" not in rows:
        entry = f"{host}:{port}" if port.isdigit() and port != "80" and ":" not in host else host
        conn.exec_driver_sql(
            "INSERT INTO settings (key, value, updated_at) VALUES ('hdhomerun_hosts', ?, CURRENT_TIMESTAMP)",
            (json.dumps([entry]),),
        )
    conn.exec_driver_sql("DELETE FROM settings WHERE key IN ('hdhomerun_host', 'hdhomerun_port')")
    # The old Settings page saved max_streams=4 (the old ceiling, meaning "all tuners") with every save.
    # Now it is an overall cap, so drop that stale value rather than keep a hidden 4-tuner limit.
    conn.exec_driver_sql("DELETE FROM settings WHERE key = 'max_streams' AND CAST(value AS INTEGER) >= 4")


def _m3_two_factor(conn) -> None:
    """users.totp_secret / totp_enabled / totp_last_step / recovery_codes (two-factor sign-in)."""
    cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)").fetchall()}
    for name, ddl in (
        ("totp_secret", "TEXT"),
        ("totp_enabled", "BOOLEAN NOT NULL DEFAULT 0"),
        ("totp_last_step", "INTEGER NOT NULL DEFAULT 0"),
        ("recovery_codes", "TEXT"),
    ):
        if name not in cols:
            conn.exec_driver_sql(f"ALTER TABLE users ADD COLUMN {name} {ddl}")


def _m4_oidc_identities(conn) -> None:
    """oidc_identities (single sign-on: provider account -> user)."""
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS oidc_identities ("
        "id INTEGER NOT NULL PRIMARY KEY, "
        "issuer VARCHAR(512) NOT NULL, "
        "subject VARCHAR(256) NOT NULL, "
        "user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE, "
        "created_at DATETIME NOT NULL DEFAULT (CURRENT_TIMESTAMP), "
        "CONSTRAINT uq_oidc_issuer_subject UNIQUE (issuer, subject))"
    )
    conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_oidc_identities_user_id ON oidc_identities (user_id)")
    # foreign keys are off in SQLite, so clear any identity whose user is gone
    conn.exec_driver_sql("DELETE FROM oidc_identities WHERE user_id NOT IN (SELECT id FROM users)")


# Ordered; migration N is MIGRATIONS[N - 1]. Append only, never reorder. Each must be idempotent.
MIGRATIONS = [_m1_playlist_key, _m2_device_list, _m3_two_factor, _m4_oidc_identities]
LATEST_SCHEMA = len(MIGRATIONS)
KEEP_BACKUPS = 5


def _db_state(path: Path) -> tuple[bool, int]:
    """(existing database with tables?, PRAGMA user_version)."""
    if not path.exists():
        return False, 0
    con = sqlite3.connect(path)
    try:
        has_tables = con.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0] > 0
        return has_tables, con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()


def backup_database(dest: Path) -> None:
    """Consistent copy of the live database using SQLite's backup API."""
    src = sqlite3.connect(config.DATABASE_PATH)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def _backup_sort_key(p: Path) -> tuple[str, str]:
    """pre-upgrade-<schema>-<stamp> -> (stamp, name); folders with odd names sort oldest."""
    parts = p.name.split("-", 3)
    return (parts[3] if len(parts) == 4 else "", p.name)


def pre_upgrade_backup(from_version: int) -> Path:
    """Copy the database and login secret into DATA_DIR/backups/pre-upgrade-<schema>-<UTC time>/."""
    root = Path(config.DATA_DIR) / "backups"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = root / f"pre-upgrade-{from_version}-{stamp}"
    folder.mkdir(parents=True)
    backup_database(folder / "otadeck.db")
    (folder / "otadeck.db").chmod(0o600)
    secret = Path(config.DATA_DIR) / ".jwt_secret"
    if secret.exists():
        shutil.copy2(secret, folder / ".jwt_secret")
    # Newest last, by the UTC timestamp (not the schema number: "10" sorts before "9" as text).
    old = sorted((p for p in root.glob("pre-upgrade-*") if p.is_dir()), key=_backup_sort_key)
    for p in old[:-KEEP_BACKUPS]:
        shutil.rmtree(p, ignore_errors=True)
    logger.info("Database schema %s -> %s: backup saved in %s", from_version, LATEST_SCHEMA, folder)
    return folder


def _run_migrations(conn) -> None:
    version = conn.exec_driver_sql("PRAGMA user_version").fetchone()[0]
    for n in range(version + 1, LATEST_SCHEMA + 1):
        MIGRATIONS[n - 1](conn)
        conn.exec_driver_sql(f"PRAGMA user_version = {n}")


async def init_db() -> None:
    # Import models so they register with Base.metadata before create_all.
    from backend import models  # noqa: F401

    path = Path(config.DATABASE_PATH)
    existing, version = await asyncio.to_thread(_db_state, path)
    if existing and version < LATEST_SCHEMA:
        await asyncio.to_thread(pre_upgrade_backup, version)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if not existing:
            # Fresh database: create_all already built the latest layout.
            await conn.exec_driver_sql(f"PRAGMA user_version = {LATEST_SCHEMA}")
        else:
            await conn.run_sync(_run_migrations)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
