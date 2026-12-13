# API

All endpoints are under `/api` and use JSON. Authentication is the `td_session_<8 hex>`
httpOnly cookie (name derived from the instance's signing key, so several TunerDecks on one host don't
sign each other out; the old name `td_session` is still accepted) set by `POST /api/auth/login`. Interactive docs (OpenAPI) are
served at **`/api/docs`**.

Errors are `{"detail": "message"}` with a meaningful HTTP status.

## Auth

| Method | Path | Who | Description |
|---|---|---|---|
| POST | `/api/auth/login` | anyone | `{username, password}` → sets cookie, returns `{user}`. 401 bad credentials, 403 disabled, 429 throttled |
| GET | `/api/auth/setup` | anyone | `{default_login: {username, password} \| null}`: the first-run default login, until it's changed |
| POST | `/api/auth/logout` | anyone | Clears the cookie |
| GET | `/api/auth/me` | user | `{id, username, role, is_admin, must_change_password, favorites}` |
| PUT | `/api/auth/password` | user | `{current_password, new_password}` (min 6) |
| PUT | `/api/auth/preferences` | user | `{favorites: ["5.1", …]}` (partial update: only keys sent change; unknown keys → 422; ≤ 500 favorites) |

## TV

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/tv/device` | user | `{configured, online, FriendlyName, ModelNumber, FirmwareVersion, TunerCount, …}` |
| GET | `/api/tv/channels` | user | `{channels: [{GuideNumber, GuideName, HD, Favorite, DRM, VideoCodec, AudioCodec}]}` |
| GET | `/api/tv/tuners` | user | `{tuners: [{number, VctNumber, VctName, SignalStrengthPercent, …}]}` |
| GET | `/api/tv/guide?start=<unix>` | user | `{guide: [{GuideNumber, GuideName, ImageURL, Guide: [{StartTime, EndTime, Title, EpisodeTitle, Synopsis, …}]}], unavailable?, reason?}` |
| GET | `/api/tv/lineup_status` | admin | Scan status from the device |
| POST | `/api/tv/scan` | admin | Start a channel scan |

## Streams

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/streams` | user | `{active, tuners_in_use, tuners_free, limit, viewers, streams: [...]}` (your own; admins see all). `tuners_free` = idle tuners per the device's `/status.json` (TVs and other apps count as busy), `null` if unavailable |
| POST | `/api/streams` | user | `{channel: "5.1", quality?: "low"\|"medium"\|"high"}` → 201 `StreamInfo`. 404 unknown channel, 422 DRM, 429 limit reached or `The server is busy` (transcode budget full). `quality` in the response is the quality actually served (it differs from the request when the viewer joined an existing encoder; `requested_quality` then says what was asked). `audio_unsupported` is `"AC-4"` for ATSC 3.0 channels, which play video-only |
| GET | `/api/streams/{id}/index.m3u8` | owner/admin | HLS playlist. The first request waits (≤30 s, including tuner retries) for the stream to start. 410 if the stream died (with the reason) |
| GET | `/api/streams/{id}/seg_NNNNN.ts` | owner/admin | MPEG-TS segment |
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

## Playlists for other apps

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/playlists` | user | `{enabled, key?, links?: {channels, favorites, guide, stream_base}}` |
| POST | `/api/playlists/key` | user | Create or regenerate your key (old links stop working) |
| DELETE | `/api/playlists/key` | user | Turn links off |
| GET | `/m3u/{key}/channels.m3u?quality=` | key | M3U of all watchable channels (`tvg-id` = channel number, logos, `url-tvg`) |
| GET | `/m3u/{key}/favorites.m3u?quality=` | key | M3U of your favorites, in your order |
| GET | `/m3u/{key}/guide.xml` | key | XMLTV for about the next 24 h |
| GET | `/m3u/{key}/stream/{channel}.ts?quality=` | key | Live MPEG-TS. `source` (default) passes the broadcast through. `low`/`medium`/`high` transcode to H.264/AAC. Counts toward the stream limit. 503 with the tuner's reason if it refuses, 429 at the limit |

## System

| Method | Path | Who | Description |
|---|---|---|---|
| GET | `/api/system/version` | user | `{version, release_build, check_enabled, latest: {version, url, published_at} \| null, update_available}` |
| POST | `/api/tv/firmware/install` | admin | Install the HDHomeRun firmware update that's waiting (the tuner reboots). 409 if there's none |

`GET /api/tv/device` also returns `firmware_update`: the waiting version, `"available"` on older models, or `null`.

## Settings (admin, except GET)

| Method | Path | Description |
|---|---|---|
| GET | `/api/settings` | `{hdhomerun_host, hdhomerun_port, max_streams, default_quality, locked: [...], version}` |
| PUT | `/api/settings` | Any subset of the fields above (fields in `locked` are ignored) |
| GET | `/api/settings/discover` | `{devices: [{DeviceID, LocalIP}]}` via SiliconDust's discovery service |

## Users (admin)

| Method | Path | Description |
|---|---|---|
| GET | `/api/users` | List |
| POST | `/api/users` | `{username, password, role}` |
| PUT | `/api/users/{id}` | `{role?, is_active?, password?}`. The last active admin can't be demoted or disabled |
| DELETE | `/api/users/{id}` | Can't delete yourself |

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
