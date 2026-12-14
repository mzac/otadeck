# Deployment

OTADeck ships as one multi-arch image (`linux/amd64`, `linux/arm64`):

```
ghcr.io/mzac/otadeck:latest     # newest stable release (recommended)
ghcr.io/mzac/otadeck:1          # newest 1.x release — features and fixes, no breaking changes
ghcr.io/mzac/otadeck:1.0.0      # one exact release
ghcr.io/mzac/otadeck:edge       # current main branch — for testing only, may break
```

Requirements:

- Network access from the container to the HDHomeRun (TCP 80 and 5004).
- Outbound internet for the program guide (`api.hdhomerun.com`). Optional.
- A persistent volume for `/data`.
- CPU for transcoding. See [sizing](../README.md#hardware-sizing).

## Docker

```bash
docker run -d --name otadeck --restart unless-stopped \
  -p 8080:8000 \
  -e HDHOMERUN_HOST=192.168.1.100 \
  -v otadeck-data:/data \
  --tmpfs /tmp/otadeck-hls:size=512m,uid=1000,gid=1000 \
  ghcr.io/mzac/otadeck:latest
```

- `--tmpfs` keeps video segments in RAM, which saves SD-card and SSD writes. It's optional, but recommended. That RAM counts toward any `--memory` limit you set: allow about 2 GB for 4 transcodes, plus ~0.5 GB per extra tuner (`MAX_TRANSCODES` defaults to one per tuner).
- The app runs as UID/GID 1000 by default. At startup the container makes `/data` writable for that user, so named volumes **and** bind mounts (`-v ./data:/data`) work without a manual `chown`. To match your own user instead, add `-e PUID=$(id -u) -e PGID=$(id -g)`.
- When the container is started as non-root (`docker --user`, Kubernetes `runAsUser`), it skips that step. `/data` must then already be writable, and if it isn't, OTADeck stops with a clear message.

## Docker Compose

```bash
cp .env.example .env      # set HDHOMERUN_HOST
docker compose up -d
```

See [`docker-compose.yml`](../docker-compose.yml). To build from source,
uncomment `build: .`.

Upgrade:

```bash
docker compose pull && docker compose up -d
```

## Kubernetes

Manifests are in [`deploy/kubernetes`](../deploy/kubernetes) (kustomize):

```bash
# 1. point it at your tuner
$EDITOR deploy/kubernetes/configmap.yaml

# 2. (optional) preset the admin password
kubectl create namespace otadeck
kubectl -n otadeck create secret generic otadeck --from-literal=ADMIN_PASSWORD='choose-one'

# 3. deploy
kubectl apply -k deploy/kubernetes
kubectl -n otadeck rollout status deploy/otadeck
```

What you get:

| Object | Notes |
|---|---|
| `Deployment` | 1 replica, `Recreate` strategy (SQLite + in-process sessions), non-root, all capabilities dropped |
| `PersistentVolumeClaim` | 256 Mi for `/data` |
| `emptyDir` (Memory) | 512 Mi for HLS segments. Memory-backed, so it **counts toward the container's memory limit** |
| `Service` | ClusterIP on port 80 |
| `Ingress` | example in `ingress.yaml` (uncomment it in `kustomization.yaml`) |

**Networking:** pods must reach the HDHomeRun's LAN IP. With most CNIs (Flannel,
Calico, Cilium in default mode) pod egress is NAT'd to the node IP, which works.
If your cluster can't route to the LAN, add `hostNetwork: true` to the pod spec.

**Ingress:** HLS is ordinary HTTP. No WebSocket annotations are needed. Turn
off proxy buffering so segments (and the `/api/events` live-update stream) aren't delayed, and set `COOKIE_SECURE: "true"`
in the ConfigMap when using TLS. Set `TRUSTED_PROXIES` in the ConfigMap to the
ingress controller pods' CIDR (or the cluster pod CIDR).

