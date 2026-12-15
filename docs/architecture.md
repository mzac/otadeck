# Architecture

OTADeck is one container: a FastAPI backend that serves a React single-page
app, talks to one or more HDHomeRuns over HTTP, and runs one ffmpeg process per
live stream.

## Components

```mermaid
flowchart LR
  subgraph Browser
    UI[React SPA<br/>Watch · Guide · Settings]
    P[Player tiles<br/>hls.js or native HLS<br/>synced playback]
  end

  HA[Home Assistant<br/>Ingress proxy]

  subgraph Container["OTADeck container"]
    API[FastAPI<br/>auth · tv · streams · users · settings · events]
    POOL[DevicePool<br/>merged lineup · tuner choice]
    SM[StreamManager<br/>limit · transcode budget · idle reaper]
    FF1[ffmpeg]
    FF2[ffmpeg]
    HLS[(HLS segments<br/>tmpfs)]
    DB[(SQLite /data<br/>users · settings)]
  end

  HDHR[HDHomeRun 1..n<br/>:80 API · :5004 streams]
  SD[SiliconDust cloud<br/>guide · discovery]
  IDP[OpenID Connect<br/>provider]

  UI -- JSON + cookie --> API
  UI -- SSE /api/events<br/>watching counts --> API
  P -- GET /api/time<br/>clock offset --> API
  P -- m3u8 / .ts --> API
  HA -. Ingress: X-Remote-User --> API
  API -. optional sign-in .-> IDP
  API --> DB
  API --> POOL
  API --> SM
  SM --> FF1 & FF2
  SM -- picks a device --> POOL
  FF1 & FF2 -- MPEG-TS --> HDHR
  FF1 & FF2 --> HLS
  API -- reads --> HLS
  POOL -- discover/lineup/status --> HDHR
  POOL -- guide (DeviceAuth) --> SD
```

| Layer | Tech | Where |
|---|---|---|
| Frontend | React 19, TypeScript 7, Vite 8, Tailwind 4, Zustand 5, hls.js (light), lucide-react | `frontend/src` |
| API | Python 3.15, FastAPI, Pydantic v2, async throughout | `backend/api` |
| Device client | httpx with small in-memory TTL caches, one per HDHomeRun | `backend/hdhomerun/client.py` |
| Device pool | merges several HDHomeRuns: lineup, guide, tuner choice, which devices are reachable | `backend/hdhomerun/pool.py` |
| Streaming | ffmpeg subprocesses, HLS output | `backend/hdhomerun/streams.py` |
| Storage | SQLite via SQLAlchemy async + aiosqlite. Schema version in `PRAGMA user_version`; ordered `MIGRATIONS` in `backend/database.py`; a pre-upgrade backup (SQLite backup API) is taken before any pending migration; zip backup/restore in `backend/backup.py` | `backend/models.py` |
| Auth | bcrypt + JWT in an httpOnly cookie | `backend/auth.py` |
| Admin CLI | Typer | `backend/cli.py` |

