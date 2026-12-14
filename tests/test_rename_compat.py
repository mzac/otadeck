"""Upgrades from TunerDeck (0.1.0): the product was renamed to OTADeck; existing installs must keep working."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import zipfile

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend import backup, config, configio, database, twofactor
from backend.updates import UpdateChecker


def _hkdf(label: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=label).derive(config.JWT_SECRET.encode())


def test_key_derivation_labels_unchanged():
    # Existing 2FA secrets and recovery codes were made with these exact labels.
    token = twofactor.encrypt_secret("JBSWY3DPEHPK3PXP")
    from cryptography.fernet import Fernet

    assert (
        Fernet(base64.urlsafe_b64encode(_hkdf(b"tunerdeck-totp-secret-v1"))).decrypt(token.encode())
        == b"JBSWY3DPEHPK3PXP"
    )
    expected = hmac.new(_hkdf(b"tunerdeck-recovery-code-v1"), b"abcdefghij", hashlib.sha256).hexdigest()
    assert twofactor.hash_recovery("abcde-fghij") == expected


def test_legacy_database_is_renamed(tmp_path):
    for suffix in ("", "-wal", "-shm"):
        (tmp_path / f"tunerdeck.db{suffix}").write_bytes(b"x" + suffix.encode())
    assert database.migrate_legacy_db(tmp_path / "otadeck.db") is True
    assert (tmp_path / "otadeck.db").read_bytes() == b"x"
    assert (tmp_path / "otadeck.db-wal").read_bytes() == b"x-wal"
    assert not (tmp_path / "tunerdeck.db").exists()


def test_legacy_database_not_renamed_when_new_exists_or_absent(tmp_path):
    assert database.migrate_legacy_db(tmp_path / "otadeck.db") is False
    (tmp_path / "tunerdeck.db").write_bytes(b"old")
    (tmp_path / "otadeck.db").write_bytes(b"new")
    assert database.migrate_legacy_db(tmp_path / "otadeck.db") is False
    assert (tmp_path / "tunerdeck.db").read_bytes() == b"old" and (tmp_path / "otadeck.db").read_bytes() == b"new"


def test_default_names_are_new():
    assert backup.default_name().startswith("otadeck-backup-")
    assert config.DATABASE_PATH.endswith("otadeck.db") or "DATABASE_PATH" in __import__("os").environ


def test_restore_accepts_legacy_backup(tmp_path, monkeypatch):
    src = tmp_path / "tunerdeck.db"
    con = sqlite3.connect(src)
    con.execute("CREATE TABLE t (a)")
    con.commit()
    con.close()
    z = tmp_path / "tunerdeck-backup-20260101T000000Z.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(src, "tunerdeck.db")
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "DATABASE_PATH", str(data / "otadeck.db"))
    backup.restore_backup(z)
    assert sqlite3.connect(data / "otadeck.db").execute("SELECT count(*) FROM t").fetchone() == (0,)


def test_restore_rejects_zip_without_db(tmp_path):
    z = tmp_path / "x.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("other", "1")
    with pytest.raises(ValueError):
        backup.restore_backup(z)


def test_config_import_accepts_legacy_format():
    data = configio._validate({"format": "tunerdeck-config", "version": 1, "users": [], "settings": {}})
    assert data["format"] == "tunerdeck-config"
    with pytest.raises(configio.ConfigError):
        configio._validate({"format": "other"})


def test_version_env_fallback(monkeypatch):
    import importlib

    monkeypatch.delenv("OTADECK_VERSION", raising=False)
    monkeypatch.setenv("TUNERDECK_VERSION", "v0.1.0")
    try:
        assert importlib.reload(config).VERSION == "v0.1.0"
        monkeypatch.setenv("OTADECK_VERSION", "v1.0.0")
        assert importlib.reload(config).VERSION == "v1.0.0"
    finally:
        monkeypatch.delenv("TUNERDECK_VERSION", raising=False)
        monkeypatch.delenv("OTADECK_VERSION", raising=False)
        importlib.reload(config)


@pytest.mark.asyncio
async def test_update_check_follows_redirect():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/repos/mzac/tunerdeck/releases/latest":
            return httpx.Response(
                301, headers={"Location": "https://api.github.com/repos/mzac/otadeck/releases/latest"}
            )
        return httpx.Response(200, json={"tag_name": "v1.0.0", "html_url": "https://x/y"})

    c = UpdateChecker(repo="mzac/tunerdeck", enabled=True, transport=httpx.MockTransport(handler))
    assert (await c.latest_release())["version"] == "v1.0.0"
    assert config.UPDATE_CHECK_REPO == "mzac/otadeck"
