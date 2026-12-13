#!/bin/sh
# Start as root only long enough to make /data writable, then drop to an
# unprivileged user. PUID/PGID let you match the owner of a bind-mounted
# folder (e.g. -v ./data:/data owned by your user). When the container is
# already started as non-root (Kubernetes runAsUser, docker --user), this is
# skipped and the app simply runs as that user.
set -e

if [ "$(id -u)" = "0" ]; then
    PUID="${PUID:-1000}"
    PGID="${PGID:-1000}"
    if [ "$(id -g tunerdeck)" != "$PGID" ]; then groupmod -o -g "$PGID" tunerdeck; fi
    if [ "$(id -u tunerdeck)" != "$PUID" ]; then usermod -o -u "$PUID" tunerdeck; fi

    mkdir -p "$DATA_DIR" "$HLS_DIR"
    # Only touch what isn't already right — fast on big volumes.
    find "$DATA_DIR" "$HLS_DIR" \( ! -user "$PUID" -o ! -group "$PGID" \) -exec chown "$PUID:$PGID" {} + 2>/dev/null || true

    exec setpriv --reuid="$PUID" --regid="$PGID" --init-groups "$@"
fi

if [ ! -w "$DATA_DIR" ]; then
    echo "ERROR: $DATA_DIR is not writable by uid $(id -u). Fix the volume's owner," >&2
    echo "       e.g. 'sudo chown -R $(id -u):$(id -g) ./data', or run as root and set PUID/PGID." >&2
    exit 1
fi
exec "$@"
