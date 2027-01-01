"""FRS / GMRS monitor (31 Dec 2026).

Matt: "monitor/see anything that is going on with the FRS/GMRS channels specifically, see the CTS codes/etc and have them logged as
they're heard so I know which locals are using these kind of channels and I can listen in and participate."

One tuning covers channels 1-7 and 15-22 (462.55-462.725 MHz), a second one 8-14 (467 MHz). The receiver sits on the first and looks at
the second for a second every few. Every transmission is kept: channel, tone or code, length, strength, a sound clip. Transmissions with
the same channel and the same code are one group of people.
What the other programs for this do, and what was taken over: one log line per transmission across all channels (SDR-Scanner,
RTLSDR-Airband), a sound file per transmission with the tone in its data (substation, GlobalScanRX), a tone read-out next to the
waterfall (the CTCSS / DCS plugins of SDR#, SDRangel), a waterfall with the channels marked on it (OpenWebRX, SDR#)."""
import os, json, time, threading, wave, math, base64, datetime as dt
import numpy as np
from scipy import signal
import audio as AU

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "walkie_log"); LOG = os.path.join(DIR, "log.jsonl"); NAMES = os.path.join(DIR, "names.json"); CFG = os.path.join(DIR, "settings.json")
CAT = "FRS/GMRS"                                # the section of the main scan that this module takes care of
KEEP_DAYS, KEEP_CLIPS, KEEP_MB = 60, 600, 300

CTCSS = [67.0, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8,
         136.5, 141.3, 146.2, 151.4, 156.7, 162.2, 167.9, 173.8, 179.9, 186.2, 192.8, 203.5, 210.7, 218.1, 225.7, 233.6, 241.8, 250.3]
ALL_TONES = sorted(set(CTCSS) | set(AU.CTCSS))
# The 83 DCS codes in the order Motorola Talkabout radios number them: 39 = 023 ... 121 = 754 (repeater-builder.com, talkabout-privacy-codes.pdf)
DCS83 = [int(x) for x in ("023 025 026 031 032 043 047 051 054 065 071 072 073 074 114 115 116 125 131 132 134 143 152 155 156 162 165 172 174 205 223 226 243 244 245 "
         "251 261 263 265 271 306 311 315 331 343 346 351 364 365 371 411 412 413 423 431 432 445 464 465 466 503 506 516 532 546 565 606 612 624 627 "
         "631 632 654 662 664 703 712 723 731 732 734 743 754").split()]
_F = {1: 462.5625, 2: 462.5875, 3: 462.6125, 4: 462.6375, 5: 462.6625, 6: 462.6875, 7: 462.7125, 8: 467.5625, 9: 467.5875, 10: 467.6125, 11: 467.6375,
      12: 467.6625, 13: 467.6875, 14: 467.7125, 15: 462.5500, 16: 462.5750, 17: 462.6000, 18: 462.6250, 19: 462.6500, 20: 462.6750, 21: 462.7000, 22: 462.7250}
CH_OF = {round(f, 4): n for n, f in _F.items()}
SPANS = {"main": (462.5375, 462.7375), "low": (467.5500, 467.7250)}
SPEC_BINS = 256

