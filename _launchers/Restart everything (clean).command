#!/bin/bash
# (19 Dec 2026) Stop every scanner process (dashboard, SDRTrunk, rtl_*, sox, feed, tunnels), then start the hidden service fresh.
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
R="$(cd "$(dirname "$0")/.." && pwd)"; O="$R/_state/restart_clean.txt"; exec > "$O" 2>&1; echo "== $(date)"
U="gui/$(id -u)"
for l in com.sdrscanner.hidden com.sdrscanner.dashboard; do launchctl bootout "$U/$l" 2>/dev/null && echo "stopped $l"; done
pkill -f "Dashboard.command"; pkill -f "run_hidden.sh"; pkill -f "dashboard2.py"; pkill -f "radio_push.py"; pkill -f "sdr-trunk"; pkill -f "io.github.dsheirer"
for p in rtl_fm rtl_power rtl_sdr rtl_tcp rtl_test sox play icecast; do pkill -x $p; done
sleep 3; pkill -9 -f "dashboard2.py"; pkill -9 -x rtl_fm; pkill -9 -x rtl_power
echo "left: $(pgrep -fl 'dashboard2|rtl_|sdr-trunk|sox|play$' | wc -l | tr -d ' ')"
rm -f "$R/SDRTRUNK_HAS_DONGLE" "$R/DMR_SCAN_ON" "$R/restart_request.txt" "$R/open_request.txt" 2>/dev/null
# tunnels keep running (they only forward to port 8765); restart them too so they reconnect cleanly
for l in com.sdrscanner.tunnel com.sdrscanner.quicktunnel; do launchctl kickstart -k "$U/$l" 2>/dev/null && echo "kicked $l"; done
sleep 2; rtl_test -t 2>&1 | head -3
launchctl bootstrap "$U" "$HOME/Library/LaunchAgents/com.sdrscanner.hidden.plist" && echo "hidden service started"
for i in $(seq 1 40); do curl -s -m 2 -o /dev/null http://127.0.0.1:8765/meter && break; sleep 1; done
curl -s -m 3 http://127.0.0.1:8765/meter | cut -c1-120; echo
echo "$(date '+%H:%M %d-%b')  clean restart of everything" >> "$R/SESSIONS.log"; echo done
