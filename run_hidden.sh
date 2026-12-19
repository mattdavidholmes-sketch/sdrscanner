#!/bin/bash
# (19 Dec 2026) The scanner with no window: launchd runs this at login and keeps it running. Same loop as Dashboard.command
# (restart after a crash, log in dashboard.log, caffeinate keeps the Mac awake) but no Terminal window and no browser tab.
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONUNBUFFERED=1 SDR_RESTARTED=1 SDR_HIDDEN=1
if curl -s -m 2 -o /dev/null http://127.0.0.1:8765/meter; then echo "$(date '+%m-%d %H:%M:%S')  already running - hidden runner not needed" >> events.log; exit 0; fi
pkill -f "dashboard2.py" 2>/dev/null; sleep 1
while true; do
  [ -f dashboard.log ] && [ "$(stat -f %z dashboard.log 2>/dev/null || echo 0)" -gt 20000000 ] && { tail -c 2000000 dashboard.log > dashboard.log.tmp && mv dashboard.log.tmp dashboard.log; }
  python3 _helpers/ensure_monitor_hook.py >> dashboard.log 2>&1
  caffeinate -i -s python3 dashboard2.py >> dashboard.log 2>&1
  code=$?
  [ -f stop_loop ] && { mv stop_loop _state/stop_loop.done 2>/dev/null; echo "dashboard stopped (stop_loop)" >> dashboard.log; break; }
  echo "$(date '+%m-%d %H:%M:%S')  dashboard exited (code $code) - restarting in 3 s" | tee -a events.log >> dashboard.log
  sleep 3
done
