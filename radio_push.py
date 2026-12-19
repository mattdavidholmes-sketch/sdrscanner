#!/usr/bin/env python3
"""mattlock.ca/radio feed (19 Dec 2026).

Reads the scanner's own local endpoints and pushes a trimmed, read-only snapshot to the Cloudflare Worker at mattlock.ca/radio:
  live (now playing, decoded calls, aircraft, digital scan)  every 10 s
  slow (channels, talkgroups, transcripts, nets, 24 h line, map, digital systems)  every 60 s
ONLY while Matt is listening (analog or SDRTrunk playing), or during a "2-hour scan" he starts from the ops page.
Otherwise it pushes nothing and only glances at /meter every 15 s, so the Mac does no extra work.
Local control (ops page button): http://<mac>:8766/status and /boost?hours=2 (hours=0 stops it).
What never leaves this Mac: the home location (replaced by downtown Toronto), the LAN address, the scanner log, audio, and any way to control the radio.
Keys live in ~/Library/Application Support/SDR Scanner/radio_push.json (made by _helpers/radio_deploy.command), never in the repo.
It stops by itself after 10 minutes without the dashboard, so it never outlives the scanner.
"""
import gzip, json, os, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

LOCAL = "http://127.0.0.1:8765"
CFG = os.path.expanduser("~/Library/Application Support/SDR Scanner/radio_push.json")
TORONTO = [43.6534, -79.3841]          # Toronto City Hall - shown instead of the receiver's real location
LIVE = {"meter": "/meter", "calls": "/api/sdrt/calls", "aircraft": "/api/aircraft", "dmrscan": "/api/sdrt/dmrscan"}
SLOW = {"state": "/api/state", "tgs": "/api/sdrt/talkgroups", "recs": "/api/recordings", "nets": "/api/nets", "hist": "/api/history", "map": "/api/map", "digital": "/api/digital"}
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "_state", "radio_push.log")
BOOST = os.path.join(HERE, "_state", "radio_boost.json")
CTL_PORT = 8766
ST = {"listening": False, "active": False, "last_push": 0, "boost_until": 0.0}


def boost_until():
    try: return float(json.load(open(BOOST)).get("until", 0))
    except (OSError, ValueError): return 0.0


def set_boost(hours):
    until = time.time() + hours * 3600 if hours > 0 else 0
    try:
        with open(BOOST, "w") as f: json.dump({"until": until}, f)
    except OSError: pass
    log(f"2-hour scan {'on until ' + time.strftime('%H:%M', time.localtime(until)) if until else 'off'}")
    return until


class Ctl(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/boost":
            try: h = max(0.0, min(4.0, float(q.get("hours", ["2"])[0])))
            except ValueError: h = 2.0
            set_boost(h)
        elif u.path != "/status":
            self.send_response(404); self.end_headers(); return
        b = boost_until()
        out = {"listening": ST["listening"], "active": ST["active"], "boost_until": b if b > time.time() else 0, "last_push": ST["last_push"], "url": "https://mattlock.ca/radio"}
        body = json.dumps(out).encode()
        self.send_response(200); self.send_header("content-type", "application/json"); self.send_header("access-control-allow-origin", "*"); self.send_header("cache-control", "no-store")
        self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)


def log(msg):
    try:
        with open(LOG, "a") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError: pass


def get(path, timeout=12):
    with urllib.request.urlopen(LOCAL + path, timeout=timeout) as r: return json.loads(r.read().decode("utf-8", "replace"))


def clean(part, d):
    """Strip what should not be published."""
    if part == "live":
        a = d.get("aircraft")
        if isinstance(a, dict): a["home"] = TORONTO
    else:
        s = d.get("state")
        if isinstance(s, dict):
            for k in ("ip", "port", "log", "background_last"): s.pop(k, None)
        m = d.get("map")
        if isinstance(m, dict) and isinstance(m.get("home"), dict): m["home"] = {"lat": TORONTO[0], "lon": TORONTO[1], "set": True}
        elif isinstance(m, dict): m["home"] = {"lat": TORONTO[0], "lon": TORONTO[1], "set": True}
    return d


