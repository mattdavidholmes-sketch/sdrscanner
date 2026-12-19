#!/bin/zsh
# (19 Dec 2026) Publish Toronto Radio Ops to mattlock.ca/radio and start this Mac's feed to it.
# Uses the same Cloudflare login as the Hartl page (wrangler, from the Layout Builder folder). Safe to run again: keys are kept, the page is refreshed.
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT/web_radio" || exit 1
OUT="$ROOT/_state/radio_deploy.txt"; exec > "$OUT" 2>&1
echo "== $(date)"
W1="$HOME/Desktop/Work/Invoices/Hartl Residence/Final Build/Builder Source/web/node_modules/.bin/wrangler"
if [ -x "$W1" ]; then WR=("$W1"); else WR=(npx --yes wrangler@4); fi
SUP="$HOME/Library/Application Support/SDR Scanner"; CFG="$SUP/radio_push.json"; mkdir -p "$SUP"
if [ ! -f "$CFG" ]; then
  PK=$(openssl rand -base64 36 | tr -d '=+/\n' | cut -c1-40); VK=$(openssl rand -base64 30 | tr -d '=+/\n' | cut -c1-32)
  python3 -c "import json,sys;json.dump({'url':'https://mattlock.ca/radio','push_key':sys.argv[1],'view_key':sys.argv[2]},open(sys.argv[3],'w'))" "$PK" "$VK" "$CFG"; chmod 600 "$CFG"; NEW=1
fi
PK=$(python3 -c "import json;print(json.load(open('$CFG'))['push_key'])"); VK=$(python3 -c "import json;print(json.load(open('$CFG'))['view_key'])")
mkdir -p dist; cp "$ROOT/ui/radio_public.html" dist/index.html; cp "$ROOT/icons/icon-192.png" "$ROOT/icons/favicon.ico" dist/
echo "== whoami"; "${WR[@]}" whoami 2>&1 | grep -v -i token | tail -8
echo "== deploy"; "${WR[@]}" deploy 2>&1 | tail -20; DEP=$?
if [ -n "$NEW" ] || [ "$1" = "keys" ]; then
  echo "== secrets"; printf '%s' "$PK" | "${WR[@]}" secret put PUSH_KEY 2>&1 | tail -2; printf '%s' "$VK" | "${WR[@]}" secret put VIEW_KEY 2>&1 | tail -2
fi
echo "== feed"
if ! pgrep -f "radio_push.py" >/dev/null; then
  PY=$(ps -axo command | grep -m1 "[d]ashboard2.py" | awk '{print $1}'); [ -x "$PY" ] || PY=python3
  nohup "$PY" "$ROOT/radio_push.py" >/dev/null 2>&1 &
  echo "feed started with $PY"
else echo "feed already running"; fi
sleep 15; tail -3 "$ROOT/_state/radio_push.log" 2>/dev/null
echo "== check"; curl -s -o /dev/null -w "page without invite: %{http_code}\n" https://mattlock.ca/radio/
curl -s -o /dev/null -w "hartl still answers: %{http_code}\n" https://mattlock.ca/hartl/
curl -s -o /dev/null -w "front page: %{http_code}\n" https://mattlock.ca/
curl -s -H "cookie: rv=$VK" https://mattlock.ca/radio/api/live | head -c 160; echo
echo "invite link is in $CFG (view_key)"
echo done
