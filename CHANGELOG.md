# Changelog

All notable changes are documented here. This project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- **Use with other apps** ([#6](https://github.com/mzac/tunerdeck/issues/6)): personal M3U playlists (all channels / favorites), XMLTV guide and per-channel stream links for VLC, Kodi, TiviMate, Jellyfin… Original quality (passthrough, no CPU) or transcoded. Streams count toward the limit and show in Active streams. The per-user key can be regenerated or turned off, and is redacted from logs.
- Favorites in the Guide: a ☆ on every channel, in the show details, and a ★ Favorites filter shared with the channel list ([#6](https://github.com/mzac/tunerdeck/issues/6)).
- Update notices for admins: new TunerDeck release on GitHub (`UPDATE_CHECK`), and HDHomeRun firmware waiting, with **Install and reboot**.
- Built-in, searchable **Help** page in the top navigation.
- `PUID`/`PGID`: the container makes `/data` writable at startup, then drops privileges. Bind mounts owned by root now just work ([#6](https://github.com/mzac/tunerdeck/issues/6)).
- `PUBLIC_URL` for the address written into playlist links.

### Changed
- A browser reload restores your tiles, but a new tab or a later visit starts on the empty Watch page instead of re-tuning last time's channels.
- The same channel can't be opened in two tiles: tapping it selects the existing tile.

### Fixed
- The 60-second pause buffer wasn't applied (the server kept 12 s), so long pauses could skip ahead.
- The admin CLI run via `docker exec` no longer creates root-owned database files.

## [0.1.0] — 2026-11-28

First release. Extracted from the HDHomeRun plugin of [UHLD](https://github.com/mzac/uhld) and rebuilt as a standalone app.

### Added
- Automatic retry when the HDHomeRun briefly refuses a stream, and plain-language errors from its `X-HDHomeRun-Error` codes (tuners in use, weak signal, DRM).
- Live TV in every major browser (Chrome, Edge, Firefox, Opera, Safari; iPhone, iPad and Android) via HLS: hls.js, or native playback on iOS.
- Up to 4 simultaneous streams in a responsive grid; tap a tile to choose its audio.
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
