#!/bin/bash
# Tests the dongle with the SDR Scanner app truly OFF. Run by the dashboard (open_request.txt): our parent IS the dashboard, so it is
# stopped by PID (pkill cannot see it from here). TEST A: rtl_fm alone into a file. TEST B: rtl_fm | play to the Mac output.
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/bin:$PATH"
OUT="_state/dongle_diag.txt"; RAW=/tmp/dongletest.raw; DASH=$PPID
echo "== $(date)  dashboard pid $DASH ($(ps -o command= -p $DASH | cut -c1-80))" > "$OUT"
touch stop_loop
for k in $(ps -axo pid=,ppid=,command= | awk -v p=$DASH '$2==p && ($3 ~ /rtl_|sox|play/){print $1}'); do kill -INT $k 2>/dev/null; done
sleep 2; kill -TERM $DASH 2>/dev/null
for i in $(seq 1 20); do curl -s -m 1 -o /dev/null http://127.0.0.1:8765/meter || break; sleep 1; done
sleep 3
{ echo "== port 8765 after stop: $(curl -s -m 1 -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/meter || echo closed)"; echo "== processes left:"; ps -axo pid,command | grep -E "dashboard2|rtl_|sdr-trunk" | grep -v grep || echo "(none)"; } >> "$OUT"
{ echo "== where the dongle is plugged in:"; system_profiler SPUSBHostDataType 2>/dev/null | awk '/^ *[A-Za-z].*:$/{name=$0} /Product ID: 0x2838/{found=1; print "   device:" name} found && /Location ID|Link Speed|Power/{print "  " $0} /^$/{if(found)exit}'; system_profiler SPUSBHostDataType 2>/dev/null | grep -B30 "Product ID: 0x2838" | grep -E "^ {4,10}[A-Za-z].*:$" | sed 's/^/   path: /'; } >> "$OUT" 2>&1
echo "== TEST A: rtl_fm 444.8 alone into a file, 60 s (healthy = +240000 bytes every 5 s)" >> "$OUT"
rtl_fm -f 444.8000M -M fm -s 24000 -g 49.6 -l 0 - 2>/tmp/dongletest.err > "$RAW" & P=$!
for i in $(seq 5 5 60); do sleep 5; echo "  ${i} s: $(stat -f %z "$RAW")" >> "$OUT"; done
kill -INT $P 2>/dev/null; sleep 2; kill $P 2>/dev/null
echo "  rtl_fm said:" >> "$OUT"; grep -v "^Oversampl\|^Buffer\|^Exact\|^Sampling\|^Output" /tmp/dongletest.err | sed 's/^/    /' >> "$OUT"
echo "== TEST B: rtl_fm | play (to the Mac output), 45 s" >> "$OUT"
( rtl_fm -f 444.8000M -M fm -s 24000 -g 49.6 -l 0 - 2>/tmp/dongletest.err | tee "$RAW" | play -q --buffer 16384 -r 24000 -t raw -e s -b 16 -c 1 - gain -3 2>/dev/null ) &
for i in $(seq 5 5 45); do sleep 5; echo "  ${i} s: $(stat -f %z "$RAW")" >> "$OUT"; done
for k in $(ps -axo pid=,command= | awk '$2 ~ /rtl_fm$/ {print $1}'); do kill -INT $k; done; sleep 2
for k in $(ps -axo pid=,command= | awk '$2 ~ /(^|\/)play$/ {print $1}'); do kill $k; done
echo "  rtl_fm said:" >> "$OUT"; grep -v "^Oversampl\|^Buffer\|^Exact\|^Sampling\|^Output" /tmp/dongletest.err | sed 's/^/    /' >> "$OUT"
echo "== done $(date '+%H:%M:%S')" >> "$OUT"
rm -f "$RAW" /tmp/dongletest.err stop_loop
open -a Terminal "$PWD/Dashboard.command"
exit 0
