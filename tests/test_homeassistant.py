"""Home Assistant app support: options, Ingress prefix, and sign-in by Home Assistant."""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from backend import auth as auth_mod
from backend import config, ha_options
from backend import homeassistant as ha
from backend import main as main_mod
from backend.database import AsyncSessionLocal
from backend.main import app
from backend.models import OidcIdentity, User
from backend.settings_store import load_settings
from tests.conftest import login

SUPERVISOR = "172.30.32.2"


# ── options.json ──────────────────────────────────────────────────────────────


def test_parse_options_full():
    o = ha_options.parse_options(
        {
            "hdhomerun_host": "192.168.0.38, 192.168.0.39:5004 ,,",
            "max_tuners": 3,
            "default_quality": "High",
            "ha_admins": ["Alice", " bob ", ""],
            "public_url": "https://tv.example.com/",
            "log_level": "debug",
        }
    )
    assert o.hdhomerun_host == "192.168.0.38,192.168.0.39:5004"
    assert o.max_tuners == 3
    assert o.default_quality == "high"
    assert o.ha_admins == ["alice", "bob"]
    assert o.public_url == "https://tv.example.com"
    assert o.log_level == "DEBUG"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        "nope",
        {},
        {"max_tuners": "lots", "default_quality": "ultra", "log_level": "loud", "public_url": "tv.local"},
        {"max_tuners": 0, "hdhomerun_host": "", "ha_admins": 5, "public_url": ""},
        {"max_tuners": 99, "hdhomerun_host": 7},
        {"max_tuners": True},
    ],
)
def test_parse_options_invalid_values_are_ignored(raw):
    assert ha_options.parse_options(raw) == ha_options.HaOptions()


def test_host_list_and_numeric_strings():
    o = ha_options.parse_options({"hdhomerun_host": ["a.local", "b.local"], "max_tuners": "2"})
    assert (o.hdhomerun_host, o.max_tuners) == ("a.local,b.local", 2)


def test_load_options_file(tmp_path):
    f = tmp_path / "options.json"
    assert ha_options.load_options(f) == ha_options.HaOptions()  # missing
    f.write_text("{not json")
    assert ha_options.load_options(f) == ha_options.HaOptions()  # corrupt
    f.write_text(json.dumps({"max_tuners": 2}))
    assert ha_options.load_options(f).max_tuners == 2


def test_ha_mode_detection(tmp_path):
    assert not ha_options.is_ha_mode({"DATA_DIR": str(tmp_path)})
    assert ha_options.is_ha_mode({"DATA_DIR": str(tmp_path), "SUPERVISOR_TOKEN": "x"})
    assert ha_options.is_ha_mode({"DATA_DIR": str(tmp_path), "HA_ADDON": "1"})
    (tmp_path / "options.json").write_text("{}")
    assert ha_options.is_ha_mode({"DATA_DIR": str(tmp_path)})
    assert ha_options.options_path({"HA_OPTIONS_PATH": "/x/o.json"}).as_posix() == "/x/o.json"


def test_environment_wins_over_options():
    opts = ha_options.HaOptions(
        hdhomerun_host="a", max_tuners=2, default_quality="low", public_url="https://x", log_level="DEBUG"
    )
    env = {"HDHOMERUN_HOST": "from-env", "LOG_LEVEL": " "}
    ha_options.apply_to_environ(opts, env)
    assert env["HDHOMERUN_HOST"] == "from-env"
    assert env["MAX_STREAMS"] == "2"
    assert env["DEFAULT_QUALITY"] == "low"
    assert env["PUBLIC_URL"] == "https://x"
    assert env["LOG_LEVEL"] == "DEBUG"  # blank counts as unset


@pytest.mark.anyio
async def test_option_values_are_locked_in_settings(client, monkeypatch):
    """Options reach settings through the same ENV_* values, so they show as locked."""
    monkeypatch.setattr(config, "ENV_HDHOMERUN_HOST", "192.168.0.38,192.168.0.39")
    monkeypatch.setattr(config, "ENV_MAX_STREAMS", 2)
    monkeypatch.setattr(config, "ENV_DEFAULT_QUALITY", "high")
    async with AsyncSessionLocal() as db:
        s = await load_settings(db)
    assert s.hdhomerun_hosts == ["192.168.0.38", "192.168.0.39"]
    assert s.max_streams == 2
    assert {"hdhomerun_hosts", "max_streams", "default_quality"} <= set(s.locked)


