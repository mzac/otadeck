# Configuration

OTADeck is configured with environment variables, and admins can change
the device settings from **Settings** in the UI.

Precedence: **environment variable → value saved in the UI → default**. A field
set by an environment variable is read-only in the UI.

## Device and streaming

| Variable | UI | Default | Description |
|---|---|---|---|
| `HDHOMERUN_HOST` | ✅ | — | IP/hostname of the HDHomeRun, or a **comma-separated list** for several: `192.168.1.100,192.168.1.101:8080`. Each entry is `host` or `host:port`. OTADeck uses all their tuners as one pool. Use **Settings → HDHomeRun → Find devices** if you don't know them. Pinned by the variable = read-only in the UI |
| `HDHOMERUN_PORT` | ✅ | `80` | HTTP API port for entries in the list that don't give one. Streams come from the URLs in each device's lineup (normally port 5004) |
| `MAX_STREAMS` | ✅ | no cap | Optional overall cap on tuners OTADeck may use, across **all** users and devices (1–32). Without it the limit is the total tuner count of the HDHomeRun devices that answer. Viewers of the same channel share one tuner, so this limits how many *different* channels are open. Use it to leave tuners for TVs and other apps |
| `MAX_TRANSCODES` | | auto | Max concurrent ffmpeg transcodes. Auto (unset or `auto`) = one per tuner, following the tuner limit, so two FLEX 4Ks give 8; set a number to protect a small CPU (one per channel + quality, shared by its viewers, plus each transcoded M3U stream). `0` = unlimited. When full, a viewer of a channel that already has an encoder at another quality joins it (the UI shows the quality it got); anyone else gets `429 The server is busy`. Size RAM and CPU for this number |
| `GUEST_ACCESS` | ✅ | off (admin decides) | `true`/`false` pins "Watch as guest" on or off and locks the **Guest access** switch in Settings → Users. Unset: the admin switches it in the UI (off by default). The number of tuners guests may use is set in the UI only |
| `DEFAULT_QUALITY` | ✅ | `medium` | Used when a viewer hasn't picked a quality. `low` = 360p ~0.9 Mbit/s, `medium` = 540p ~1.9 Mbit/s, `high` = 720p ~3.6 Mbit/s |
| `STREAM_IDLE_TIMEOUT` | | `30` | Seconds without playlist/segment requests before a stream is stopped |
| `FFMPEG_PRESET` | | `veryfast` | x264 speed/quality trade-off: `ultrafast`, `superfast`, `veryfast`, `faster`, `fast` |
| `FFMPEG_THREADS` | | `2` | Threads for each x264 encode, so one transcode can't use every core |
| `FFMPEG_PATH` | | `ffmpeg` | Path to the ffmpeg binary |
| `HLS_DIR` | | `/tmp/otadeck-hls` | Where live segments are written. Mount a tmpfs here (RAM: it counts toward the container's memory limit; ~15 MB per encoder at medium) |

Viewers can override the quality for their own device in **Settings → Playback**.

## Guide

| Variable | Default | Description |
|---|---|---|
| `GUIDE_URL` | `https://api.hdhomerun.com/api/guide` | Guide endpoint. Only change it for testing (the fake tuner serves `/api/guide`) |
| `GUIDE_CACHE_SECONDS` | `900` | How long guide responses are cached |

The guide uses the device's `DeviceAuth` token from `/discover.json`. It works
with any current HDHomeRun firmware, and doesn't need an HDHomeRun DVR
subscription for the basic listings.

## Other apps (M3U / XMLTV)

| Variable | Default | Description |
|---|---|---|
| `PUBLIC_URL` | — | Base URL written into playlists and guide links, e.g. `https://tv.example.com`. Defaults to the address the request came in on |

Each user turns their links on in **Settings → Use with other apps**. Links
contain a per-user key, and a user can replace it (which revokes the old links)
or turn it off. The key is redacted from the access log.

## Updates

| Variable | Default | Description |
|---|---|---|
| `UPDATE_CHECK` | `true` | Ask GitHub (`api.github.com`) for the latest release every 6 h and show admins a notice. `false` = never contact GitHub |
| `UPDATE_CHECK_REPO` | `mzac/otadeck` | Repository to check (for forks) |

HDHomeRun firmware status comes from the device itself and needs no setting.

## Accounts and sessions

| Variable | Default | Description |
|---|---|---|
| `ADMIN_USERNAME` | `admin` | First admin account, created only when the database is empty |
| `ADMIN_PASSWORD` | — | Its password. If unset, it is `admin` and must be changed at first sign-in |
| `SESSION_HOURS` | `168` (7 days) | Sign-in lifetime |
| `COOKIE_SECURE` | `false` | Mark the session cookie `Secure`. Set `true` behind HTTPS |
| `TRUSTED_PROXIES` | — | Comma-separated IPs or CIDRs of your reverse proxy (e.g. `172.16.0.0/12`). `X-Forwarded-For` / `X-Forwarded-Proto` are believed only from these addresses; empty means never (uvicorn's own `--forwarded-allow-ips` / `FORWARDED_ALLOW_IPS` is overridden by this setting). Used for the real client IP in login throttling |
| `JWT_SECRET` | generated | Signing key for sessions. If unset, a random key is created and stored in `/data/.jwt_secret` |

The session cookie is named `td_session_` plus 8 characters derived from `JWT_SECRET`. Browsers share cookies
between ports on one host, so this keeps several OTADecks on the same machine (say `:8080` and `:8090`) from
signing each other out. Changing the key signs everyone out, as before.

## Storage and logging

| Variable | Default | Description |
|---|---|---|
| `DATA_DIR` | `/data` | Persistent data directory |
| `PUID` / `PGID` | `1000` | Container only: the app drops to this user/group after making `/data` and the HLS folder writable. Ignored when the container is started as non-root (Kubernetes `runAsUser`, `docker --user`) |
| `DATABASE_PATH` | `$DATA_DIR/otadeck.db` | SQLite database file |
| `STATIC_DIR` | `<app>/static` | Folder with the built web app (the container sets it; only change it when running from source with a different build folder) |
| `OTADECK_VERSION` | `dev` | Version shown in the UI and used by the update check. Set by the image at build time; `TUNERDECK_VERSION` is still read as a fallback for upgrades from 0.1.0 |
| `LOG_LEVEL` | `INFO` | `DEBUG` also logs ffmpeg's messages per stream |
| `TZ` | UTC | Container time zone (log timestamps only; the guide uses the browser's time zone) |

## Home Assistant app

Run as a Home Assistant app, options from `/data/options.json` fill `HDHOMERUN_HOST`, `MAX_STREAMS`, `DEFAULT_QUALITY`, `PUBLIC_URL` and `LOG_LEVEL` unless those variables are set. `HA_ADDON=1` / `SUPERVISOR_TOKEN` force Home Assistant mode, `HA_OPTIONS_PATH` moves the options file and `HA_INGRESS_PEER` (default `172.30.32.2`, comma list) is the only peer whose `X-Remote-User-*` / `X-Ingress-Path` headers are believed. See [home-assistant.md](home-assistant.md).

## Single sign-on (OpenID Connect)

Optional. Let people sign in with Authentik, Keycloak, Authelia, Pocket ID, Google, Microsoft Entra or any other OpenID Connect provider. Set the variables below, or fill in **Settings → Sign-in** (admins). A field set by a variable is locked in the UI. The client secret is write-only: it is never shown again.

Register this **redirect URI** at your provider (Settings → Sign-in shows the exact value): `PUBLIC_URL` + `/api/auth/oidc/callback`, for example `https://tv.example.com/api/auth/oidc/callback`. Without `PUBLIC_URL` it is built from the address of the request (behind a proxy, set `TRUSTED_PROXIES` so the https address is believed). OTADeck uses the authorization code flow with PKCE (S256) and checks the ID token's signature (RS256/ES256 and similar, from the provider's published keys), issuer, audience, expiry and nonce.

| Variable | Default | Description |
|---|---|---|
| `OIDC_ISSUER` | — | Issuer URL of the provider; `/.well-known/openid-configuration` must be reachable from the OTADeck server |
| `OIDC_CLIENT_ID` | — | Client ID registered for OTADeck |
| `OIDC_CLIENT_SECRET` | — | Client secret (confidential client) |
| `OIDC_SCOPES` | `openid profile email groups` | Scopes to request (`openid` is always added). Google has no `groups` scope: use `openid profile email` |
| `OIDC_BUTTON_LABEL` | `SSO` | The sign-in page shows "Sign in with *label*" |
| `OIDC_AUTO_CREATE` | `false` | Create an account at a person's first sign-in. Off: they are told to ask an admin |
| `OIDC_DEFAULT_ROLE` | `viewer` | Role of new accounts, and of everyone not in an admin group |
| `OIDC_ADMIN_GROUPS` | — | Comma-separated groups whose members are admins. Checked at every sign-in; others get the default role. The last active admin is never demoted. Empty: roles are only changed in Users, and a manually promoted admin stays admin |
| `OIDC_ALLOWED_GROUPS` | — | Comma-separated groups; only their members may sign in. Empty: everyone the provider lets in |
| `OIDC_USERNAME_CLAIM` | `preferred_username` | Claim used as the username (made unique if taken). A dotted name reads a nested claim |
| `OIDC_GROUPS_CLAIM` | `groups` | Claim that lists the groups (a list, or a comma-separated string, never split on spaces; dotted names allowed, e.g. `realm_access.roles`) |
| `LOCAL_LOGIN` | `false` | `true` always shows the password form on the sign-in page, even if an admin chose to hide it (break-glass) |

Two more switches live only in Settings → Sign-in: **Link existing users by username** (off: a first sign-in never takes over an existing account) and **Hide password sign-in** (takes effect only while at least one active admin has signed in with the provider, so you can't lock yourself out; the password API stays available and `LOCAL_LOGIN=true` shows the form again).

Accounts: each provider account (issuer + subject) is linked to one OTADeck user. Auto-created users have a random local password nobody knows, so they sign in with the provider only. Disabled users can't sign in. A single-sign-on session skips OTADeck's own two-factor step and the "Require two-factor for admins" gate: the provider is responsible for that.

### Provider examples

Always: redirect URI as above, confidential client, scopes `openid profile email` plus a groups claim.

- **Authentik**: create an OAuth2/OpenID provider (client type Confidential, redirect URI strict match) and an application. Issuer: `https://authentik.example.com/application/o/<application-slug>/` (the trailing slash matters). Groups arrive in the `groups` claim with the default `profile` scope mapping.
- **Keycloak**: client with *Client authentication* on and *Standard flow* only; issuer `https://keycloak.example.com/realms/<realm>`. Add a *Group Membership* mapper (token claim name `groups`, full path off, add to ID token), or use `OIDC_GROUPS_CLAIM=realm_access.roles` for realm roles.
- **Authelia**: add a client under `identity_providers.oidc.clients` with `client_secret` (hashed), `authorization_policy`, `redirect_uris` and scopes `openid profile email groups`; issuer is your Authelia address, e.g. `https://auth.example.com`. Authelia sends `preferred_username` and `groups`.
- **Pocket ID**: create an OIDC client, copy its ID and secret, issuer is your Pocket ID address. Turn on *Restrict access to user groups* if you want, and use `OIDC_USERNAME_CLAIM=preferred_username` (the default) and `groups`.
- **Google**: create an OAuth client of type *Web application* in Google Cloud Console; issuer `https://accounts.google.com`; `OIDC_SCOPES=openid profile email`. Google has no groups, so leave the group variables empty and use `OIDC_USERNAME_CLAIM=email` (or `name`); keep **Create accounts automatically** off unless any Google account may join, and add users by hand with *Link existing users by username* (username = their email address).

OTADeck reads the provider's documents with httpx and caches them for an hour. A wrong issuer, client ID or secret shows a clear message on the sign-in page.

## Two-factor sign-in

Two-factor (TOTP) is configured in the UI, not by environment variables: users turn it on in Settings → Account; admins can switch on **Require two-factor for admins** in Settings → Users (stored in the database). TOTP secrets are encrypted with a key derived from the instance secret (`JWT_SECRET`, or the generated `DATA_DIR/.jwt_secret`), so **keep that secret with your backups**: if it changes, stored secrets can't be decrypted and users must be reset (`python -m backend.cli reset-2fa <user>`). Lockout recovery: that CLI command, or an admin's **Reset 2FA** in Settings → Users.
