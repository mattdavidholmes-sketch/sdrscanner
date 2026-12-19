#!/bin/bash
# (19 Dec 2026) Until the radio.mattlock.ca DNS record exists, a Cloudflare quick tunnel gives the scanner a public address (random *.trycloudflare.com).
# The address is written to _state/quick_tunnel_url.txt and pushed to the mattlock.ca/radio Worker, which redirects visitors to it.
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
R="$(cd "$(dirname "$0")/.." && pwd)"; SUP="$HOME/Library/Application Support/SDR Scanner"
cat > "$SUP/quick_tunnel.sh" <<SH
#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
cd "$R"
while true; do
  : > _state/quick_tunnel.log
  cloudflared tunnel --no-autoupdate --url http://localhost:8765 >> _state/quick_tunnel.log 2>&1 &
  CF=\$!
  for i in \$(seq 1 60); do sleep 1; U=\$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' _state/quick_tunnel.log | head -1); [ -n "\$U" ] && break; done
  if [ -n "\$U" ]; then echo "\$U" > _state/quick_tunnel_url.txt; python3 "$R/radio_push.py" --announce "\$U" >> _state/radio_push.log 2>&1; fi
  wait \$CF; sleep 5
done
SH
chmod +x "$SUP/quick_tunnel.sh"
P="$HOME/Library/LaunchAgents/com.sdrscanner.quicktunnel.plist"
cat > "$P" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.sdrscanner.quicktunnel</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$SUP/quick_tunnel.sh</string></array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>20</integer>
  <key>StandardOutPath</key><string>$R/_state/quick_tunnel_runner.log</string><key>StandardErrorPath</key><string>$R/_state/quick_tunnel_runner.log</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/com.sdrscanner.quicktunnel" 2>/dev/null; launchctl bootstrap "gui/$(id -u)" "$P"
sleep 25; cat "$R/_state/quick_tunnel_url.txt" 2>/dev/null > "$R/_state/cf_quick.txt"; tail -3 "$R/_state/quick_tunnel.log" >> "$R/_state/cf_quick.txt"
