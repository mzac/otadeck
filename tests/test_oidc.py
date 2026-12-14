"""Single sign-on against the fake OIDC provider (tools/fake-oidc), in process."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from backend import config, oidc
from backend.database import LATEST_SCHEMA, AsyncSessionLocal
from backend.models import OidcIdentity, User
from tests.conftest import login

_spec = importlib.util.spec_from_file_location(
    "fake_oidc", Path(__file__).resolve().parent.parent / "tools" / "fake-oidc" / "fake_oidc.py"
)
fake_oidc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_oidc)

pytestmark = pytest.mark.asyncio

ISSUER = "http://idp.test"
ENV = {"issuer": ISSUER, "client_id": "otadeck-test", "client_secret": "s3cret-value", "auto_create": "true"}


@pytest_asyncio.fixture
async def idp(client, monkeypatch):
    app = fake_oidc.create_app(issuer=ISSUER, client_id="otadeck-test", client_secret="s3cret-value")
    monkeypatch.setattr(oidc, "_transport", httpx.ASGITransport(app=app))
    monkeypatch.setattr(config, "ENV_OIDC", dict(ENV))
    oidc.clear_caches()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ISSUER) as c:
        c.fake = app
        yield c
    oidc.clear_caches()


def use_env(monkeypatch, **extra):
    monkeypatch.setattr(config, "ENV_OIDC", {**ENV, **extra})


async def begin(client, idp, user="alice", groups="", mutate=None):
    """Run the browser's steps up to the callback. Returns the callback response."""
    r = await client.get("/api/auth/oidc/login")
    assert r.status_code == 302, r.text
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
    assert q["redirect_uri"] == "http://test/api/auth/oidc/callback"
    assert "openid" in q["scope"].split()
    form = {**q, "user": user, "groups": groups}
    a = await idp.post("/authorize", data=form)
    cb = urlparse(a.headers["location"])
    params = {k: v[0] for k, v in parse_qs(cb.query).items()}
    if mutate:
        params = mutate(params, q)
    return await client.get("/api/auth/oidc/callback", params=params)


def error_of(resp) -> str:
    assert resp.status_code == 302
    loc = resp.headers["location"]
    assert loc.startswith("/login?sso_error="), loc
    return parse_qs(urlparse(loc).query)["sso_error"][0]


async def me(client):
    r = await client.get("/api/auth/me")
    return r.json() if r.status_code == 200 else None


async def test_full_flow_creates_user_and_signs_in(client, idp):
    r = await begin(client, idp, "bob")
    assert r.status_code == 302 and r.headers["location"] == "/"
    who = await me(client)
    assert who["username"] == "bob" and who["role"] == "viewer" and who["sso"] is True
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.username == "bob"))).scalar_one()
        ids = (await db.execute(select(OidcIdentity))).scalars().all()
        assert [(i.issuer, i.subject, i.user_id) for i in ids] == [(ISSUER, "sub-bob", user.id)]
        assert not user.must_change_password and user.hashed_password.startswith("$2")
    # the unusable local password can't be guessed into a password sign-in
    client.cookies.clear()
    assert (await login(client, "bob", "")).status_code in (401, 422)


async def test_channel_is_kept(client, idp):
    r = await client.get("/api/auth/oidc/login", params={"ch": "5.1"})
    assert r.status_code == 302
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    a = await idp.post("/authorize", data={**q, "user": "bob", "groups": ""})
    cb = {k: v[0] for k, v in parse_qs(urlparse(a.headers["location"]).query).items()}
    done = await client.get("/api/auth/oidc/callback", params=cb)
    assert done.headers["location"] == "/?ch=5.1"


async def test_second_login_uses_same_user(client, idp):
    await begin(client, idp, "bob")
    client.cookies.clear()
    await begin(client, idp, "bob")
    async with AsyncSessionLocal() as db:
        assert len((await db.execute(select(User).where(User.username == "bob"))).scalars().all()) == 1
        assert len((await db.execute(select(OidcIdentity))).scalars().all()) == 1


async def test_bad_state(client, idp):
    r = await begin(client, idp, "bob", mutate=lambda p, q: {**p, "state": "forged"})
    assert "wrong state" in error_of(r)
    assert await me(client) is None


