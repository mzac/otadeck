#!/usr/bin/env bash
# Run OTADeck with plain `docker run`. Change the IP to your HDHomeRun's.
docker run -d --name otadeck --restart unless-stopped \
  -p 8080:8000 \
  -e HDHOMERUN_HOST=192.168.1.100 \
  -v otadeck-data:/data \
  --tmpfs /tmp/otadeck-hls:size=512m,uid=1000,gid=1000 \
  ghcr.io/mzac/otadeck:latest

# RAM: allow about 2 GB for the default 4 transcodes (MAX_TRANSCODES), including the tmpfs above.
# Add --memory 2g if you want a hard limit.
echo "Open http://localhost:8080 and sign in with admin / admin"
