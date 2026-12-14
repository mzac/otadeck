"""Backup and restore: a zip with the database and the login secret."""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from backend import config
from backend.database import backup_database

DB_NAME = "otadeck.db"
LEGACY_DB_NAME = "tunerdeck.db"  # backups made before the rename to OTADeck
SECRET_NAME = ".jwt_secret"


def _secret_path() -> Path:
    return Path(config.DATA_DIR) / SECRET_NAME


def timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def default_name() -> str:
    return f"otadeck-backup-{timestamp()}.zip"


def create_backup(dest: Path) -> Path:
    """Write a zip with a consistent copy of the database and .jwt_secret."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / DB_NAME
        backup_database(snap)
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snap, DB_NAME)
            if _secret_path().exists():
                zf.write(_secret_path(), SECRET_NAME)
    os.chmod(dest, 0o600)  # contains the login secret
    return dest


def restore_backup(src: Path) -> Path:
    """Replace the database and secret with the ones in `src`. Returns the safety backup's path
    (or None when there was nothing to save). The server must not be running."""
    with zipfile.ZipFile(src) as zf:
        names = set(zf.namelist())
        member = DB_NAME if DB_NAME in names else LEGACY_DB_NAME if LEGACY_DB_NAME in names else None
        if member is None:
            raise ValueError(f"not an OTADeck backup (no {DB_NAME} inside)")
        with tempfile.TemporaryDirectory() as tmp:
            zf.extract(member, tmp)
            con = sqlite3.connect(Path(tmp) / member)
            try:
                ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            finally:
                con.close()
            if not ok:
                raise ValueError("the database in this backup is damaged")
            db = Path(config.DATABASE_PATH)
            safety = None
            if db.exists():
                safety = create_backup(Path(config.DATA_DIR) / "backups" / f"pre-restore-{timestamp()}.zip")
            db.parent.mkdir(parents=True, exist_ok=True)
            for suffix in ("-wal", "-shm"):
                Path(str(db) + suffix).unlink(missing_ok=True)
            shutil.copyfile(Path(tmp) / member, db)
        if SECRET_NAME in names:
            sp = _secret_path()
            sp.write_bytes(zf.read(SECRET_NAME))
            sp.chmod(0o600)
    return safety
