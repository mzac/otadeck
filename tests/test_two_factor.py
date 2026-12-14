"""Two-factor sign-in (TOTP): setup, two-step login, recovery codes, throttling, admin reset, gate, CLI, upgrade."""

from __future__ import annotations

import sqlite3
import time

import pyotp
import pytest
from sqlalchemy import select

from backend import auth as auth_mod
from backend import twofactor
from backend.database import AsyncSessionLocal
from backend.models import User
from tests.conftest import login
from tests.test_data_foundation import _cli, _py, _user_version

pytestmark = pytest.mark.asyncio


def code(secret: str, offset: int = 0) -> str:
    return pyotp.TOTP(secret).at(time.time() + 30 * offset)


async def enable_2fa(client) -> tuple[str, list[str]]:
    """Signed-in admin turns 2FA on; returns (secret, recovery codes)."""
    r = await client.post("/api/auth/2fa/setup")
    assert r.status_code == 200
    secret = r.json()["secret"]
    # The previous step's code (still accepted) so the current one stays unused for the sign-in tests: the code
    # that turned two-factor on can't be replayed to sign in.
    r = await client.post("/api/auth/2fa/enable", json={"code": code(secret, -1)})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


async def step_one(client, username="admin", password="admin") -> str:
    r = await login(client, username, password)
    assert r.status_code == 200
    body = r.json()
    assert body["two_factor_required"] is True and "user" not in body
    assert (await client.get("/api/auth/me")).status_code == 401  # nothing signed in yet
    return body["ticket"]


async def step_two(client, ticket: str, value: str):
    return await client.post("/api/auth/login/2fa", json={"ticket": ticket, "code": value})


async def test_enable_flow(client):
    await login(client)
    r = await client.post("/api/auth/2fa/setup")
    data = r.json()
    assert data["otpauth_uri"].startswith("otpauth://totp/OTADeck:admin?")
    assert "issuer=OTADeck" in data["otpauth_uri"]
    assert data["qr_svg"].lstrip().startswith("<svg")
    secret = data["secret"]
    bad = await client.post("/api/auth/2fa/enable", json={"code": "000000" if code(secret) != "000000" else "111111"})
    assert bad.status_code == 400
    assert (await client.get("/api/auth/2fa")).json()["enabled"] is False
    r = await client.post("/api/auth/2fa/enable", json={"code": code(secret)})
    assert r.status_code == 200
    codes = r.json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    st = (await client.get("/api/auth/2fa")).json()
    assert st["enabled"] and st["recovery_codes_left"] == 10
    assert (await client.get("/api/users")).json()["users"][0]["two_factor"] is True
    assert (await client.get("/api/auth/me")).json()["two_factor"] is True
    assert (await client.post("/api/auth/2fa/setup")).status_code == 409  # already on


