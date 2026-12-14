# Changelog

All notable changes are documented here. This project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Colourful channel grid**: every channel gets its own colour (the same one in the grid and the channel list): a tinted box with a colour stripe, a matching progress bar and channel number, and, when a channel has no logo, its initials on a coloured plate. Logos are a little bigger, and a small picture of the current show appears when the guide has one.
- **Grid with channel list**: new Settings → Appearance option *On, with channel list* keeps the channel list beside the grid on large screens. One search box (the list's) filters both, and the list's + button opens a channel in a new tile. Phones and small windows show the grid only.
- **Retro TV effects menu** (Settings → Appearance, with Retro TV mode on): four presets (Classic, Clean 80s Trinitron, Worn 70s set, VHS night) plus *Customize effects* with a live preview and a 0-100 slider per effect: scanlines, phosphor mask, glow, tube curve, snow, flicker and hum bar, VHS tracking, and new **vertical hold** and **horizontal hold** (the picture is steady, rolls on a channel change and slips now and then). Also colour (normal, warm, washed-out), and switches for the 4:3 screen, channel-change static, on-screen display (now also MUTE and volume) and power-on warm-up. Moving effects are switched off when the device asks for reduced motion. The default look is unchanged.

### Security
- **Trusted proxies**: the image no longer trusts `X-Forwarded-For` from everyone (it ran uvicorn with `--forwarded-allow-ips "*"`, so any client could fake its IP and dodge the login throttle). New `TRUSTED_PROXIES` (IPs/CIDRs, default empty = ignore proxy headers). **If you run behind a reverse proxy, set it** (e.g. `172.16.0.0/12`), otherwise all users share the proxy's IP for login throttling. Examples and the Kubernetes ConfigMap are updated.

### Changed
- Help now works like Settings: a topic menu on the left with search (on phones a list of topics, one page each, with a Back button). Topics are in order: Getting started first, then A-Z, admin topics in their own group. Each topic has its own address (`/help/away`); old `/help#away` links still work.

### Fixed
- Backup pruning keeps the newest five pre-upgrade backups by time, not by schema number (a restore followed by an upgrade could delete the newest); the copied database in those folders is private (0600).
- Settings → Backup: the restore command uses the real downloaded file name pattern, wraps on narrow screens, has a Copy button and is readable in light mode; docs say to stop TunerDeck first.
- ATSC 3.0 (AC-4) tiles no longer show a "Tap to unmute" prompt or mute button that did nothing; the "No audio (AC-4)" badge stays.
- Transcoded M3U streams retry once without audio if ffmpeg fails on the audio of a channel with no codec hint.
- `TRUSTED_PROXIES` is the only thing deciding whether `X-Forwarded-For` is believed, also under bare `uvicorn` (which used to trust 127.0.0.1).
- Stopping a stream no longer logs "Task was destroyed but it is pending!".

### Added
- **What's on now**: when nothing is playing, Watch shows a grid with a box per channel (logo, current show with progress, next show), search, Favorites and Recently watched. Setting under Settings → Appearance: On, Large screens only, Off (per device). The channel list and grid refresh the current show every 30 seconds.
- Recently watched channels have a small ✕ to remove them.
- **Settings → Appearance: Match device and Retro TV mode.** Theme is now Dark, Light or **Match device** (follows the phone's or computer's light/dark setting live; the header sun/moon button still works and stays in sync; the default for new devices). **Retro TV mode** (off by default, remembered per device) shows player tiles on a 4:3 CRT-style screen (picture cropped to fit) with scanlines, slow grain and vignette, a green pixel-style channel number in the top-right corner for 3 seconds when a tile starts or changes channel (`05`, `5-1`) and a 300 ms static burst. CSS only (no per-frame JavaScript); the grain and burst are off under reduced motion; captions, controls and badges stay above the effect. Bundles the VT323 font (SIL OFL 1.1, licence in `frontend/src/fonts/`). Settings menu is alphabetical (Account, Appearance, Other apps, Playback, Updates). New Help topics; `tools/check_retro.py` is the browser check.
- **Two-factor sign-in (TOTP).** Accounts with a password can turn on an authenticator app in Settings → Account → Two-factor sign-in: scan the QR code (rendered by the server, no external service) or type the key, confirm with a code, then save 10 one-time recovery codes (copy/download; stored only as keyed hashes). Sign-in becomes two steps: the password returns a short-lived, single-use ticket, then a code (±1 step; a code is accepted once) or a recovery code completes it, throttled per user and IP like passwords. You can get new recovery codes (current code) and turn it off (password + current code); changing your password keeps two-factor and still signs out other devices. TOTP secrets are encrypted at rest with a key derived from `.jwt_secret`. Admins see **2FA on** in the Users list, can **Reset 2FA** for others (for themselves it needs password + code), and can switch on **Require two-factor for admins**: an admin without it must set it up right after signing in and can't use the app until done (viewers, guests and View as are unaffected). Lockouts: `python -m backend.cli reset-2fa <user>`. Schema 3 adds four columns to `users` (automatic pre-upgrade backup). New libraries: `pyotp`, `segno`, `cryptography`. Help has a new "Two-factor sign-in" topic.
- **Guest access.** An admin can switch on **Guest access** (Settings → Users, off by default) so the sign-in page offers **Watch as guest**. A guest has no account: a signed session of 12 hours, no playlists, no settings beyond Playback and Appearance, no device information, favorites kept in the browser only. Guests may start a new channel only while fewer than **Tuners guests may use** (default 1) distinct channels are theirs and one tuner stays free for signed-in users; joining a channel that already plays is always allowed. If a signed-in user needs a tuner (or a transcode slot) and none is free, the guests' most recently started channel that no signed-in user watches is stopped (the guest sees "A family member needed this tuner"). Turning guest access off ends every guest session and stops their streams. "Watch as guest" is limited to 10 per IP per hour; Active streams shows "Guest (address)". `GUEST_ACCESS` can pin the switch. New `device_info` permission (device status, tuners, app version and settings reads are no longer open to guests).
- **Permissions and View as.** Requests now resolve to a principal with an explicit permission set (admin, viewer, and a guest shape for later); every API route declares what it needs, enforced by a test. `GET /api/auth/me` returns `permissions`, and the UI shows menus, Settings sections and buttons from it. An admin can't change their own role, disable or delete themselves, and the last active admin can never be demoted, disabled or deleted (409; the Users page disables those controls with an explanation). Admins can **View as viewer / guest** (Users and Account): the server applies that role to every request, an amber bar shows "Viewing as … · Exit", Exit restores the admin session, and start/exit are logged.
- **Several HDHomeRuns in the UI.** Settings → HDHomeRun is now a device list: one collapsible card per device (name, model, address, tuners, firmware, online status; Device ID, firmware update notice, lineup source, tuners with signal bars and channel scan inside), **Add device** by address, **Find devices** (lists devices not yet added) and **Remove**. Changes apply at once, no restart. A list pinned by `HDHOMERUN_HOST` is shown read-only. The tuner limit explains it is a total across devices. Admins see which device each stream uses ("on Living room FLEX") under Active streams and get one firmware notice per device. Viewers no longer receive device addresses, ids or names from the API (`/api/tv/device`, `/api/tv/channels`, `/api/tv/tuners`, `/api/streams`, `/api/settings`). New Help topic "Several HDHomeRuns" and a README note; the old fixed stream-count wording is now tuner-based.
- **Several HDHomeRuns as one tuner pool.** `HDHOMERUN_HOST` takes a comma-separated list of `host[:port]` (a single value works as before); Settings → HDHomeRun lists the devices (see below). The channel list is the union by channel number; a new channel is played from the device with the most free tuners and falls back to the next device when one is busy or unreachable. The stream limit is the total tuner count of the reachable devices; `MAX_STREAMS` is now an optional overall cap (1–32, default no cap; the Watch screen still shows 4 tiles). The guide is merged per device. `/api/streams` reports `devices` and each stream's `device`; `/api/tv/device` lists every device; firmware install and channel scan are per device (`/api/tv/devices/{id}/…`; the old routes only work with one device); diagnostics list all devices. One device going offline no longer affects the others, and it comes back by itself. Upgrading keeps your configured host (schema 2 migrates the single host/port into the new list and drops the old saved default stream limit of 4, which used to mean "all tuners"). The fake tuner can imitate several devices (`FAKE_DEVICE_ID`, `FAKE_CHANNELS`).
- **Watch away from home** docs: README, Help and deployment guide explain using a VPN (Tailscale, WireGuard, OpenVPN) to watch from anywhere, with data use per quality and why not to forward the port.
- **Transcode budget**: `MAX_TRANSCODES` (default auto = one per tuner, so with several HDHomeRuns every tuner can be watched in a browser; `0` = unlimited) caps concurrent ffmpeg transcodes (shared HLS encoders and transcoded M3U streams). When the tuners are all busy, the message says so rather than "server is busy". When it is full, a viewer joins the channel's existing encoder at another quality (the tile shows the quality it got), otherwise sees "The server is busy". x264 uses `-threads 2` (`FFMPEG_THREADS`).
- **Free tuners from the device**: `GET /api/streams` returns `tuners_free` (from the HDHomeRun's `/status.json`, so TVs and other apps count); the header counter's tooltip shows it.
- **ATSC 3.0**: channels with HEVC video and AC-4 audio play video-only with a "No audio (AC-4)" badge instead of failing, and the channel list shows an "ATSC 3.0" hint. The fake tuner has test channels 8.1 and 8.2 (10-bit HEVC).
- **Backups and safe upgrades**: the database has a schema version; before any migration TunerDeck copies the database and login secret to `/data/backups/pre-upgrade-*/` (newest 5 kept). `python -m backend.cli backup` / `restore`, and Settings → Backup → Download backup (admins). Upgrading from v0.1.0 is covered by a test.
- **Use with other apps** ([#6](https://github.com/mzac/tunerdeck/issues/6)): personal M3U playlists (all channels / favorites), XMLTV guide and per-channel stream links for VLC, Kodi, TiviMate, Jellyfin… Original quality (passthrough, no CPU) or transcoded. Streams count toward the limit and show in Active streams. The per-user key can be regenerated or turned off, and is redacted from logs.
- Favorites in the Guide: a ☆ on every channel, in the show details, and a ★ Favorites filter shared with the channel list ([#6](https://github.com/mzac/tunerdeck/issues/6)).
- Update notices for admins: new TunerDeck release on GitHub (`UPDATE_CHECK`), and HDHomeRun firmware waiting, with **Install and reboot**.
- Built-in, searchable **Help** page in the top navigation.
- `PUID`/`PGID`: the container makes `/data` writable at startup, then drops privileges. Bind mounts owned by root now just work ([#6](https://github.com/mzac/tunerdeck/issues/6)).
- `PUBLIC_URL` for the address written into playlist links.

### Changed
- Tuners are released faster: one ~5 s linger per channel instead of two back to back, and admin **Stop channel** / removing a user free the tuner immediately.
- "Max simultaneous streams" is now called **Tuner limit** everywhere.
- Kubernetes example: memory limit 2Gi (4 transcodes plus the Memory-backed HLS volume); compose and docker examples mention RAM sizing.
- Saving account preferences is now a partial update: only the settings sent change, unknown settings are rejected, so future account-level preferences can't be wiped by saving favorites.
- Closed captions are drawn by TunerDeck: large (about 5% of the tile height), bottom-centred, Netflix-style white text with a soft shadow and no box, in screen order, each held long enough to read. iPhone's native fullscreen uses the system captions. The CC list entry is named "English".
- Settings on phones is an iOS-style list of sections; each opens full-screen with "‹ Settings". Sections are in alphabetical order within each group.
- A browser reload restores your tiles, but a new tab or a later visit starts on the empty Watch page instead of re-tuning last time's channels.
- The same channel can't be opened in two tiles: tapping it selects the existing tile.

### Fixed
- Joining a channel while its source was closing could fail with "This channel is no longer streaming".
- A server-side encoder that can't keep up now says "The server is too busy to transcode this channel right now" instead of blaming the viewer's connection.
- Several TunerDecks on one host (different ports) no longer sign each other out: the session cookie name is per instance.
- A restart or network drop no longer sends you to the login page; the app shows "Reconnecting to TunerDeck…" and recovers.
- "No captions on this channel" only appears when you turned CC on for that tile, not for tiles captioned automatically by "Only on muted tiles".
- The 60-second pause buffer wasn't applied (the server kept 12 s), so long pauses could skip ahead.
- The admin CLI run via `docker exec` no longer creates root-owned database files.

## [0.1.0] — 2026-11-28

First release. Extracted from the HDHomeRun plugin of [UHLD](https://github.com/mzac/uhld) and rebuilt as a standalone app.

### Added
- Automatic retry when the HDHomeRun briefly refuses a stream, and plain-language errors from its `X-HDHomeRun-Error` codes (tuners in use, weak signal, DRM).
- Live TV in every major browser (Chrome, Edge, Firefox, Opera, Safari; iPhone, iPad and Android) via HLS: hls.js, or native playback on iOS.
- Watch as many channels at once as you have tuners (up to 4 on one screen) in a responsive grid; tap a tile to choose its audio.
- Pause/resume live TV with a 60-second server buffer, LIVE indicator and "Go live" button; Stop per tile and Stop all.
- Program guide (SiliconDust cloud) with now/next, a scrollable grid and show details.
- Channel list with search (by channel or show), favorites, now-playing progress.
- Accounts with admin/viewer roles, first-run default login shown on the login page until changed, forced password change, login throttling.
- Admin settings: device host/port, "Find my HDHomeRun", stream limit, default quality, channel scan, tuner signal, active streams (with stop), user management.
- Per-device quality (360p / 540p / 720p).
- Global stream limit capped by tuner count; idle streams stopped automatically; tab close releases tuners via `sendBeacon`.
- Docker image (amd64/arm64, non-root), Compose files, Kubernetes manifests, reverse-proxy examples.
- Fake HDHomeRun for demos, development, CI and screenshots.
- pytest suite and a Playwright end-to-end run in CI.
