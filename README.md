<p align="center">
  <img src="frontend/public/icon.svg" width="80" alt="">
</p>

<h1 align="center">OTADeck</h1>

<p align="center">
  <b>OTADeck: watch over-the-air TV from your HDHomeRun in any browser, on any device.</b><br>
  Sign in, pick a channel, watch. Watch as many channels at once as you have tuners (four fit on one screen, six or nine on a big display), with a full program guide.
</p>

<p align="center">
  <a href="https://github.com/mzac/otadeck/actions/workflows/ci.yml"><img src="https://github.com/mzac/otadeck/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/mzac/otadeck/pkgs/container/otadeck"><img src="https://img.shields.io/badge/ghcr.io-mzac%2Fotadeck-blue?logo=docker" alt="Container image"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

<p align="center">
  <img src="docs/images/watch-quad.png" alt="Four live channels at once with the channel list" width="900">
</p>

---

## Features

- **Live TV in the browser.** Chrome, Edge, Firefox, Opera and Safari on desktop, plus **iPhone, iPad and Android**. Nothing to install, no plugins.
- **As many channels at once as you have tuners** (4 on one screen, or 6 or 9 on big screens, your choice per device) in an automatic grid. Tap a tile to hear it, drag tiles to rearrange them, and use **Full screen** to fill the display with all of them.
- **A colourful channel grid.** With nothing playing, *What's on now* shows a box per channel with its logo, the current show (with its picture), a progress bar and what is next. A slider sets the card size; phones get one column.
- **Volume per tile**, not just mute: hover slider, mouse wheel, arrow keys, or tile **⚙ → Volume** on touch.
- **Second audio (SAP).** Channels with more than one audio track (Spanish, French, audio description) offer all of them in the tile's **⚙ → Audio** menu, with no restart.
- **Captions** with a per-device **caption style** (size, colour, edge, background, font), and automatic captions if you want them.
- **Pause live TV** and pick up where you left off (about a minute of buffer), or jump back to live.
- **Synced playback.** Everyone watching the same channel sees the same moment (within about a second), so you can follow a game in separate rooms or devices without spoilers. Pausing steps you out of sync; **Go live** brings you back.
- **Program guide.** What's on now and next, with a scrollable grid you can tap to watch.
- **Guest access.** Optional (admins switch it on in Settings → Users): the sign-in page gets a *Watch as guest* button for visitors who need no account. Guests can watch and set device preferences, but get no playlists, settings or device info, use a limited number of tuners (the + buttons grey out at that many open tiles; tapping a channel switches the tile) and always leave one free for the family; if a family member needs a tuner, a guest's channel yields.
- **Single sign-on.** Optional sign-in with your own OpenID Connect provider (Authentik, Keycloak, Authelia, Pocket ID, Google, Microsoft…): group-based admin and access rules, accounts created on first sign-in if you want. See [Configuration](docs/configuration.md#single-sign-on-openid-connect).
- **Two-factor sign-in.** Optional authenticator-app codes (TOTP) for password accounts, with recovery codes; admins can require it for admins and reset it for users. Lost everything? `python -m backend.cli reset-2fa <user>`.
- **Accounts.** Every viewer signs in. *Admins* manage the tuners and users; *viewers* just watch. Admins can use **View as viewer / guest** to see what others see, and can't lock themselves (or the last admin) out.
- **Account menu.** A round avatar at the top right (next to the light/dark toggle) holds your account settings and **Sign out**; guests get **Sign in**, and **Exit view as** appears while an admin is viewing as someone else.
- **Favorites, search, dark/light/match-device theme**, and "Add to Home Screen" on phones. Star channels in the list or the guide; favorites follow your account, while quality, captions and theme are remembered per device. Caption size, colour, edge, background and font are adjustable in **Settings → Playback → Caption style** (iPhone full screen uses the system style: iOS Settings → Accessibility → Subtitles & Captioning).
- **Retro TV mode.** Optional, per device (Settings → Appearance): pictures on an old 4:3 tube screen with scanlines, grain and a green channel number in the corner, like old Sony TVs. Four presets plus per-effect sliders (scanlines, phosphor mask, glow, tube curve, snow, flicker, VHS tracking, vertical and horizontal hold, colour, black & white). Optional **camera and signal effects**, and **TV knobs** in fullscreen: a wood-grain panel with Volume, Color, Hue, V-Hold and H-Hold knobs, a Color / B&W switch, an antenna to adjust and a TV to give a whack when the picture misbehaves. The basic effects are pure CSS, no extra CPU.

  <table>
    <tr>
      <td><img src="docs/images/retro.png" alt="Retro TV mode: 4:3 picture with scanlines and a green channel number" width="420"></td>
      <td><img src="docs/images/retro-knobs.png" alt="Retro TV mode in fullscreen with the wood-grain knob panel" width="420"></td>
    </tr>
  </table>

- **Watch away from home.** Connected to your home network over a VPN (Tailscale, WireGuard, your router's VPN), your phone or laptop gets your home TV anywhere, in the browser. See [Watch away from home](#watch-away-from-home).
- **Home Assistant.** Runs as a Home Assistant app with a sidebar panel (Ingress) that signs you in as your Home Assistant user. See [Home Assistant](#home-assistant).
- **Config export and import.** Move settings and users to another install as a JSON file (no secrets; password hashes only if you tick the box), separate from the full zip backup.
- **Use it in other apps.** Personal M3U playlists (all channels or favorites), an XMLTV guide and per-channel links for VLC, Kodi, TiviMate, Jellyfin and other IPTV players. Choose original quality (no CPU) or a smaller transcode.
- **Update notices.** Admins see when a new OTADeck release or HDHomeRun firmware is out, and can install the firmware from OTADeck.
- **Built-in help.** A searchable Help page, laid out like Settings (topic menu on the left, a list of topics on phones), covers everything from first steps to error messages.
- **Live updates.** Channels someone is watching show a red *N watching* badge in the list and guide, the header tuner counter updates by itself, and when all tuners are busy the other channels fade out. Counts only, never who.
- **Shares the tuners fairly.** A tuner limit across all devices (by default every tuner you have), and streams nobody is watching stop automatically.
- **Several HDHomeRuns, one pool.** List more than one device and OTADeck merges their channels and uses all their tuners, picking the device with the most free tuners and falling back to another when one is busy or switched off.
- **One small container** for Docker or Kubernetes. Runs as non-root, stores its data in SQLite, and needs no external database.

<table>
  <tr>
    <td><img src="docs/images/mobile-watch.png" alt="Two channels on a phone" width="240"></td>
    <td><img src="docs/images/mobile-channels.png" alt="Channel picker on a phone" width="240"></td>
    <td><img src="docs/images/mobile-guide.png" alt="Program guide on a phone" width="240"></td>
  </tr>
</table>

## Quick start

You need Docker and an HDHomeRun on your network.

```bash
docker run -d --name otadeck --restart unless-stopped \
  -p 8080:8000 \
  -e HDHOMERUN_HOST=192.168.1.100 \
  -v otadeck-data:/data \
  ghcr.io/mzac/otadeck:latest
```

Open **http://&lt;your-server&gt;:8080**. On a fresh install the login page shows the
default login (**admin / admin**) with a *Fill in for me* button. Sign in, choose
your own password, and you're watching. The hint disappears once the password is changed.

<p align="center"><img src="docs/images/login.png" alt="First-run login page showing the default credentials" width="560"></p>

> Don't know your HDHomeRun's IP? Leave out `HDHOMERUN_HOST`, sign in, go to
> **Settings → HDHomeRun → Find devices**. More than one device? Use a comma-separated list:
> `HDHOMERUN_HOST=192.168.1.100,192.168.1.101`, or add them in Settings (see below).

### More than one HDHomeRun?

Add each one under **Settings → HDHomeRun** (**Find devices**, or type its address, then **Add device**), or list them in `HDHOMERUN_HOST`. OTADeck then treats all their tuners as one pool: one channel list, and each channel you open plays from the device with the most free tuners (on a tie, the one with fewer channels, so channels only the other device has stay playable). If every device that carries a channel is fully used by OTADeck, you get a clear "only on … all its tuners are in use" message right away. The header shows the total (for example `5/8 tuners`), admins see which device each stream uses under **Active streams**, and if one device is unplugged only its channels go away until it is back. Viewers never see device addresses.

<details>
<summary><b>Docker Compose</b></summary>

```bash
curl -O https://raw.githubusercontent.com/mzac/otadeck/main/docker-compose.yml
curl -o .env https://raw.githubusercontent.com/mzac/otadeck/main/.env.example
nano .env            # set HDHOMERUN_HOST
docker compose up -d
```
</details>

<details>
<summary><b>Home Assistant</b></summary>

Add the OTADeck app repository (button under [Home Assistant](#home-assistant) below), install **OTADeck**, enter your HDHomeRun's address in the app options, start it and open it from the sidebar. Details in [docs/home-assistant.md](docs/home-assistant.md).
</details>

<details>
<summary><b>Kubernetes</b></summary>

```bash
git clone https://github.com/mzac/otadeck && cd otadeck
nano deploy/kubernetes/configmap.yaml      # set HDHOMERUN_HOST
kubectl apply -k deploy/kubernetes
kubectl -n otadeck port-forward svc/otadeck 8080:80
```
See [docs/deployment.md](docs/deployment.md#kubernetes) for ingress and TLS.
</details>

<details>
<summary><b>No HDHomeRun? Try the demo</b></summary>

The repo includes a fake HDHomeRun with 8 test-pattern channels, 4 tuners and a generated guide:

```bash
git clone https://github.com/mzac/otadeck && cd otadeck
docker compose -f docker-compose.demo.yml up --build
```
Open http://localhost:8080 (admin / admin).
</details>

### Upgrading from TunerDeck 0.1.0

OTADeck was called TunerDeck up to 0.1.0. Nothing is lost (see the [1.0.0 upgrade notes](CHANGELOG.md)): change the image name to `ghcr.io/mzac/otadeck:latest` and recreate the container. Your existing volume can stay named `tunerdeck-data`, and the database file `tunerdeck.db` is renamed to `otadeck.db` automatically on first start. Passwords, 2FA codes and sessions keep working. The old image `ghcr.io/mzac/tunerdeck` is no longer published, so the image name must change. `TUNERDECK_VERSION` is still read when `OTADECK_VERSION` is not set.

## Using it

| To… | Do this |
|---|---|
| Watch a channel | Tap it in the channel list (desktop: right side; phone: **Channels** button) |
| Change channel | Tap another channel. It replaces the highlighted tile |
| Watch several at once | Tap **+** next to a channel (4 per screen, or 6 or 9 on big screens; and as many as you have tuners) |
| Choose which one you hear | Tap that tile. The highlighted tile has the sound |
| Volume | Per tile: hover the speaker for a slider, mouse wheel, **↑/↓** or **+/-** keys; on touch, tile **⚙ → Volume** (iPhone/iPad: side buttons, OTADeck can only mute) |
| Pause / resume | ⏸ on the tile. You resume where you paused (up to ~60 s back) |
| Catch up to live | **Go live** (shown when you're behind; otherwise you'll see a red **LIVE**) |
| Stop a stream | ✕ in the tile's top-right corner (frees the tuner). **Stop all** when several are open |
| Captions | **CC** on the tile (or press **c**); automatic mode in **Settings → Playback** |
| Second audio (SAP) | tile **⚙ → Audio** (shown when the channel has 2+ tracks); default language in **Settings → Playback** |
| Quality, caption track, stats, move a tile | ⚙ at the tile's bottom right (a bottom sheet on phones). Quality applies to that tile only; **Stats for nerds** is also **i** |
| Rearrange tiles | Desktop: drag a tile's grip (top left) onto another tile to swap them. Phone: tile **⚙ → Move**. Videos keep playing while moved; the order is remembered until you close the tab |
| Fullscreen | Double-click / the ⛶ button for one tile. **Full screen** above the tiles (or **Shift+F**) fills the screen with all 2–9 tiles. On iPhone it opens a full-window "theater" view instead; **Exit** or Esc leaves |
| See what's on later | **Guide** tab. Tap a show for details or to watch |
| Save data on mobile | **Settings → Playback → Low · 360p** |
| Favorites | ☆ next to a channel (list or guide); **★ Favorites** filters both |
| Watch in VLC / TiviMate / Kodi / Jellyfin | **Settings → Other apps → Create my links**, then copy a playlist or channel link |
| Anything else | **Help** at the top |

Browsers block autoplay with sound, so streams start muted. Tap **Tap to unmute** once.

<table>
  <tr>
    <td><img src="docs/images/grid.png" alt="The What's on now channel grid" width="420"></td>
    <td><img src="docs/images/watch-menu.png" alt="Four tiles with a tile's gear menu open: quality, captions, stats, move" width="420"></td>
  </tr>
  <tr>
    <td><img src="docs/images/guide.png" alt="Program guide with favorites" width="420"></td>
    <td><img src="docs/images/guide-details.png" alt="Guide details dialog with the show's picture" width="420"></td>
  </tr>
  <tr>
    <td><img src="docs/images/watch-quad-light.png" alt="The light theme" width="420"></td>
    <td><img src="docs/images/settings-appearance.png" alt="Settings, Appearance" width="420"></td>
  </tr>
  <tr>
    <td><img src="docs/images/settings-apps.png" alt="M3U and XMLTV links for other apps" width="420"></td>
    <td><img src="docs/images/guide-light.png" alt="Program guide, light theme" width="420"></td>
  </tr>
  <tr>
    <td><img src="docs/images/settings.png" alt="Settings with the section menu" width="420"></td>
    <td><img src="docs/images/help.png" alt="Built-in help" width="420"></td>
  </tr>
</table>

## Watch away from home

Away from home, connect to your home network with a **VPN**. OTADeck then works exactly
as it does on your couch: open the same address in the browser on your phone, tablet or laptop,
and watch live TV, the guide and your favorites, on hotel Wi-Fi or mobile data.

1. **Set up a VPN to your home** if you don't have one. Any of these works:
   - [Tailscale](https://tailscale.com): the easiest. Install it on the OTADeck server (or one
     machine at home as a subnet router) and on your phone, and sign in on both.
   - **WireGuard** or **OpenVPN** on your router or firewall (many have it built in:
     UniFi, OPNsense, pfSense, Fritz!Box, ASUS…), or in Home Assistant.
2. **Connect the VPN** on your phone or laptop.
3. **Open OTADeck at its home address** (e.g. `http://192.168.1.10:8080`, or the server's
   Tailscale name) and sign in.
4. On mobile data, pick a smaller quality in **Settings → Playback**:

   | Quality | Picture | Data per hour (about) |
   |---|---|---|
   | Low | 360p | 0.4 GB |
   | Medium | 540p | 0.9 GB |
   | High | 720p | 1.6 GB |

   Settings → Playback is remembered per device, so your phone can use Low while the TV at
   home stays on High.

Your playlist links (**Settings → Other apps**) work over the VPN too, so TiviMate or VLC on
your phone can play your home channels. Choose **Low** or **Medium** in the link, not
**Original** (8–19 Mbit/s).

Away viewers use your tuners like anyone at home: if someone at home is already watching that
channel, you share their tuner.

> [!WARNING]
> **Don't forward OTADeck's port on your router.** That puts your sign-in page on the open
> internet. If you really want access without a VPN, put OTADeck behind HTTPS with a reverse
> proxy, give everyone a strong password, and read [Reverse proxies and HTTPS](docs/deployment.md#reverse-proxies-and-https).

## Configuration

Everything is optional. Settings marked ⚙️ can also be changed from the admin **Settings** page. An environment variable, when set, wins and locks that field in the UI.

| Variable | Default | Description |
|---|---|---|
| `HDHOMERUN_HOST` ⚙️ | — | IP or hostname of your HDHomeRun, or a comma-separated list of `host[:port]` for several (all their tuners are used together) |
| `HDHOMERUN_PORT` ⚙️ | `80` | HTTP port for list entries without one |
| `MAX_STREAMS` ⚙️ | no cap | Optional cap on tuners OTADeck may use, for everyone combined (1–32). By default it may use every tuner of the reachable devices. Viewers of the same channel share one tuner |
| `MAX_TRANSCODES` | auto | Max ffmpeg transcodes running at once (shared HLS encoders + transcoded M3U streams). Auto = one per tuner, so every tuner can be watched in a browser; set a number to protect a small CPU, `0` = unlimited. When full, a new viewer joins the channel's existing encoder at another quality if there is one, otherwise gets "The server is busy" |
| `DEFAULT_QUALITY` ⚙️ | `medium` | `low` 360p · `medium` 540p · `high` 720p |
| `ADMIN_USERNAME` | `admin` | Name of the first admin account |
| `ADMIN_PASSWORD` | — | Its password. If unset, it's `admin`, shown on the login page until changed, and must be changed at first login |
| `COOKIE_SECURE` | `false` | Set `true` when served over HTTPS |
| `TRUSTED_PROXIES` | — | IPs/CIDRs of your reverse proxy (e.g. `172.16.0.0/12`) whose `X-Forwarded-For` is trusted. Empty = ignore the header, so clients can't fake their IP |
| `SESSION_HOURS` | `168` | How long a sign-in lasts |
| `STREAM_IDLE_TIMEOUT` | `30` | Seconds before an unwatched stream is stopped |
| `FFMPEG_PRESET` | `veryfast` | x264 preset. `ultrafast` uses less CPU, `faster` looks better |
| `FFMPEG_THREADS` | `2` | Threads per x264 transcode, so one stream can't take every core |
| `JWT_SECRET` | auto | Session signing key. Generated and saved in `/data` if unset |
| `LOG_LEVEL` | `INFO` | `DEBUG` shows ffmpeg output |
| `PUID` / `PGID` | `1000` | User/group the app runs as. Set them to your user's ids when bind-mounting a folder for `/data` |
| `PUBLIC_URL` | — | Address written into M3U/XMLTV links, e.g. `https://tv.example.com`, if players reach OTADeck differently from your browser |
| `UPDATE_CHECK` | `true` | Check GitHub for new OTADeck releases (admins see a notice). `false` turns it off |

Full reference: [docs/configuration.md](docs/configuration.md).

## Browser support

| Browser | Playback | Notes |
|---|---|---|
| Chrome / Edge / Opera / Brave (desktop & Android) | ✅ hls.js | |
| Firefox (desktop & Android) | ✅ hls.js | |
| Safari (macOS) | ✅ hls.js | |
| Safari / Chrome / Firefox on **iPhone & iPad** | ✅ native HLS | All iOS browsers use Safari's engine. Fullscreen uses the iOS player |
| Samsung Internet | ✅ hls.js | |

OTADeck converts the broadcast (MPEG-2 or H.264, usually 1080i, with AC-3 audio) to **H.264 + AAC over HLS**. That is the only live format that plays everywhere, including iPhone, which can't use the WebSocket/MSE approach other web players rely on.

## How it works

```
 Browser ──HTTPS──▶ OTADeck (FastAPI) ──HTTP──▶ HDHomeRun
   ▲  hls.js / native HLS      │  ffmpeg per stream:
   └──── index.m3u8 + .ts ◀────┘  deinterlace → scale → H.264/AAC → 2 s HLS segments
```

Each tile you open starts one ffmpeg process that pulls the channel from an HDHomeRun (with several, the one with the most free tuners that carries it) and writes HLS segments to RAM. Closing the tile, the tab, or just walking away (30 s with no requests) stops it and frees the tuner.

Read more in [docs/architecture.md](docs/architecture.md).

## Hardware sizing

Transcoding is the only real work: one ffmpeg per open tile. Measured on an
**Intel N100** (4 cores) at the default *medium* quality:

| Streams | CPU (of 400%) | RAM |
|---|---|---|
| 1 | ~40% | ~150 MB |
| 2 | ~82% | ~210 MB |
| 4 | ~145% | ~320 MB |

Transcodes are capped by `MAX_TRANSCODES` (default: one per tuner): each distinct channel + quality
is one ffmpeg, shared by everyone watching it. Size the container's RAM for that many
encoders **plus the HLS segment folder**, which lives in RAM when you use a tmpfs/`emptyDir`
(Memory) and counts toward the container's memory limit: about **2 GB** for 4 transcodes (add ~0.5 GB per extra tuner). On a small machine, set `MAX_TRANSCODES` lower than your tuner count.
These numbers come from the bundled test channels (720p). Real 1080i broadcasts cost more
to decode and deinterlace, so budget roughly **0.5–0.8 core per stream** at medium,
less at `low` or with `FFMPEG_PRESET=ultrafast`. Bandwidth to each viewer is about
1 / 2 / 3.7 Mbit/s for low / medium / high.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "HDHomeRun unreachable" | Can the server reach it? `curl http://<ip>/discover.json` from the Docker host. In Kubernetes, the pod network must route to your LAN |
| "All tuners are in use" / "HDHomeRun refused the stream" | Another app or TV is using the tuners (check **Settings → HDHomeRun** for which channel each tuner is on), or the stream limit is reached. OTADeck retries twice on its own before showing this. Admins can stop streams in **Settings → Active streams** |
| "The server is busy" | `MAX_TRANSCODES` ffmpeg encoders are already running. Pick a lower quality or a channel that's already playing, or raise `MAX_TRANSCODES` (or remove it to use the default, one per tuner) if the CPU can take it |
| "No audio (AC-4)" on a channel | ATSC 3.0 (NextGen TV) channels with AC-4 audio play video-only: ffmpeg can't decode AC-4 |
| "Tuner couldn't lock" / "no video" | Weak signal on that channel right now. Check the signal bars in **Settings → HDHomeRun** |
| "This channel is copy-protected" | DRM channels (some cable) can't be streamed by any third-party app |
| Video stutters | Lower the quality, or set `FFMPEG_PRESET=ultrafast`. Check the CPU with `docker stats` |
| No guide | The guide comes from SiliconDust's cloud and needs internet access plus a device with current firmware |
| Signed out after restart | Make sure `/data` is a persistent volume |
| Permission error on `/data` | With a bind mount like `-v ./data:/data`, set `PUID`/`PGID` to the folder owner's ids (`id -u`, `id -g`). OTADeck fixes ownership at startup |
| Backup / restore | Settings → Backup → Download backup; restore with `python -m backend.cli restore FILE.zip` ([details](docs/deployment.md#backup-and-reset)). OTADeck also backs up by itself before upgrades that change the database |
| Move settings and users | Settings → Backup → Export settings and users / Import (Merge or Replace); CLI `export-config` / `import-config`. No secrets; password hashes only if you tick the box ([backup or export?](docs/deployment.md#backup-or-export)) |
| Locked out by two-factor (lost phone and recovery codes) | `docker exec otadeck python -m backend.cli reset-2fa admin` |
| Forgot admin password | `docker exec otadeck python -m backend.cli reset-password admin NEWPASS` |

## Home Assistant

[![Add the app to Home Assistant](https://my.home-assistant.io/badges/supervisor_addon.svg)](https://my.home-assistant.io/redirect/supervisor_app/?app=3f6e2cf8_otadeck&repository_url=https%3A%2F%2Fgithub.com%2Fmzac%2Fha-apps)

OTADeck also runs as a Home Assistant app: options for your HDHomeRun, a sidebar panel through Ingress that signs you in as your Home Assistant user, and the direct port for TVs and VLC. See [docs/home-assistant.md](docs/home-assistant.md).

## Documentation

- [Architecture](docs/architecture.md): components, streaming pipeline, design decisions
- [Home Assistant app](docs/home-assistant.md): options, Ingress, sign-in
- [Deployment](docs/deployment.md): Docker, Compose, Kubernetes, reverse proxies, HTTPS
- [Configuration](docs/configuration.md): every setting
- [API](docs/api.md): REST endpoints
- [Security](docs/security.md): how accounts and sessions are protected, review results, reporting a vulnerability
- [Development](docs/development.md): run locally, tests, fake tuner, screenshots
- [Examples](examples/): Caddy, nginx, Traefik, `docker run`

## Credits

OTADeck grew out of the HDHomeRun plugin in [UHLD](https://github.com/mzac/uhld) and shares its stack and look.
The Retro TV channel number uses the [VT323](https://fonts.google.com/specimen/VT323) font by Peter Hull, under the SIL Open Font License (`frontend/src/fonts/VT323-OFL.txt`).
HDHomeRun is a trademark of SiliconDust USA Inc. This project is not affiliated with or endorsed by SiliconDust.

## License

[MIT](LICENSE)
