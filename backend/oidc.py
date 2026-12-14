"""Single sign-on with any OpenID Connect provider: settings, the authorization-code + PKCE flow, accounts.

Settings: an environment variable (OIDC_*) pins its field (locked in the UI); otherwise the value stored by an
admin in Settings → Sign-in is used. The client secret is write-only: nothing here ever returns it to a client.

Flow: `start_login` builds the provider URL and a short-lived signed state cookie (state, nonce, PKCE verifier);
`finish_login` exchanges the code and validates the ID token (signature via the provider's JWKS, iss, aud, exp,
nonce); `resolve_user` maps the provider account to a TunerDeck user (and applies the group rules).
Every failure is an `OidcError` whose message is safe to show on the sign-in page.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend import config
from backend.auth import hash_password
from backend.models import OidcIdentity, Setting, User

logger = logging.getLogger("tunerdeck.audit")

STATE_COOKIE = "td_oidc_state"
CALLBACK_PATH = "/api/auth/oidc/callback"
STATE_SECONDS = 600
ROLES = ("viewer", "admin")
# Signature algorithms accepted for ID tokens. Never HMAC (the client secret would become a signing key) or "none".
ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256")
_CACHE_SECONDS = 3600

_TEXT = (
    "issuer",
    "client_id",
    "client_secret",
    "scopes",
    "button_label",
    "default_role",
    "username_claim",
    "groups_claim",
)
_LISTS = ("admin_groups", "allowed_groups")
_BOOLS = ("auto_create",)
# Settings only an admin can change in the UI (no environment variable).
_UI_ONLY_BOOLS = ("link_users", "hide_password")
_DEFAULTS = {
    "scopes": "openid profile email groups",
    "button_label": "SSO",
    "default_role": "viewer",
    "username_claim": "preferred_username",
    "groups_claim": "groups",
}
STORED = _TEXT + _LISTS + _BOOLS + _UI_ONLY_BOOLS


class OidcError(Exception):
    """A sign-in problem with a message for the person signing in."""


@dataclass
class OidcSettings:
    issuer: str = ""
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    scopes: str = _DEFAULTS["scopes"]
    button_label: str = _DEFAULTS["button_label"]
    auto_create: bool = False
    default_role: str = "viewer"
    admin_groups: list[str] = field(default_factory=list)
    allowed_groups: list[str] = field(default_factory=list)
    username_claim: str = _DEFAULTS["username_claim"]
    groups_claim: str = _DEFAULTS["groups_claim"]
    link_users: bool = False
    hide_password: bool = False
    locked: list[str] = field(default_factory=list)

    @property
    def enabled(self) -> bool:
        return bool(self.issuer and self.client_id and self.client_secret)

    def as_public(self) -> dict:
        """Everything but the secret (only whether one is set)."""
        out = {k: getattr(self, k) for k in (*_TEXT, *_LISTS, *_BOOLS, *_UI_ONLY_BOOLS) if k != "client_secret"}
        out["admin_groups"] = ", ".join(self.admin_groups)
        out["allowed_groups"] = ", ".join(self.allowed_groups)
        out["client_secret_set"] = bool(self.client_secret)
        out["locked"] = self.locked
        out["enabled"] = self.enabled
        return out


def split_list(raw: Any) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"[,\n]", str(raw or ""))
    out: list[str] = []
    for item in items:
        item = str(item).strip()
        if item and item not in out:
            out.append(item)
    return out


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


async def load_oidc(db: AsyncSession) -> OidcSettings:
    rows = (await db.execute(select(Setting).where(Setting.key.in_([f"oidc_{k}" for k in STORED])))).scalars().all()
    stored = {r.key[5:]: r.value for r in rows if r.value is not None}
    env = config.ENV_OIDC
    values: dict[str, Any] = {}
    for key in STORED:
        raw = env[key] if key in env else stored.get(key)
        if raw is None or (raw == "" and key in _DEFAULTS):
            continue
        if key in _LISTS:
            values[key] = split_list(raw)
        elif key in _BOOLS or key in _UI_ONLY_BOOLS:
            values[key] = _truthy(raw)
        else:
            values[key] = str(raw).strip()
    s = OidcSettings(**values)
    s.issuer = s.issuer.rstrip("/")
    if s.default_role not in ROLES:
        s.default_role = "viewer"
    s.locked = sorted(k for k in env if k in STORED)
    return s


async def save_oidc(db: AsyncSession, updates: dict) -> OidcSettings:
    """Store the changed fields. Pinned (env) fields are ignored; an empty client secret keeps the old one."""
    env = config.ENV_OIDC
    for key, value in updates.items():
        if key not in STORED or key in env or value is None:
            continue
        if key == "client_secret" and not str(value).strip():
            continue
        if key in _LISTS:
            value = ", ".join(split_list(value))
        elif key in _BOOLS or key in _UI_ONLY_BOOLS:
            value = "true" if value else "false"
        else:
            value = str(value).strip()
        row = await db.get(Setting, f"oidc_{key}")
        if row is None:
            db.add(Setting(key=f"oidc_{key}", value=value))
        else:
            row.value = value
    await db.commit()
    return await load_oidc(db)


async def can_hide_password(db: AsyncSession) -> bool:
    """True while at least one active admin has signed in with single sign-on (so hiding the form can't lock out)."""
    n = await db.scalar(
        select(func.count())
        .select_from(OidcIdentity)
        .join(User, User.id == OidcIdentity.user_id)
        .where(User.role == "admin", User.is_active.is_(True))
    )
    return bool(n)


async def public_info(db: AsyncSession) -> dict | None:
    """What the sign-in page needs (no secrets): None when single sign-on is not set up."""
    s = await load_oidc(db)
    if not s.enabled:
        return None
    hide = s.hide_password and not config.LOCAL_LOGIN and await can_hide_password(db)
    return {"label": s.button_label, "hide_password": hide}


def redirect_uri(request: Any) -> str:
    """The address to register at the provider: PUBLIC_URL, else the address this request came in on."""
    base = config.PUBLIC_URL or str(request.base_url).rstrip("/")
    return base + CALLBACK_PATH


# ── Provider documents ────────────────────────────────────────────────────────

_transport: httpx.AsyncBaseTransport | None = None  # tests plug the fake provider in here
_discovery: dict[str, tuple[float, dict]] = {}
_jwks: dict[str, tuple[float, dict]] = {}


def clear_caches() -> None:
    _discovery.clear()
    _jwks.clear()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=_transport, timeout=10, follow_redirects=False)


