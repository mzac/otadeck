# Home Assistant app

OTADeck runs as a Home Assistant app (add-on) from [mzac/ha-apps](https://github.com/mzac/ha-apps). It is the same image: the app only adds options, a sidebar panel and sign-in by Home Assistant.

## Install

[![Add the app to Home Assistant](https://my.home-assistant.io/badges/supervisor_addon.svg)](https://my.home-assistant.io/redirect/supervisor_app/?app=3f6e2cf8_otadeck&repository_url=https%3A%2F%2Fgithub.com%2Fmzac%2Fha-apps)

Click the badge (or add `https://github.com/mzac/ha-apps` as an app repository, then install **OTADeck**), start it and open it from the sidebar. Available once OTADeck 1.0 is released.

## Options

Set them in the app's **Configuration** tab. They are read when the app starts (Home Assistant restarts the app when you save). OTADeck is in Home Assistant mode when `/data/options.json` exists (or `HA_ADDON` / `SUPERVISOR_TOKEN` is set).

| Option | Becomes | Meaning |
|---|---|---|
| `hdhomerun_host` | `HDHOMERUN_HOST` | HDHomeRun address; a comma-separated list for several devices |
| `max_tuners` | `MAX_STREAMS` | Optional cap on tuners OTADeck may use (1-32); empty = all |
| `default_quality` | `DEFAULT_QUALITY` | `low`, `medium` or `high` |
| `ha_admins` | | Home Assistant usernames who become OTADeck admins |
| `public_url` | `PUBLIC_URL` | Address players use to reach OTADeck's direct port, used in playlist links |
| `log_level` | `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

Invalid or empty values are ignored (a warning is logged). A real environment variable always wins over an option. Values that come from options are locked (greyed out) in Settings, like environment-pinned ones; change them in the app's Configuration tab.

## Ingress and the direct port

- **Sidebar (Ingress):** Home Assistant proxies the UI under a prefix such as `/api/hassio_ingress/<token>/` and tells OTADeck the prefix in `X-Ingress-Path`. The page, API calls, HLS video, downloads and the session cookie all work under it (OTADeck writes `<base href>` into the page and the login cookie is scoped to the prefix).
- **Direct port (8000):** TVs, VLC, other browsers and playlist links use the port directly, at `/`, with normal OTADeck accounts and playlist keys. Publish the port in the app's Network section. Set `public_url` (for example `http://homeassistant.local:8000`) so playlist links use that address instead of the Home Assistant one.

## Sign-in

Requests through Ingress carry `X-Remote-User-Id`, `X-Remote-User-Name` and `X-Remote-User-Display-Name`. OTADeck believes them only in Home Assistant mode and only from the Supervisor's ingress proxy (`172.30.32.2`, override with `HA_INGRESS_PEER` for testing); everywhere else they are ignored, so nobody can sign in by adding a header on the direct port.

- Opening OTADeck from the sidebar signs you in: no login page, no two-factor prompt (Home Assistant did the sign-in).
- First visit creates an OTADeck account linked to your Home Assistant user: a **viewer**, or an **admin** if your username is in `ha_admins`. The account has no usable password; use the sidebar to sign in.
- `ha_admins` is checked on every visit: listed means admin, not listed means viewer. The last active admin is never demoted. Disabling the account in Settings → Users blocks that person's sidebar access.
- Accounts you create yourself (and the first-run `admin`) work on the direct port as before.

## Backups

Everything lives in the app's `/data` folder, so Home Assistant backups include OTADeck (database, login secret, settings). Restoring a Home Assistant backup restores OTADeck. OTADeck's own pre-upgrade backups are in `/data/backups`; see [Deployment](deployment.md#backup-or-export).
