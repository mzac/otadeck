# ── Stage 1: build the React frontend ─────────────────────────────────────────
FROM node:26-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build            # → /app/static

# ── Stage 2: Python runtime + ffmpeg ──────────────────────────────────────────
FROM python:3.15-slim AS runtime

ARG VERSION=dev
LABEL org.opencontainers.image.title="TunerDeck" \
      org.opencontainers.image.description="Watch live TV from your HDHomeRun in any browser" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./backend/
COPY --from=frontend /app/static ./static/

RUN useradd --uid 1000 --create-home tunerdeck \
    && mkdir -p /data \
    && chown tunerdeck:tunerdeck /data
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

ENV TUNERDECK_VERSION=${VERSION} \
    PUID=1000 \
    PGID=1000 \
    DATA_DIR=/data \
    HLS_DIR=/tmp/tunerdeck-hls \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# No USER here: the entrypoint fixes /data ownership, then drops to PUID:PGID.
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# Proxy headers are handled by the app itself (TRUSTED_PROXIES), so uvicorn's own is off.
# tini reaps ffmpeg children and forwards signals so streams stop cleanly.
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
