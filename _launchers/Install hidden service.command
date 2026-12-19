#!/bin/bash
# (19 Dec 2026) Runs the scanner hidden and always on: no Terminal window, no browser tab. Starts at login, restarts if it stops.
# The old window-opening watchdog is switched off. Use the app from mattlock.ca/radio (or http://localhost:8765 on this Mac).
FOLDER="$(cd "$(dirname "$0")/.." && pwd)"; L="$HOME/Library/LaunchAgents"; P="$L/com.sdrscanner.hidden.plist"; mkdir -p "$L"
chmod +x "$FOLDER/run_hidden.sh"
launchctl bootout "gui/$(id -u)/com.sdrscanner.dashboard" 2>/dev/null
[ -f "$L/com.sdrscanner.dashboard.plist" ] && mv "$L/com.sdrscanner.dashboard.plist" "$HOME/Library/Application Support/SDR Scanner/com.sdrscanner.dashboard.plist.off" 2>/dev/null
cat > "$P" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.sdrscanner.hidden</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$FOLDER/run_hidden.sh</string></array>
  <key>WorkingDirectory</key><string>$FOLDER</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$FOLDER/_state/hidden_runner.log</string>
  <key>StandardErrorPath</key><string>$FOLDER/_state/hidden_runner.log</string>
</dict></plist>
PL
pkill -f "Dashboard.command" 2>/dev/null
launchctl bootout "gui/$(id -u)/com.sdrscanner.hidden" 2>/dev/null
launchctl bootstrap "gui/$(id -u)" "$P"
for i in $(seq 1 30); do curl -s -m 2 -o /dev/null http://127.0.0.1:8765/meter && break; sleep 1; done
if curl -s -m 2 -o /dev/null http://127.0.0.1:8765/meter; then echo "SDR Scanner is running hidden. You can close this window."; else echo "Not answering yet - see $FOLDER/_state/hidden_runner.log"; fi
echo "$(date '+%H:%M %d-%b')  hidden service installed (com.sdrscanner.hidden)" >> "$FOLDER/SESSIONS.log"
sleep 3
osascript -e 'tell application "Terminal" to close (every window whose name contains "Install hidden service")' >/dev/null 2>&1 &
exit 0
