# Security

OTADeck is a self-hosted app for a household. It holds user accounts, a link to your tuners and, optionally,
a connection to your single sign-on provider. This page explains how it protects them, what a review of the
v1.0.0 sign-in and permission features found, and how to report a problem.

## Reporting a vulnerability

Please **don't open a public issue** for a security problem. Report it privately through
[GitHub security advisories](https://github.com/mzac/otadeck/security/advisories/new) (the repository's
**Security** tab → **Report a vulnerability**). Include the version (`/health` shows it), how you run OTADeck
(Docker, Kubernetes, Home Assistant) and the steps to reproduce. You'll get a reply within a few days; fixes are
released as soon as they are ready and credited in the changelog unless you prefer otherwise. Only the latest
release is supported. (The same policy is in [SECURITY.md](../SECURITY.md).)

## How it is protected

- **Sessions** are signed cookies (HS256 with the per-install `.jwt_secret`), `HttpOnly`, `SameSite=Lax`,
  `Secure` when `COOKIE_SECURE=true`. The account is re-read on every request: disabling a user, changing their
  role or password takes effect at once (a password change signs out every other session).
- **Permissions**: every request resolves to a *principal* (admin, viewer, guest; an admin's "View as" uses the
  role being viewed). Every API route declares the permission it needs and a test fails if one doesn't.
- **Viewers and guests never see device addresses, IDs or `DeviceAuth`.**
- **Sign-in throttling** per IP and per username; "Watch as guest" is limited per IP.
- **Two-factor** (TOTP): secrets encrypted at rest, recovery codes stored as keyed hashes, codes accepted once.
- **Single sign-on**: authorization code + PKCE, signed state cookie, nonce, issuer/audience/expiry checks,
  asymmetric signatures only.
- **HTTP**: cross-site state changes are refused, request bodies are size-limited, API answers are never cached
  (`Cache-Control: no-store`), and every answer has `X-Content-Type-Options: nosniff` and
  `Referrer-Policy: same-origin`.
- **Logs** never contain passwords, 2FA codes, tickets, playlist keys, single sign-on codes or the HDHomeRun DeviceAuth token (database and HTTP client libraries are held at WARNING even when LOG_LEVEL=DEBUG).

## Review of the v1.0.0 sign-in and permission features (December 2026)

Scope: everything added since 0.x (permissions and View as, guest access, two-factor sign-in, single sign-on,
config export/import, guest tile limit, account menu, Home Assistant sign-in) and the session/auth core.
Result per area: **fixed** (with a regression test in `tests/test_security.py` unless named), **ok** (checked, no
change), or **accepted risk** (with the reason).

### Permissions

| Area | Result |
|---|---|
| Every API route declares a permission (incl. HLS playlist/segment URLs `/api/streams/{id}/…`) | ok: enforced by `test_every_route_declares_what_it_needs` and the role matrix test |
| HLS files of another person's stream | ok: 404 unless it is yours (admins may open any); stream IDs are random UUIDs |
| `/m3u/{key}/…` links | ok: authorised by the 256-bit playlist key only, not by any cookie; guests and View as guest can't create or read keys |
| View as: reaching admin endpoints, nesting, choosing `admin` | ok: the server applies the viewed role to every request; only `viewer`/`guest` accepted; the claim is ignored unless the account is still an admin |
| Guest calling playlists, settings, devices, users, export/import | ok: 403 |
| Viewers seeing device addresses / IDs | ok: whitelisted fields only |

### Guests

| Area | Result |
|---|---|
| Revocation | ok: turning guest access off (Settings or import) bumps the guest epoch, so every guest cookie is refused at its next request, and stops guest streams |
| Tuner use / preemption | ok: guests are capped by "Tuners guests may use", one tuner always stays free for signed-in people, guests can never preempt signed-in users |
| Piling up viewers with a script | **fixed**: a guest session may have at most 8 open streams (`GUEST_MAX_VIEWERS`; the UI shows at most 4) |
| Minting sessions | ok: 10 per IP per hour |
| Re-enabling guest access with `GUEST_ACCESS` pinned in the environment | accepted risk: old guest cookies (12 h) become valid again after a restart that flips it back on; switch it off in the UI to revoke instead |

### Two-factor sign-in

| Area | Result |
|---|---|
| Skipping the second step (using the ticket as a session cookie) | ok: tickets carry `kind=2fa` and are refused as sessions |
| Ticket reuse / guessing | ok: single use, 5 minutes, 5 wrong codes burn it, plus the per-user/IP throttle |
| TOTP replay | ok: a step is accepted once (atomic update) |
| The code that turned 2FA on could be used again to sign in within ~90 s | **fixed**: enabling records that step as used |
| Recovery codes | ok: ~49 bits, keyed hashes, constant-time compare, removed atomically when used |
| Password change / admin reset | ok: changing a password keeps 2FA; an admin reset of a password doesn't touch 2FA; resetting your own 2FA needs password + code |
| Single sign-on and Home Assistant users | accepted risk (by design): the provider / Home Assistant is responsible for the second factor, so "Require two-factor for admins" doesn't apply to them |
| Timing-safe comparisons (codes, recovery hashes, OIDC state/nonce) | ok: `hmac.compare_digest` |

