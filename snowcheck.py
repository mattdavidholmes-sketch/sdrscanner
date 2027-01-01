"""Snow check (31 Dec 2026).

Matt: "monitor digital frequencies quickly at times of snowfall to pinpoint the ones that are emitting sound and are active, if they are
active, we'll launch SDRtrunk to validate/record the audio and at this point we'll know exactly what is going on with the best channels
to monitor for snow/storm conditions in toronto", and "if snowto is contracted, figure out what these guys are talking on".

Nobody who plows Toronto's streets holds a radio licence of their own (ISED file of 30 Nov 2026: nothing for A&F Di Carlo, Infrastructure
Maintenance, their joint venture, Maple-Crete or Emcon within 250 km). So they are either on somebody else's network or on telephones, and
the way to find out is to look: SYSTEMS below are the networks a plow or a salter around here could be on. One pass tunes the dongle
across them (five tunings, a few seconds each), measures every channel ten times a second against the noise beside it, and says for each
system whether its control channel reaches this antenna at all and how much its voice channels were keyed. Every pass is kept with the
weather of that moment, so after a few passes in snow and a few without it is plain which voice channels get busy WHEN IT SNOWS - those
are the ones to open in SDRTrunk. This module only measures power; it cannot tell a plow from a taxi. SDRTrunk's call log does that."""
import os, json, time, threading, base64, datetime as dt
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "snow_log"); LOG = os.path.join(DIR, "passes.jsonl"); CFG = os.path.join(DIR, "settings.json")
SPEC_BINS = 256; ON_DB = 6.0                    # a channel is "on" in a tenth of a second when it stands this far over the noise beside it

# key, name, what SDRTrunk target decodes it ("" = nothing here can), why it is on the list, control channels, voice channels (MHz)
SYSTEMS = [
    {"key": "works", "name": "City Works / Transportation on Toronto Hydro's network", "mode": "P25 Phase 2, 900 MHz", "target": "p25:City Works + Toronto Hydro (900 MHz)",
     "why": "RadioReference: 'used by Toronto Hydro and the City of Toronto Works, Transportation, Roads, Solid Waste groups'. Licensed to 'Toronto Hydro and City of Toronto (works)'; "
            "one of its six sites is at 1300 Islington Ave. The Hydro talkgroups are encrypted; whether the City's are is not known.",
     "cc": [938.4125, 938.4250, 938.4375, 938.4500], "vc": [936.6375, 936.6500, 936.6625, 936.6750, 936.6875, 936.8750, 938.3875, 938.4000, 938.4625, 938.4750, 938.8875, 938.9000, 938.9125]},
    {"key": "city", "name": "Toronto City Services (the ROADS group)", "mode": "DMR Capacity Max, 900 MHz, CN Tower", "target": "dmrt:939.1375",
     "why": "Listed talkgroups: roads and winter maintenance for Toronto / East York and Scarborough, waste east of Yonge. The channels are licensed to Bearcom, a radio "
            "rental company - the City rents airtime on it. No call has ever been decoded here.",
     "cc": [939.1375], "vc": [937.0125, 937.0375, 938.5125, 938.5375, 938.5625, 938.5875, 939.1625]},
    {"key": "city2", "name": "Toronto City Services - Scarborough site", "mode": "DMR Capacity Max, 900 MHz", "target": "dmrt:937.0500",
     "why": "The same network's east site (4301 Kingston Rd, 29 km away). Here mainly to show whether it reaches this antenna at all.",
     "cc": [937.0500], "vc": [937.0750, 939.1875, 939.2125]},
    {"key": "fleet", "name": "Fleet Connect (commercial network)", "mode": "DMR Connect Plus, CN Tower", "target": "dmrt:451.5125",
     "why": "Rented airtime for businesses. RadioReference lists talkgroups 'Snow Clearing, Toronto', three more 'Snow Clearing' and Mississauga snow supervisors, none "
            "marked encrypted, and says the provincial highway crews for Toronto / York / Peel (401, 427, QEW) are on it. A contractor with no licence of its own would be on a network like this.",
     "cc": [451.5125], "vc": [454.1625]},
    {"key": "onq", "name": "OnQ (commercial network)", "mode": "NXDN trunked, CN Tower", "target": "",
     "why": "Rented airtime. Listed: 'Snow Clearing (Etobicoke)', 'Snow Clearing (Downtown)', four 'SnowClearing' channels, winter maintenance of the 401. SDRTrunk has not "
            "decoded NXDN here yet, so for now this row only shows whether it gets busy.",
     "cc": [422.2000, 422.3000, 422.6375], "vc": [422.20625, 422.2125, 422.2375, 422.3125, 422.3375, 422.4000, 422.40625, 422.4125, 422.4375, 422.5000, 422.50625, 422.5125, 422.5375, 422.6000, 422.60625, 422.6125]},
    {"key": "miller", "name": "Miller Paving (highway and road maintenance)", "mode": "DMR and analog, own channels", "target": "",
     "why": "Licensed for 'various locations in Greater Toronto Area'. Miller's maintenance arm plows provincial highways.",
     "cc": [], "vc": [452.0625, 453.9375, 454.1375]},
]
USABLE = 2.0                                    # MHz of one tuning that is trusted (the outer 200 kHz are rolled off)