**Resources:** each transcode is one ffmpeg using roughly 0.3–1 core and 150–250 MB
of RAM; `MAX_TRANSCODES` (default: one per tuner) caps how many run at once. The example sets
`limits.memory: 2Gi`, enough for 4 transcodes plus the Memory-backed HLS `emptyDir`
(which counts toward that limit). Size `limits.cpu` for `MAX_TRANSCODES` at your
chosen quality, and lower `MAX_TRANSCODES` on a small machine.

## Home Assistant

Run it as a Home Assistant app instead of a container you manage: add the app repository, install OTADeck, set your HDHomeRun's address in the app options, and start it. A sidebar panel (Ingress) signs you in as your Home Assistant user; the direct port still works for TVs and VLC. Options, admins and what Ingress trusts are in [home-assistant.md](home-assistant.md).

## Watching away from home

Use a VPN (Tailscale, WireGuard, your router's) rather than exposing OTADeck. If you must publish it, put it behind HTTPS and a reverse proxy (next section) and set `COOKIE_SECURE=true`, `TRUSTED_PROXIES` and `PUBLIC_URL`. See [Watch away from home](../README.md#watch-away-from-home).

## Reverse proxies and HTTPS

The simplest and safest way to watch away from home is a VPN to your home network
(Tailscale, WireGuard, OpenVPN): nothing is exposed to the internet and no proxy is needed. See
[Watch away from home](../README.md#watch-away-from-home). If you want access without a VPN, put
OTADeck behind HTTPS with a reverse proxy. Never forward the plain HTTP port on your router.
Ready-to-use configs:

- [Caddy](../examples/caddy) (automatic certificates, easiest)
- [nginx](../examples/nginx/otadeck.conf)
- [Traefik](../examples/traefik/docker-compose.yml)

Checklist:

1. Proxy everything to the container's port 8000.
2. Disable response buffering for `/api/streams/` and `/api/events` (live updates, a long-lived server-sent-events response; allow it to stay open for an hour or more). OTADeck sends `X-Accel-Buffering: no` and a heartbeat every 15 s, so nginx, Caddy (`flush_interval -1`) and Traefik work as in the examples.
3. Allow up to ~35 s for the first playlist request (tuner lock, ffmpeg start, retries).
4. Set `COOKIE_SECURE=true`.
5. Set `TRUSTED_PROXIES` to the proxy's address.
6. Forward the original `Host` header (the examples do), or set `PUBLIC_URL`. Older browsers are checked against
   it before a change is accepted (cross-site protection, see [security.md](security.md)).

OTADeck believes `X-Forwarded-For` / `X-Forwarded-Proto` **only** when the
connection comes from an address in `TRUSTED_PROXIES` (comma-separated IPs or
CIDRs). It is empty by default, so the headers are ignored and every request
counts as coming from the address that connected. Without this, a proxy
makes all users look like one IP, so one person's failed logins can lock out
everyone. Trusting everything (`*`) would let any client fake its IP and dodge the login throttle.

| Setup | `TRUSTED_PROXIES` |
|---|---|
| Caddy / Traefik / nginx in the same Compose project or Docker network | `172.16.0.0/12` (all Docker-assigned networks), or the proxy container's exact IP or your network's subnet |
| nginx on the Docker host, port published | the bridge gateway, usually `172.17.0.1`, or `172.16.0.0/12` |
| Kubernetes ingress | the ingress controller's pod CIDR, or the cluster pod CIDR |

The proxy must set `X-Forwarded-For` itself (Caddy, Traefik and the nginx example do).

## Security notes

- Change the default password (you're forced to on first login) or set `ADMIN_PASSWORD`.
- Give family members **viewer** accounts.
- Exposing it to the internet is reasonable behind HTTPS, but a VPN is better: anyone with an account can use your tuners and your server's CPU.
- Back up your data now and then (see [Backup and reset](#backup-and-reset)), especially if you have many users.

## Backup and reset

Everything OTADeck stores lives in `/data`: `otadeck.db` (users, favorites, settings) and `.jwt_secret` (keeps people signed in). A backup is a zip with both.

```bash
# backup: Settings -> Admin -> Backup -> Download backup, or on the server:
docker exec otadeck python -m backend.cli backup                 # -> /data/backups/otadeck-backup-<time>.zip
docker exec otadeck python -m backend.cli backup /data/my.zip    # or choose a file

# restore: stop OTADeck first. Downloads are named otadeck-backup-<UTC time>.zip, so use the real
# name of your file. ('docker compose run' starts a new container and cannot see a server that is still
# running, so it cannot refuse for you; only `docker exec ... restore` detects a running server.)
docker compose stop
docker compose run --rm -v "$PWD:/in" otadeck python -m backend.cli restore /in/otadeck-backup-<time>.zip
docker compose start
```

Restore replaces the database and secret, after saving what was there to `/data/backups/pre-restore-<time>.zip`. The zip contains the login secret: keep it private.

### Backup or export?

| | Backup zip | Config export (JSON) |
|---|---|---|
| Contains | The whole database and the login secret | Settings and users (role, favorites, preferences, SSO links) |
| Passwords | Hashes (inside the database) | Hashes only if you tick **Include password hashes**; otherwise one-time passwords on import |
| Never included | - | Login secret, playlist keys, SSO client secret, 2FA secrets and recovery codes (set up 2FA again) |
| Use it to | Restore the same server exactly (people stay signed in) | Move to a new install, clone settings, or review them |
| How | Settings → Backup, `backend.cli backup` / `restore` (OTADeck stopped) | Settings → Backup → Export / Import, `backend.cli export-config` / `import-config` (while running or not) |

Import has two modes. **Merge** adds users that are missing and updates settings; existing users stay unless you choose to overwrite matching users. **Replace** also removes users that are not in the file, but never the admin doing the import and never the last admin. A backup (`/data/backups/pre-import-<time>.zip`) is saved before anything changes, and settings pinned by environment variables are skipped. The file contains hashes only if you asked for them: treat it as sensitive.

```bash
docker exec otadeck python -m backend.cli export-config -o /data/config.json            # add --include-password-hashes if wanted
docker exec otadeck python -m backend.cli import-config /data/config.json --mode merge  # or --mode replace, --yes to skip the question
```

```bash
# reset a password
docker exec otadeck python -m backend.cli reset-password admin 'new-password'

# list / add users from the shell
docker exec otadeck python -m backend.cli list-users
docker exec otadeck python -m backend.cli create-user alice 'pass123' --role viewer
```

## Upgrading

**From TunerDeck (0.1.0)**: the product is now called OTADeck. Change the image to `ghcr.io/mzac/otadeck:latest` and recreate the container. The existing volume can stay named `tunerdeck-data` (only the image name needs to change). On first start `tunerdeck.db` (with its `-wal`/`-shm` files) is renamed to `otadeck.db`; with `DATABASE_PATH` set, nothing is renamed. Backups named `tunerdeck-backup-*.zip` (with `tunerdeck.db` inside) still restore, and `TUNERDECK_VERSION` is still read as a fallback for `OTADECK_VERSION`. The same tags are also published to the legacy image `ghcr.io/mzac/tunerdeck` for the 1.x series, so an unchanged `tunerdeck:latest` keeps updating. To go back to 0.1.0, rename `otadeck.db` to `tunerdeck.db` (downgrading across schema changes is not supported anyway).

Pull the new image and recreate the container (`docker compose pull && docker compose up -d`). Your data is kept.

- The database has a schema version. When a new version changes it, OTADeck first copies the database and secret to `/data/backups/pre-upgrade-<old version>-<UTC time>/` (using SQLite's backup, so it is consistent), then migrates. The newest 5 such folders are kept. Nothing happens, and no backup is made, when no change is pending.
- **Downgrading is not supported.** An older OTADeck does not understand a newer database. To go back, stop it, restore the matching `pre-upgrade-*` folder (copy `otadeck.db` and `.jwt_secret` back into `/data`), and start the older image.
