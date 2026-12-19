#!/bin/bash
# Turns the SDR Scanner OFF until asked again: removes the login watchdog that re-opens it every 3 minutes (the plist is moved
# aside, not deleted), then stops the dashboard loop, SDRTrunk and the dongle programs. To turn it back on: double-click
# Dashboard.command (one session) or "Install as service (starts at login).command" (always on again).
cd "$(dirname "$0")/.."
APP="$HOME/Library/Application Support/SDR Scanner"
launchctl bootout "gui/$(id -u)/com.sdrscanner.dashboard" 2>/dev/null
[ -f "$HOME/Library/LaunchAgents/com.sdrscanner.dashboard.plist" ] && mkdir -p "$APP" && mv -f "$HOME/Library/LaunchAgents/com.sdrscanner.dashboard.plist" "$APP/com.sdrscanner.dashboard.plist.off"
touch stop_loop
pkill -f "dashboard2.py"; pkill -f "radio_push.py"; pkill -f "sdr-trunk"; pkill -x rtl_fm; pkill -x rtl_power; pkill -x rtl_sdr; pkill -x sox; pkill -x play; pkill -x icecast
sleep 4
echo "$(date '+%m-%d %H:%M:%S')  scanner turned OFF (Stop scanner.command) - login watchdog removed" >> events.log
echo
if launchctl print "gui/$(id -u)/com.sdrscanner.dashboard" >/dev/null 2>&1; then echo "watchdog: STILL LOADED"; else echo "watchdog: removed"; fi
if pgrep -f "dashboard2.py|sdr-trunk" >/dev/null; then echo "programs: something is still running"; else echo "programs: all stopped"; fi
echo "The scanner is off and will not re-open by itself."
echo "STOP_SCANNER_DONE $(date '+%H:%M:%S')" > _state/stop_scanner_result.txt
launchctl print "gui/$(id -u)/com.sdrscanner.dashboard" >/dev/null 2>&1 && echo "watchdog loaded" >> _state/stop_scanner_result.txt
pgrep -fl "dashboard2.py|sdr-trunk|rtl_fm|rtl_power" >> _state/stop_scanner_result.txt
exit 0