_sos = signal.butter(6, 270 / 12000.0, output="sos")
def tone_of(raw):
    """The tone under one transmission, from its unfiltered FM audio (24 kS/s, int16). Returns {"kind": "ctcss"|"dcs"|"none"|"short", ...}.
    ctcss: one steady line between 60 and 260 Hz that holds most of the power down there and sits at the same place in every part of the
    transmission (the pitch of a voice wanders). dcs: the same 23-bit word at least twice. Half a second is enough for most codes; the decoder the
    rest of the app uses needs three seconds, longer than most people talk on these radios."""
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
    if len(a) < 24 * 450: return {"kind": "short"}
    y = signal.sosfiltfilt(_sos, a - np.median(a))[::24]                     # 1 kS/s, nothing above 270 Hz
    if len(y) > 700: y = y[60:-60]                                           # the squelch's edges
    n = len(y); T = n / 1000.0
    def line(seg):
        m = len(seg); N = 1 << max(13, int(math.ceil(math.log2(m * 4)))); w = np.hanning(m)
        p = np.abs(np.fft.rfft((seg - seg.mean()) * w, N)) ** 2; f = np.fft.rfftfreq(N, 0.001); b = (f >= 55) & (f <= 265); pb = np.where(b, p, 0); k = int(pb.argmax())
        l, c, r = (math.log(p[j] + 1e-9) for j in (k - 1, k, k + 1)); d = 0.5 * (l - r) / (l - 2 * c + r) if (l - 2 * c + r) else 0.0
        return (k + d) * 1000.0 / N, float(p[b & (abs(f - f[k]) <= 2.0 / (m / 1000.0))].sum() / (p[b].sum() + 1e-9)), math.sqrt(float(p[b].sum()) / (w @ w) / N * 2)
    f0, share, lvl = line(y)
    parts = np.array_split(y, max(2, min(6, int(T / 0.4)))); fs = [line(p) for p in parts]
    tol = 0.35 / (T / len(parts)) + 0.6; steady = sum(abs(f - f0) <= tol and s > 0.45 for f, s, _ in fs)
    near = min(ALL_TONES, key=lambda t: abs(t - f0)); gap = min(abs(near - t) for t in ALL_TONES if t != near)
    if share > 0.6 and steady >= len(parts) - (1 if len(parts) > 3 else 0) and lvl > 60 and abs(near - f0) < min(0.45 * gap, 1.2):
        std = min(CTCSS, key=lambda t: abs(t - f0))                          # consumer radios have the 38 standard tones only
        return {"kind": "ctcss", "tone": std if abs(std - f0) < 1.3 and (near == std or T < 1.2) else near, "hz": round(f0, 1)}
    hits = {}; spb = 1000.0 / 134.4; seg = 1500
    for s0 in range(0, max(1, n - 380), seg):
        z = y[s0:s0 + seg + 180]
        if len(z) < 380: break
        lo, hi = np.percentile(z, [8, 92]); z = z - (lo + hi) / 2
        for ph in range(8):
            idx = (ph * spb / 8 + spb * np.arange(int((len(z) - spb) / spb))).round().astype(int); bits = (z[idx[idx < len(z)]] > 0).astype(int)
            if len(bits) < 46: continue
            w = 0
            for i, b in enumerate(bits):
                w = (w >> 1) | (int(b) << 22)                                # least significant bit first
                if i >= 22 and w in AU._DCS_WORDS: k = (AU._DCS_WORDS[w], i % 23, ph, s0); hits[k] = hits.get(k, 0) + 1
    best = {}
    for (c, _, _, s0), v in hits.items():
        if v >= 2: best[c] = best.get(c, 0) + v
    if best:
        c = max(best, key=best.get); return {"kind": "dcs", "code": c, "inv": DCS_INV.get(c)}
    return {"kind": "none" if T >= 0.85 else "short"}                         # under a second a code can be missed: that is not "no code"
def _inv():
    W = AU._DCS_WORDS; out = {}
    for w, c in W.items():
        for k in range(23):
            r = (~AU._rot23(w, k)) & 0x7FFFFF
            if r in W: out[c] = W[r]; break
    return out
DCS_INV = _inv()
def tone_text(t):
    k = t.get("kind")
    return f"CTCSS {t['tone']}" if k == "ctcss" else f"DCS {t['code']:03d}" if k == "dcs" else ""
def code_no(tone):
    """The number a person dials on the radio for this tone ("code 12"), by Motorola's list; None where there is none."""
    if tone.startswith("CTCSS"):
        f = float(tone.split()[1]); return CTCSS.index(f) + 1 if f in CTCSS else None
    if tone.startswith("DCS"):
        c = int(tone.split()[1]); return DCS83.index(c) + 39 if c in DCS83 else None
    return None

def _load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d
def _save(p, v):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(v, f)
    os.replace(p + ".tmp", p)

