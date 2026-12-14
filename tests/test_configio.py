from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from backend import config
from backend.database import AsyncSessionLocal
from backend.models import OidcIdentity, Setting, User
from tests.conftest import login

pytestmark = pytest.mark.asyncio


async def _setup(client):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    await client.put("/api/settings", json={"hdhomerun_hosts": ["10.0.0.5"], "default_quality": "high"})
    async with AsyncSessionLocal() as db:
        kid = (await db.execute(select(User).where(User.username == "kid"))).scalar_one()
        kid.preferences = json.dumps({"favorites": ["5.1"], "theme": "dark"})
        kid.playlist_key = "PLAYLISTKEY123"
        kid.totp_secret = "TOTPSECRETXYZ"
        kid.recovery_codes = '["RECOVERYHASH"]'
        db.add(OidcIdentity(issuer="https://sso", subject="abc", user_id=kid.id))
        db.add(Setting(key="oidc_client_secret", value="CLIENTSECRET99"))
        db.add(Setting(key="oidc_issuer", value="https://sso"))
        await db.commit()


async def _export(client, hashes=False):
    r = await client.get("/api/system/config/export", params={"include_password_hashes": hashes})
    assert r.status_code == 200
    return r.text, r.json()


async def test_export_content_and_no_secrets(client):
    await _setup(client)
    text, data = await _export(client)
    assert data["format"] == "tunerdeck-config" and data["version"] == 1 and data["app_version"]
    assert data["settings"]["app"]["hdhomerun_hosts"] == ["10.0.0.5"]
    kid = next(u for u in data["users"] if u["username"] == "kid")
    assert kid["favorites"] == ["5.1"] and kid["preferences"] == {"theme": "dark"}
    assert kid["oidc_identities"] == [{"issuer": "https://sso", "subject": "abc"}]
    assert "password_hash" not in kid
    for secret in (config.JWT_SECRET, "PLAYLISTKEY123", "CLIENTSECRET99", "TOTPSECRETXYZ", "RECOVERYHASH", "$2b$"):
        assert secret not in text
    text2, data2 = await _export(client, hashes=True)
    assert all(u["password_hash"].startswith("$2") for u in data2["users"])
    for secret in (config.JWT_SECRET, "PLAYLISTKEY123", "CLIENTSECRET99", "TOTPSECRETXYZ", "RECOVERYHASH"):
        assert secret not in text2


async def test_export_admin_only(client):
    await _setup(client)
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    assert (await client.get("/api/system/config/export")).status_code == 403
    r = await client.post("/api/system/config/import/preview", json={"config": {}})
    assert r.status_code == 403


async def _body(data, mode="merge", overwrite=False):
    return {"config": data, "mode": mode, "overwrite_users": overwrite}


async def test_merge_restores_and_preview(client):
    await _setup(client)
    _, data = await _export(client, hashes=True)
    await client.put("/api/settings", json={"default_quality": "low"})
    kid_id = next(u["id"] for u in (await client.get("/api/users")).json()["users"] if u["username"] == "kid")
    await client.delete(f"/api/users/{kid_id}")
    prev = (await client.post("/api/system/config/import/preview", json=await _body(data))).json()
    assert prev["users"]["add"] == ["kid"] and prev["users"]["protected"] == ["admin"]
    assert any(c["key"] == "default_quality" and c["to"] == "high" for c in prev["settings"]["change"])
    assert prev["users"]["new_without_password"] == [] and prev["can_apply"]
    r = await client.post("/api/system/config/import", json=await _body(data))
    assert r.status_code == 200
    body = r.json()
    assert body["added"] == ["kid"] and body["new_passwords"] == [] and body["backup"].startswith("pre-import-")
    assert (Path(config.DATA_DIR) / "backups" / body["backup"]).exists()
    assert (await client.get("/api/settings")).json()["default_quality"] == "high"
    client.cookies.clear()
    assert (await login(client, "kid", "cartoons")).status_code == 200  # hash restored
    me = (await client.get("/api/auth/me")).json()
    assert me["favorites"] == ["5.1"]


async def test_no_hash_gets_one_time_password(client):
    await _setup(client)
    _, data = await _export(client)
    kid_id = next(u["id"] for u in (await client.get("/api/users")).json()["users"] if u["username"] == "kid")
    await client.delete(f"/api/users/{kid_id}")
    body = (await client.post("/api/system/config/import", json=await _body(data))).json()
    pw = body["new_passwords"][0]
    assert pw["username"] == "kid" and len(pw["password"]) >= 8
    client.cookies.clear()
    r = await login(client, "kid", pw["password"])
    assert r.status_code == 200
    assert (await client.get("/api/auth/me")).json()["must_change_password"] is True