async def _fetch_json(url: str, what: str, **kwargs) -> dict:
    try:
        async with _client() as c:
            r = await c.get(url, **kwargs)
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("oidc: could not read %s from %s: %s", what, url, type(exc).__name__)
        raise OidcError(f"Could not reach the sign-in provider ({what}). Try again, or ask your admin.") from exc
    if not isinstance(data, dict):
        raise OidcError(f"The sign-in provider sent an unexpected {what}.")
    return data


async def discover(issuer: str) -> dict:
    hit = _discovery.get(issuer)
    if hit and time.monotonic() - hit[0] < _CACHE_SECONDS:
        return hit[1]
    doc = await _fetch_json(issuer + "/.well-known/openid-configuration", "discovery document")
    if str(doc.get("issuer", "")).rstrip("/") != issuer:
        raise OidcError(
            "The sign-in provider's address doesn't match its issuer. Ask your admin to check the issuer URL."
        )
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(doc.get(key), str):
            raise OidcError("The sign-in provider's discovery document is incomplete.")
    _discovery[issuer] = (time.monotonic(), doc)
    return doc


# Key types that fit each signature family; a key of another type (e.g. a symmetric "oct" key) is never used.
_KTY_FOR_ALG = {"RS": "RSA", "PS": "RSA", "ES": "EC"}
_JWKS_MIN_REFRESH = 60  # unknown kids / bad signatures re-read the key set at most once a minute


def _usable_key(k: Any, alg: str) -> bool:
    return (
        isinstance(k, dict)
        and k.get("use") in (None, "sig")
        and k.get("kty") == _KTY_FOR_ALG.get(alg[:2])
        and k.get("alg") in (None, alg)  # a key published for one algorithm isn't used with another
    )


async def _jwk_for(jwks_uri: str, kid: str | None, alg: str, refresh: bool = False) -> Any:
    for attempt in (0, 1):  # a second pass re-reads the key set once, for rotated keys
        hit = _jwks.get(jwks_uri)
        age = time.monotonic() - hit[0] if hit else None
        stale = age is None or age >= _CACHE_SECONDS
        if stale or ((refresh or attempt == 1) and age >= _JWKS_MIN_REFRESH):
            _jwks[jwks_uri] = (time.monotonic(), await _fetch_json(jwks_uri, "signing keys"))
        elif attempt == 1:
            break  # read moments ago: don't let forged tokens make us hammer the provider
        raw = _jwks[jwks_uri][1].get("keys", [])
        keys = [k for k in (raw if isinstance(raw, list) else []) if _usable_key(k, alg)]
        if kid:
            keys = [k for k in keys if k.get("kid") == kid]
        if len(keys) == 1 or (keys and not kid):
            try:
                return jwt.PyJWK(keys[0]).key
            except jwt.PyJWTError as exc:
                raise OidcError("The sign-in provider's signing key can't be used.") from exc
    raise OidcError("The sign-in token was signed with a key the provider doesn't publish.")


