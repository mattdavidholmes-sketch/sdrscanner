#!/bin/bash
# (19 Dec 2026) radio.mattlock.ca -> this Mac's scanner (http://localhost:8765) through a Cloudflare Tunnel: free, unmetered, no Worker requests.
# Uses the Cloudflare login wrangler already has (the Hartl page's). Safe to run again. Output: _state/cf_tunnel.txt
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
R="$(cd "$(dirname "$0")/.." && pwd)"; O="$R/_state/cf_tunnel.txt"; exec > "$O" 2>&1; echo "== $(date)"
WR="$HOME/Desktop/Work/Invoices/Hartl Residence/Final Build/Builder Source/web/node_modules/.bin/wrangler"
"$WR" whoami >/dev/null 2>&1   # refreshes the OAuth token
TOK=$(python3 - <<'PY'
import re,os
t=open(os.path.expanduser('~/Library/Preferences/.wrangler/config/default.toml')).read()
m=re.search(r'oauth_token\s*=\s*"([^"]+)"',t); print(m.group(1) if m else '')
PY
)
[ -n "$TOK" ] || { echo "no wrangler token"; exit 1; }
cf(){ curl -s -m 30 -H "Authorization: Bearer $TOK" -H "Content-Type: application/json" "$@"; }
ACC=$(cf https://api.cloudflare.com/client/v4/accounts | python3 -c "import json,sys;d=json.load(sys.stdin);r=d.get('result') or [];print(r[0]['id'] if r else '');print(d.get('errors'),file=sys.stderr)")
echo "account: ${ACC:0:6}..."; [ -n "$ACC" ] || exit 1
ZONE=$(cf "https://api.cloudflare.com/client/v4/zones?name=mattlock.ca" | python3 -c "import json,sys;d=json.load(sys.stdin);r=d.get('result') or [];print(r[0]['id'] if r else '');print(d.get('errors'),file=sys.stderr)")
echo "zone: ${ZONE:0:6}..."
# tunnel (reuse if it exists)
TID=$(cf "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel?name=sdr-radio&is_deleted=false" | python3 -c "import json,sys;d=json.load(sys.stdin);r=d.get('result') or [];print(r[0]['id'] if r else '')")
if [ -z "$TID" ]; then
  TID=$(cf -X POST "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel" -d '{"name":"sdr-radio","config_src":"cloudflare"}' | python3 -c "import json,sys;d=json.load(sys.stdin);print((d.get('result') or {}).get('id',''));print(d.get('errors'),file=sys.stderr)")
fi
echo "tunnel: ${TID:0:8}..."; [ -n "$TID" ] || exit 1
cf -X PUT "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel/$TID/configurations" -d '{"config":{"ingress":[{"hostname":"radio.mattlock.ca","service":"http://localhost:8765","originRequest":{"noTLSVerify":true,"connectTimeout":10}},{"service":"http_status:404"}]}}' | python3 -c "import json,sys;d=json.load(sys.stdin);print('ingress ok' if d.get('success') else d.get('errors'))"
if [ -n "$ZONE" ]; then
  EX=$(cf "https://api.cloudflare.com/client/v4/zones/$ZONE/dns_records?name=radio.mattlock.ca" | python3 -c "import json,sys;d=json.load(sys.stdin);r=d.get('result') or [];print(r[0]['id'] if r else '')")
  BODY="{\"type\":\"CNAME\",\"name\":\"radio\",\"content\":\"$TID.cfargotunnel.com\",\"proxied\":true,\"ttl\":1}"
  if [ -n "$EX" ]; then cf -X PUT "https://api.cloudflare.com/client/v4/zones/$ZONE/dns_records/$EX" -d "$BODY"; else cf -X POST "https://api.cloudflare.com/client/v4/zones/$ZONE/dns_records" -d "$BODY"; fi | python3 -c "import json,sys;d=json.load(sys.stdin);print('dns ok' if d.get('success') else d.get('errors'))"
fi
TT=$(cf "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel/$TID/token" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d.get('result') or '')")
[ -n "$TT" ] || { echo "no tunnel token"; exit 1; }
command -v cloudflared >/dev/null || brew install cloudflared >/dev/null 2>&1
command -v cloudflared || { echo "cloudflared not installed"; exit 1; }
SUP="$HOME/Library/Application Support/SDR Scanner"; mkdir -p "$SUP"; printf '%s' "$TT" > "$SUP/tunnel_token.txt"; chmod 600 "$SUP/tunnel_token.txt"
P="$HOME/Library/LaunchAgents/com.sdrscanner.tunnel.plist"
cat > "$P" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.sdrscanner.tunnel</string>
  <key>ProgramArguments</key><array><string>$(command -v cloudflared)</string><string>tunnel</string><string>--no-autoupdate</string><string>run</string><string>--token-file</string><string>$SUP/tunnel_token.txt</string></array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>20</integer>
  <key>StandardOutPath</key><string>$R/_state/tunnel.log</string><key>StandardErrorPath</key><string>$R/_state/tunnel.log</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/com.sdrscanner.tunnel" 2>/dev/null; launchctl bootstrap "gui/$(id -u)" "$P" && echo "tunnel service installed"
sleep 8; tail -3 "$R/_state/tunnel.log"
curl -s -o /dev/null -w "radio.mattlock.ca: %{http_code}\n" -m 20 https://radio.mattlock.ca/
echo done
