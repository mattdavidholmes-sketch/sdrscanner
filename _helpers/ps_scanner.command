#!/bin/bash
cd "$(dirname "$0")/.."
{ date; ps -axo pid,ppid,lstart,command | grep -iE "dashboard|rtl_|sdr-trunk|Dashboard.command|caffeinate|sox |watchdog.sh|tail -n 30" | grep -v grep; echo; lsof -nP -iTCP:8765 -sTCP:LISTEN 2>/dev/null; } > _state/ps_scanner.txt 2>&1
exit 0