# ── Ingress prefix ────────────────────────────────────────────────────────────


def test_clean_prefix():
    assert ha.clean_prefix("/api/hassio_ingress/abc-123_X/") == "/api/hassio_ingress/abc-123_X"
    assert ha.clean_prefix("") == ""
    for bad in ('/x"><script>', "http://evil", "//evil", "/a/../b", "no-slash", "/a b"):
        assert ha.clean_prefix(bad) == "", bad


def test_render_index_adds_base():
    html = "<html><head><title>T</title></head></html>"
    assert '<base href="/">' in ha.render_index(html, "")
    assert '<base href="/api/hassio_ingress/t/">' in ha.render_index(html, "/api/hassio_ingress/t")


@pytest.fixture
def ha_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HA_MODE", True)
    monkeypatch.setattr(config, "HA_ADMINS", ["alice"])
    monkeypatch.setattr(config, "HA_INGRESS_PEERS", (SUPERVISOR,))
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!DOCTYPE html><html><head><title>TunerDeck</title></head><body></body></html>")
    monkeypatch.setattr(main_mod, "STATIC_DIR", static)


def _client(peer: str):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=(peer, 5000)), base_url="http://test")


INGRESS = {"X-Ingress-Path": "/api/hassio_ingress/tok", "X-Remote-User-Id": "u1", "X-Remote-User-Name": "alice"}


@pytest.mark.anyio
async def test_index_base_follows_ingress_prefix(client, ha_mode):
    r = await client.get("/")
    assert '<base href="/">' in r.text  # direct port, no header
    r = await client.get("/", headers=INGRESS)  # header from a non-Supervisor peer: ignored
    assert '<base href="/">' in r.text
    async with _client(SUPERVISOR) as c:
        r = await c.get("/settings/users", headers=INGRESS)
        assert '<base href="/api/hassio_ingress/tok/">' in r.text
        r = await c.get("/", headers={"X-Ingress-Path": '/x"><script>'})
        assert '<base href="/">' in r.text


@pytest.mark.anyio
async def test_prefix_ignored_outside_ha_mode(client, monkeypatch):
    monkeypatch.setattr(config, "HA_INGRESS_PEERS", ("127.0.0.1", SUPERVISOR))
    async with _client(SUPERVISOR) as c:
        r = await c.get("/health", headers=INGRESS)
        assert r.status_code == 200
        assert ha.current_prefix.get() == ""


@pytest.mark.anyio
async def test_cookie_path_follows_prefix(client, ha_mode):
    async with _client(SUPERVISOR) as c:
        r = await login(c, "admin", "admin")  # normal password sign-in through Ingress (viewer headers absent)
        assert r.status_code == 200
        assert r.headers["set-cookie"].lower().find("path=/;") >= 0
        r = await c.post(
            "/api/auth/login",
            json={"username": "admin", "password": "admin"},
            headers={"X-Ingress-Path": "/api/hassio_ingress/tok"},
        )
        assert "Path=/api/hassio_ingress/tok" in r.headers["set-cookie"]
    r = await login(client)  # direct port
    assert "Path=/;" in r.headers["set-cookie"]


def test_redirects_get_the_prefix():
    p = "/api/hassio_ingress/t"
    assert ha._prefixed("/login", p, "h") == p + "/login"
    assert ha._prefixed(p + "/login", p, "h") == p + "/login"
    assert ha._prefixed("http://h/api/x", p, "h") == f"http://h{p}/api/x"
    assert ha._prefixed("https://idp.example/auth", p, "h") == "https://idp.example/auth"


# ── Home Assistant sign-in ────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_remote_user_ignored_without_ha_mode(client):
    async with _client(SUPERVISOR) as c:
        r = await c.get("/api/auth/me", headers=INGRESS)
    assert r.status_code == 401


@pytest.mark.anyio
async def test_remote_user_ignored_from_other_peer(client, ha_mode):
    r = await client.get("/api/auth/me", headers=INGRESS)
    assert r.status_code == 401
    async with _client("10.0.0.9") as c:
        assert (await c.get("/api/auth/me", headers=INGRESS)).status_code == 401
    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(User).where(User.username == "alice"))).scalar_one_or_none() is None