class Monitor:
    """The log, the live picture, and the hooks a Channelizer calls. One of these for the whole app: it does not matter whether the receiver was
    started by the monitor or by somebody listening."""
    def __init__(self):
        self.lock = threading.Lock(); self.rows = []; self.seq = 0; self.rev = 0; self.names = _load(NAMES, {}); self.cfg = {"band": "both", "novoice": True, **_load(CFG, {})}
        self.spec = {k: [] for k in SPANS}; self.live = {}; self.recent = []; self.session = None; self.t_block = 0.0
        cut = time.time() - KEEP_DAYS * 86400
        try:
            for l in open(LOG, encoding="utf-8"):
                try: r = json.loads(l)
                except ValueError: continue
                if r.get("t", 0) >= cut: self.seq += 1; r["id"] = self.seq; self.rows.append(r)
        except OSError: pass
        bad = {id(r) for i, r in enumerate(self.rows) if r["db"] < 3 or any(o is not r and abs(o["t"] - r["t"]) < 15 and o["t"] < r["t"] + r["secs"] and o["t"] + o["secs"] > r["t"] and o["db"] > r["db"] + 28 for o in self.rows[max(0, i - 6):i + 7])}
        self.rows = [r for r in self.rows if id(r) not in bad]               # the ones logged before that check
    # ------------------------------------------------ called by the receiver (channelizer.py)
    def attach(self, ses):
        self.session = ses; ses.on_tone = self.on_tone; ses.solo = self.solo; ses.stay = self.stay; ses.watch = self
    on_tone = None                                                           # set by dashboard2: the tone goes on the channel in the big list (and so into the CHIRP export)
    def stay(self, center, ngroups):
        """seconds on a quiet window before the other one gets a look"""
        if self.solo: return 3600.0 if (self.solo < 465) == (center < 465e6) else 0.0
        return 4.0 if center < 465e6 else 1.0
    solo = 0.0
    def set_solo(self, ch):
        """0 = every channel in the speaker; 5 = only channel 5 (the others go on being logged, as far as they are in the same window)"""
        self.solo = round(_F.get(int(ch), 0.0), 4)
        if self.session is not None: self.session.solo = self.solo
    def on_block(self, iq, center, fs, t):
        """the waterfall: two rows a second of the part of the band with the channels in it"""
        self.t_block = t
        k = "main" if center < 465e6 else "low"; rows = self.spec[k]
        if rows and t - rows[-1][0] < 0.28: return
        N = 8192; m = (min(len(iq), N * 12) // N) * N
        if not m: return
        p = np.fft.fftshift(np.mean(np.abs(np.fft.fft(iq[:m].reshape(-1, N) * np.hanning(N), axis=1)) ** 2, axis=0)); f = (np.arange(N) - N // 2) * fs / N + center
        lo, hi = (x * 1e6 for x in SPANS[k]); q = p[(f >= lo) & (f <= hi)]
        if len(q) < 64: return
        db = 10 * np.log10(np.interp(np.linspace(0, len(q) - 1, SPEC_BINS), np.arange(len(q)), q) + 1e-12); db -= np.median(10 * np.log10(p[(f >= lo - 2e5) & (f <= hi + 2e5)] + 1e-12))
        rows.append((t, np.clip((db + 4) * 5.0, 0, 255).astype(np.uint8).tobytes())); del rows[:-240]      # 0 = 4 dB under the noise, 255 = 47 dB over it
    def on_open(self, mhz, t): self.live[round(mhz, 4)] = {"t": t, "db": 0.0, "tone": "", "voice": False}
    def on_level(self, mhz, db, voice):
        l = self.live.get(round(mhz, 4))
        if l: l["db"] = max(l["db"], db); l["voice"] = l["voice"] or voice
    def on_part(self, mhz, raw):
        """a second and a bit into the transmission: what the tone looks like so far, for the live display"""
        l = self.live.get(round(mhz, 4))
        if l and not l["tone"]: l["tone"] = tone_text(tone_of(raw))
    def on_close(self, mhz, t0, t1, db, voice, raw, out):
        """one transmission is over. Returns the tone as text."""
        k = round(mhz, 4); self.live.pop(k, None); secs = round(t1 - t0, 1); n = CH_OF.get(k)
        if n is None or secs < 0.3: return ""
        with self.lock:
            self.recent = [r for r in self.recent if t1 - r[2] < 30]
            near = [(d, a) for f, a, b, d in self.recent if 0 < abs(f - k) < 0.03 and a < t1 and b > t0] + [(l["db"], l["t"]) for f, l in self.live.items() if 0 < abs(f - k) < 0.03]
            self.recent.append((k, t0, t1, db))
        if any(d > db + 6 for d, _ in near): return ""                        # the splash of a strong radio on the channel beside it
        loud = [d for f, a, b, d in self.recent if f != k and a < t1 and b > t0] + [l["db"] for f, l in self.live.items() if f != k]
        if db < 3 or any(d > db + 28 for d in loud): return ""                 # (31 Dec 2026) a handheld close by puts faint copies of itself on other channels
        tn = tone_of(raw); tone = tone_text(tn)
        if not voice and (secs < 0.5 or db < 8 or not self.cfg.get("novoice", True)): return tone
        row = {"t": round(t0, 1), "ch": n, "mhz": k, "secs": secs, "db": round(db), "tone": tone, "voice": bool(voice)}
        if tn["kind"] == "short": row["short"] = 1
        if tn.get("inv"): row["inv"] = tn["inv"]
        if voice and out:
            name = f"{dt.datetime.fromtimestamp(t0):%Y%m%d_%H%M%S}_ch{n}.wav"
            try:
                os.makedirs(DIR, exist_ok=True)
                with wave.open(os.path.join(DIR, name), "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(out)
                row["clip"] = name
            except OSError: pass
        with self.lock:
            last = self.rows[-1] if self.rows else None
            if row.get("short") and not tone:                                  # too short to read: the same people, when they were on this channel a moment ago
                p = next((r for r in reversed(self.rows[-40:]) if r["ch"] == n and t0 - r["t"] < 60 and not r.get("short")), None)
                if p and p["tone"]: row["like"] = p["tone"]
            self.seq += 1; self.rev += 1; self.rows.append(dict(row, id=self.seq))
            try:
                os.makedirs(DIR, exist_ok=True)
                with open(LOG, "a", encoding="utf-8") as f: f.write(json.dumps(row) + "\n")
            except OSError: pass
        if self.seq % 25 == 0: threading.Thread(target=self.prune, daemon=True).start()
        return tone
    def prune(self):
        cut = time.time() - KEEP_DAYS * 86400
        try: cl = sorted((f for f in os.listdir(DIR) if f.endswith(".wav")), reverse=True)
        except OSError: return
        tot = 0
        for i, f in enumerate(cl):
            p = os.path.join(DIR, f)
            try:
                tot += os.path.getsize(p)
                if i >= KEEP_CLIPS or tot > KEEP_MB << 20 or os.path.getmtime(p) < cut: os.remove(p)
            except OSError: pass
        with self.lock:
            keep = [r for r in self.rows if r["t"] >= cut][-20000:]
            if len(keep) < len(self.rows) - 500:
                self.rows = keep
                with open(LOG + ".tmp", "w", encoding="utf-8") as f: f.writelines(json.dumps({k: v for k, v in r.items() if k != "id"}) + "\n" for r in keep)
                os.replace(LOG + ".tmp", LOG)
    # ------------------------------------------------ for the page
    @staticmethod
    def key(r): return f"{r['ch']}|{r['tone'] or r.get('like') or ('?' if r.get('short') else '')}"
    def groups(self):
        g = {}
        for r in self.rows:
            if not r.get("voice"): continue
            k = self.key(r); e = g.get(k)
            if e is None: e = g[k] = {"key": k, "ch": r["ch"], "mhz": r["mhz"], "tone": k.split("|", 1)[1], "n": 0, "secs": 0.0, "first": r["t"], "last": 0, "talks": 0, "hours": [0] * 24, "db": 0, "days": set()}
            if r["t"] - e["last"] > 600: e["talks"] += 1
            e["n"] += 1; e["secs"] += r["secs"]; e["last"] = r["t"] + r["secs"]; e["db"] = max(e["db"], r["db"]); d = dt.datetime.fromtimestamp(r["t"]); e["hours"][d.hour] += 1; e["days"].add(d.date())
            if r.get("inv"): e["inv"] = r["inv"]
            if r.get("clip"): e["clip"] = r["clip"]
        out = []
        for k, e in g.items():
            e["days"] = len(e["days"]); e["secs"] = round(e["secs"]); e["name"] = self.names.get(k, ""); e["code"] = code_no(e["tone"]) if e["tone"] not in ("", "?") else None; out.append(e)
        return sorted(out, key=lambda e: -e["last"])
    def view(self, rev=-1, since=0.0, limit=200):
        """since = time of the last waterfall row the page has; rev = the log it has (the log is sent only when it is a newer one)"""
        now = time.time(); day = now - 86400; ses = self.session; run = bool(ses is not None and getattr(ses, "alive", False) and now - self.t_block < 3)
        with self.lock:
            last, cnt, tn = {}, {}, {}
            for r in self.rows:
                if not r.get("voice"): continue
                last[r["ch"]] = r["t"]; tn[r["ch"]] = r["tone"] or r.get("like") or ""
                if r["t"] >= day: cnt[r["ch"]] = cnt.get(r["ch"], 0) + 1
            lv = {CH_OF.get(k): v for k, v in list(self.live.items())} if run else {}
            ch = [{"n": n, "mhz": f, "last": last.get(n, 0), "today": cnt.get(n, 0), "tone": tn.get(n, ""), **({"on": round(now - lv[n]["t"], 1), "db": round(lv[n]["db"]), "now": lv[n]["tone"], "voice": lv[n]["voice"]} if n in lv else {})} for n, f in sorted(_F.items())]
            o = {"now": now, "running": run, "rev": self.rev, "band": self.cfg["band"], "solo": CH_OF.get(self.solo, 0), "window": ("main" if (getattr(ses, "center", 0) or 0) < 465e6 else "low") if run else "", "err": getattr(ses, "err", "") if ses is not None else "",
                 "chans": ch, "spans": SPANS, "spec": {k: [[round(t, 2), base64.b64encode(b).decode()] for t, b in v if t > since + 0.005][-120:] for k, v in self.spec.items()}}
            if rev != self.rev: o["log"] = [dict(r, code=code_no(r["tone"]) if r["tone"] else None, name=self.names.get(self.key(r), "")) for r in self.rows[-limit:]][::-1]; o["groups"] = self.groups(); o["total"] = len(self.rows)
        return o
    def rename(self, key, name):
        with self.lock:
            name = " ".join(name.split())[:60]
            if name: self.names[key] = name
            else: self.names.pop(key, None)
            _save(NAMES, self.names); self.rev += 1
    def set(self, **kw):
        self.cfg.update(kw); _save(CFG, self.cfg); self.rev += 1
    def csv(self):
        q = lambda s: '"' + str(s).replace('"', '""') + '"'
        with self.lock:
            return "time,channel,MHz,tone,privacy code,who,seconds,dB over noise,voice\r\n" + "".join(",".join((f"{dt.datetime.fromtimestamp(r['t']):%Y-%m-%d %H:%M:%S}", str(r["ch"]), f"{r['mhz']:.4f}", r["tone"] or ("too short" if r.get("short") else "none"),
                str(code_no(r["tone"]) or "") if r["tone"] else "", q(self.names.get(self.key(r), "")), str(r["secs"]), str(r["db"]), "yes" if r.get("voice") else "no")) + "\r\n" for r in self.rows)
    def channels(self, chans):
        b = self.cfg.get("band", "both"); return [c for c in chans if b == "both" or (c[0] < 465) == (b == "main")]
MON = Monitor()
