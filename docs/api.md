# API

All endpoints are under `/api` and use JSON. Authentication is the `td_session_<8 hex>`
httpOnly cookie (name derived from the instance's signing key, so several OTADecks on one host don't
sign each other out; the old name `td_session` is still accepted) set by `POST /api/auth/login`. Interactive docs (OpenAPI) are
served at **`/api/docs`**.

Errors are `{"detail": "message"}` with a meaningful HTTP status.

For every endpoint: a POST/PUT/PATCH/DELETE that a browser marks as coming from another site (`Sec-Fetch-Site:
cross-site` or `same-site`, or a foreign `Origin` on older browsers) gets **403** "Cross-site request refused";
request bodies over 1 MiB (10 MiB for `/api/system/config/import*`) get **413**. API answers carry
`Cache-Control: no-store` unless noted. Scripts (no browser headers) are unaffected. See [security.md](security.md).

## Auth

| Method | Path | Who | Description |
|---|---|---|---|
| POST | `/api/auth/login` | anyone | `{username, password}` → sets cookie, returns `{user}`. 401 bad credentials, 403 disabled, 429 throttled |
| POST | `/api/auth/login/2fa` | anyone | Second sign-in step for accounts with two-factor: `{ticket, code}` (the `ticket` comes from `/login`, valid a few minutes; `code` is an authenticator code or a recovery code). Sets the cookie. 401 wrong code or expired ticket, 429 throttled |
| GET | `/api/auth/2fa` | account | `{enabled, recovery_codes_left, required}` |
| POST | `/api/auth/2fa/setup` | account | Start setup: `{secret, otpauth_uri, qr_svg}`. The secret stays pending until `enable` confirms it. 409 if already on |
| POST | `/api/auth/2fa/enable` | account | `{code}` from the authenticator app: turns two-factor on and returns the one-time recovery codes |
| POST | `/api/auth/2fa/recovery-codes` | account | `{code}`: replaces the recovery codes and returns the new ones |
| POST | `/api/auth/2fa/disable` | account | `{password, code}`: turns two-factor off (400 for a wrong password or code) |
| GET | `/api/auth/setup` | anyone | `{default_login: {username, password} \| null, guest_access, sso: {label, hide_password} \| null}`: the first-run default login, until it's changed, whether to show "Watch as guest", and the single sign-on button (null when not set up) |
| GET | `/api/auth/oidc/login` | anyone | Single sign-on: redirect to the provider (`?ch=` keeps a channel). Failures redirect to `/login?sso_error=...` |
| GET | `/api/auth/oidc/callback` | anyone | The provider's return address: validates, signs in (session cookie) and redirects to `/` |
| GET, PUT | `/api/settings/oidc` | admin | Single sign-on settings with `locked` fields and the `redirect_uri`; the client secret is write-only (`client_secret_set`) |
| GET | `/api/auth/me` | any | The signed-in principal. For guests (and an admin viewing as guest) it includes `guest_tile_limit`: the setting *Tuners guests may use*, clamped 1-4, which the UI uses to disable the "+" (new tile) buttons. Absent for everyone else |
| POST | `/api/auth/guest` | anyone | Start a guest session (cookie, 12 h, no account); returns `{user}` with `kind: "guest"`, `id: null`. 403 when guest access is off, 429 after 10 per IP per hour |
| POST | `/api/auth/logout` | anyone | Clears the cookie |
| GET | `/api/auth/me` | signed in | `{id, username, kind, role, real_role, is_admin, view_as, permissions, must_change_password, favorites}`. `role`, `is_admin` and `permissions` are the effective ones (see View as) |
| POST | `/api/auth/view-as` | admin | `{role: "viewer"\|"guest"}`: from now on this session is treated as that role (admin endpoints 403) until exit. Returns the `me` object |
| POST | `/api/auth/view-as/exit` | signed in | Back to the admin session |
| PUT | `/api/auth/password` | account | `{current_password, new_password}` (min 6). 400 wrong current password, 429 after 10 wrong ones a minute (like sign-in) |
| PUT | `/api/auth/preferences` | favorites | `{favorites: ["5.1", …]}` (partial update: only keys sent change; unknown keys → 422; ≤ 500 favorites) |

