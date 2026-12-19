#!/usr/bin/env python3
"""mattlock.ca/radio feed (19 Dec 2026).

Reads the scanner's own local endpoints and pushes a trimmed, read-only snapshot to the Cloudflare Worker at mattlock.ca/radio:
  live (now playing, decoded calls, aircraft, digital scan)  every 10 s
  slow (channels, talkgroups, transcripts, nets, 24 h line, map, digital systems)  every 60 s
What never leaves this Mac: the home location (replaced by downtown Toronto), the LAN address, the scanner log, audio, and any way to control the radio.
Keys live in ~/Library/Application Support/SDR Scanner/radio_push.json (made by _helpers/radio_deploy.command), never in the repo.
It stops by itself after 10 minutes without the dashboard, so it never outlives the scanner.
"""
import gzip, json, os, subprocess, sys, time, urllib.request

LOCAL = "http://127.0.0.1:8765"
CFG = os.path.expanduser("~/Library/Application Support/SDR Scanner/radio_push.json")
TORONTO = [43.6534, -79.3841]          # Toronto City Hall - shown instead of the receiver's real location
LIVE = {"meter": "/meter", "calls": "/api/sdrt/calls", "aircraft": "/api/aircraft", "dmrscan": "/api/sdrt/dmrscan"}
SLOW = {"state": "/api/state", "tgs": "/api/sdrt/talkgroups", "recs": "/api/recordings", "nets": "/api/nets", "hist": "/api/history", "map": "/api/map", "digital": "/api/digital"}
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "_state", "radio_push.log")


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
    last_slow, down_since, last_code = 0.0, None, ""
    log("started, pushing to " + cfg["url"])
    while True:
        t0 = time.time()
        live = bundle("live")
        if live is None:
            down_since = down_since or t0
            if t0 - down_since > 600: log("dashboard gone for 10 min - stopping"); return 0
            time.sleep(15); continue
        down_since = None
        code = push(cfg, "live", live)
        if t0 - last_slow >= 60:
            slow = bundle("slow")
            if slow: code = push(cfg, "slow", slow) or code; last_slow = t0
        if code != last_code: log("push answer " + code); last_code = code
        time.sleep(max(1.0, 10 - (time.time() - t0)))


if __name__ == "__main__":
    sys.exit(main() or 0)
