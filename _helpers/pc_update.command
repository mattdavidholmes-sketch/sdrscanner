#!/bin/bash
# (31 Dec 2026) sends the current app (GitHub) to the Windows PC over Tailscale and says whether it came back. SDRTrunk keeps playing.
R="$(cd "$(dirname "$0")/.." && pwd)"; exec > "$R/_state/pc_update.txt" 2>&1; B=http://100.113.169.108:8765; date
curl -s -m 90 "$B/api/update"; echo; sleep 8
for i in $(seq 20); do C=$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$B/meter"); [ "$C" = 200 ] && break; sleep 2; done; echo "back: $C"
curl -s -m 8 "$B/meter" | cut -c1-900; echo; curl -s "$B/debug" | python3 -c "import json,sys;print('\n'.join(json.load(sys.stdin)['events'][-6:]))"; echo done