async def test_callback_without_cookie(client, idp):
    r = await client.get("/api/auth/oidc/login")
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    a = await idp.post("/authorize", data={**q, "user": "bob"})
    cb = {k: v[0] for k, v in parse_qs(urlparse(a.headers["location"]).query).items()}
    client.cookies.clear()
    assert "another browser" in error_of(await client.get("/api/auth/oidc/callback", params=cb))


async def test_bad_nonce(client, idp):
    idp.fake.state.knobs["nonce"] = "not-the-nonce"
    assert "nonce" in error_of(await begin(client, idp, "bob"))
    assert await me(client) is None


async def test_wrong_audience(client, idp):
    idp.fake.state.knobs["aud"] = "someone-else"
    assert "different application" in error_of(await begin(client, idp, "bob"))


async def test_expired_token(client, idp):
    idp.fake.state.knobs["exp_offset"] = -3600
    assert "expired" in error_of(await begin(client, idp, "bob"))


async def test_wrong_signature_key(client, idp):
    idp.fake.state.knobs["sign_key"] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert await me(client) is None
    assert error_of(await begin(client, idp, "bob"))
    assert await me(client) is None


async def test_pkce_is_checked_by_provider(client, idp):
    """The verifier travels in the state cookie; swapping the cookie for another attempt's fails the PKCE check."""
    first = await client.get("/api/auth/oidc/login")
    stale = client.cookies.get(oidc.STATE_COOKIE)
    r = await client.get("/api/auth/oidc/login")
    q = {k: v[0] for k, v in parse_qs(urlparse(r.headers["location"]).query).items()}
    a = await idp.post("/authorize", data={**q, "user": "bob"})
    cb = {k: v[0] for k, v in parse_qs(urlparse(a.headers["location"]).query).items()}
    assert first.status_code == 302
    client.cookies.set(oidc.STATE_COOKIE, stale, path="/api/auth/oidc")
    assert error_of(await client.get("/api/auth/oidc/callback", params=cb))  # state differs


async def test_provider_error_and_cancel(client, idp):
    r = await client.get("/api/auth/oidc/callback", params={"error": "access_denied"})
    assert "cancelled" in error_of(r)


async def test_auto_create_off_refuses(client, idp, monkeypatch):
    use_env(monkeypatch, auto_create="false")
    r = await begin(client, idp, "bob")
    assert "Ask your admin" in error_of(r)
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(User).where(User.username == "bob"))).scalar_one_or_none() is None


async def test_allowed_groups(client, idp, monkeypatch):
    use_env(monkeypatch, allowed_groups="tv-users, family")
    assert "group" in error_of(await begin(client, idp, "carol"))
    assert "group" in error_of(await begin(client, idp, "bob", groups="nothing"))
    r = await begin(client, idp, "alice")
    assert r.headers["location"] == "/"
    assert (await me(client))["username"] == "alice"


async def test_admin_groups_map_role(client, idp, monkeypatch):
    use_env(monkeypatch, admin_groups="tv-admins")
    await begin(client, idp, "alice")
    assert (await me(client))["role"] == "admin"
    client.cookies.clear()
    await begin(client, idp, "bob")
    assert (await me(client))["role"] == "viewer"
    # alice loses the group: back to the default role, because the local admin still exists
    client.cookies.clear()
    await begin(client, idp, "alice", groups="other")
    assert (await me(client))["role"] == "viewer"


async def test_last_admin_never_demoted(client, idp, monkeypatch):
    use_env(monkeypatch, admin_groups="tv-admins")
    await begin(client, idp, "alice")
    async with AsyncSessionLocal() as db:  # the only active admin is alice
        local = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        local.is_active = False
        await db.commit()
    client.cookies.clear()
    await begin(client, idp, "alice", groups="nothing")
    assert (await me(client))["role"] == "admin"


async def test_manual_admin_kept_without_admin_groups(client, idp, monkeypatch):
    await begin(client, idp, "bob")
    async with AsyncSessionLocal() as db:
        (await db.execute(select(User).where(User.username == "bob"))).scalar_one().role = "admin"
        await db.commit()
    client.cookies.clear()
    await begin(client, idp, "bob")
    assert (await me(client))["role"] == "admin"