def listening(meter):
    if not isinstance(meter, dict): return False
    sd = meter.get("sdrtrunk") or {}
    return bool(meter.get("playing")) or bool(sd.get("alive"))


def bundle(part):
    eps = LIVE if part == "live" else SLOW
    data, got = {}, 0
    for k, p in eps.items():
        try: data[k] = get(p, 20 if k == "state" else 10); got += 1
        except Exception: data[k] = None
    if not got: return None
    return {"at": int(time.time()), "data": clean(part, data)}


def push(cfg, part, obj):
    body = gzip.compress(json.dumps(obj, separators=(",", ":")).encode())
    r = subprocess.run(["curl", "-sS", "-m", "25", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST",
                        "-H", "authorization: Bearer " + cfg["push_key"], "-H", "content-type: application/json", "-H", "content-encoding: gzip",
                        "--data-binary", "@-", cfg["url"].rstrip("/") + "/api/push?part=" + part], input=body, capture_output=True)
    return r.stdout.decode().strip() or r.stderr.decode().strip()[:120]


def main():
    try: cfg = json.load(open(CFG))
    except (OSError, ValueError): log("no config - run _helpers/radio_deploy.command first"); return 1
    try: threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", CTL_PORT), Ctl).serve_forever, daemon=True).start()
    except OSError as e: log(f"control port {CTL_PORT} busy ({e}) - another feed is running; stopping"); return 0
    me, mtime = os.path.abspath(__file__), os.path.getmtime(os.path.abspath(__file__))
    last_slow, down_since, last_code, was_active = 0.0, None, "", False
    log("started (pushes only while listening or during a 2-hour scan) -> " + cfg["url"])
    while True:
        t0 = time.time()
        try:                                   # a new version of this file takes over by itself
            if os.path.getmtime(me) != mtime: log("updated - restarting"); os.execv(sys.executable, [sys.executable, me])
        except OSError: pass
        try: meter = get("/meter", 6); down_since = None
        except Exception:
            meter = None; down_since = down_since or t0
            if t0 - down_since > 600: log("dashboard gone for 10 min - stopping"); return 0
            time.sleep(15); continue
        b = boost_until(); ST["listening"] = listening(meter); ST["boost_until"] = b
        active = ST["listening"] or b > t0; ST["active"] = active
        if not active:
            if was_active:                     # tell the page once that the feed is resting, then do nothing
                push(cfg, "live", {"at": int(t0), "idle": True, "data": {}}); log("resting - not listening"); was_active = False
            time.sleep(15); continue
        if not was_active: log("live - " + ("listening" if ST["listening"] else "2-hour scan")); last_slow = 0.0
        was_active = True
        live = bundle("live")
        if live:
            live["boost_until"] = b if b > t0 else 0
            code = push(cfg, "live", live); ST["last_push"] = int(t0)
            if t0 - last_slow >= 60:
                slow = bundle("slow")
                if slow: code = push(cfg, "slow", slow) or code; last_slow = t0
            if code != last_code: log("push answer " + code); last_code = code
        time.sleep(max(1.0, 10 - (time.time() - t0)))


def announce(url):
    """(19 Dec 2026) Tell the mattlock.ca/radio Worker where the live app is (the quick tunnel's address), so it can send visitors there."""
    try: cfg = json.load(open(CFG))
    except (OSError, ValueError): log("announce: no config"); return 1
    body = json.dumps({"at": int(time.time()), "app_url": url}).encode()
    r = subprocess.run(["curl", "-sS", "-m", "20", "-o", "/dev/null", "-w", "%{http_code}", "-X", "POST", "-H", "authorization: Bearer " + cfg["push_key"],
                        "-H", "content-type: application/json", "--data-binary", "@-", cfg["url"].rstrip("/") + "/api/push?part=app"], input=body, capture_output=True)
    log("announce " + url + " -> " + (r.stdout.decode().strip() or r.stderr.decode().strip()[:80])); return 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--announce": sys.exit(announce(sys.argv[2]))
    sys.exit(main() or 0)
