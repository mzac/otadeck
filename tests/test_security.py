"""Security review (docs/security.md): probes across features and regression tests for each fix."""

from __future__ import annotations

import logging

import httpx
import pyotp
import pytest

from backend import auth as auth_mod
from backend import config, oidc, security
from backend import proxy as proxy_mod
from backend.api import auth as auth_api
from backend.api import streams as streams_api
from backend.main import _RedactPlaylistKeys, app
from tests.conftest import login
from tests.test_guest import _enable, _guest, _new_client
from tests.test_homeassistant import INGRESS, SUPERVISOR, ha_mode  # noqa: F401  (fixture)
from tests.test_pool import boxes, routed_manager  # noqa: F401  (fixtures)
from tests.test_two_factor import code, enable_2fa, step_one, step_two

CRAFTED = {
    "format": "tunerdeck-config",
    "version": 1,
    "settings": {"app": {"guest_access": True}},
    "users": [{"username": "mallory", "role": "admin", "is_active": True}],
}


async def _viewer(admin, name="vic") -> httpx.AsyncClient:
    await admin.post("/api/users", json={"username": name, "password": "pass-1234", "role": "viewer"})
    c = _new_client()
    assert (await login(c, name, "pass-1234")).status_code == 200
    return c


# ── Permission probes (the validator's list) ─────────────────────────────────


@pytest.mark.asyncio
async def test_view_as_cannot_reach_admin_endpoints(client):
    await login(client)
    for role in ("viewer", "guest"):
        assert (await client.post("/api/auth/view-as", json={"role": role})).status_code == 200
        for method, path, body in (
            ("GET", "/api/users", None),
            ("POST", "/api/users", {"username": "x1", "password": "pass-1234", "role": "admin"}),
            ("PUT", "/api/settings", {"guest_access": True}),
            ("GET", "/api/system/config/export", None),
            ("POST", "/api/system/config/import", {"config": CRAFTED, "mode": "replace"}),
            ("GET", "/api/system/backup", None),
            ("POST", "/api/auth/view-as", {"role": "viewer"}),  # no nesting / no escalation
        ):
            r = await client.request(method, path, json=body)
            assert r.status_code == 403, (role, method, path, r.status_code)
        assert (await client.post("/api/auth/view-as/exit")).status_code == 200
    assert (await client.get("/api/users")).status_code == 200


@pytest.mark.asyncio
async def test_view_as_admin_role_is_refused(client):
    await login(client)
    assert (await client.post("/api/auth/view-as", json={"role": "admin"})).status_code == 422


@pytest.mark.asyncio
async def test_guest_cannot_use_playlists_settings_devices_or_m3u(client, routed_manager):  # noqa: F811
    await login(client)
    r = await client.post("/api/playlists/key")
    key = r.json()["key"]
    await _enable(client)
    g = await _guest()
    for method, path in (
        ("GET", "/api/playlists"),
        ("POST", "/api/playlists/key"),
        ("DELETE", "/api/playlists/key"),
        ("GET", "/api/settings"),
        ("PUT", "/api/settings"),
        ("GET", "/api/tv/devices"),
        ("GET", "/api/tv/device"),
        ("GET", "/api/settings/oidc"),
        ("GET", "/api/system/config/export"),
    ):
        assert (await g.request(method, path, json={})).status_code == 403, (method, path)
    # The m3u links work by key only: a guest cookie gives nothing, a made-up key is a 404.
    assert (await g.get("/m3u/" + "x" * 43 + "/channels.m3u")).status_code == 404
    assert (await g.get(f"/m3u/{key}/channels.m3u")).status_code == 200  # the key itself is the credential
    await g.aclose()


@pytest.mark.asyncio
async def test_hls_files_of_another_user_are_not_served(client, routed_manager):
    await login(client)
    await _enable(client)
    v = await _viewer(client)
    r = await v.post("/api/streams", json={"channel": "2.1"})
    assert r.status_code == 201
    sid = r.json()["id"]
    g = await _guest()
    assert (await g.get(f"/api/streams/{sid}/index.m3u8")).status_code == 404
    assert (await g.post(f"/api/streams/{sid}/keepalive")).status_code == 404
    assert (await g.delete(f"/api/streams/{sid}")).status_code == 404
    other = await _viewer(client, "val")
    assert (await other.get(f"/api/streams/{sid}/index.m3u8")).status_code == 404
    for c in (v, g, other):
        await c.aclose()


@pytest.mark.asyncio
async def test_import_and_export_need_admin(client):
    await login(client)
    v = await _viewer(client)
    for c in (v,):
        assert (await c.get("/api/system/config/export")).status_code == 403
        r = await c.post("/api/system/config/import", json={"config": CRAFTED, "mode": "replace"})
        assert r.status_code == 403
        r = await c.post("/api/system/config/import/preview", json={"config": CRAFTED, "mode": "replace"})
        assert r.status_code == 403
    anon = _new_client()
    assert (await anon.post("/api/system/config/import", json={"config": CRAFTED})).status_code == 401
    names = [u["username"] for u in (await client.get("/api/users")).json()["users"]]
    assert "mallory" not in names
    await v.aclose()
    await anon.aclose()


