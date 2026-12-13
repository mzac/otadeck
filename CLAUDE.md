# CLAUDE.md

Guidance for AI coding agents working in this repo.

TunerDeck: watch HDHomeRun live TV in any browser (incl. iPhone). FastAPI + React, one container.
Read `docs/architecture.md` first.

## Commands
```bash
pip install -r requirements-dev.txt && pytest          # backend tests (no ffmpeg/tuner needed)
black backend tests                                   # format (line length 120)
cd frontend && npm install && npm run build           # typecheck + build → ../static
docker compose -f docker-compose.demo.yml up --build  # full stack with fake tuner on :8080
python tools/screenshots.py --url http://localhost:8080 --new-password x-pass-123  # browser E2E
```

## Rules
- Streaming is **HLS** on purpose (iPhone has no MSE). Don't switch to WebSockets/MSE.
- The client sends a channel *number*, never a URL; the server resolves it from the lineup.
- Never return `DeviceAuth` or other device fields outside the whitelist in `api/tv.py`.
- Every device/cloud call must fail softly (clear error, no crash). The guide never raises.
- Tuner sharing: one HDHomeRun connection (ChannelSource) per channel, any number of viewers. Limit = distinct channels open = total TunerCount of the reachable HDHomeRuns, optionally capped by MAX_STREAMS (≤ 32). Several devices form one `DevicePool` (`backend/hdhomerun/pool.py`): merged lineup, a new channel goes to the device with the most free tuners and falls through to the next on busy/unreachable. Viewers must always be stoppable by the reaper.
- UI: Tailwind v4 theme tokens (`bg-surface-2`, `text-muted`, `accent`…) only, so both themes work. Test at phone width.
- Mute/unmute must happen inside the user gesture (layout effect), or iOS pauses playback.
- Keep it simple: no new settings without a strong reason.