## TV

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/tv/device` | user (viewers get only `{configured, online, devices: [{online}]}`: no addresses, ids or names) | `{configured, online, FriendlyName, ModelNumber, FirmwareVersion, TunerCount, firmware_update, devices: [...], …}`: the first reachable device's fields on top, `firmware_update` set when any device has one waiting, and `devices` with every device: `{id, host, name, online, free, FriendlyName, ModelNumber, FirmwareVersion, TunerCount, firmware_update, error?}`. `id` is the device's address (`host` or `host:port`) |
| GET | `/api/tv/devices` | admin | `{devices: [...]}` as above |
| GET | `/api/tv/channels` | user (`devices` ids for admins only) | `{channels: [{GuideNumber, GuideName, HD, Favorite, DRM, VideoCodec, AudioCodec, devices: [ids], available}]}`: the union of all devices' lineups, once per channel |
| GET | `/api/tv/tuners?device=<id>` | user (`device` tags and the filter are admin-only) | `{tuners: [{device, number, VctNumber, VctName, SignalStrengthPercent, …}]}` for every device (or one) |
| GET | `/api/tv/guide?start=<unix>` | user | `{guide: [{GuideNumber, GuideName, ImageURL, Guide: [{StartTime, EndTime, Title, EpisodeTitle, Synopsis, …}]}], unavailable?, reason?}` |
| GET | `/api/tv/devices/{id}/lineup_status` | admin | Scan status from one device |
| POST | `/api/tv/devices/{id}/scan` | admin | Start a channel scan on one device |
| GET | `/api/tv/lineup_status`, POST `/api/tv/scan` | admin | Same, for a setup with a single device (400 when several are configured) |

## Streams

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/streams` | user | `{active, tuners_in_use, tuners_free, limit, viewers, devices, streams: [...], ended: [{id, reason}]}` (your own; admins see all). `limit` = total tuners of the reachable devices, capped by `MAX_STREAMS`. `tuners_free` = idle tuners summed over the devices per their `/status.json` (TVs and other apps count as busy), `null` if unavailable. `devices` = `[{id, name, host, online, tuners, in_use, free}]` (`in_use` = OTADeck's own). Each stream has `device: {id, name}`, the HDHomeRun serving it. Viewers get `device: null` and `devices: []`, so no device addresses leave the server. `ended` lists your streams stopped on purpose (a guest's tuner given to a family member, an admin stopping your stream or its channel), kept 5 minutes; their playlist then answers 410 with the reason. Guest streams show as `Guest (ip)` to admins |
| POST | `/api/streams` | user | `{channel: "5.1", quality?: "low"\|"medium"\|"high"}` → 201 `StreamInfo`. 404 unknown channel, 422 DRM, 429 limit reached, `<channel> is only on <device>, and all its tuners are in use` (viewers: `its HDHomeRun`) or `The server is busy` (transcode budget full) or a guest session already has 8 open streams. `quality` in the response is the quality actually served (it differs from the request when the viewer joined an existing encoder; `requested_quality` then says what was asked). `audio_unsupported` is `"AC-4"` for ATSC 3.0 channels, which play video-only |
| POST | `/api/streams/{id}/keepalive` | owner/admin | 204. The player pings this while paused so the stream isn't reaped |
| POST | `/api/streams/channel/{channel}/stop` | admin | Stop every viewer of a channel (frees its tuner): `{stopped}` |
| GET | `/api/streams/{id}/signal` | owner/admin | `{tuner}`: the tuner status (signal strength/quality/symbol quality) of the tuner serving this stream, or `null`. Used by Stats for nerds; never contains device ids or addresses |
| GET | `/api/streams/{id}/index.m3u8` | owner/admin | HLS playlist. The first request waits (≤30 s, including tuner retries) for the stream to start. 410 if the stream died (with the reason) |
| GET | `/api/streams/{id}/seg_NNNNN.ts` | owner/admin | MPEG-TS segment |
| GET | `/api/streams/{id}/{name}` | owner/admin | The general form of the two rows above: any playlist (`index.m3u8`, the master and per-quality playlists) or segment file the stream has written. Anything else is 404 |
| DELETE | `/api/streams/{id}` | owner/admin | Stop the stream |
| POST | `/api/streams/{id}/stop` | owner/admin | Same, for `navigator.sendBeacon` |

`StreamInfo`:

```json
{
  "id": "91fa61f3ee2742849c19df0831d0529f",
  "username": "admin",
  "channel": "5.1",
  "channel_name": "NEWS 5",
  "quality": "medium",
  "started_at": 1795829895,
  "running": true,
  "error": null,
  "playlist": "/api/streams/91fa61f3ee2742849c19df0831d0529f/index.m3u8"
}
```

Any playlist or segment request keeps the stream alive. After
`STREAM_IDLE_TIMEOUT` seconds without one, it's stopped.