async def test_merge_keeps_existing_unless_overwrite(client):
    await _setup(client)
    _, data = await _export(client)
    kid_id = next(u["id"] for u in (await client.get("/api/users")).json()["users"] if u["username"] == "kid")
    await client.put(f"/api/users/{kid_id}", json={"role": "admin"})
    plan = (await client.post("/api/system/config/import/preview", json=await _body(data))).json()
    assert "kid" in plan["users"]["keep"] and plan["users"]["update"] == []
    plan = (await client.post("/api/system/config/import/preview", json=await _body(data, overwrite=True))).json()
    assert plan["users"]["update"] == ["kid"]
    await client.post("/api/system/config/import", json=await _body(data, overwrite=True))
    users = {u["username"]: u for u in (await client.get("/api/users")).json()["users"]}
    assert users["kid"]["role"] == "viewer"


async def test_replace_removes_others_but_not_importer(client):
    await _setup(client)
    _, data = await _export(client)
    data["users"] = [u for u in data["users"] if u["username"] == "kid"]  # admin isn't in the file
    await client.post("/api/users", json={"username": "extra", "password": "extrapass"})
    plan = (await client.post("/api/system/config/import/preview", json=await _body(data, "replace"))).json()
    assert plan["users"]["remove"] == ["extra"] and plan["users"]["protected"] == ["admin"]
    await client.post("/api/system/config/import", json=await _body(data, "replace"))
    names = {u["username"] for u in (await client.get("/api/users")).json()["users"]}
    assert names == {"admin", "kid"}


async def test_replace_never_leaves_no_admin(client):
    await _setup(client)
    _, data = await _export(client)
    async with AsyncSessionLocal() as db:
        from backend import configio

        admin = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        data["users"] = [u for u in data["users"] if u["username"] == "kid"]
        plan = await configio.make_plan(db, data, "replace", importer_id=None)  # CLI: no importer
        assert plan.users_remove == [] and "admin" in plan.users_protected and admin.role == "admin"


async def test_version_checks(client, monkeypatch):
    monkeypatch.setattr(config, "VERSION", "1.0.0")
    await login(client)
    _, data = await _export(client)
    data["version"] = 2
    prev = (await client.post("/api/system/config/import/preview", json=await _body(data))).json()
    assert prev["can_apply"] is False and "version" in prev["warnings"][0]
    assert (await client.post("/api/system/config/import", json=await _body(data))).status_code == 422
    data["version"], data["app_version"] = 1, "99.0.0"
    prev = (await client.post("/api/system/config/import/preview", json=await _body(data))).json()
    assert prev["can_apply"] and any("newer" in w for w in prev["warnings"])
    bad = await client.post("/api/system/config/import/preview", json=await _body({"hello": 1}))
    assert bad.status_code == 422


async def test_env_pinned_skipped(client, monkeypatch):
    await _setup(client)
    _, data = await _export(client)
    monkeypatch.setattr(config, "ENV_DEFAULT_QUALITY", "low")
    prev = (await client.post("/api/system/config/import/preview", json=await _body(data))).json()
    assert any(s["key"] == "default_quality" for s in prev["settings"]["skipped"])


async def test_cli_round_trip(client, tmp_path):
    await _setup(client)
    _, data = await _export(client, hashes=True)
    f = tmp_path / "cfg.json"
    f.write_text(json.dumps(data))
    env = {**os.environ, "DATA_DIR": str(tmp_path / "d"), "DATABASE_PATH": str(tmp_path / "d" / "fresh.db")}
    env.pop("ADMIN_PASSWORD", None)
    root = str(Path(__file__).resolve().parent.parent)

    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "backend.cli", *args], cwd=root, env=env, capture_output=True, text=True, timeout=60
        )

    r = run("import-config", str(f), "--mode", "replace", "--yes")
    assert r.returncode == 0, r.stdout + r.stderr
    out = tmp_path / "out.json"
    r = run("export-config", "--include-password-hashes", "-o", str(out))
    assert r.returncode == 0, r.stderr
    again = json.loads(out.read_text())
    strip = lambda d: [{k: v for k, v in u.items() if k != "created_at"} for u in d["users"]]  # noqa: E731
    assert strip(again) == strip(data)
    assert again["settings"] == data["settings"]