### Passwords and sessions

| Area | Result |
|---|---|
| Unknown usernames answered faster than wrong passwords (tells which names exist) | **fixed**: a dummy bcrypt check runs for unknown names |
| Guessing the current password through Change password with a stolen session | **fixed**: throttled like sign-in |
| Signing out doesn't revoke the cookie server-side | accepted risk: sessions are stateless; the cookie is deleted from the browser, and a password change, disabling the user or rotating `.jwt_secret` revokes all of a user's sessions |
| "Must change password" is enforced by the web app, not the API | accepted risk: it only guards the documented default `admin/admin` and admin-set temporary passwords, both of which the holder already knows |
| Throttle counters are in memory | accepted risk: reset on restart; one replica |

### Single sign-on (OpenID Connect)

| Area | Result |
|---|---|
| State / nonce / PKCE | ok: random state, nonce and S256 verifier in a signed, 10-minute, path-scoped cookie; a mismatched state is refused |
| Issuer mix-up | ok: one provider is configured; the discovery document's issuer must equal the configured one and the ID token's `iss` must match |
| Open redirect via the return address | ok: only a channel number matching `[A-Za-z0-9._-]{1,16}` is kept; redirects always go to `/` or `/login` |
| Algorithm confusion | **fixed (hardening)**: besides allowing only RS/PS/ES algorithms, a published key must be of the matching type (never a symmetric `oct` key) and, when it names an algorithm, the same one |
| JWKS caching / refresh | **fixed**: refreshed after an hour or on an unknown key, but at most once a minute, so forged tokens can't make OTADeck hammer the provider |
| Groups claim types | **fixed**: a single string like `"TV Admins"` was split on spaces into `TV` and `Admins`, which could match an admin group; strings are now split on commas only. Lists of strings/numbers are used; objects are ignored |
| "Link existing users by username" | accepted risk (off by default): only turn it on if users can't choose their own username at the provider, or someone could claim an existing account, including an admin's |
| `http://` issuers | accepted risk: allowed for providers on the local network; use https anywhere else |
| Client secret | ok: write-only, never returned or exported |

### Config export / import

| Area | Result |
|---|---|
| Export / import / preview without admin (incl. View as and guests) | ok: 403 |
| Secrets in the export | ok: never the login secret, playlist keys, SSO client secret, 2FA secrets or recovery codes; password hashes only when asked |
| File size | **fixed**: requests are limited to 1 MiB, the import endpoints to 10 MiB (413) |
| Malicious JSON (wrong types for settings) | **fixed**: a setting whose value has the wrong type is skipped with a warning instead of failing the import |
| Usernames, roles, password hashes | ok: validated (name pattern, `admin`/`viewer`, bcrypt format); the importing admin and the last admin are always kept |
| Single sign-on links in the file | accepted risk: an import is trusted admin input; only import files you exported yourself |
| Zip / path safety | ok: the web app never accepts zip uploads; `cli restore` (server stopped, run by the host admin) only extracts the two known file names |

### Home Assistant

| Area | Result |
|---|---|
| `X-Remote-User-*` / `X-Ingress-Path` from anyone but the Supervisor | ok outside the next item: only believed in Home Assistant mode and only from `HA_INGRESS_PEER` |
| `X-Forwarded-For: 172.30.32.2` through a trusted proxy (or `TRUSTED_PROXIES=*`) made any client look like the Supervisor, so it could sign in as any Home Assistant user, including an admin | **fixed**: the check uses the real TCP peer, recorded before proxy headers are applied |
| Ingress path | ok: strict pattern, no `..` or `//`; redirects keep the prefix and never point to another host |

### HTTP and logs

| Area | Result |
|---|---|
| CSRF | **fixed (hardening)**: all state changes are already non-GET, and JSON bodies are required where a body is taken; `SameSite=Lax` keeps the cookie off cross-site POSTs, but not off *same-site* ones (another app on the same host name or IP, another port). API POST/PUT/PATCH/DELETE requests whose `Sec-Fetch-Site` is `cross-site` or `same-site` are now refused (403); older browsers fall back to comparing `Origin` with the Host, `X-Forwarded-Host` or `PUBLIC_URL` |
| Cache-Control on auth answers | **fixed**: every API answer is `no-store` unless the route sets its own (HLS: `no-cache, no-store`; the keyed XMLTV guide is now `private`) |
| Content sniffing / referrers | **fixed**: `nosniff` and `Referrer-Policy: same-origin` everywhere |
| Clickjacking (`X-Frame-Options`) | accepted risk: not set, because Home Assistant (Ingress and iframe panels) shows OTADeck in a frame |
| Log redaction | **fixed**: the access log now also hides the single sign-on `code`/`state` query values (playlist keys were already hidden); audit lines never contain secrets |
| Server-side requests to admin-entered addresses (HDHomeRun hosts, SSO issuer) | accepted risk: admin-only settings |

## Behind a reverse proxy

Set `TRUSTED_PROXIES` to your proxy's address so the login throttle sees real client IPs, and forward the
original `Host` (or set `PUBLIC_URL`) so browsers without `Sec-Fetch-Site` pass the cross-site check. See
[deployment.md](deployment.md#reverse-proxies-and-https).