## Live updates (server-sent events)

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/events` | watchers | `text/event-stream`. First a `streams` event, then another on every change (debounced 0.3 s) and a `: heartbeat` comment every 15 s: counts only (channel to viewers, tuners in use, the limit; free tuners for those who may see device info), never who. Browsers reconnect by themselves (`retry: 3000`). 429 above 6 open connections per account. Behind a reverse proxy, turn response buffering off for this path (OTADeck sends `X-Accel-Buffering: no`) |

## Playlists for other apps

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/playlists` | user | `{enabled, key?, links?: {channels, favorites, guide, stream_base}}` |
| POST | `/api/playlists/key` | user | Create or regenerate your key (old links stop working) |
| DELETE | `/api/playlists/key` | user | Turn links off |
| GET | `/m3u/{key}/channels.m3u?quality=&audio=` | key | M3U of all watchable channels (`tvg-id` = channel number, logos, `url-tvg`) |
| GET | `/m3u/{key}/favorites.m3u?quality=` | key | M3U of your favorites, in your order |
| GET | `/m3u/{key}/guide.xml` | key | XMLTV for about the next 24 h |
| GET | `/m3u/{key}/stream/{channel}.ts?quality=&audio=` | key | Live MPEG-TS. `audio=<lang>` (e.g. `fre`, `es`; transcoded only) picks that audio track, falling back to the first. `source` (default) passes the broadcast through. `low`/`medium`/`high` transcode to H.264/AAC. Counts toward the stream limit. 503 with the tuner's reason if it refuses, 429 at the limit |

## System

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/system/version` | user | `{version, release_build, check_enabled, latest: {version, url, published_at} \| null, update_available}` |
| GET | `/api/time` | watchers | `{now_ms, target_latency_s}`: the server clock. Synced playback measures its offset from it (NTP style) and aims every viewer of a channel at the same moment |
| GET | `/api/system/diagnostics` | admin | Support snapshot for bug reports: versions, devices (numbered, no addresses), guide and stream counts. No addresses, credentials or user names |
| GET | `/api/system/backup` | admin | Zip with the database and the login secret (**Settings → Backup**) |
| GET | `/api/system/config/export?include_password_hashes=false` | admin | Settings and users as a versioned JSON file download. Password hashes only when asked, secrets never |
| POST | `/api/system/config/import/preview` | admin | `{config, mode: "merge"\|"replace", overwrite_users?}` → what an import would add, change and remove, without changing anything. 422 for an invalid file |
| POST | `/api/system/config/import` | admin | Same body. Saves an automatic backup, then applies: `{backup, added, updated, removed, settings_changed, new_passwords}` (new users without a hash get a one-time password, shown once) |
| POST | `/api/tv/devices/{id}/firmware/install` | admin | Install the firmware update that's waiting on that HDHomeRun (it reboots). 409 if there's none. `POST /api/tv/firmware/install` does it for a single-device setup (400 with several) |

`GET /api/tv/device` also returns `firmware_update`: the waiting version, `"available"` on older models, or `null`.

## Settings (admin, except GET)

| Method | Path | Description |
|---|---|---|
| GET | `/api/settings` | (viewers get only `max_streams`, `default_quality`, `locked`, `version`) `{hdhomerun_hosts: ["host[:port]", …], hdhomerun_host, hdhomerun_port, max_streams, default_quality, guest_access, guest_tuners, locked: [...], version}` (guests get 403: `device_info` permission). `hdhomerun_host`/`hdhomerun_port` are the first device (for older clients); when `HDHOMERUN_HOST` is set, `hdhomerun_hosts` and `hdhomerun_host` are in `locked` |
| PUT | `/api/settings` | Any subset of the fields above (fields in `locked` are ignored). `guest_access` (bool) and `guest_tuners` (1-32); turning `guest_access` off ends all guest sessions and stops their streams. `hdhomerun_hosts` replaces the device list (422 on a bad address); sending the older `hdhomerun_host` (+ `hdhomerun_port`) means a one-device list |
| GET | `/api/settings/discover` | `{devices: [{DeviceID, LocalIP}]}`: every HDHomeRun on your network, via SiliconDust's discovery service |

## Users (admin)

| Method | Path | Description |
|---|---|---|
| GET | `/api/users` | List |
| POST | `/api/users` | `{username, password, role}` |
| PUT | `/api/users/{id}` | `{role?, is_active?, password?}`. 409 when changing your own role, disabling yourself, or removing the last active admin |
| DELETE | `/api/users/{id}` | 409 for yourself or the last active admin |
| POST | `/api/users/{id}/reset-2fa` | Turn two-factor off for a user who lost their phone and recovery codes (they set it up again). Resetting your own needs `{password, code}` |

## Health

`GET /health` → `{"status": "ok", "version": "…"}`. No auth, and it doesn't touch the tuner. Use it for liveness and readiness probes.

## Example: watch from the command line

```bash
curl -c jar -H 'content-type: application/json' \
  -d '{"username":"admin","password":"…"}' http://tv.local:8080/api/auth/login

ID=$(curl -s -b jar -H 'content-type: application/json' \
  -d '{"channel":"5.1"}' http://tv.local:8080/api/streams | jq -r .id)

ffplay -headers "Cookie: $(awk '/td_session_/{print $6"="$7}' jar)" \
  http://tv.local:8080/api/streams/$ID/index.m3u8
```