The stack, the theme tokens and the auth pattern are carried over from
[UHLD](https://github.com/mzac/uhld) so the two projects feel the same.

## Starting a stream

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser (Player tile)
  participant A as OTADeck API
  participant M as StreamManager
  participant F as ffmpeg
  participant H as HDHomeRun

  B->>A: POST /api/streams {channel: "5.1"}
  A->>H: lineup.json (cached 60 s)
  A->>M: start(channel URL, quality, limit)
  alt limit reached
    M-->>A: StreamLimitError
    A-->>B: 429 "Stream limit reached"
  end
  M->>F: spawn
  F->>H: GET /auto/v5.1
  H-->>F: MPEG-TS (MPEG-2 1080i + AC-3)
  A-->>B: 201 {id, playlist}
  B->>A: GET /api/streams/{id}/index.m3u8
  Note over A: waits until ffmpeg writes<br/>the first playlist (~2–3 s, ≤30 s with retries)
  F-->>F: writes seg_00000.ts, index.m3u8
  A-->>B: playlist
  loop every 2 s
    B->>A: GET index.m3u8, seg_N.ts
    Note over M: each request "touches" the session
  end
  B->>A: DELETE /api/streams/{id} (tile closed)<br/>or sendBeacon …/stop (tab closed)
  A->>M: stop → SIGTERM ffmpeg, delete segments
```

If neither stop request arrives (phone locked, network lost), the **idle
reaper** stops any session that hasn't been requested for
`STREAM_IDLE_TIMEOUT` seconds (default 30), so tuners never stay locked.

### The ffmpeg pipeline

```
-i http://hdhomerun:5004/auto/v5.1
-vf yadif(deint=interlaced) → scale(down to 360/540/720, keep aspect) → fps=30
-c:v libx264 -profile main -preset veryfast -tune zerolatency, CBR-ish, GOP = 2 s
-c:a aac 128k stereo 48 kHz
-f hls -hls_time 2 -hls_list_size 6 delete_segments+independent_segments+omit_endlist+temp_file+program_date_time
```

- **Deinterlace only interlaced frames**: most ATSC/cable HD is 1080i.
- **Downscale only**: SD channels are never upscaled.
- **2-second keyframe interval = segment length**: every segment starts with a keyframe, so a player can join at any segment.
- **30-segment (60 s) sliding window, deleted as it goes**: lets viewers pause and resume where they left off. It costs ~15 MB of tmpfs per stream at medium quality.

Playback starts about 7–9 s behind the antenna (see *Synced playback* below). Players never skip forward on their own. After a pause,
the tile shows **Go live · -Ns**, and the viewer decides when to jump to the
live edge. A paused tile keeps its tuner, because the player keeps refreshing
the playlist. A pause longer than the 60 s window resumes at the oldest
available point.

## Synced playback

Viewers of one channel share one encoder and the same segments, so they would only drift apart because each player
picks its own distance from the live edge. Instead every player aims at the same wall-clock moment, like a multicast:

- ffmpeg writes `EXT-X-PROGRAM-DATE-TIME` on every segment (`program_date_time`), stamped from the server clock. Only the
  master playlist is rewritten when served (`label_master`), so the tags reach the player, audio renditions included.
- `GET /api/time` returns `{now_ms, target_latency_s}`. The client samples it 5 times at start (lowest round trip wins,
  NTP style: offset = server time minus the local midpoint) and again every 5 minutes, so a wrong device clock doesn't matter.
- `TARGET_LATENCY_SECONDS = 3 × SEGMENT_SECONDS + 1` (7 s) is decided by the server and the same for everybody; no messages
  between viewers are needed.
- `frontend/src/lib/liveSync.ts` runs every 500 ms: error = playhead timecode (`hls.playingDate`, or Safari's
  `getStartDate() + currentTime`) minus (server now − target). Under 40 ms: normal speed. Otherwise `playbackRate`
  1 ± min(5 %, error / 4), pitch preserved. It seeks only **forward**, when more than 2 s behind (over 300 ms for the first
  alignment after joining), and **never backward**. A channel nobody was watching has less video than the shared delay, so
  its first tile starts at once, closer to live than the target, and only slows down (down to 0.95×) until the target
  catches up: it eases into sync over up to ~2 minutes, with no repeated video or sound. Viewers who join later meet the
  shared timeline (they start at or behind it and are already in sync). It stays idle while paused or time-shifted (a user pause latches until **Go live**, which rejoins the shared position)
  and when the stream has no timecodes. hls.js's own catch-up is off (`liveSyncDuration` = target, `maxLiveSyncPlaybackRate` 1).
- Gear → Stats shows a *Sync* row (`±35 ms`, or `off (paused)`). There is no setting.

Expect browsers on the same network within about 50-150 ms of each other; iOS native HLS may be around 200 ms.
Test hooks (dev builds, `?tdtest` or `localStorage td-test-hooks=1`): `window.__tdSync[tile]` and `window.__tdSyncLive(tile)`.

## Why HLS instead of WebSockets + MSE

UHLD's HDHomeRun plugin sent fragmented MP4 over a WebSocket into Media Source
Extensions. That gives lower latency, but **iPhone Safari has no MSE**, so it
can't play at all, and every reverse proxy and ingress needs WebSocket
configuration. OTADeck's goal is "works in every browser, simply", so it uses
HLS:

| | WebSocket + MSE (UHLD) | HLS (OTADeck) |
|---|---|---|
| iPhone | ❌ | ✅ native |
| Android / desktop | ✅ | ✅ hls.js |
| Proxy / ingress config | WebSocket upgrade needed | plain HTTP |
| Recover from network blips | custom code | built into players |
| Latency | ~1–2 s | ~4–6 s |
| AirPlay / iOS fullscreen | ❌ | ✅ |

Tiles are **independent streams** (one ffmpeg each), not one server-side
composited mosaic as in UHLD. Each tile can be resized, fullscreened, swapped,
closed or given audio on its own, and with nothing composited, each stream can
use full quality.

## External players (M3U / XMLTV)

`backend/api/playlists.py`. Players can't use the cookie, so each user can
create a random 256-bit **playlist key** (`users.playlist_key`) that appears in
the URLs and is redacted from the access log. A stream request reserves a
*direct* session in the same `StreamManager`, so it shares the global limit,
appears under Active streams, and can be stopped by an admin or the reaper:

- `quality=source` proxies the tuner's MPEG-TS byte for byte (no CPU).
- Second audio (SAP): `HlsEncoder` learns the source's audio tracks (language, descriptive flag) from ffmpeg's input description; with 2+ decodable tracks it restarts once, mapping each as an HLS audio rendition (`a0.m3u8`, `a1.m3u8`, segments `seg_<name>_N.ts`; `label_master` names them when the master is served). One track stays muxed into the video as before. AC-4 tracks are skipped. Direct transcodes take `audio=<lang>` (`-map 0:a:m:language:`).
- `low|medium|high` runs ffmpeg with the same encoder settings as the browser player, but writes one continuous MPEG-TS to stdout instead of HLS.

OTADeck waits for the first bytes before sending headers, so a refused tuner
becomes a real `503` with the HDHomeRun's reason rather than an empty stream.
The XMLTV is the SiliconDust guide, fetched forward in steps to cover about
24 hours. Channel ids match the M3U's `tvg-id`.

## Tuner sharing and the transcode budget

One `ChannelSource` (one HDHomeRun connection, one tuner) serves a channel; each
`(channel, quality)` has one `HlsEncoder` (one ffmpeg) fed from it; viewers
share both. Lifetimes:

- An encoder outlives its last viewer by **one** ~5 s linger (reloads re-use it). The source follows its last subscriber (encoder or direct viewer) at once, so a channel is held for one linger, not two.
- Admin **Stop channel** and `stop_user` skip the linger: the encoder and the tuner connection close immediately.
- A new encoder subscribes to the source *before* its awaited ffmpeg spawn, so a source can't linger-close under a joining viewer.
- An encoder that can't keep up is cut off with "The server is too busy to transcode this channel right now" (a viewer's own slow connection gets "Your connection was too slow").

`MAX_TRANSCODES` (default auto = the current tuner limit, `0` = unlimited) caps live ffmpeg transcodes: HLS
encoders plus transcoded M3U streams. A viewer needing a *new* encoder when the
budget is full joins the channel's existing encoder at the closest other quality
(the API reports the actual `quality`); with none to join, an encoder that only
lingers is evicted, and otherwise the request fails with 429 "The server is
busy". x264 runs with `-threads FFMPEG_THREADS` (default 2).

`GET /api/streams` also returns `tuners_free`, from the device's `/status.json`
(cached 3 s), so the header can say how many tuners are free on the device
including TVs and other apps; `tuners_in_use` stays OTADeck's own count.

## Live updates (SSE)

`GET /api/events` (any signed-in principal) is a server-sent-events stream: `retry: 3000`, then an `event: streams` with `{channels: {number: viewers}, tuners_in_use, limit, tuners_free}` on connect and after every start/stop/join/leave (debounced 300 ms), and a `: heartbeat` comment every 15 s. Counts only, no usernames, IPs or devices (`tuners_free` only with the device-info permission). `StreamManager.notify()` wakes every open connection (`manager.watchers`); a principal may hold at most 6 connections (429 beyond). The frontend opens one `EventSource` per tab (`lib/events.ts`, backoff 1-30 s) and falls back to polling `/api/streams` while it is down. The badge and dimming rule is `lib/live.ts` + `components/LiveBadge.tsx`, shared by the channel list and guide.

## ATSC 3.0

ATSC 3.0 (NextGen TV) channels carry HEVC video and AC-4 audio. ffmpeg identifies
AC-4 but has no decoder, so OTADeck plays those channels **video-only**: when the
lineup says `AudioCodec` AC4 (or ffmpeg reports an `ac4` stream), the encoder runs
without audio instead of failing, and the tile shows "No audio (AC-4)". HEVC
10-bit sources are converted to 8-bit yuv420p like everything else. The channel
list shows a small "ATSC 3.0" hint when the lineup codecs are HEVC/AC-4. The fake
tuner serves test channels 8.1 and 8.2 (10-bit) built this way.

## Several HDHomeRuns (device pool)

```mermaid
flowchart LR
  API[API routes] --> Pool[DevicePool]
  Pool --> A[client A<br/>2 tuners]
  Pool --> B[client B<br/>4 tuners]
  SM[StreamManager<br/>one ChannelSource per channel] -- "candidates: [(B, url), (A, url)]" --> A & B
```

`HDHOMERUN_HOST` (or Settings → HDHomeRun, where admins add, find and remove devices) holds a list of `host[:port]`. The
**pool** (`DevicePool`) owns one `HDHomeRunClient` per device, each with its own
cache, and is rebuilt only when the list changes (clients of unchanged devices
are kept).

- **Lineup**: the union of all lineups by `GuideNumber`, in number order. The
  first device that carries a channel supplies its name and HD/DRM flags. Each
  merged channel records the devices that carry it (`devices` in `/api/tv/channels`)
  and `available`: false when every device carrying it is unreachable (the
  channel stays listed, from the device's last known lineup, and starting it
  gives a clear "only on …, which can't be reached" error).
- **Allocation**: starting a *new* channel asks the pool for `candidates`: the
  devices carrying it that answer, best first. "Best" = the most free tuners as
  the device itself reports them (`/status.json`, so TVs and other apps count),
  minus our own streams that are still connecting; ties by list order. The
  `ChannelSource` tries them in that order: a 503/busy answer or a connection
  error moves on to the next device, and only when every device refused does it
  retry (1.5 s, 3 s) and finally report "all tuners busy". The source remembers
  the device it ended up on (`device` in `/api/streams`).
- **Sharing** is unchanged: one source per channel, whichever device serves it.
- **Reachability**: a device that fails a call is skipped for 5 s, then probed
  with `/discover.json` before it is used again, so one dead box neither slows
  the others nor needs a restart to come back.
- **Guide**: fetched per device (each with its own `DeviceAuth`, which never
  leaves the server) and merged by `GuideNumber`; programmes are de-duplicated
  by start time. A device with no guide contributes nothing.
- **Admin actions** (firmware install, channel scan, scan status) are per device:
  `/api/tv/devices/{id}/…`. The old un-suffixed routes work only with a single
  device.

## Stream limit

```
effective limit = min(MAX_STREAMS cap (default 32 = no cap), total TunerCount of the reachable devices)
```

The limit is global across all users, because tuners are a shared physical
resource. Failed sessions don't count toward it. The cap is optional: by default
every tuner of every reachable device may be used. (The Watch screen still shows
at most 4 tiles per screen (6 or 9 on big screens when chosen in Settings → Appearance); more tuners serve more people, M3U players and other browsers.)

### When the tuner refuses

The HDHomeRun answers a stream request with HTTP 5xx and an
`X-HDHomeRun-Error` header when it can't serve it. ffmpeg only reports a
generic "5XX", so on a refusal while starting, OTADeck:

1. **Probes** the stream URL itself (3 s timeout) to read the real code.
2. **Retries** after 1.5 s and then 3 s, or immediately if the probe found the
   tuner free again. Tuners are often still being released right after a
   channel change. Permanent codes (801 unknown channel, 811 DRM) are not retried.
3. Otherwise **reports** a plain-language reason:

| Code | Shown to the viewer |
|---|---|
| 805 | All tuners are in use (a TV or another app may be using them) |
| 806 / 807 | Couldn't lock / no video: the signal may be too weak |
| 811 | Copy-protected (DRM) |
| 801 | Unknown channel, so run a channel scan |

Respawns happen under the manager lock, so a Stop (or the idle reaper) during a
retry can never leave an orphaned ffmpeg holding a tuner. The first playlist
request waits up to 30 s to cover this.

## Authentication and authorization

- Passwords: bcrypt. Sessions: HS256 JWT in an `httpOnly`, `SameSite=Lax` cookie (`td_session_<8 hex of sha256(JWT_SECRET)>`, so instances on one host don't clash; legacy `td_session` still accepted and cleared on logout), `Secure` when `COOKIE_SECURE=true`.
- Video requests (playlists and segments) use the same cookie. Because they're same-origin, hls.js (with `withCredentials`) and iOS native playback both send it.
- A stream is visible only to the user who started it (admins can see and stop all of them).
- Roles: `admin` (settings, users, scan, stop any stream) and `viewer` (watch, guide, favorites, own password). See *Principals and permissions* below.
- First run creates `admin/admin` with **must-change-password**, or uses `ADMIN_PASSWORD`. While the default password is unchanged, the public `GET /api/auth/setup` returns it so the login page can show it. It only ever reveals the documented default, never `ADMIN_PASSWORD`, and stops as soon as the password changes.
- Login throttling: 10 failures per IP per minute → HTTP 429.
- The device's `DeviceAuth` token (a credential for the SiliconDust cloud) never leaves the server. The API whitelists which device and channel fields it returns.
- The client never sends a stream URL. It sends a channel number, which the server resolves against the device's own lineup, so OTADeck can't be used to proxy or transcode arbitrary URLs.
- Segment file names are validated against `seg_<digits>.ts` / `index.m3u8`, so there's no path traversal.

## Principals and permissions

Each request resolves a **principal** from the session (`backend/permissions.py`, `backend.auth.get_principal`): `kind` (`user` | `guest`; the session's signed `kind` claim picks the resolver; `display` is reserved for phase 5 kiosk screens: add a role and a resolver, routes need no change), the account (`user`), the effective `role`, `view_as` and a permission set. Routes never test roles; they declare `Depends(require_permission("playlists"))` or `require_admin`. `tests/test_permissions.py` walks every route and fails if a non-public route declares nothing, and checks the matrix below against all routes.

| Permission | admin | viewer | guest | Covers |
|---|---|---|---|---|
| `watch` | yes | yes | yes | channels, guide, start/stop own streams |
| `device_info` | yes | yes | no | device status (no addresses for viewers), tuner signal, app version, general settings |
| `favorites` | yes | yes | no | account favourites (`PUT /api/auth/preferences`) |
| `playlists` | yes | yes | no | Other apps (M3U/XMLTV key) |
| `streams` | yes | yes | no | "My streams" in Settings |
| `account` | yes | yes | no | password (2FA later) |
| `preferences` | yes | yes | yes | device preferences (kept on the device) |
| `admin` | yes | no | no | devices, users, settings, backup, diagnostics, stopping others' streams |

`GET /api/auth/me` returns `kind`, effective `role`, `real_role`, `view_as` and `permissions`; the UI shows menus, Settings sections and buttons from that one list (hiding is cosmetic; the server enforces).

**Self-role protection.** An admin can't change their own role, disable or delete themselves (409). The last active admin can't be demoted, disabled or deleted by anyone (409). The Users UI disables those controls with an explanation.

**View as.** An admin can `POST /api/auth/view-as {role: viewer|guest}`: the session cookie gets a signed `view_as` claim and every request is then evaluated with that role's permissions (admin endpoints answer 403, including starting another view-as). `POST /api/auth/view-as/exit` restores the admin session without signing in again. A claim with an unknown role, or on an account that is no longer admin, is rejected (401). Streams started meanwhile are real streams of the admin's account. Start and exit are logged (`otadeck.audit`). The UI shows an amber "Viewing as … · Exit" bar on every page.

## Guest access

`POST /api/auth/guest` (only while the setting `guest_access` is on, or pinned by `GUEST_ACCESS`) sets a cookie signed with `kind: guest`, a random `gid`, the current **guest epoch** (`ge`, setting `guest_epoch`) and a 12 h expiry. `get_principal` accepts it only while guest access is on and `ge` equals the stored epoch, and returns a principal with no account (`guest_id`, `username` = `guest:<id>`, role `guest`). Turning access off bumps the epoch (every guest session fails with 401 at its next request) and `StreamManager.stop_guests()` stops their streams. No schema change: both values are rows in `settings`. Sign-ins are limited per IP (`GUEST_LOGINS_PER_HOUR`, 10) with the same in-memory throttle style as password logins.

Tuner rules live in `StreamManager._make_room`, under the start lock, when a channel needs a *new* source (joining a live source is always free). A guest may open it only if guests' distinct channels (`guest_channels()`) are below *Tuners guests may use* and at least one tuner stays free (`tuners_in_use < limit - 1`; an idle lingering source is evicted first). A signed-in user who finds no free tuner (or no transcode slot) stops the most recently started live source whose viewers are all guests; those viewers are remembered in `StreamManager.ended` for five minutes, so their tiles get `410` with the reason and `GET /api/streams` lists them under `ended`. A source with any signed-in viewer is never preempted. Admins see guest streams as `Guest (ip)`. The UI also stops the common case up front: `/me` (and the guest sign-in response) carries `guest_tile_limit` (the setting clamped 1-4); at that many open tiles every "+" (channel list, guide *Add tile*) is `aria-disabled` with a tooltip, tapping it shows a short note, and `useWatch.add` refuses too (`frontend/src/lib/tileLimit.tsx`). Tapping a channel still switches the tile. The server checks above remain the authority.

## Configuration precedence

```
environment variable  >  value saved from the Settings page (SQLite)  >  default
```

Fields pinned by an environment variable are shown read-only in the UI.

## Home Assistant ingress

Run as a Home Assistant app, OTADeck sits behind the Supervisor's Ingress proxy. `IngressMiddleware` (`backend/homeassistant.py`) believes the `X-Remote-User-*` and `X-Ingress-Path` headers only from the proxy's address (`HA_INGRESS_PEER`, default `172.30.32.2`), signs that Home Assistant user in (creating the account on first visit; names in `HA_ADMINS` become admins) and serves the app under the ingress path. The direct port keeps normal sign-in, so TVs and VLC still work. See [home-assistant.md](home-assistant.md).

## Data

| What | Where | Persistent? |
|---|---|---|
| Users, roles, favorites, settings (incl. the device list, `hdhomerun_hosts`) | `/data/otadeck.db` | yes, mount a volume |
| Session signing key (if `JWT_SECRET` unset) | `/data/.jwt_secret` | yes |
| Live video segments | `/tmp/otadeck-hls` | no, tmpfs recommended |
| Guide | memory, 15 min cache | no |

## Frontend structure

```
frontend/src
├── api.ts                 typed fetch client
├── store/
│   ├── auth.ts            current user
│   ├── tv.ts              device, channels, guide, stream counter
│   ├── watch.ts           tiles, which tile has audio, quality (persisted)
│   └── theme.ts
├── components/
│   ├── Player.tsx         one tile: start session → hls.js/native → stop
│   ├── TileMenu.tsx       the tile's ⚙ menu (popover; bottom sheet on phones): quality, captions, stats, move
│   ├── Dialog.tsx         modal/sheet shell; `lib/dialog.ts` `useDialog` = Esc, focus in/out, outside click, scroll lock, Tab trap
│   ├── CaptionOverlay.tsx draws closed captions (bottom-centred, sized to the tile, held to be readable)
│   ├── ChannelList.tsx    search, favorites, now-playing, tune / +
│   ├── Layout.tsx         top nav (desktop), tab bar (phone)
│   └── …
└── pages/ Login · Watch · Guide · Settings
```

Dialog rule: every modal, sheet and popover uses `useDialog` (or `Dialog`) so Esc closes it, focus moves in and returns to the opener, and it carries `role=dialog`/`menu` with a label. Tiles can carry their own `quality` (gear menu); unset follows the device preference.

Mobile details that matter:
- `playsinline` and muted autoplay, with a single "Tap to unmute". Mute changes run in a layout effect so they happen inside the user's tap (iOS pauses videos unmuted outside a gesture).
- On iOS/iPadOS the player uses **native** HLS (AirPlay, battery, iOS fullscreen); everywhere else it uses hls.js.
- Leaving the Watch page stops its players (freeing tuners). The tiles are remembered and resume when you come back.
- **Preferences are either account-level or device-level.** Account-level ones are stored on the server (`users.preferences` JSON) and follow the user to every device: currently only `favorites`. Device-level ones live in the browser's `localStorage` (`store/watch.ts`): quality, captions mode, favorites filter, recently watched, theme (`td-theme`: dark, light or system, in `store/theme.ts`, which also follows `prefers-color-scheme`) and Retro TV mode (`td-retro`) and its effect settings (`td-retro-fx` = `{preset, values}`, sliders 0-100; written as `--fx-*` CSS variables on `.retro-screen`; CSS in `index.css`, `components/RetroEffect.tsx`, at most 4 `.retro-layer` per tile, only transform/opacity animated, hold slips set `data-slip` on `.retro-picture`). `PUT /api/auth/preferences` is a partial update: only the keys present change, other stored keys are kept, `{}` changes nothing, and unknown keys or invalid values are rejected with 422 (`favorites`: list of strings, at most 500). To add an account-level preference, add a field to `PreferencesRequest` in `backend/api/auth.py`.
- Open tiles live in `sessionStorage`: a reload restores them, but a new tab or a later visit starts empty, so OTADeck never takes tuners on its own. (The device-level preferences in the bullet above live in `localStorage`.)
- `100dvh`, safe-area insets, 16 px inputs (no iOS zoom), a bottom tab bar, and a bottom-sheet channel picker.
- A web app manifest, so it can be added to the home screen as an app.

## Non-goals (for now)

- Recording / DVR: the HDHomeRun DVR or Channels/Plex already do it well.
- Hardware transcoding (VAAPI/QSV/NVENC). See the roadmap in the README issues.
- Horizontal scaling: sessions live in one process, so run 1 replica.

## Two-factor sign-in (TOTP)

`backend/twofactor.py` (helpers), `backend/api/twofactor.py` (account endpoints under `/api/auth/2fa`), login step in `backend/api/auth.py`. Schema 3 adds `users.totp_secret`, `totp_enabled`, `totp_last_step`, `recovery_codes`.

- **At rest.** `totp_secret` is Fernet-encrypted with a key derived (HKDF) from the instance secret (`config.JWT_SECRET`); recovery codes are a JSON list of HMAC-SHA256 hashes (keyed the same way) and are removed when used (compare-and-swap update). A stored secret with `totp_enabled=false` is a pending setup.
- **Login.** `POST /api/auth/login` with a correct password for a 2FA user sets no cookie and returns `{two_factor_required, ticket}`; the ticket is a JWT with `kind: "2fa"`, the user and password version (`pv`), 5 minute expiry and a `jti`. It is single use (kept in memory until it expires) and burnt after 5 wrong codes. `POST /api/auth/login/2fa {ticket, code}` accepts a TOTP (±1 step) whose step is newer than `totp_last_step` (replays fail; the update is conditional) or a recovery code. Both steps use the per-IP and per-user failure throttle; the password step does not clear failures for 2FA users. A ticket is never a session: `get_principal` rejects any cookie whose `kind` is not a user session (this is also where `display` would be added in phase 5).
- **Confirmations.** Enabling, regenerating codes, disabling and an admin resetting their own 2FA check a current TOTP (plus the password for disabling/own reset) without consuming the step, so a code just used to sign in still works for these in-session actions.
- **Gate.** With setting `require_2fa_admins` on, `require_permission` answers 403 to an admin (not while viewing as, never guests) whose `totp_enabled` is false, except on routes declared `setup_ok=True` (`/me` and the 2FA setup routes). `/me` and login return `two_factor_setup_required`; the UI shows a blocking setup dialog.
- **Admin / CLI.** `POST /api/users/{id}/reset-2fa`, `python -m backend.cli reset-2fa <user>`. Password changes keep 2FA.

## Single sign-on (OpenID Connect)

`backend/oidc.py` (settings, flow, accounts), `backend/api/oidc.py` (routes), login button in `frontend/src/pages/Login.tsx`, admin form in `components/SignIn.tsx`. Schema 4 adds `oidc_identities (issuer, subject) -> user_id` (unique pair, cascade on user delete).

- **Settings.** `OIDC_*` env (`config.ENV_OIDC`) > `settings` rows `oidc_*` > defaults, like the device settings; env-pinned fields are `locked`. The client secret is stored in the settings table (it has to be sent to the provider), is write-only over the API (`client_secret_set` only), and never appears in `/api/settings`, diagnostics or logs. It is in the database file, so backups are as sensitive as before.
- **Flow.** `GET /api/auth/oidc/login` -> discovery (cached 1 h) -> redirect with `state`, `nonce`, S256 challenge; state, nonce and the PKCE verifier travel in a signed 10 minute cookie (`td_oidc_state`, path `/api/auth/oidc`, SameSite=Lax so the provider's redirect carries it). `GET /api/auth/oidc/callback` checks state, exchanges the code (client_secret_basic unless the provider only offers post), validates the ID token (RS/ES/PS algorithms only, key by `kid` from the cached JWKS with one refetch on a bad signature, `iss`, `aud`/`azp`, `exp`, `nonce`), optionally fills missing claims from userinfo, maps the account and sets the normal session cookie with an `sso` claim. Any failure redirects to `/login?sso_error=<message>`.
- **Accounts.** Known (issuer, subject) -> its user. Otherwise link by username (only if enabled, never to an account already linked at that issuer) or auto-create (unique username, random unusable bcrypt password), else refuse. Allowed groups are checked first; admin groups set the role at each sign-in (default role otherwise), except that the last active admin is never demoted and nothing changes when no admin groups are set. Disabled users are refused.
- **Sessions.** The `sso` claim is kept when the token is re-issued (view as, password change). An SSO session skips the "require two-factor for admins" gate. The `kind`-based `get_principal` is unchanged, so the phase 5 `display` principal needs nothing from this module.
- **Login page.** `GET /api/auth/setup` carries `sso: {label, hide_password}` (null when not configured); `hide_password` is true only while an active admin has an identity and `LOCAL_LOGIN` is off.