@pytest.mark.asyncio
async def test_import_rejects_wrong_setting_types(client):
    await login(client)
    bad = {
        **CRAFTED,
        "users": [],
        "settings": {"app": {"guest_access": {"x": 1}, "max_streams": "lots", "guest_tuners": 2}},
    }
    r = await client.post("/api/system/config/import/preview", json={"config": bad})
    body = r.json()
    assert r.status_code == 200
    skipped = {s["key"] for s in body["settings"]["skipped"]}
    assert {"guest_access", "max_streams"} <= skipped
    assert [c["key"] for c in body["settings"]["change"]] == ["guest_tuners"]
    r = await client.post("/api/system/config/import", json={"config": bad})
    assert r.status_code == 200, r.text


# ── Two-factor ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_ticket_is_not_a_session_and_cannot_skip_step_two(client):
    await login(client)
    await enable_2fa(client)
    client.cookies.clear()
    ticket = await step_one(client)
    for name in (auth_mod.cookie_name(), auth_mod.LEGACY_COOKIE_NAME):
        client.cookies.clear()
        client.cookies.set(name, ticket)
        assert (await client.get("/api/auth/me")).status_code == 401
        assert (await client.get("/api/users")).status_code == 401
    client.cookies.clear()
    assert (await step_two(client, ticket, "")).status_code == 401


@pytest.mark.asyncio
async def test_totp_replay_refused(client):
    await login(client)
    secret, _ = await enable_2fa(client)
    client.cookies.clear()
    now = code(secret)
    assert (await step_two(client, await step_one(client), now)).status_code == 200
    client.cookies.clear()
    assert (await step_two(client, await step_one(client), now)).status_code == 401


@pytest.mark.asyncio
async def test_code_that_enabled_2fa_cannot_be_replayed_to_sign_in(client):
    """Fixed: enabling left the last used step at 0, so the confirming code worked again for ~90 s."""
    await login(client)
    r = await client.post("/api/auth/2fa/setup")
    secret = r.json()["secret"]
    used = pyotp.TOTP(secret).now()
    assert (await client.post("/api/auth/2fa/enable", json={"code": used})).status_code == 200
    client.cookies.clear()
    ticket = await step_one(client)
    if used == pyotp.TOTP(secret).now():  # still the same 30 s step
        assert (await step_two(client, ticket, used)).status_code == 401


# ── Passwords ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_unknown_username_spends_a_password_check(client, monkeypatch):
    """Fixed: an unknown name answered without running bcrypt (timing told which names exist)."""
    calls = []
    real = auth_api.verify_password
    monkeypatch.setattr(auth_mod, "verify_password", lambda p, h: calls.append(h) or real(p, h))
    r = await login(client, "nobody-here", "whatever")
    assert r.status_code == 401
    assert len(calls) == 1 and calls[0].startswith("$2")


@pytest.mark.asyncio
async def test_password_change_is_throttled(client):
    """Fixed: a stolen session could guess the current password without limit."""
    await login(client)
    for _ in range(auth_mod._LOGIN_MAX_FAILURES):
        r = await client.put("/api/auth/password", json={"current_password": "wrong-one", "new_password": "x-pass-1"})
        assert r.status_code == 400
    r = await client.put("/api/auth/password", json={"current_password": "admin", "new_password": "x-pass-1"})
    assert r.status_code == 429


# ── OIDC ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_groups_string_is_not_split_on_spaces():
    """Fixed: a single-string claim "TV Admins" became the groups "TV" and "Admins"."""
    assert oidc.groups_of({"groups": "TV Admins"}, "groups") == ["TV Admins"]
    assert oidc.groups_of({"groups": "a, b"}, "groups") == ["a", "b"]
    assert oidc.groups_of({"groups": {"admins": True}}, "groups") == []
    assert oidc.groups_of({"groups": ["x", 3, None, ["y"]]}, "groups") == ["x", "3"]


def test_jwk_must_fit_the_algorithm():
    rsa_key = {"kty": "RSA", "use": "sig", "alg": "RS256"}
    assert oidc._usable_key(rsa_key, "RS256")
    assert not oidc._usable_key(rsa_key, "PS256")  # published for RS256 only
    assert not oidc._usable_key({"kty": "oct", "k": "c2VjcmV0"}, "RS256")  # never a symmetric key
    assert not oidc._usable_key({"kty": "RSA", "use": "enc"}, "RS256")
    assert oidc._usable_key({"kty": "EC"}, "ES256") and not oidc._usable_key({"kty": "EC"}, "RS256")


@pytest.mark.asyncio
async def test_jwks_refresh_is_rate_limited(monkeypatch):
    """Fixed: every token with an unknown key id re-read the provider's key set."""
    fetches = []

    async def fake_fetch(url, what, **kw):
        fetches.append(url)
        return {"keys": []}

    monkeypatch.setattr(oidc, "_fetch_json", fake_fetch)
    oidc.clear_caches()
    for _ in range(5):
        with pytest.raises(oidc.OidcError):
            await oidc._jwk_for("http://idp/jwks", "unknown", "RS256", refresh=True)
    assert len(fetches) == 1
    oidc.clear_caches()


