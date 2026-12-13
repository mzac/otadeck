#!/usr/bin/env bash
# Run TunerDeck with plain `docker run`. Change the IP to your HDHomeRun's.
docker run -d --name tunerdeck --restart unless-stopped \
  -p 8080:8000 \
  -e HDHOMERUN_HOST=192.168.1.100 \
  -v tunerdeck-data:/data \
  --tmpfs /tmp/tunerdeck-hls:size=512m,uid=1000,gid=1000 \
  ghcr.io/mzac/tunerdeck:latest

# RAM: allow about 2 GB for the default 4 transcodes (MAX_TRANSCODES), including the tmpfs above.
# Add --memory 2g if you want a hard limit.
echo "Open http://localhost:8080 and sign in with admin / admin"