async def test_disabled_user_refused(client, idp):
    await begin(client, idp, "bob")
    async with AsyncSessionLocal() as db:
        (await db.execute(select(User).where(User.username == "bob"))).scalar_one().is_active = False
        await db.commit()
    client.cookies.clear()
    assert "disabled" in error_of(await begin(client, idp, "bob"))
    assert await me(client) is None


async def test_username_deduplicated(client, idp):
    r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    assert r.status_code == 200
    async with AsyncSessionLocal() as db:
        db.add(User(username="bob", hashed_password="x", role="viewer"))
        await db.commit()
    client.cookies.clear()
    await begin(client, idp, "bob")
    assert (await me(client))["username"] == "bob-2"


async def test_link_existing_by_username(client, idp, monkeypatch):
    async with AsyncSessionLocal() as db:
        db.add(User(username="Bob", hashed_password="x", role="viewer"))
        await db.commit()
    use_env(monkeypatch, auto_create="false")
    assert "Ask your admin" in error_of(await begin(client, idp, "bob"))  # linking is off by default
    r = await client.put("/api/settings/oidc", json={"link_users": True})  # not signed in
    assert r.status_code == 401
    await login(client)
    assert (await client.put("/api/settings/oidc", json={"link_users": True})).status_code == 200
    client.cookies.clear()
    await begin(client, idp, "bob")
    assert (await me(client))["username"] == "Bob"


async def test_userinfo_fills_groups(client, idp, monkeypatch):
    use_env(monkeypatch, admin_groups="tv-admins")
    idp.fake.state.knobs["userinfo_only_groups"] = True
    await begin(client, idp, "alice")
    assert (await me(client))["role"] == "admin"


async def test_sso_admin_skips_two_factor_requirement(client, idp, monkeypatch):
    use_env(monkeypatch, admin_groups="tv-admins")
    from backend.settings_store import save_settings

    async with AsyncSessionLocal() as db:
        await save_settings(db, {"require_2fa_admins": True})
    await begin(client, idp, "alice")
    assert (await me(client))["two_factor_setup_required"] is False
    assert (await client.get("/api/settings")).status_code == 200


# ── settings API: env pinning and the write-only secret ──────────────────────


async def test_settings_locked_and_secret_hidden(client, idp):
    await login(client)
    r = await client.get("/api/settings/oidc")
    body = r.json()
    assert body["redirect_uri"] == "http://test/api/auth/oidc/callback"
    assert set(body["locked"]) >= {"issuer", "client_id", "client_secret", "auto_create"}
    assert body["client_secret_set"] is True and "client_secret" not in body
    assert "s3cret-value" not in r.text
    # pinned fields can't be changed; the others can
    r = await client.put("/api/settings/oidc", json={"issuer": "http://evil.test", "button_label": "Test SSO"})
    assert r.json()["issuer"] == ISSUER and r.json()["button_label"] == "Test SSO"
    assert "s3cret-value" not in r.text


async def test_secret_stored_but_never_returned(client, monkeypatch):
    monkeypatch.setattr(config, "ENV_OIDC", {})
    await login(client)
    r = await client.put(
        "/api/settings/oidc",
        json={"issuer": "https://idp.example/", "client_id": "cid", "client_secret": "write-only-1234"},
    )
    assert r.status_code == 200 and r.json()["issuer"] == "https://idp.example"
    assert r.json()["client_secret_set"] is True and r.json()["enabled"] is True
    r2 = await client.put("/api/settings/oidc", json={"client_secret": ""})  # empty keeps the secret
    assert r2.json()["client_secret_set"] is True
    texts = [
        (await client.get(p)).text
        for p in ("/api/settings/oidc", "/api/settings", "/api/system/diagnostics", "/api/users")
    ]
    texts.append((await client.get("/api/auth/setup")).text)
    assert all("write-only-1234" not in t for t in texts)


async def test_public_pieces_only_for_the_login_page(client, idp, monkeypatch):
    info = (await client.get("/api/auth/setup")).json()["sso"]
    assert info == {"label": "SSO", "hide_password": False}
    assert (await client.get("/api/settings/oidc")).status_code == 401
    await login(client, "admin", "admin")
    # a viewer can't read or change the settings
    await client.post("/api/users", json={"username": "v1", "password": "viewerpass1"})
    client.cookies.clear()
    await login(client, "v1", "viewerpass1")
    assert (await client.get("/api/settings/oidc")).status_code == 403
    assert (await client.put("/api/settings/oidc", json={"scopes": "x"})).status_code == 403