# ── The flow ──────────────────────────────────────────────────────────────────


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _state_cookie(payload: dict) -> str:
    claims = {**payload, "typ": "oidc-state", "exp": datetime.now(UTC) + timedelta(seconds=STATE_SECONDS)}
    return jwt.encode(claims, config.JWT_SECRET, algorithm="HS256")


def _read_state(cookie: str | None) -> dict:
    try:
        claims = jwt.decode(cookie or "", config.JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        claims = None
    if not claims or claims.get("typ") != "oidc-state":
        raise OidcError("The sign-in took too long or was started in another browser. Please try again.")
    return claims


async def start_login(s: OidcSettings, request: Any, channel: str = "") -> tuple[str, str]:
    """(provider URL to send the browser to, value of the state cookie)."""
    doc = await discover(s.issuer)
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    scopes = s.scopes.split()
    if "openid" not in scopes:
        scopes.insert(0, "openid")
    params = {
        "response_type": "code",
        "client_id": s.client_id,
        "redirect_uri": redirect_uri(request),
        "scope": " ".join(scopes),
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    url = str(httpx.URL(doc["authorization_endpoint"]).copy_merge_params(params))
    return url, _state_cookie({"st": state, "nonce": nonce, "cv": verifier, "ch": channel})


async def finish_login(s: OidcSettings, request: Any, code: str, state: str, cookie: str | None) -> tuple[dict, dict]:
    """Validate the return from the provider. Returns (ID token claims, the state cookie's data)."""
    saved = _read_state(cookie)
    if not state or not hmac.compare_digest(str(saved.get("st", "")), state):
        raise OidcError("The sign-in response didn't match the request (wrong state). Please try again.")
    doc = await discover(s.issuer)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(request),
        "code_verifier": saved["cv"],
        "client_id": s.client_id,
    }
    kwargs: dict = {}
    methods = doc.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    if "client_secret_basic" in methods:
        kwargs["auth"] = httpx.BasicAuth(_form_quote(s.client_id), _form_quote(s.client_secret))
    else:
        data["client_secret"] = s.client_secret
    try:
        async with _client() as c:
            r = await c.post(doc["token_endpoint"], data=data, headers={"Accept": "application/json"}, **kwargs)
        tokens = r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OidcError("Could not reach the sign-in provider to finish signing in.") from exc
    if r.status_code != 200 or not isinstance(tokens, dict) or not tokens.get("id_token"):
        logger.warning(
            "oidc: token request refused (%s %s)",
            r.status_code,
            str(tokens.get("error"))[:60] if isinstance(tokens, dict) else "",
        )
        raise OidcError("The sign-in provider refused the sign-in. Check the client ID and secret.")
    claims = await _verify_id_token(s, doc, tokens["id_token"], saved["nonce"])
    await _merge_userinfo(s, doc, claims, tokens.get("access_token"))
    return claims, saved


def _form_quote(value: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(value)


def _decode(s: OidcSettings, doc: dict, token: str, key: Any, alg: str) -> dict:
    return jwt.decode(
        token,
        key,
        algorithms=[alg],
        audience=s.client_id,
        issuer=doc["issuer"],
        leeway=60,
        options={"require": ["exp", "iss", "aud", "sub"]},
    )


async def _verify_id_token(s: OidcSettings, doc: dict, token: str, nonce: str) -> dict:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise OidcError("The sign-in token is not valid.") from exc
    alg = header.get("alg")
    if alg not in ALGORITHMS:
        raise OidcError("The sign-in token uses a signature type TunerDeck doesn't accept.")
    try:
        try:
            claims = _decode(s, doc, token, await _jwk_for(doc["jwks_uri"], header.get("kid"), alg), alg)
        except jwt.InvalidSignatureError:  # maybe the provider rotated its keys: read them again, once
            claims = _decode(s, doc, token, await _jwk_for(doc["jwks_uri"], header.get("kid"), alg, True), alg)
    except jwt.InvalidSignatureError as exc:
        raise OidcError("The sign-in token's signature is wrong. It wasn't signed by your provider.") from exc
    except jwt.ExpiredSignatureError as exc:
        raise OidcError("The sign-in token has expired. Please try again.") from exc
    except jwt.InvalidAudienceError as exc:
        raise OidcError("The sign-in token is for a different application (wrong client ID).") from exc
    except jwt.InvalidIssuerError as exc:
        raise OidcError("The sign-in token comes from a different provider than the one configured.") from exc
    except jwt.PyJWTError as exc:
        raise OidcError("The sign-in token could not be verified.") from exc
    aud = claims.get("aud")
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != s.client_id:
        raise OidcError("The sign-in token is for a different application (wrong client ID).")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise OidcError("The sign-in token has no subject.")
    if not isinstance(claims.get("nonce"), str) or not hmac.compare_digest(claims["nonce"], nonce):
        raise OidcError("The sign-in token doesn't belong to this sign-in attempt (wrong nonce). Please try again.")
    return claims


async def _merge_userinfo(s: OidcSettings, doc: dict, claims: dict, access_token: str | None) -> None:
    """Fill in a missing username or groups claim from the userinfo endpoint (optional; failures are ignored)."""
    endpoint = doc.get("userinfo_endpoint")
    if not endpoint or not access_token:
        return
    if claim_value(claims, s.username_claim) and claim_value(claims, s.groups_claim) is not None:
        return
    try:
        info = await _fetch_json(endpoint, "user details", headers={"Authorization": f"Bearer {access_token}"})
    except OidcError:
        return
    if info.get("sub") != claims.get("sub"):
        return
    for key, value in info.items():
        claims.setdefault(key, value)


def claim_value(claims: dict, path: str) -> Any:
    """A claim by name; a dotted name ("realm_access.roles") also walks into nested objects."""
    if path in claims:
        return claims[path]
    node: Any = claims
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def groups_of(claims: dict, path: str) -> list[str]:
    value = claim_value(claims, path)
    if isinstance(value, str):
        # One group, or a comma-separated list. Never split on spaces: "TV Admins" must not become "Admins".
        return split_list(value)
    if isinstance(value, list):
        return [str(v) for v in value if isinstance(v, (str, int))]
    return []


# ── Accounts ──────────────────────────────────────────────────────────────────

_USERNAME_OK = re.compile(r"[^A-Za-z0-9_.@-]+")


def clean_username(raw: Any, subject: str) -> str:
    name = _USERNAME_OK.sub("", str(raw or "").strip().replace(" ", "_"))[:56]
    return name or "user-" + hashlib.sha256(subject.encode()).hexdigest()[:8]


async def _unique_username(db: AsyncSession, base: str) -> str:
    n = 1
    while True:
        candidate = base if n == 1 else f"{base}-{n}"
        taken = await db.scalar(
            select(func.count()).select_from(User).where(func.lower(User.username) == candidate.lower())
        )
        if not taken:
            return candidate
        n += 1


async def _active_admins(db: AsyncSession) -> int:
    return (
        await db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.is_active.is_(True)))
        or 0
    )


