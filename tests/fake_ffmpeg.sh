#!/bin/sh
# Stand-in for ffmpeg in tests: writes an HLS playlist + one segment to the
# path given as the last argument, then idles until killed.
# URL containing "busy": always refused (HTTP 5xx). "flaky": refused once, then works.
for last; do :; done
# MPEG-TS to stdout (external-player transcode): emit some bytes and finish.
if [ "$last" = "pipe:1" ]; then
  for arg; do case "$arg" in *busy*) echo "Server returned 5XX Server Error reply" >&2; exit 1;; esac; done
  head -c 4096 /dev/zero | tr '\000' 'G'
  exit 0
fi
dir=$(dirname "$last")
case "$last" in *%v.m3u8) last="$dir/index.m3u8"; printf '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nindex.m3u8\n' > "$dir/master.m3u8";; esac
for arg; do case "$arg" in
  *busy*) echo "Error opening input files: Server returned 5XX Server Error reply" >&2; exit 1;;
  *flaky*) if [ ! -f "$dir/.tried" ]; then touch "$dir/.tried"; echo "Server returned 5XX Server Error reply" >&2; exit 1; fi;;
esac; done
printf 'segment' > "$dir/seg_00000.ts"
printf '#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2.0,\nseg_00000.ts\n' > "$last"
exec sleep 300
