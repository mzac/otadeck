"""A tiny OpenID Connect provider for developing and testing TunerDeck's single sign-on.

Not secure on purpose: anyone who can reach it can sign in as any test user.

    cd tools/fake-oidc && uvicorn fake_oidc:app --host 127.0.0.1 --port 5601

Settings (environment): FAKE_OIDC_ISSUER (default http://127.0.0.1:5601), FAKE_OIDC_CLIENT_ID (tunerdeck-test),
FAKE_OIDC_CLIENT_SECRET (test-secret). Register http://127.0.0.1:<app port>/api/auth/oidc/callback as redirect URI.
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import secrets
import time
from urllib.parse import parse_qs, urlencode

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

# name -> (default groups, email)
USERS = {
    "alice": (["tv-admins", "tv-users"], "alice@example.test"),
    "bob": (["tv-users"], "bob@example.test"),
    "carol": (["guests"], "carol@example.test"),
}


def create_app(issuer: str | None = None, client_id: str | None = None, client_secret: str | None = None) -> FastAPI:
    issuer = (issuer or os.getenv("FAKE_OIDC_ISSUER", "http://127.0.0.1:5601")).rstrip("/")
    client_id = client_id or os.getenv("FAKE_OIDC_CLIENT_ID", "tunerdeck-test")
    client_secret = client_secret or os.getenv("FAKE_OIDC_CLIENT_SECRET", "test-secret")
    app = FastAPI(title="fake-oidc")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "fake-key-1"
    codes: dict[str, dict] = {}

    # Test knobs: tests change these to make the provider misbehave.
    app.state.knobs = {
        "aud": None,  # token audience override
        "exp_offset": 3600,  # seconds from now
        "nonce": None,  # nonce override
        "sign_key": None,  # a different private key to sign with (wrong signature)
        "userinfo_only_groups": False,  # leave groups out of the ID token, serve them from userinfo
        "calls": [],
    }
    app.state.key, app.state.kid, app.state.issuer = key, kid, issuer

    def jwk() -> dict:
        data = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        return {**data, "kid": kid, "use": "sig", "alg": "RS256"}

    @app.get("/.well-known/openid-configuration")
    async def discovery():
        return {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "userinfo_endpoint": f"{issuer}/userinfo",
            "jwks_uri": f"{issuer}/jwks",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        }

    @app.get("/jwks")
    async def jwks():
        return {"keys": [jwk()]}

    @app.get("/authorize", response_class=HTMLResponse)
    async def authorize(request: Request):
        q = request.query_params
        if q.get("client_id") != client_id:
            raise HTTPException(400, "unknown client_id")
        if q.get("response_type") != "code" or q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            raise HTTPException(400, "authorization code + PKCE (S256) required")
        keep = "".join(
            f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(q[k])}">'
            for k in ("redirect_uri", "state", "nonce", "code_challenge", "scope")
            if k in q
        )
        options = "".join(
            f'<option value="{n}">{n} (groups: {", ".join(g) or "none"})</option>' for n, (g, _e) in USERS.items()
        )
        return f"""<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Test SSO</title><body style="font-family:sans-serif;max-width:26rem;margin:3rem auto;padding:0 1rem">
<h1>Test SSO</h1><p>Pick a test user to sign in as.</p>
<form method="post" action="{issuer}/authorize">{keep}
<p><label>User <select name="user" id="user">{options}</select></label></p>
<p><label>Groups (comma separated, empty = the user's own) <input name="groups" id="groups"></label></p>
<p><button type="submit" id="approve">Sign in</button>
<button type="submit" name="deny" value="1">Cancel</button></p></form></body>"""

    async def _form(request: Request) -> dict:
        raw = (await request.body()).decode()
        return {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}

    @app.post("/authorize")
    async def authorize_submit(request: Request):
        f = await _form(request)
        redirect_uri, state, nonce = f.get("redirect_uri", ""), f.get("state", ""), f.get("nonce", "")
        code_challenge, scope, user, groups, deny = (
            f.get("code_challenge", ""),
            f.get("scope", ""),
            f.get("user", "alice"),
            f.get("groups", ""),
            f.get("deny", ""),
        )
        sep = "&" if "?" in redirect_uri else "?"
        if deny:
            return RedirectResponse(f"{redirect_uri}{sep}{urlencode({'error': 'access_denied', 'state': state})}", 303)
        if user not in USERS:
            raise HTTPException(400, "unknown test user")
        code = secrets.token_urlsafe(16)
        chosen = [g.strip() for g in groups.split(",") if g.strip()] or USERS[user][0]
        codes[code] = {
            "user": user,
            "groups": chosen,
            "nonce": nonce,
            "challenge": code_challenge,
            "redirect_uri": redirect_uri,
            "scope": scope,
            "at": time.time(),
        }
        return RedirectResponse(f"{redirect_uri}{sep}{urlencode({'code': code, 'state': state})}", 303)

    def _client_ok(request: Request, form: dict, authz: str | None) -> bool:
        from urllib.parse import unquote_plus

        if authz and authz.lower().startswith("basic "):
            try:
                cid, _, secret = base64.b64decode(authz[6:]).decode().partition(":")
            except ValueError:
                return False
            return unquote_plus(cid) == client_id and unquote_plus(secret) == client_secret
        return form.get("client_id") == client_id and form.get("client_secret") == client_secret

    @app.post("/token")
    async def token(request: Request):
        form = await _form(request)
        app.state.knobs["calls"].append("token")
        if not _client_ok(request, form, request.headers.get("authorization")):
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        data = codes.pop(form.get("code", ""), None)
        if form.get("grant_type") != "authorization_code" or data is None:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if form.get("redirect_uri") != data["redirect_uri"]:
            return JSONResponse(
                {"error": "invalid_grant", "error_description": "redirect_uri mismatch"}, status_code=400
            )
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        if challenge != data["challenge"]:
            return JSONResponse({"error": "invalid_grant", "error_description": "PKCE check failed"}, status_code=400)
        k = app.state.knobs
        name = data["user"]
        now = int(time.time())
        claims = {
            "iss": issuer,
            "sub": f"sub-{name}",
            "aud": k["aud"] or client_id,
            "iat": now,
            "exp": now + k["exp_offset"],
            "nonce": k["nonce"] if k["nonce"] is not None else data["nonce"],
            "preferred_username": name,
            "email": USERS[name][1],
            "name": name.title(),
        }
        if not k["userinfo_only_groups"]:
            claims["groups"] = data["groups"]
        access = secrets.token_urlsafe(16)
        app.state.tokens = getattr(app.state, "tokens", {})
        app.state.tokens[access] = {**claims, "groups": data["groups"]}
        id_token = jwt.encode(claims, k["sign_key"] or key, algorithm="RS256", headers={"kid": kid})
        return {"access_token": access, "token_type": "Bearer", "expires_in": 3600, "id_token": id_token}

    @app.get("/userinfo")
    async def userinfo(request: Request):
        tok = request.headers.get("authorization", "")[7:]
        claims = getattr(app.state, "tokens", {}).get(tok)
        if claims is None:
            return JSONResponse({"error": "invalid_token"}, status_code=401)
        return {k: claims[k] for k in ("sub", "preferred_username", "email", "name", "groups")}

    return app


app = create_app()
