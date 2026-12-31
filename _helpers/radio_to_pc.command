#!/bin/bash
# (31 Dec 2026) radio.mattlock.ca -> the scanner on the Windows PC over Tailscale ("mac" as first line of _state/radio_target.txt sends it back to this Mac).
# The tunnel itself keeps running on this Mac; only where it delivers changes. Nothing is changed unless the target answers. Output: _state/radio_to_pc.txt
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
R="$(cd "$(dirname "$0")/.." && pwd)"; exec > "$R/_state/radio_to_pc.txt" 2>&1; date
W=$(head -1 "$R/_state/radio_target.txt" 2>/dev/null)
if [ "$W" = mac ]; then H=localhost; else H=$(tailscale status --json | python3 -c "import json,sys;d=json.load(sys.stdin);print(next((p['TailscaleIPs'][0] for p in (d.get('Peer') or {}).values() if p.get('OS')=='windows' and p.get('Online')),''))"); fi
echo "target: ${H:-no Windows PC online on Tailscale}"; [ -n "$H" ] || exit 1
C=$(curl -s -m 8 -o /dev/null -w '%{http_code}' "http://$H:8765/meter"); echo "scanner there answers: $C"; [ "$C" = 200 ] || { echo "not switched"; exit 1; }
curl -s -m 8 "http://$H:8765/debug" | cut -c1-3000; echo
[ "$W" = check ] && exit 0
WR="$HOME/Desktop/Work/Invoices/Hartl Residence/Final Build/Builder Source/web/node_modules/.bin/wrangler"; "$WR" whoami >/dev/null 2>&1
TOK=$(python3 -c "import re,os;t=open(os.path.expanduser('~/Library/Preferences/.wrangler/config/default.toml')).read();m=re.search(r'oauth_token\s*=\s*\"([^\"]+)\"',t);print(m.group(1) if m else '')")
[ -n "$TOK" ] || { echo "no Cloudflare login"; exit 1; }
cf(){ curl -s -m 30 -H "Authorization: Bearer $TOK" -H "Content-Type: application/json" "$@"; }
ACC=$(cf https://api.cloudflare.com/client/v4/accounts | python3 -c "import json,sys;print(json.load(sys.stdin)['result'][0]['id'])")
TID=$(cf "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel?name=sdr-radio&is_deleted=false" | python3 -c "import json,sys;print(json.load(sys.stdin)['result'][0]['id'])")
cf -X PUT "https://api.cloudflare.com/client/v4/accounts/$ACC/cfd_tunnel/$TID/configurations" -d '{"config":{"ingress":[{"hostname":"radio.mattlock.ca","service":"http://'$H':8765","originRequest":{"noTLSVerify":true,"connectTimeout":10}},{"service":"http_status:404"}]}}' | python3 -c "import json,sys;d=json.load(sys.stdin);print('switched' if d.get('success') else d.get('errors'))"
sleep 5; curl -s -o /dev/null -w "radio.mattlock.ca: %{http_code} (401 = asks for the password, as it should)\n" -m 20 https://radio.mattlock.ca/; echo done