async def test_login_two_step_totp_and_replay(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    client.cookies.clear()
    ticket = await step_one(client)
    r = await step_two(client, ticket, code(secret))
    assert r.status_code == 200 and r.json()["user"]["username"] == "admin"
    assert (await client.get("/api/auth/me")).status_code == 200
    # Same code again (new ticket): replay is refused.
    client.cookies.clear()
    ticket2 = await step_one(client)
    assert (await step_two(client, ticket2, code(secret))).status_code == 401
    # The previous/next step still works (clock drift of one step) once it is newer than the used one.
    assert (await step_two(client, ticket2, code(secret, 1))).status_code == 200


async def test_totp_window_is_one_step(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    client.cookies.clear()
    ticket = await step_one(client)
    assert (await step_two(client, ticket, code(secret, 3))).status_code == 401
    assert (await step_two(client, ticket, code(secret, -3))).status_code == 401
    assert (await step_two(client, ticket, code(secret, -1))).status_code == 401  # used to turn it on: replay
    assert (await step_two(client, ticket, code(secret, 1))).status_code == 200


async def test_recovery_code_single_use(client):
    await login(client)
    secret, codes = await enable_2fa(client)
    client.cookies.clear()
    ticket = await step_one(client)
    r = await step_two(client, ticket, codes[0].upper().replace("-", " "))  # forgiving about case/spacing
    assert r.status_code == 200 and r.json()["recovery_codes_left"] == 9
    client.cookies.clear()
    ticket = await step_one(client)
    assert (await step_two(client, ticket, codes[0])).status_code == 401
    assert (await step_two(client, ticket, codes[1])).status_code == 200


async def test_ticket_single_use_expiry_and_forgery(client, monkeypatch):
    await login(client)
    secret, _ = await enable_2fa(client)
    client.cookies.clear()
    ticket = await step_one(client)
    assert (await step_two(client, ticket, code(secret))).status_code == 200
    client.cookies.clear()
    assert (await step_two(client, ticket, code(secret, 1))).status_code == 401  # ticket already used
    assert (await step_two(client, "garbage", code(secret, 1))).status_code == 401
    # A ticket is not a session.
    client.cookies.clear()
    ticket = await step_one(client)
    client.cookies.set(auth_mod.cookie_name(), ticket)
    assert (await client.get("/api/auth/me")).status_code == 401
    client.cookies.clear()
    # Expiry
    monkeypatch.setattr(twofactor, "TICKET_SECONDS", -5)
    ticket = await step_one(client)
    assert (await step_two(client, ticket, code(secret, 1))).status_code == 401


async def test_ticket_burns_after_too_many_wrong_codes(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    client.cookies.clear()
    ticket = await step_one(client)
    for _ in range(twofactor.MAX_TICKET_ATTEMPTS):
        assert (await step_two(client, ticket, "123456")).status_code == 401
    assert (await step_two(client, ticket, code(secret))).status_code == 401


async def test_throttle_on_code_step(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    client.cookies.clear()
    statuses = []
    for _ in range(12):
        # A new ticket each time: guessing can't be made free by restarting the login.
        r = await login(client)
        if r.status_code == 429:
            statuses.append(429)
            break
        statuses.append((await step_two(client, r.json()["ticket"], "123456")).status_code)
    assert 429 in statuses
    # even the right code is refused while throttled
    r = await login(client)
    assert r.status_code == 429


async def test_disable_needs_password_and_code(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    assert (
        await client.post("/api/auth/2fa/disable", json={"password": "nope", "code": code(secret)})
    ).status_code == 400
    assert (await client.post("/api/auth/2fa/disable", json={"password": "admin", "code": "000000"})).status_code == 400
    assert (await client.post("/api/auth/2fa/disable", json={"password": "admin"})).status_code == 422
    assert (await client.get("/api/auth/2fa")).json()["enabled"] is True
    r = await client.post("/api/auth/2fa/disable", json={"password": "admin", "code": code(secret)})
    assert r.status_code == 200
    assert (await client.get("/api/auth/2fa")).json()["enabled"] is False
    client.cookies.clear()
    assert "user" in (await login(client)).json()  # plain password sign-in again


async def test_regenerate_recovery_codes(client):
    await login(client)
    secret, old = await enable_2fa(client)
    assert (await client.post("/api/auth/2fa/recovery-codes", json={"code": "000000"})).status_code == 400
    r = await client.post("/api/auth/2fa/recovery-codes", json={"code": code(secret)})
    new = r.json()["recovery_codes"]
    assert len(new) == 10 and not set(new) & set(old)
    client.cookies.clear()
    ticket = await step_one(client)
    assert (await step_two(client, ticket, old[0])).status_code == 401
    assert (await step_two(client, ticket, new[0])).status_code == 200


async def test_secret_not_stored_in_plaintext(client):
    await login(client)
    secret, codes = await enable_2fa(client)
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        stored = (user.totp_secret, user.recovery_codes)
    assert secret not in stored[0] and twofactor.decrypt_secret(stored[0]) == secret
    assert all(c not in stored[1] and c.replace("-", "") not in stored[1] for c in codes)
    from backend.database import config

    raw = sqlite3.connect(config.DATABASE_PATH).execute("SELECT totp_secret, recovery_codes FROM users").fetchall()
    assert secret not in str(raw)


async def test_admin_reset_2fa(client):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    secret, _ = await enable_2fa(client)
    # a viewer cannot reset
    kid_id = (await client.get("/api/auth/me")).json()["id"]
    assert (await client.post(f"/api/users/{kid_id}/reset-2fa")).status_code == 403
    client.cookies.clear()
    await login(client)
    r = await client.post(f"/api/users/{kid_id}/reset-2fa")
    assert r.status_code == 200 and r.json()["two_factor"] is False
    client.cookies.clear()
    assert "user" in (await login(client, "kid", "cartoons")).json()


async def test_reset_own_2fa_needs_password_and_code(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    me = (await client.get("/api/auth/me")).json()["id"]
    assert (await client.post(f"/api/users/{me}/reset-2fa")).status_code == 422
    r = await client.post(f"/api/users/{me}/reset-2fa", json={"password": "admin", "code": "000000"})
    assert r.status_code == 400
    r = await client.post(f"/api/users/{me}/reset-2fa", json={"password": "admin", "code": code(secret)})
    assert r.status_code == 200 and r.json()["two_factor"] is False


async def require_then_drop_2fa(client):
    """Turn the requirement on (needs 2FA on the acting admin), then drop 2FA so the admin is gated."""
    secret, _ = await enable_2fa(client)
    r = await client.put("/api/settings", json={"require_2fa_admins": True})
    assert r.json()["require_2fa_admins"] is True
    me = (await client.get("/api/auth/me")).json()["id"]
    r = await client.post(f"/api/users/{me}/reset-2fa", json={"password": "admin", "code": code(secret, 1)})
    assert r.status_code == 200


async def test_require_2fa_refused_while_admin_has_none(client):
    await login(client)
    r = await client.put("/api/settings", json={"require_2fa_admins": True})
    assert r.status_code == 409
    assert (await client.put("/api/settings", json={"guest_access": False})).status_code == 200


async def test_require_2fa_for_admins_gate(client):
    await login(client)
    await client.post("/api/users", json={"username": "kid", "password": "cartoons", "role": "viewer"})
    await require_then_drop_2fa(client)
    me = (await client.get("/api/auth/me")).json()
    assert me["two_factor_setup_required"] is True
    # Gated: the app and admin pages are refused, setup stays open.
    assert (await client.get("/api/tv/channels")).status_code == 403
    assert (await client.get("/api/users")).status_code == 403
    assert (await client.get("/api/settings")).status_code == 403
    secret, _ = await enable_2fa(client)
    assert (await client.get("/api/auth/me")).json()["two_factor_setup_required"] is False
    assert (await client.get("/api/users")).status_code == 200
    # Viewers are unaffected, and so is view-as for an admin who is set up.
    client.cookies.clear()
    await login(client, "kid", "cartoons")
    assert (await client.get("/api/auth/me")).json()["two_factor_setup_required"] is False
    assert (await client.get("/api/settings")).status_code == 200
    assert "require_2fa_admins" not in (await client.get("/api/settings")).json()


async def test_gate_login_response_flags_setup(client):
    await login(client)
    await require_then_drop_2fa(client)
    client.cookies.clear()
    r = await login(client)
    assert r.json()["user"]["two_factor_setup_required"] is True


async def test_password_change_keeps_2fa_and_signs_out_others(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    other = client.cookies.get(auth_mod.cookie_name())
    r = await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "newpass99"})
    assert r.status_code == 200
    assert (await client.get("/api/auth/2fa")).json()["enabled"] is True
    client.cookies.set(auth_mod.cookie_name(), other)
    assert (await client.get("/api/auth/me")).status_code == 401
    client.cookies.clear()
    r = await login(client, "admin", "newpass99")
    assert r.json()["two_factor_required"] is True


async def test_ticket_dies_when_password_changes(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "newpass99"})
    c2_ticket = twofactor.create_ticket(
        type("U", (), {"username": "admin"})(), "stale-password-version"
    )  # a ticket from before the change
    client.cookies.clear()
    assert (await step_two(client, c2_ticket, code(secret, 1))).status_code == 401


async def test_cli_reset_2fa(tmp_path):
    script = """
import asyncio
from backend.database import init_db, AsyncSessionLocal
from backend.models import User
from backend import twofactor
from backend.auth import hash_password
async def main():
    await init_db()
    async with AsyncSessionLocal() as db:
        u = User(username="lost", hashed_password=hash_password("pw123456"), role="admin")
        u.totp_secret = twofactor.encrypt_secret(twofactor.new_secret()); u.totp_enabled = True
        u.recovery_codes = twofactor.encode_recovery(["aaaaa-bbbbb"])
        db.add(u); await db.commit()
asyncio.run(main())
"""
    _py(tmp_path, script)
    assert _cli(tmp_path, "reset-2fa", "nobody").returncode == 1
    r = _cli(tmp_path, "reset-2fa", "lost")
    assert r.returncode == 0, r.stderr
    row = (
        sqlite3.connect(tmp_path / "otadeck.db")
        .execute("SELECT totp_secret, totp_enabled, recovery_codes FROM users WHERE username='lost'")
        .fetchone()
    )
    assert row == (None, 0, None)


async def test_upgrade_from_schema_2(tmp_path):
    db = tmp_path / "otadeck.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64) NOT NULL UNIQUE,
            hashed_password VARCHAR(256) NOT NULL, role VARCHAR(32) NOT NULL, is_active BOOLEAN NOT NULL,
            must_change_password BOOLEAN NOT NULL, playlist_key VARCHAR(64), preferences TEXT,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE settings (key VARCHAR(128) PRIMARY KEY, value TEXT, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
        PRAGMA user_version = 2;
        """)
    con.execute(
        "INSERT INTO users (username, hashed_password, role, is_active, must_change_password) VALUES ('old','x','admin',1,0)"
    )
    con.commit()
    con.close()
    _py(tmp_path, "import asyncio; from backend.database import init_db; asyncio.run(init_db())")
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(users)")}
    assert {"totp_secret", "totp_enabled", "totp_last_step", "recovery_codes"} <= cols
    from backend import database

    assert _user_version(db) == database.LATEST_SCHEMA >= 3
    assert sqlite3.connect(db).execute("SELECT totp_enabled FROM users").fetchone() == (0,)
    folders = list((tmp_path / "backups").glob("pre-upgrade-2-*"))
    assert len(folders) == 1 and _user_version(folders[0] / "otadeck.db") == 2


async def test_gated_admin_with_forced_password_change_can_change_password(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    await client.put("/api/settings", json={"require_2fa_admins": True})
    r = await client.post("/api/users", json={"username": "bob", "password": "bobpass1", "role": "admin"})
    bob = r.json()["id"]
    assert (await client.put(f"/api/users/{bob}", json={"password": "temp1234"})).status_code == 200
    client.cookies.clear()
    r = await login(client, "bob", "temp1234")
    assert r.json()["user"]["must_change_password"] is True
    assert r.json()["user"]["two_factor_setup_required"] is True
    r = await client.put("/api/auth/password", json={"current_password": "temp1234", "new_password": "newpass99"})
    assert r.status_code == 200


async def test_qr_svg_has_namespace():
    assert 'xmlns="http://www.w3.org/2000/svg"' in twofactor.qr_svg("otpauth://totp/x?secret=AAAA")