@pytest.mark.anyio
async def test_supervisor_peer_signs_in_and_creates_user(client, ha_mode):
    async with _client(SUPERVISOR) as c:
        r = await c.get("/api/auth/me", headers={**INGRESS, "X-Remote-User-Id": "u2", "X-Remote-User-Name": "Carol"})
        assert r.status_code == 200
        me = r.json()
        assert me["username"] == "Carol" and me["role"] == "viewer" and me["sso"] is True
        assert (
            await c.get("/api/users", headers={"X-Remote-User-Id": "u2", "X-Remote-User-Name": "Carol"})
        ).status_code == 403
        # same HA user again: same account, no duplicate
        again = await c.get("/api/auth/me", headers={"X-Remote-User-Id": "u2", "X-Remote-User-Name": "Carol"})
        assert again.json()["id"] == me["id"]
        # no headers: not signed in
        assert (await c.get("/api/auth/me")).status_code == 401
    async with AsyncSessionLocal() as db:
        ident = (await db.execute(select(OidcIdentity).where(OidcIdentity.subject == "u2"))).scalar_one()
        user = await db.get(User, ident.user_id)
        assert ident.issuer == ha.ISSUER and not auth_mod.verify_password("", user.hashed_password)
        assert not user.totp_enabled


@pytest.mark.anyio
async def test_ha_admins_maps_to_admin_and_skips_two_factor(client, ha_mode):
    async with _client(SUPERVISOR) as c:
        r = await c.get("/api/auth/me", headers=INGRESS)  # alice is listed
        assert r.json()["role"] == "admin"
        assert (await c.get("/api/settings", headers=INGRESS)).status_code == 200


@pytest.mark.anyio
async def test_ha_admins_reevaluated_but_last_admin_kept(client, ha_mode, monkeypatch):
    async with _client(SUPERVISOR) as c:
        assert (await c.get("/api/auth/me", headers=INGRESS)).json()["role"] == "admin"
        monkeypatch.setattr(config, "HA_ADMINS", [])
        # the built-in admin is still an admin, so alice can be demoted
        assert (await c.get("/api/auth/me", headers=INGRESS)).json()["role"] == "viewer"
        monkeypatch.setattr(config, "HA_ADMINS", ["alice"])
        assert (await c.get("/api/auth/me", headers=INGRESS)).json()["role"] == "admin"
        # make alice the only admin: she is never demoted
        async with AsyncSessionLocal() as db:
            for u in (await db.execute(select(User).where(User.username == "admin"))).scalars():
                u.role = "viewer"
            await db.commit()
        monkeypatch.setattr(config, "HA_ADMINS", [])
        assert (await c.get("/api/auth/me", headers=INGRESS)).json()["role"] == "admin"


@pytest.mark.anyio
async def test_disabled_linked_user_is_refused(client, ha_mode):
    async with _client(SUPERVISOR) as c:
        await c.get("/api/auth/me", headers=INGRESS)
        async with AsyncSessionLocal() as db:
            u = (await db.execute(select(User).where(User.username == "alice"))).scalar_one()
            u.is_active = False
            await db.commit()
        assert (await c.get("/api/auth/me", headers=INGRESS)).status_code == 401


@pytest.mark.anyio
async def test_username_collision_gets_a_new_name(client, ha_mode):
    async with _client(SUPERVISOR) as c:
        r = await c.get("/api/auth/me", headers={"X-Remote-User-Id": "u9", "X-Remote-User-Name": "admin"})
    assert r.json()["username"] == "admin-2" and r.json()["role"] == "viewer"  # never takes over the local admin


@pytest.mark.anyio
async def test_view_as_works_for_ha_admin(client, ha_mode):
    async with _client(SUPERVISOR) as c:
        r = await c.post("/api/auth/view-as", json={"role": "viewer"}, headers=INGRESS)
        assert r.status_code == 200
        # the cookie is scoped to the Ingress prefix; the test client does not rewrite paths, so send it by hand
        cookies = {auth_mod.cookie_name(): r.cookies.get(auth_mod.cookie_name(), path="/api/hassio_ingress/tok")}
        c.cookies.clear()
        me = await c.get("/api/auth/me", headers=INGRESS, cookies=cookies)
        assert me.json()["view_as"] == "viewer" and me.json()["role"] == "viewer"
        # a different HA user on the same browser does not inherit it
        other = await c.get(
            "/api/auth/me", headers={"X-Remote-User-Id": "u7", "X-Remote-User-Name": "dave"}, cookies=cookies
        )
        assert other.json()["view_as"] is None