def tunings():
    """[(centre MHz, [(system key, role, MHz)])]: the fewest tunings that hold every channel"""
    ch = sorted({(f, s["key"], r) for s in SYSTEMS for r in ("cc", "vc") for f in s[r]}); out = []
    for f, k, r in ch:
        if out and f - out[-1][0][2] <= USABLE: out[-1].append((k, r, f))
        else: out.append([(k, r, f)])
    return [(round((g[0][2] + g[-1][2]) / 2, 4), g) for g in out]

def measure(blocks, centre_mhz, fs, chans):
    """blocks: 0.1 s pieces of IQ at one tuning. Returns ({MHz: dB over the noise, one value per block}, waterfall rows, clipped share).
    The noise is the median of the whole tuning in that same block, so a gain change or a drifting floor cannot look like a signal."""
    N = 4096; w = np.hanning(N).astype(np.float32); f = (np.arange(N) - N // 2) * fs / N / 1e6 + centre_mhz
    hw = {m: min([0.0045] + [0.42 * abs(m - o) for o in chans if o != m]) for m in chans}                 # NXDN channels sit 6.25 kHz apart: each gets its own slice
    idx = {m: np.where(np.abs(f - m) <= hw[m])[0] for m in chans}; db = {m: [] for m in chans}; rows = []; clip = 0.0
    lo, hi = min(chans) - 0.05, max(chans) + 0.05; span = (f >= lo) & (f <= hi)
    for b in blocks:
        n = (len(b) // N) * N
        if not n: continue
        clip = max(clip, float(np.mean((np.abs(b.real) > 0.985) | (np.abs(b.imag) > 0.985))))
        p = np.fft.fftshift(np.mean(np.abs(np.fft.fft(b[:n].reshape(-1, N) * w, axis=1)) ** 2, axis=0)); floor = float(np.median(p)) + 1e-12
        for m, ix in idx.items(): db[m].append(10 * np.log10(float(p[ix].mean()) / floor + 1e-12) if len(ix) else -99.0)
        if len(rows) < 240 and len(db[chans[0]]) % 2 == 1:
            q = p[span]; r = 10 * np.log10(np.interp(np.linspace(0, len(q) - 1, SPEC_BINS), np.arange(len(q)), q) / floor + 1e-12)
            rows.append(np.clip((r + 4) * 5.0, 0, 255).astype(np.uint8).tobytes())
    return db, rows, (round(lo, 4), round(hi, 4)), clip

def judge(series):
    """one channel over one look -> how much of the time it was on, how many separate transmissions, how strong"""
    a = np.asarray(series, dtype=np.float64)
    if not len(a): return {"duty": 0.0, "n": 0, "db": 0.0, "secs": 0.0}
    on = a > ON_DB; edges = int(np.sum(on[1:] & ~on[:-1]) + (1 if on[0] else 0))
    return {"duty": round(float(on.mean()), 3), "n": edges, "db": round(float(np.median(a[on])) if on.any() else float(a.max()), 1), "secs": round(float(on.sum()) / 10.0, 1)}

def weather(lat, lon):
    """{"snow": cm in the last hour, "code": WMO code, "temp": C} or {} - the pass is kept either way"""
    try:
        import urllib.request
        u = f"https://api.open-meteo.com/v1/forecast?latitude={lat:.3f}&longitude={lon:.3f}&current=temperature_2m,snowfall,weather_code&timezone=America%2FToronto"
        c = json.loads(urllib.request.urlopen(u, timeout=6).read()).get("current") or {}
        return {"snow": float(c.get("snowfall") or 0), "code": int(c.get("weather_code") or 0), "temp": c.get("temperature_2m")}
    except Exception: return {}
def snowing(w): return bool(w) and (w.get("snow", 0) > 0 or w.get("code") in (71, 73, 75, 77, 85, 86))

def _load(p, d):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d

class Check:
    def __init__(self):
        self.lock = threading.Lock(); self.cfg = {"auto": True, **_load(CFG, {})}; self.passes = []; self.spec = {}; self.state = {"busy": False, "step": "", "err": "", "want": False, "t_auto": 0.0}
        try:
            for l in open(LOG, encoding="utf-8"):
                try: self.passes.append(json.loads(l))
                except ValueError: pass
        except OSError: pass
        self.passes = self.passes[-400:]
    def set(self, **kw):
        self.cfg.update(kw); os.makedirs(DIR, exist_ok=True)
        with open(CFG, "w", encoding="utf-8") as f: json.dump(self.cfg, f)
    def run(self, open_rx, secs=8.0, lat=43.65, lon=-79.52, stop=lambda: False):
        """One pass. open_rx(centre Hz) -> an object with block(), retune(Hz), cmd(c, v), close() (channelizer.RtlTcp). Returns the pass, or None when stopped."""
        import channelizer as CH
        T = tunings(); rx = None; res = {}; spec = {}; gains = {}; t0 = time.time(); nb = int(secs * 10)
        try:
            for i, (c, g) in enumerate(T):
                if stop(): return None
                self.state["step"] = f"tuning {i + 1} of {len(T)}: {g[0][2]:.3f}-{g[-1][2]:.3f} MHz"
                if rx is None: rx = open_rx(c * 1e6)
                else: rx.retune(c * 1e6)
                chans = [f for _, _, f in g]; gain = 49.6
                for attempt in range(3):                                       # a site 4 km away can overload the converter: turn down and look again
                    rx.cmd(4, int(round(gain * 10)))
                    for _ in range(4): rx.block()
                    blocks = []
                    for _ in range(nb):
                        if stop(): return None
                        blocks.append(rx.block())
                    db, rows, span, clip = measure(blocks, c, CH.FS, chans)
                    if clip < 0.01 or gain < 15: break
                    gain -= 12.0
                gains[f"{c:.4f}"] = gain; spec[f"{c:.4f}"] = {"span": span, "rows": rows, "marks": [[k, r, f] for k, r, f in g]}
                for k, r, f in g: res[f"{f:.5f}"] = dict(judge(db[f]), sys=k, role=r)
        finally:
            if rx is not None: rx.close()
        w = weather(lat, lon); p = {"t": round(t0), "secs": secs, "wx": w, "snow": snowing(w), "ch": res, "gain": gains}
        with self.lock:
            self.passes.append(p); self.passes = self.passes[-400:]; self.spec = spec
            try:
                os.makedirs(DIR, exist_ok=True)
                with open(LOG, "a", encoding="utf-8") as f: f.write(json.dumps(p) + "\n")
            except OSError: pass
        return p
    def view(self):
        with self.lock: ps = list(self.passes); spec = self.spec
        last = ps[-1] if ps else None; snow = [p for p in ps if p.get("snow")]; dry = [p for p in ps if not p.get("snow")]
        def mean(pp, f, key="duty"):
            v = [p["ch"][f][key] for p in pp if f in p["ch"]]
            return round(sum(v) / len(v), 3) if v else None
        out = []
        for s in SYSTEMS:
            rows = []
            for r in ("cc", "vc"):
                for m in s[r]:
                    f = f"{m:.5f}"; c = (last or {}).get("ch", {}).get(f) or {}
                    rows.append({"mhz": m, "role": r, "duty": c.get("duty"), "n": c.get("n"), "db": c.get("db"), "secs": c.get("secs"), "snow": mean(snow, f), "dry": mean(dry, f)})
            cc = [x for x in rows if x["role"] == "cc" and x["duty"] is not None]; vc = [x for x in rows if x["role"] == "vc" and x["duty"] is not None]
            heard = [x for x in cc if x["duty"] >= 0.8]; best = max((x["db"] for x in heard), default=None)
            # a voice channel that is on the whole look is a second control channel or a data carrier, not a conversation
            talk = [x for x in vc if 0.03 <= x["duty"] < 0.97]; always = [x for x in vc if x["duty"] >= 0.97]
            ds = [x["snow"] for x in rows if x["role"] == "vc" and x["snow"] is not None]; dd = [x["dry"] for x in rows if x["role"] == "vc" and x["dry"] is not None]
            out.append({"key": s["key"], "name": s["name"], "mode": s["mode"], "target": s["target"], "why": s["why"], "chans": rows, "looked": bool(cc or vc),
                        "reach": None if not s["cc"] or not cc else bool(heard), "cc_db": best, "talk": len(talk), "talk_secs": round(sum(x["secs"] for x in talk), 1), "always": len(always),
                        "snow_duty": round(sum(ds) / len(ds), 3) if ds else None, "dry_duty": round(sum(dd) / len(dd), 3) if dd else None})
        return {"now": time.time(), "busy": bool(self.state["busy"] or self.state["want"]), "step": self.state["step"] or ("waiting for the receiver" if self.state["want"] else ""), "err": self.state["err"], "auto": bool(self.cfg.get("auto")), "systems": out,
                "last": {"t": last["t"], "wx": last.get("wx") or {}, "snow": bool(last.get("snow")), "secs": last.get("secs")} if last else None, "n_snow": len(snow), "n_dry": len(dry),
                "spec": {k: {"span": v["span"], "marks": v["marks"], "rows": [base64.b64encode(r).decode() for r in v["rows"]]} for k, v in spec.items()}}
CHK = Check()