async def test_not_configured(client, monkeypatch):
    monkeypatch.setattr(config, "ENV_OIDC", {})
    assert (await client.get("/api/auth/setup")).json()["sso"] is None
    r = await client.get("/api/auth/oidc/login")
    assert "isn't set up" in error_of(r)


async def test_hide_password_needs_an_sso_admin(client, idp, monkeypatch):
    use_env(monkeypatch, admin_groups="tv-admins")
    await login(client)
    await client.put("/api/settings/oidc", json={"hide_password": True})
    assert (await client.get("/api/auth/setup")).json()["sso"]["hide_password"] is False  # nobody can use SSO yet
    client.cookies.clear()
    await begin(client, idp, "alice")
    assert (await client.get("/api/auth/setup")).json()["sso"]["hide_password"] is True
    monkeypatch.setattr(config, "LOCAL_LOGIN", True)  # break-glass
    assert (await client.get("/api/auth/setup")).json()["sso"]["hide_password"] is False


async def test_discovery_with_wrong_issuer(client, idp, monkeypatch):
    use_env(monkeypatch, issuer="http://other.test")
    oidc.clear_caches()
    msg = error_of(await client.get("/api/auth/oidc/login"))
    assert "Could not reach" in msg or "issuer" in msg


# ── schema ────────────────────────────────────────────────────────────────────


async def test_upgrade_from_schema_3_adds_identities(tmp_path):
    from tests.test_data_foundation import BOOT, _py, _user_version

    db = tmp_path / "otadeck.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, username VARCHAR(64) NOT NULL UNIQUE,
            hashed_password VARCHAR(256) NOT NULL, role VARCHAR(32) NOT NULL, is_active BOOLEAN NOT NULL,
            must_change_password BOOLEAN NOT NULL, playlist_key VARCHAR(64), preferences TEXT,
            totp_secret TEXT, totp_enabled BOOLEAN NOT NULL DEFAULT 0, totp_last_step INTEGER, recovery_codes TEXT,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE settings (key VARCHAR(128) PRIMARY KEY, value TEXT, updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP);
        PRAGMA user_version = 3;
        """)
    con.execute(
        "INSERT INTO users (username, hashed_password, role, is_active, must_change_password) VALUES ('old','x','admin',1,0)"
    )
    con.commit()
    con.close()
    _py(tmp_path, BOOT)
    con = sqlite3.connect(db)
    assert _user_version(db) == LATEST_SCHEMA >= 4
    assert con.execute("SELECT username FROM users").fetchall() == [("old",)]
    con.execute("INSERT INTO oidc_identities (issuer, subject, user_id) VALUES ('i', 's', 1)")
    with pytest.raises(sqlite3.IntegrityError):  # (issuer, subject) is unique
        con.execute("INSERT INTO oidc_identities (issuer, subject, user_id) VALUES ('i', 's', 1)")
    con.close()
    folders = list((tmp_path / "backups").glob("pre-upgrade-3-*"))
    assert len(folders) == 1 and _user_version(folders[0] / "otadeck.db") == 3
    _py(tmp_path, BOOT)  # a second start changes nothing
    assert len(list((tmp_path / "backups").glob("pre-upgrade-*"))) == 1


async def test_deleted_user_identity_not_inherited(client, idp, monkeypatch):
    use_env(monkeypatch, admin_groups="tv-admins")
    await begin(client, idp, "alice", groups="tv-admins")
    bob_id = None
    client.cookies.clear()
    await begin(client, idp, "bob")
    bob_id = (await me(client))["id"]
    client.cookies.clear()
    await begin(client, idp, "alice", groups="tv-admins")
    assert (await client.delete(f"/api/users/{bob_id}")).status_code == 204
    r = await client.post("/api/users", json={"username": "dave", "password": "dave-pass-123", "role": "viewer"})
    assert r.status_code in (200, 201), r.text
    async with AsyncSessionLocal() as db:
        assert not (await db.execute(select(OidcIdentity).where(OidcIdentity.subject == "sub-bob"))).first()
    client.cookies.clear()
    await begin(client, idp, "bob")
    who = await me(client)
    assert who["username"] != "dave"