@pytest.mark.asyncio
async def test_oidc_callback_with_mismatched_state_is_refused(client, monkeypatch):
    monkeypatch.setattr(config, "ENV_OIDC", {"issuer": "http://idp.test", "client_id": "c", "client_secret": "s"})
    state_cookie = oidc._state_cookie({"st": "right-state", "nonce": "n", "cv": "v", "ch": ""})
    client.cookies.set(oidc.STATE_COOKIE, state_cookie, path="/api/auth/oidc")
    r = await client.get("/api/auth/oidc/callback", params={"code": "abc", "state": "wrong-state"})
    assert r.status_code == 302 and "wrong%20state" in r.headers["location"]
    assert (await client.get("/api/auth/me")).status_code == 401


# ── Home Assistant ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_forwarded_for_cannot_impersonate_the_supervisor(client, ha_mode):  # noqa: F811
    """Fixed: with TRUSTED_PROXIES set (or "*"), X-Forwarded-For: 172.30.32.2 made X-Remote-User-* trusted."""
    wrapped = proxy_mod.TrustedProxyHeaders(app, trusted_hosts=["*"])
    attacker = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wrapped, client=("10.0.0.66", 5000)), base_url="http://test"
    )
    async with attacker:
        r = await attacker.get("/api/auth/me", headers={**INGRESS, "X-Forwarded-For": SUPERVISOR})
        assert r.status_code == 401
    supervisor = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=wrapped, client=(SUPERVISOR, 5000)), base_url="http://test"
    )
    async with supervisor:
        r = await supervisor.get("/api/auth/me", headers=INGRESS)
        assert r.status_code == 200 and r.json()["username"] == "alice"


# ── CSRF, body size, headers, logs ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_cross_site_state_changes_are_refused(client):
    await login(client)
    for headers in (
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},  # another app on the same host, other port
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
    ):
        r = await client.post("/api/playlists/key", headers=headers)
        assert r.status_code == 403, headers
        r = await client.post("/api/auth/login", json={"username": "admin", "password": "admin"}, headers=headers)
        assert r.status_code == 403, headers
    for headers in ({"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://test"}, {}):
        r = await client.post("/api/playlists/key", headers=headers)
        assert r.status_code == 200, headers
    # Reads are never blocked (links from other sites still open the app).
    assert (await client.get("/api/auth/me", headers={"Sec-Fetch-Site": "cross-site"})).status_code == 200


def test_cross_site_origin_fallback_honours_proxy_and_public_url(monkeypatch):
    assert not security.is_cross_site({"origin": "https://tv.example", "x-forwarded-host": "tv.example"})
    monkeypatch.setattr(config, "PUBLIC_URL", "https://tv.example")
    assert not security.is_cross_site({"origin": "https://tv.example", "host": "10.0.0.5:8080"})
    assert security.is_cross_site({"origin": "https://other.example", "host": "10.0.0.5:8080"})
    assert not security.is_cross_site({"origin": "http://ha.local:8123", "host": "x"}, ingress=True)


@pytest.mark.asyncio
async def test_oversized_bodies_are_refused(client):
    await login(client)
    big = "x" * (security.MAX_BODY_BYTES + 10)
    r = await client.put("/api/auth/preferences", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413

    async def chunks():  # no Content-Length: counted while streaming
        for _ in range(20):
            yield b"x" * (security.MAX_BODY_BYTES // 10)

    r = await client.put("/api/auth/preferences", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert security.body_limit("/api/system/config/import") == security.MAX_IMPORT_BYTES


@pytest.mark.asyncio
async def test_api_responses_are_not_cached(client):
    r = await login(client)
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "same-origin"
    assert (await client.get("/api/auth/me")).headers["cache-control"] == "no-store"
    assert (await client.get("/api/auth/setup")).headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_guest_cannot_pile_up_viewers(client, routed_manager):
    await login(client)
    await _enable(client)
    g = await _guest()
    for _ in range(streams_api.GUEST_MAX_VIEWERS):
        assert (await g.post("/api/streams", json={"channel": "2.1"})).status_code == 201
    r = await g.post("/api/streams", json={"channel": "2.1"})
    assert r.status_code == 429 and "guest" in r.json()["detail"]
    await g.aclose()


def test_access_log_redacts_secrets_in_urls():
    f = _RedactPlaylistKeys()
    rec = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4", "GET", "/api/auth/oidc/callback?code=SECRETCODE&state=SECRETSTATE", "1.1", 302),
        None,
    )
    f.filter(rec)
    assert "SECRET" not in str(rec.args)
    rec.args = ("1.2.3.4", "GET", "/m3u/KEYKEYKEY/channels.m3u", "1.1", 200)
    f.filter(rec)
    assert "KEYKEYKEY" not in str(rec.args)
