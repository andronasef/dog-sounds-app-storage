#!/usr/bin/env bash
set -euo pipefail
in="$1"; out="$2"
LIM="${NORM_LIMIT:-0.89}"   # impulsive clips (toys) pass NORM_LIMIT=0.7 so the MP3 encode stays under the -0.5 dB gate
TRIM='silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.03,areverse,silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.08,areverse'
M=$(ffmpeg -hide_banner -nostats -i "$in" -af "$TRIM,loudnorm=I=-16:TP=-1:LRA=11:print_format=json" -f null - 2>&1 | sed -n '/^{/,/^}/p')
read -r I TP LRA TH OFF < <(printf '%s' "$M" | python3 -I -c "import json,sys;d=json.load(sys.stdin);print(d['input_i'],d['input_tp'],d['input_lra'],d['input_thresh'],d['target_offset'])")
if [[ "$I" == "-inf" ]]; then   # clips under ~0.5 s: loudnorm cannot gate
  MAXV=$(ffmpeg -hide_banner -nostats -i "$in" -af "$TRIM,volumedetect" -f null - 2>&1 | grep -o 'max_volume: [-0-9.]*' | cut -d' ' -f2)
  GAIN=$(python3 -I -c "print(-3.0-($MAXV))")
  AF="$TRIM,volume=${GAIN}dB,alimiter=limit=0.7:level=false"
else
  AF="$TRIM,loudnorm=I=-16:TP=-1:LRA=11:measured_I=$I:measured_TP=$TP:measured_LRA=$LRA:measured_thresh=$TH:offset=$OFF:linear=true,alimiter=limit=${LIM}:level=false"
fi
ffmpeg -hide_banner -loglevel error -y -i "$in" -af "$AF" -ac 1 -ar 44100 -c:a libmp3lame -b:a 96k -map_metadata -1 "$out"
