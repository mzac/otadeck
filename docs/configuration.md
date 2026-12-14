# Configuration

TunerDeck is configured with environment variables, and admins can change
the device settings from **Settings** in the UI.

Precedence: **environment variable → value saved in the UI → default**. A field
set by an environment variable is read-only in the UI.

## Device and streaming

| Variable | UI | Default | Description |
|---|---|---|---|
| `HDHOMERUN_HOST` | ✅ | — | IP/hostname of the HDHomeRun, or a **comma-separated list** for several: `192.168.1.100,192.168.1.101:8080`. Each entry is `host` or `host:port`. TunerDeck uses all their tuners as one pool. Use **Settings → HDHomeRun → Find devices** if you don't know them. Pinned by the variable = read-only in the UI |
| `HDHOMERUN_PORT` | ✅ | `80` | HTTP API port for entries in the list that don't give one. Streams come from the URLs in each device's lineup (normally port 5004) |
| `MAX_STREAMS` | ✅ | no cap | Optional overall cap on tuners TunerDeck may use, across **all** users and devices (1–32). Without it the limit is the total tuner count of the HDHomeRun devices that answer. Viewers of the same channel share one tuner, so this limits how many *different* channels are open. Use it to leave tuners for TVs and other apps |
| `MAX_TRANSCODES` | | auto | Max concurrent ffmpeg transcodes. Auto (unset or `auto`) = one per tuner, following the tuner limit, so two FLEX 4Ks give 8; set a number to protect a small CPU (one per channel + quality, shared by its viewers, plus each transcoded M3U stream). `0` = unlimited. When full, a viewer of a channel that already has an encoder at another quality joins it (the UI shows the quality it got); anyone else gets `429 The server is busy`. Size RAM and CPU for this number |
| `GUEST_ACCESS` | ✅ | off (admin decides) | `true`/`false` pins "Watch as guest" on or off and locks the **Guest access** switch in Settings → Users. Unset: the admin switches it in the UI (off by default). The number of tuners guests may use is set in the UI only |
| `DEFAULT_QUALITY` | ✅ | `medium` | Used when a viewer hasn't picked a quality. `low` = 360p ~0.9 Mbit/s, `medium` = 540p ~1.9 Mbit/s, `high` = 720p ~3.6 Mbit/s |
| `STREAM_IDLE_TIMEOUT` | | `30` | Seconds without playlist/segment requests before a stream is stopped |
| `FFMPEG_PRESET` | | `veryfast` | x264 speed/quality trade-off: `ultrafast`, `superfast`, `veryfast`, `faster`, `fast` |
| `FFMPEG_THREADS` | | `2` | Threads for each x264 encode, so one transcode can't use every core |
| `FFMPEG_PATH` | | `ffmpeg` | Path to the ffmpeg binary |
| `HLS_DIR` | | `/tmp/tunerdeck-hls` | Where live segments are written. Mount a tmpfs here (RAM: it counts toward the container's memory limit; ~15 MB per encoder at medium) |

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
| `UPDATE_CHECK_REPO` | `mzac/tunerdeck` | Repository to check (for forks) |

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
between ports on one host, so this keeps several TunerDecks on the same machine (say `:8080` and `:8090`) from
signing each other out. Changing the key signs everyone out, as before.

## Storage and logging

| Variable | Default | Description |
|---|---|---|
| `DATA_DIR` | `/data` | Persistent data directory |
| `PUID` / `PGID` | `1000` | Container only: the app drops to this user/group after making `/data` and the HLS folder writable. Ignored when the container is started as non-root (Kubernetes `runAsUser`, `docker --user`) |
| `DATABASE_PATH` | `$DATA_DIR/tunerdeck.db` | SQLite database file |
| `LOG_LEVEL` | `INFO` | `DEBUG` also logs ffmpeg's messages per stream |
| `TZ` | UTC | Container time zone (log timestamps only; the guide uses the browser's time zone) |

## Two-factor sign-in

Two-factor (TOTP) is configured in the UI, not by environment variables: users turn it on in Settings → Account; admins can switch on **Require two-factor for admins** in Settings → Users (stored in the database). TOTP secrets are encrypted with a key derived from the instance secret (`JWT_SECRET`, or the generated `DATA_DIR/.jwt_secret`), so **keep that secret with your backups**: if it changes, stored secrets can't be decrypted and users must be reset (`python -m backend.cli reset-2fa <user>`). Lockout recovery: that CLI command, or an admin's **Reset 2FA** in Settings → Users.
