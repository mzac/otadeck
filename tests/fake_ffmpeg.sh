#!/bin/sh
# Stand-in for ffmpeg in tests. Like the real thing it reads MPEG-TS from stdin (pipe:0).
#  - HLS mode (last arg ends in %v.m3u8): prints a source description on stderr, writes an HLS
#    playlist + one segment into the output dir, then records stdin to stdin.ts until it closes.
#  - MPEG-TS-to-stdout mode (pipe:1): emits some bytes and finishes without reading stdin.
for last; do :; done
[ -n "$FAKE_ARGS_FILE" ] && echo "$*" >> "$FAKE_ARGS_FILE"
if [ "$last" = "pipe:1" ]; then
  # Like ffmpeg: a -map by language the source doesn't carry is fatal (FAKE_LANGS = languages it has).
  for a; do
    case "$a" in 0:a:m:language:*)
      case " $FAKE_LANGS " in *" ${a#0:a:m:language:} "*) ;; *)
        echo "Stream map '' matches no streams." >&2; echo "Error opening output files: Invalid argument" >&2; exit 1;; esac;;
    esac
  done
  if [ -n "$FAKE_AC4" ]; then
    case " $* " in *" 0:a:0? "*) echo "[error] Decoding requested, but no decoder found for: ac4" >&2; exit 1;; esac
  fi
  head -c 4096 /dev/zero | tr '\000' 'G'
  exit 0
fi
dir=$(dirname "$last")
# Like ffmpeg, produce nothing until the input delivers data; fail on immediate EOF.
if [ "$(dd bs=188 count=1 2>/dev/null | wc -c)" = "0" ]; then echo "[error] pipe:0: Invalid data found when processing input" >&2; exit 1; fi
echo "[info] Stream #0:0[0x31]: Video: mpeg2video (Main), yuv420p(tv, top first), 1920x1080 [SAR 1:1 DAR 16:9], 29.97 fps, 29.97 tbr, 90k tbn" >&2
if [ -n "$FAKE_AC4" ]; then
  # ATSC 3.0 audio: identified by the demuxer, but there is no decoder. Fails only when asked to map it.
  echo "[info] Stream #0:1[0x34]: Audio: ac4, 48000 Hz, 5.1(side), fltp" >&2
  case " $* " in *" 0:a:0? "*) echo "[error] Decoding requested, but no decoder found for: ac4" >&2; exit 1;; esac
elif [ -n "$FAKE_TWO_AUDIO" ]; then
  # SAP: English + a second (French) track, told apart by ISO-639 language.
  echo "[info] Stream #0:1[0x34](eng): Audio: ac3, 48000 Hz, 5.1(side), fltp, 384 kb/s" >&2
  echo "[info] Stream #0:2[0x35](fre): Audio: ac3, 48000 Hz, stereo, fltp, 192 kb/s" >&2
  echo "[info] Output #0, hls, to 'x/%v.m3u8':" >&2
  case " $* " in *" 0:a:1? "*) ;; *) exec cat > /dev/null;; esac  # first run maps one track: wait to be restarted
else
  echo "[info] Stream #0:1[0x34]: Audio: ac3, 48000 Hz, 5.1(side), fltp, 384 kb/s" >&2
fi
case "$last" in *%v.m3u8) last="$dir/index.m3u8"; printf '#EXTM3U\n#EXT-X-MEDIA:TYPE=CLOSED-CAPTIONS,GROUP-ID="cc",NAME="CC1",LANGUAGE="en",INSTREAM-ID="CC1"\n#EXT-X-STREAM-INF:BANDWIDTH=1,CLOSED-CAPTIONS="cc"\nindex.m3u8\n' > "$dir/master.m3u8"
  if [ -n "$FAKE_TWO_AUDIO" ]; then
    printf '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="group_aud",NAME="audio_1",DEFAULT=YES,LANGUAGE="eng",URI="a0.m3u8"\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="group_aud",NAME="audio_2",DEFAULT=NO,LANGUAGE="fre",URI="a1.m3u8"\n' >> "$dir/master.m3u8"
  fi;; esac
printf 'segment' > "$dir/seg_00000.ts"
printf '#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2.0,\nseg_00000.ts\n' > "$last"
exec cat > "$dir/stdin.ts"
