# Development

## Prerequisites

- Python 3.13+ (the image uses 3.15)
- Node 22+ (the image builds with Node 26 LTS)
- ffmpeg on your `PATH`

## Run locally with the fake tuner

Three terminals:

```bash
# 1. fake HDHomeRun on :5004 (10 test channels incl. ATSC 3.0 test channels 8.1/8.2 with HEVC + AC-4, 4 tuners, guide)
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cd tools/fake-hdhomerun && FAKE_BASE_URL=http://127.0.0.1:5004 uvicorn fake_hdhomerun:app --port 5004
# Several devices: one instance each, with its own FAKE_BASE_URL, FAKE_DEVICE_ID, TUNER_COUNT and FAKE_CHANNELS
# (comma list of the GuideNumbers it carries), then HDHOMERUN_HOST=127.0.0.1:5501,127.0.0.1:5502

# 2. backend on :8000 (auto-reload)
DATA_DIR=./data HDHOMERUN_HOST=127.0.0.1 HDHOMERUN_PORT=5004 \
GUIDE_URL=http://127.0.0.1:5004/api/guide \
uvicorn backend.main:app --reload --port 8000

# 3. frontend on :5173 (proxies /api to :8000)
cd frontend && npm install && npm run dev
```

Running bare `uvicorn` does not trust `X-Forwarded-For` from `127.0.0.1` the way uvicorn normally does:
only `TRUSTED_PROXIES` (empty by default) decides, whatever `--forwarded-allow-ips` or `FORWARDED_ALLOW_IPS`
say. Set `TRUSTED_PROXIES=127.0.0.1` to try a local reverse proxy.

Open http://localhost:5173 and sign in with admin / admin. To test on your phone,
open `http://<your-computer-ip>:5173` (Vite listens on all interfaces).

Or run the whole thing in containers:

```bash
docker compose -f docker-compose.demo.yml up --build
```

## Tests

```bash
pytest -v                          # backend: auth, roles, settings, streams, device client
black --check backend tests        # formatting
cd frontend && npm run build       # TypeScript type check + production build
```

The backend tests don't need ffmpeg or a tuner: `tests/fake_ffmpeg.sh` stands in
for ffmpeg (it writes a playlist and sleeps), and the HDHomeRun is mocked with
`httpx.MockTransport`.

### Single sign-on test provider

`tools/fake-oidc/` is a tiny OpenID Connect issuer for developing and testing sign-in (discovery, a generated RSA key at `/jwks`, an authorize page where you pick the test user and groups, a token endpoint that checks PKCE). Never expose it: anyone can sign in as anybody. Test users: `alice` (groups `tv-admins`, `tv-users`), `bob` (`tv-users`), `carol` (`guests`); the groups box overrides them.

```bash
cd tools/fake-oidc && uvicorn fake_oidc:app --host 127.0.0.1 --port 5601   # issuer http://127.0.0.1:5601
# app: OIDC_ISSUER=http://127.0.0.1:5601 OIDC_CLIENT_ID=otadeck-test OIDC_CLIENT_SECRET=test-secret \
#      OIDC_BUTTON_LABEL="Test SSO" OIDC_AUTO_CREATE=true OIDC_ADMIN_GROUPS=tv-admins \
#      OIDC_ALLOWED_GROUPS=tv-admins,tv-users PUBLIC_URL=http://127.0.0.1:8501 uvicorn backend.main:app --port 8501
python tools/check_sso.py --url http://127.0.0.1:8501    # Playwright: alice -> admin, bob -> viewer, carol refused
```

`tests/test_oidc.py` runs the whole flow in process against `fake_oidc.create_app()` (its `app.state.knobs` make it
send a wrong audience, expired token, bad nonce or a token signed with another key).

### End-to-end + screenshots

`tools/screenshots.py` drives a real Chromium against a running instance. It
signs in, plays 1 and then 4 streams, opens the guide and settings, then
repeats on a phone viewport. It fails if any stream doesn't reach "playing".
CI runs it against the demo stack and uploads the pictures.

```bash
pip install playwright && playwright install chromium
python tools/screenshots.py --url http://localhost:8080 --new-password demo-pass-123 --out docs/images
# writes grid, watch-single, watch-quad(+light), watch-menu (gear menu), guide(+light), guide-details (with a show
# picture: the fake tuner generates them), settings, settings-appearance, settings-apps, help, retro, retro-knobs
# and the phone views. Look at every image before committing.
```

## Project layout

```
backend/
  main.py              app, lifespan, SPA fallback, /health
  config.py            environment variables
  auth.py              bcrypt, JWT cookie, login throttle, dependencies
  settings_store.py    env > DB > default settings
  deps.py              shared dependencies (device client, stream manager)
  cli.py               admin CLI
  api/                 auth · users · settings · tv · streams
  hdhomerun/
    client.py          HDHomeRun + guide HTTP client
    streams.py         StreamManager, ffmpeg command, HLS sessions
frontend/src/          React app (see architecture.md)
tests/                 pytest suite
tools/
  fake-hdhomerun/      device emulator (+ Dockerfile)
  screenshots.py       browser E2E / screenshots
deploy/kubernetes/     kustomize manifests
examples/              reverse proxy and docker-run examples
```

## Conventions

Inherited from UHLD:

- Python: Black (line length 120), `from __future__ import annotations`, type hints, async everywhere.
- Every call to the device is wrapped. A tuner or cloud failure returns a clear error and never crashes the app.
- TypeScript strict. Components use the theme tokens (`bg-surface-2`, `text-muted`, `accent`…) so dark and light both work.
- Test on a phone-sized viewport for every UI change.

## Releasing

1. Update `CHANGELOG.md`.
2. Create a GitHub release `vX.Y.Z`. The *Publish Docker image* workflow pushes `ghcr.io/mzac/otadeck:X.Y.Z`, `X.Y` and `latest` for amd64 and arm64.