async def resolve_user(db: AsyncSession, s: OidcSettings, claims: dict) -> User:
    """The TunerDeck user for a validated ID token, creating or linking one as the settings allow."""
    issuer, subject = s.issuer, claims["sub"]
    groups = groups_of(claims, s.groups_claim)
    if s.allowed_groups and not set(groups) & set(s.allowed_groups):
        raise OidcError("Your account isn't in a group that may use TunerDeck. Ask your admin for access.")
    wanted = clean_username(claim_value(claims, s.username_claim) or claims.get("email"), subject)

    identity = (
        await db.execute(select(OidcIdentity).where(OidcIdentity.issuer == issuer, OidcIdentity.subject == subject))
    ).scalar_one_or_none()
    user = await db.get(User, identity.user_id) if identity else None
    if identity is not None and user is None:
        await db.delete(identity)  # orphan from a deleted user: never follow it
        await db.flush()
    if user is None:
        user = await _link_or_create(db, s, issuer, subject, wanted)
    if not user.is_active:
        raise OidcError("This account is disabled. Ask your admin.")

    if s.admin_groups:
        target = "admin" if set(groups) & set(s.admin_groups) else s.default_role
        if target != user.role:
            if user.role == "admin" and await _active_admins(db) <= 1:
                logger.warning("oidc: kept %s as admin (the last active admin is never demoted)", user.username)
            else:
                logger.info("audit: %s is now %s (from the provider's groups)", user.username, target)
                user.role = target
    await db.commit()
    return user


async def _link_or_create(db: AsyncSession, s: OidcSettings, issuer: str, subject: str, wanted: str) -> User:
    user = None
    if s.link_users:
        user = (await db.execute(select(User).where(func.lower(User.username) == wanted.lower()))).scalar_one_or_none()
        if user is not None:
            other = await db.scalar(
                select(func.count())
                .select_from(OidcIdentity)
                .where(OidcIdentity.issuer == issuer, OidcIdentity.user_id == user.id)
            )
            if other:
                raise OidcError("That TunerDeck account is already linked to a different provider account.")
    if user is None:
        if not s.auto_create:
            raise OidcError("You don't have a TunerDeck account yet. Ask your admin to add you.")
        user = User(
            username=await _unique_username(db, wanted),
            hashed_password=hash_password(secrets.token_urlsafe(32)),  # nobody knows it: provider sign-in only
            role=s.default_role,
        )
        db.add(user)
        await db.flush()
        logger.info("audit: created %s from single sign-on", user.username)
    db.add(OidcIdentity(issuer=issuer, subject=subject, user_id=user.id))
    await db.flush()
    return user
