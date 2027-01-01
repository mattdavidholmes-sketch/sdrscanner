#!/usr/bin/env python3
"""Channelizer: one RTL-SDR dongle, many channels at once.

rtl_tcp streams 2.4 MS/s of raw IQ; every channel inside that window is mixed to baseband, decimated to 24 kHz
and demodulated (NFM / AM / WFM) in numpy - all of them at the same time, no retuning, nothing missed. Channel
groups wider than the window are visited in turn (a hop costs ~50 ms, not the ~700 ms of restarting rtl_fm).
Each channel gets its own squelch (audio.ZcrSquelch), recorder and tone decoder; the strongest open channel is
what you hear, the others are still logged and recorded.

Interface matches audio.Session / audio.Monitor: read() -> 24 kHz int16 PCM blocks, stop(), meter(), gate, mhz, rtl.
Needs numpy + scipy (Install channelizer.command). Falls back to audio.Monitor when they are missing.
"""
import json, math, os, socket, struct, subprocess, threading, time, datetime as dt
import numpy as np
from scipy import signal

import audio as AU
try: import airband as AB            # (v196) the airband voice receiver; without it a single AM channel is handled as before
except Exception: AB = None

def airband_on():
    """The airband receiver is used for single AM channels unless _state/airband_rx.txt says "off" (a switch, not a setting:
    it is there so the old path can be had back without a deploy)."""
    try: return open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_state", "airband_rx.txt")).read().strip().lower() != "off"
    except OSError: return True

def _fs():
    """(v176) Dongle sample rate. 2.4 MS/s unless _state/sample_rate.txt (or SDR_FS) says 2880000: the wider rate puts ~20% more
    spectrum in every window (fewer hops for Monitor and the sweep) but pushes more data through USB - only switch it on after
    `rtl_test -s 2880000` shows no lost samples on this dongle and port."""
    try: v = int(os.environ.get("SDR_FS") or open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_state", "sample_rate.txt")).read().strip())
    except Exception: v = 2_400_000
    return v if v in (2_400_000, 2_880_000) else 2_400_000
FS = _fs()                     # dongle sample rate
RATE = 24_000                  # audio / baseband rate
DECIM1, DECIM2 = FS // 240_000, 10        # FS -> 240 kS/s -> 24 kS/s
BLOCK = FS // 10               # 0.1 s of IQ per processing block
WINDOW = FS - 400_000          # usable span (the outer 200 kHz on each side are rolled off by the tuner filter)
TCP_PORT = 1234
OPEN_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "monitor_opens.log")   # one line per squelch open (name, secs, max modulation, mean SNR, voice verdict)

NFFT = 1024                    # (v190) one averaged spectrum per block: 2.34 kHz bins at 2.4 MS/s
_HANN = np.hanning(NFFT).astype(np.float32)
_GAPS = (37_500, 62_500, 87_500, 112_500)   # Hz beside a channel, both sides: between the channels of a 25 kHz raster. Eight looks, the median wins,
                               # so a neighbour that happens to be talking (or sits on a 12.5 kHz raster) does not move the floor
_HALF = 2                      # a channel = its centre bin +-2 = 11.7 kHz, the width of an AM voice channel

def _band_bin(off):
    """centre bin of a band at `off` Hz from the tuned centre, or None when it cannot be measured there"""
    k = int(round(off / (FS / NFFT)))
    if abs(k) + _HALF >= NFFT // 2 - 8: return None          # off the edge of the sampled window
    if abs(k) <= _HALF + 1: return None                      # the dongle's DC spike sits on the tuned centre
    return k

def ref_possible(off):
    """can window_refs() give this channel a floor? (its own band and at least two of the four gaps beside it are measurable)"""
    return _band_bin(off) is not None and sum(_band_bin(off + sg * d) is not None for d in _GAPS for sg in (1, -1)) >= 3

_HANN_POW = float(np.sum(_HANN.astype(np.float64) ** 2))
_fb = np.abs(np.fft.fftfreq(NFFT, 1.0 / FS)); _FLOOR_BINS = np.where((_fb > 10_000) & (_fb < WINDOW / 2))[0]; del _fb    # not the centre spike, not the filter skirts

class NoiseLog:
    """(v201) One line a minute per tuned window in diag/noise_log.csv: time, window centre (MHz), tuner gain (dB), then the median,
    10th and 90th percentile of the window's noise density over that minute (dB re full scale per Hz) and the number of 0.1 s looks.
    Why: on the airband this receiver is limited by noise that comes in through the antenna (README, 11 Nov), and noise made by
    things in a house comes and goes - a furnace, a lamp, a charger. The log shows when it rises and by how much, which is how
    the source gets found. The figure is only comparable at the same gain and on the same band; it is not calibrated in dBm."""
    MAX_BYTES = 3 << 20
    def __init__(self, gain_db):
        self.path = os.path.join(os.path.dirname(OPEN_LOG), "diag", "noise_log.csv"); self.gain = gain_db; self.acc = {}; self.t0 = time.time()
    def add(self, center_hz, floor_db, now):
        if floor_db is None or not math.isfinite(floor_db): return
        self.acc.setdefault(round(center_hz / 1e6, 3), []).append(floor_db)
        if now - self.t0 >= 60.0: self.flush(now)
    def flush(self, now=None):
        now = now or time.time(); acc, self.acc, self.t0 = self.acc, {}, now
        rows = [(c, v) for c, v in sorted(acc.items()) if len(v) >= 20]             # two seconds of looks at least
        if not rows: return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            new = not os.path.exists(self.path)
            if not new and os.path.getsize(self.path) > self.MAX_BYTES:           # keep the newer half
                lines = open(self.path).read().splitlines(); keep = lines[:1] + lines[len(lines) // 2:]
                with open(self.path + ".tmp", "w") as f: f.write("\n".join(keep) + "\n")
                os.replace(self.path + ".tmp", self.path)
            with open(self.path, "a") as f:
                if new: f.write("time,center_mhz,gain_db,noise_db_per_hz,p10,p90,looks\n")
                stamp = dt.datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S")
                for c, v in rows:
                    a = np.asarray(v); f.write(f"{stamp},{c:.3f},{self.gain:.1f},{np.median(a):.2f},{np.percentile(a, 10):.2f},{np.percentile(a, 90):.2f},{len(v)}\n")
        except OSError: pass                                                        # a log must never stop the listening

def window_refs(iq, offsets):
    """(v190) For each channel offset (Hz from the tuned centre): how many dB the channel stands above the noise measured IN THE SAME
    BLOCK in the gaps beside it. One FFT pass serves every channel in the window. A scanner's squelch compares a channel with its own
    past; this compares it with its neighbourhood right now, so a call that is already running when the scan arrives stands out at
    once and a gain step after a retune cancels out. None where it cannot be measured."""
    n = (len(iq) // NFFT) * NFFT
    if n < NFFT * 8: return [None] * len(offsets)
    ps = np.mean(np.abs(np.fft.fft(iq[:n].reshape(-1, NFFT) * _HANN, axis=1)) ** 2, axis=0)
    # (v201) the window's noise floor in this block, as a density (dB re full scale, per Hz): the median bin of the usable span.
    # Signals occupy a few bins of several hundred, so the median does not see them.
    window_refs.floor_db = 10 * math.log10(float(np.median(ps[_FLOOR_BINS])) / _HANN_POW / FS + 1e-30)
    def power(off):
        k = _band_bin(off)
        return None if k is None else float(np.sum(ps[np.arange(k - _HALF, k + _HALF + 1) % NFFT]))
    out = []
    for off in offsets:
        p = power(off)
        gaps = [g for g in (power(off + sg * d) for d in _GAPS for sg in (1, -1)) if g is not None]
        out.append(10 * math.log10((p + 1e-20) / (float(np.median(gaps)) + 1e-20)) if (p is not None and len(gaps) >= 3) else None)
    return out

class Tap:
    """(v195) Keeps what the radio actually received: the 24 kS/s complex baseband of a channel for as long as a carrier is on it,
    half a second before and after included. One file per transmission (<mhz>_<date>_<time>.c64: complex64, little-endian, the
    channel at 0 Hz, as wide as the channel filter) and one line about it in index.jsonl (per 0.1 s block: dB over the noise
    beside the channel, channel power, floor, modulation, squelch state).
    Why: a receive chain can only be judged on real signals, and a recording of the audio has the chain baked in. The same
    samples can be put through any number of demodulators afterwards and the results compared."""
    PRE, POST, MAX_BLOCKS, MAX_MB = 5, 8, 1200, 400
    def __init__(self, path):
        self.dir = path; os.makedirs(path, exist_ok=True); self.pre = {}; self.files = {}
        try: self.bytes = sum(os.path.getsize(os.path.join(path, f)) for f in os.listdir(path))
        except OSError: self.bytes = 0
    def feed(self, ch):
        x = getattr(ch, "x24", None)
        if x is None: return
        k = round(ch.mhz, 4); g = ch.gate
        ref = ch.ref_db if ch.ref_db is not None else (ch.pow_db - ch.floor_db if ch.floor_db is not None else 0.0)
        on = bool(ch.am_open or ref >= 3.0) if ch.mode == "am" else bool(g.open)
        rx = getattr(ch, "rx", None); line = False
        if rx is not None:
            # (v200) With the airband receiver on the channel a transmission is a carrier LINE, and that is what gets kept - down to
            # 3 dB under the noise, so the ground stations that are too weak to open the squelch are still on file. The old test
            # (3 dB more power than the gaps beside the channel) filled the folder with 0.3 s files whenever a channel read high
            # without a carrier on it: 151 of them between 04:00 and 04:10 on 11 Nov, on 124.475 and 125.400 at the same time.
            # (What that was is not known. The two channels sit +-462.5 kHz either side of the tuned centre, so it may be
            # the receiver as much as the air. v201's noise log is there to find out.)
            line = bool(rx.line_db >= rx.LINE_DB and rx.cnr_db >= -3.0); on = bool(ch.am_open) or line
        row = [round(ref, 1), round(ch.pow_db, 1), round(ch.floor_db, 1) if ch.floor_db is not None else None, round(ch.voice_mod, 2),
               int(bool(ch.am_open)), int(bool(ch.voice_ok)), int(bool(g.open)),
               round(float(rx.cnr_db), 1) if rx is not None else None, round(float(rx.line_db), 1) if rx is not None else None]
        raw = np.asarray(x, dtype=np.complex64).tobytes()
        st = self.files.get(k)
        if st is None and on and self.bytes < self.MAX_MB * (1 << 20):
            name = f"{ch.mhz:.4f}_{dt.datetime.now():%Y%m%d_%H%M%S}.c64"
            st = self.files[k] = {"fh": open(os.path.join(self.dir, name), "wb"), "file": name, "mhz": ch.mhz, "name": ch.name, "mode": ch.mode,
                                  "start": time.time(), "quiet": 0, "rows": [], "best": 0.0, "voice": False, "line": False, "cnr": None}
            for b, r in self.pre.get(k, []): self._write(st, b, r)
        if st is not None:
            self._write(st, raw, row)
            st["quiet"] = 0 if on else st["quiet"] + 1
            st["best"] = max(st["best"], ref); st["voice"] = st["voice"] or bool(ch.voice_ok if ch.mode == "am" else g.open)
            if line: st["line"] = True; st["cnr"] = max(st["cnr"] if st["cnr"] is not None else -99.0, float(rx.cnr_db))
            if st["quiet"] > self.POST or len(st["rows"]) >= self.MAX_BLOCKS: self.close(k)
        buf = self.pre.setdefault(k, []); buf.append((raw, row)); del buf[:-self.PRE]
    def _write(self, st, raw, row):
        st["fh"].write(raw); st["rows"].append(row); self.bytes += len(raw)
    def close(self, k):
        st = self.files.pop(k, None)
        if st is None: return
        try: st["fh"].close()
        except OSError: pass
        p = os.path.join(self.dir, st["file"])
        if st["best"] < 3.0 and not st["voice"] and not st["line"]:    # a flicker of the noise floor: not worth keeping
            try: self.bytes -= os.path.getsize(p); os.remove(p)
            except OSError: pass
            return
        try:
            with open(os.path.join(self.dir, "index.jsonl"), "a") as f:
                f.write(__import__("json").dumps({"file": st["file"], "mhz": st["mhz"], "name": st["name"], "mode": st["mode"], "rate": RATE,
                                                  "start": dt.datetime.fromtimestamp(st["start"]).strftime("%Y-%m-%d %H:%M:%S"), "secs": round(len(st["rows"]) / 10, 1),
                                                  "best_db": round(st["best"], 1), "best_cnr_db": round(st["cnr"], 1) if st["cnr"] is not None else None,
                                                  "voice": st["voice"], "pre_blocks": self.PRE,
                                                  "cols": ["db_over_noise", "pow_db", "floor_db", "mod", "am_open", "voice_ok", "gate_open", "cnr_db", "line_db"], "blocks": st["rows"]}) + "\n")
        except OSError: pass
    def end_visit(self):
        """the scan is leaving this window: the stream stops here, so every open file ends and the pre-roll is forgotten"""
        for k in list(self.files): self.close(k)
        self.pre.clear()

# (v224) What this file's FM discriminator puts out with no carrier at all: white noise through sos1 (80 kHz) and sos2 (9 kHz), the
# phase step of each sample scaled to +-16384, one-pole high-pass, rms per 0.1 s. Measured by putting noise through Channel.process
# (fm_noise_level() below): 8,230, every block within 2 %. (rtl_fm's figure is 9,459: no channel filter in front of its discriminator.)
FM_N0 = 8230.0
def fm_noise_level(blocks=40, seed=3):
    """measure FM_N0 again - run after any change to the channel filters"""
    rng = np.random.default_rng(seed); ch = Channel(146.0, "fm", "noise", 146.0e6 - 200e3, manual=30); lv = []
    for i in range(blocks):
        ch.process((rng.standard_normal(BLOCK) + 1j * rng.standard_normal(BLOCK)).astype(np.complex64), i * 0.1)
        if i >= 8: lv.append(ch.gate.level)
    return float(np.mean(lv)), float(min(lv)), float(max(lv))
# (v239) WHAT AN EMPTY FM CHANNEL REALLY READS IN THE SCAN. FM_N0 is the figure for white noise. Through rtl_fm (a listen) real empty
# channels read 97 % of rtl_fm's own figure on 2 m and 68-78 % on 70 cm, which is why the listen squelch measures the level itself
# (audio.FmSquelch, v231). Whether this file's receiver shows the same on the air is not known: nothing ever recorded it. This
# records it and changes nothing else: for every FM channel of a scan, per visit, the level it stood at when highest (an empty
# channel: its noise; one with a carrier all through: lower) and when lowest. The last 200 visits of each channel are kept in
# _state/fm_empty.json, written every five minutes.
_FME = {"d": None, "t": 0.0}
def fm_empty_note(chans, now=None):
    now = now or time.time()
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_state", "fm_empty.json")
    if _FME["d"] is None:
        try:
            import json
            with open(path) as fh: _FME["d"] = json.load(fh).get("channels", {})
        except Exception: _FME["d"] = {}
    for ch in chans or []:
        lv = (getattr(ch, "fm_all", None) or [])[2:]              # the first two blocks of a visit still carry the retune
        if len(lv) < 3: continue
        med = [float(np.median(lv[i:i + 10])) for i in range(0, len(lv) - 9, 5)] if len(lv) >= 10 else [float(np.median(lv))]
        e = _FME["d"].setdefault(f"{ch.mhz:.4f}", {"name": ch.name, "top": [], "low": []})
        e["name"] = ch.name; e["top"] = (e["top"] + [round(max(med))])[-200:]; e["low"] = (e["low"] + [round(min(med))])[-200:]
    if now - _FME["t"] >= 300 and _FME["d"]:
        _FME["t"] = now
        try:
            import json
            out = {"about": "FM channels in the scan (channelizer.py): per visit, the level the channel stood at when highest (top) and lowest (low) - the last 200 visits each. "
                            "white_noise is what the receiver gives for noise alone; the carrier squelch calls it a carrier under 0.70 of that.",
                   "white_noise": FM_N0, "written": time.strftime("%Y-%m-%d %H:%M"), "channels": _FME["d"]}
            with open(path + ".tmp", "w") as fh: json.dump(out, fh)
            os.replace(path + ".tmp", path)
        except Exception: pass
def _sos(cut, fs, order=6):
    return signal.butter(order, cut / (fs / 2), output="sos")

class Channel:
    def __init__(self, mhz, mode, name, center_hz, manual=None, record_dir=None):
        self.mhz = mhz; self.mode = mode; self.name = name
        self.offset = mhz * 1e6 - center_hz
        self.rot = complex(1, 0)                   # phase carried between blocks (one complex multiply, not a new exp() per block)
        self._nco = None
        self.gate = AU.ZcrSquelch("fm" if mode == "wbfm" else mode, manual)
        self.tones = AU.ToneDecoder()
        self.rec = AU.Recorder(record_dir, mhz, name) if record_dir else None
        self.last_raw = b""
        # stateful filters: wide first stage, narrow second stage; narrower for NFM/AM than for WFM
        self.sos1 = _sos(80_000 if mode != "wbfm" else 110_000, FS, 4).astype(np.float32); self.zi1 = signal.sosfilt_zi(self.sos1).astype(np.complex64)
        self.sosw = _sos(11_000, FS // DECIM1, 6).astype(np.float32); self.ziw = signal.sosfilt_zi(self.sosw).astype(np.float32)   # WFM audio low-pass before decimation
        bw2 = 9_000 if mode == "fm" else (5_500 if mode == "am" else 11_000)
        self.sos2 = _sos(bw2, FS // DECIM1, 6).astype(np.float32); self.zi2 = signal.sosfilt_zi(self.sos2).astype(np.complex64)
        self.last = complex(1, 0)                  # previous baseband sample for the FM discriminator
        self.sosv = _sos(3_400 if mode == "am" else 2_800, RATE, 4); self.ziv = signal.sosfilt_zi(self.sosv)      # voice low-pass
        self.sosh = signal.butter(2, 300 / (RATE / 2), btype="high", output="sos"); self.zih = signal.sosfilt_zi(self.sosh)
        self.agc = 1.0; self.car = None              # car: carrier level smoothed ACROSS blocks (a per-block value put a step at every 0.1 s edge)
        self.level = 0.0; self.open_since = None; self.last_open = 0.0; self.secs_open = 0.0
        # AM (airband): a real carrier squelch. Channel power vs this channel's own noise floor - the way a scanner does it.
        # Far more sensitive than judging the demodulated audio, because an AM carrier is there even between words.
        self.floor_db = None; self.pow_db = -99.0; self.am_open = False; self.am_hang = 0; self.carrier = False
        self.ref_db = None                         # (v190) dB over the noise in the gaps beside this channel, same block (set by the Channelizer); None = not measurable
        # AM (airband): a weak tower/aircraft carrier lifts the envelope power by only ~3 dB here (measured 5 Nov on 118.35); idle jitter is +-0.3 dB, so 1.5 dB is safe
        self.carrier_margin = 1.5 if mode == "am" else 4.0
        self.weak_blocks = 0                       # consecutive blocks open on a weak carrier without voice evidence
        self.open_blocks = 0                       # consecutive blocks the AM carrier squelch has been open
        self.nblk = 0                              # blocks processed since this channel object was made (retune)
        self.pinned = False                        # set when the carrier never dropped for 20 s: a beacon / ATIS / data, not a conversation
        self.pin_why = ""                          # (v193) why it was pinned, for the log line
        self.rx_n = 0; self.rx_lv = []                              # (v252) blocks of this opening so far; the level of its audio in 50 ms steps (dB), the last 1.5 s
        self.rx = None; self.rx_was = False; self.rx_voice = 0     # (v196) airband.AmRx for this AM channel; its squelch last block; blocks with speech on the carrier
        self.rec_gate = False; self.rec_below = 0  # (v215) squelch held open: is the automatic squelch open (the recorder follows that one)
        self.rx_scan = False                       # (v197) part of a scan: nothing is played until speech shows on the carrier, and a carrier that never stops is locked out
        self.cnr_hist = []                         # (v200) the last second of the receiver's carrier figure (None = no carrier line in that block)
        self.cv_max = 0.0; self.data_end = False   # (v193) FM: the most speech-like the envelope got during this opening; the data detector ended it without any
        self.env_hist = []; self.voice_mod = 0.0; self.voice_ok = False; self.am_blocks = 0   # syllabic modulation detector (AM): speech ~0.5-1.0, steady noise/carrier < 0.15
        self.pending = []; self.pending_raw = []; self.live = b""; self.max_mod = 0.0; self.open_n = 0; self.snr_sum = 0.0; self.confirmed = True   # confirmed: the last AM open carried speech (FM: always)
        self.nb = None                                             # noise blanker state
        # (v224) FM in a scan with the squelch on automatic: carrier squelch + speech on the carrier. See _fm_gate.
        self.fmq = mode == "fm" and manual is None; self.fm_all = []
        self.fm_q = False; self.fm_blocks = 0; self.fm_hang = 0; self.fm_idle = 0; self.fm_hist = []; self.fm_conf = False; self.fm_lv = []
        self.zdh = signal.sosfilt_zi(self.sosh) * 0.0; self.zdv = signal.sosfilt_zi(self.sosv) * 0.0
        if self.fmq: self.confirmed = False
    def _fm_gate(self, raw):
        """(v224) FM squelch for the Monitor scan and the voice check, squelch on automatic. Decides g.open, self.confirmed and what
        is played; returns the audio to play (silence when shut).
        Why: the zero-crossing squelch counts how often the audio crosses zero and calls it a signal when that is less often than
        the channel's noise. Under a weak FM carrier it is MORE often (no de-emphasis: the noise that is left is all treble) -
        the Skywide repeater on 13 Nov read 0.52-0.62 with its carrier up against 0.50 without. The squelch opened on the loudest
        syllables only and cut every transmission into pieces; v222/v223 fixed that for a listen, this is the scan.
        Two measurements, both on the audio that is already there:
          the carrier - an FM receiver with no signal puts out full-scale noise (FM_N0) and any carrier quiets it. Carrier = the
                        level is under 0.70 x FM_N0 (and stays one until it is back over 0.80).
          speech -      the level of the voice band (300-2,800 Hz), 20 ms at a time, over the last second of carrier: how far it
                        rises and falls, as (85th - 15th percentile) / median. Percentiles, not the standard deviation: a weak FM
                        carrier clicks, one click lifts one 20 ms frame, and the standard deviation took three clicks for a
                        syllable. Bench (real speech on a carrier): 1.0-2.0 while somebody talks, 0.5-0.8 for a talker a third as
                        loud; a carrier alone never over 0.20 from 7.5 dB over the noise up, no carrier 0.16, a digital channel
                        0.13. 0.35 = somebody is talking. A carrier at the very edge (6 dB: it crackles) reached 0.65 on its
                        own, so where the level has not been under a quarter of FM_N0 in the last second it takes 0.80.
        A scan must not stop for a carrier with nobody on it, so here the carrier alone does not open (in a listen it does):
          a new carrier gets 1.5 s to show speech; what it sends meanwhile is held back and played from its start once it has;
          once it has, the channel is open until the carrier drops - pauses, the repeater's tail and all (0.3 s silent hang for
          a flutter); a carrier that then says nothing for 6 s is shut again until somebody talks.
        Digital channels (a steady buzz in the voice band) never show speech and never open; the data detector is still there
        behind this for bursts that do."""
        g = self.gate; q_was = self.fm_q
        if len(self.fm_all) < 600: self.fm_all.append(g.level)       # (v239) for fm_empty_note: what the channel read, block by block
        self.fm_q = g.level < (0.80 if q_was else 0.70) * FM_N0
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
        b, self.zdh = signal.sosfilt(self.sosh, a, zi=self.zdh); b, self.zdv = signal.sosfilt(self.sosv, b, zi=self.zdv)
        if self.fm_q and q_was:
            m = len(b) - len(b) % 480
            if m: self.fm_hist.extend(np.sqrt(np.mean(b[:m].reshape(-1, 480) ** 2, axis=1)).tolist()); self.fm_hist = self.fm_hist[-50:]
        else: self.fm_hist = []                                       # no carrier, or its first block (the filters still ring with the noise before it)
        h = self.fm_hist; mod = 0.0
        if len(h) >= 30: p15, p50, p85 = np.percentile(h, [15, 50, 85]); mod = float((p85 - p15) / (p50 + 1e-9))
        self.voice_mod = mod
        self.fm_lv = (self.fm_lv + [g.level])[-10:] if self.fm_q else []
        need = 0.35 if (self.fm_lv and min(self.fm_lv) < 0.25 * FM_N0) else 0.80
        if not self.fm_q:
            self.fm_blocks = 0
            if self.fm_hang > 0: self.fm_hang -= 1
            else: self.fm_conf = False; self.fm_idle = 0
        else:
            if not q_was and self.fm_hang <= 0: self.fm_conf = False; self.fm_idle = 0; self.confirmed = False     # a new carrier: nothing proven yet
            self.fm_blocks += 1
            if mod >= need: self.fm_conf = True; self.confirmed = True; self.fm_idle = 0
            elif self.fm_conf and len(h) >= 30:
                self.fm_idle = self.fm_idle + 1 if mod < 0.25 else 0
                if self.fm_idle >= 60: self.fm_conf = False; self.fm_idle = 0
            if self.fm_conf: self.fm_hang = 3
        # self.confirmed = "this carrier has had speech on it": it outlives the carrier, as on AM, because the Channelizer asks after
        # the channel has shut whether what it just heard counts. self.fm_conf is the squelch's own state.
        self.voice_ok = self.fm_conf
        g.open = g.n > AU.SETTLE and ((self.fm_q and (self.fm_conf or self.fm_blocks <= 15)) or (not self.fm_q and self.fm_conf and self.fm_hang > 0))
        return raw if (g.open and self.fm_q) else bytes(len(raw))
    def process(self, iq, t_block):
        """iq: complex64 block at FS. Returns (audio_int16_bytes or None, is_open)."""
        n = len(iq)
        if self._nco is None or len(self._nco) != n:
            k = np.arange(n, dtype=np.float64)
            self._nco = np.exp(-2j * np.pi * (self.offset / FS) * k).astype(np.complex64)
            self._step = np.exp(-2j * np.pi * (self.offset / FS) * n)
        x = iq * (self._nco * np.complex64(self.rot))
        self.rot *= self._step; self.rot /= abs(self.rot)
        x, self.zi1 = signal.sosfilt(self.sos1, x, zi=self.zi1); x = x[::DECIM1]          # 240 kS/s
        if self.mode == "wbfm":
            # broadcast FM: demodulate at 240 kS/s (needs the full +-75 kHz deviation), then low-pass and decimate the audio
            prev = np.concatenate(([self.last], x[:-1])); self.last = x[-1]
            d = np.angle(x * np.conj(prev)).astype(np.float32)
            d, self.ziw = signal.sosfilt(self.sosw, d, zi=self.ziw); audio = d[::DECIM2] * (16384.0 / np.pi) * 0.6
        else:
            x, self.zi2 = signal.sosfilt(self.sos2, x, zi=self.zi2); x = x[::DECIM2]       # 24 kS/s complex baseband
            self.x24 = x                                                                   # (v195) kept for the tap
            if self.rx is not None: return self._airband(x, t_block)
            if self.mode == "am":
                env = np.abs(x)
                # noise blanker: clip impulse spikes (ignition / lightning) to 3x the median envelope
                med = float(np.median(env)) + 1e-9; env = np.minimum(env, 3.0 * med)
                self.pow_db = 10 * np.log10(float(np.mean(env * env)) + 1e-12)
                self.nblk += 1
                ref = self.ref_db
                if ref is not None:
                    # (v190) the floor comes from the SAME block (window_refs): no blind half second after a retune, no slow floor to
                    # learn, and a call already in progress is not mistaken for the quiet level. 20 s of unbroken carrier is still
                    # "not a conversation" (ATIS, a beacon): pinned, and the Channelizer locks it out for the session.
                    self.floor_db = self.pow_db - max(0.0, ref)
                    if self.am_open:
                        self.open_blocks += 1
                        if self.open_blocks >= 200: self.open_blocks = 0; self.pinned = True
                elif self.nblk <= 5: self.floor_db = self.pow_db                       # (5 Nov) tuner gain ramps for ~0.5 s after a retune: the floor is learned after that, never from the quiet start
                elif not self.am_open: self.floor_db = min(self.floor_db + 0.05, 0.9 * self.floor_db + 0.1 * self.pow_db)   # track the floor slowly upward, quickly downward
                else:
                    # (5 Nov) while open the floor still creeps up 0.02 dB/block (a 5 s call loses 1 dB), and after 20 s of continuous "open"
                    # the level IS the floor (a tuner settle step or a continuous carrier had frozen the old one and pinned the window)
                    self.floor_db = min(self.floor_db + 0.02, self.pow_db); self.open_blocks += 1
                    if self.open_blocks >= 200: self.floor_db = self.pow_db; self.open_blocks = 0; self.pinned = True   # continuous carrier: not voice
                if not self.am_open: self.open_blocks = 0
                snr = self.pow_db - self.floor_db
                # (v178) once speech is confirmed the carrier may sag to 0.3 dB over the floor before the channel is called closed (was 0.8 dB:
                # a weak aircraft fluttering around the threshold was chopped into pieces)
                self.am_open = (ref is not None or self.nblk > 5) and (snr > self.carrier_margin or (self.am_open and snr > self.carrier_margin - 0.7)); self.carrier = self.am_open
                # audio = envelope minus the carrier, normalised by the carrier (so a weak carrier and a strong one sound the same).
                # The carrier estimate is smoothed across blocks: using each block's own median put a DC step (a click) at every edge.
                self.car = med if self.car is None else 0.85 * self.car + 0.15 * med
                audio = (env - self.car) * (10000.0 / self.car)
            else:
                # carrier detector (fast, 1 block): channel power against this channel's own noise floor. Decides the HOP, not the audio.
                self.pow_db = 10 * np.log10(float(np.mean(np.abs(x) ** 2)) + 1e-12)
                self.nblk += 1
                ref = self.ref_db
                if ref is not None:                                              # (v190) as in the AM branch: the floor comes from the gaps beside the channel, same block
                    self.floor_db = self.pow_db - max(0.0, ref)
                    # 20 s of carrier with the audio gate shut = a data link or a birdie. With the gate open it is somebody talking: a net
                    # control reading the roll for a minute must never get the repeater locked out (the old rule did exactly that).
                    if self.carrier and not self.gate.open:
                        self.open_blocks += 1
                        if self.open_blocks >= 200: self.open_blocks = 0; self.pinned = True
                    elif self.gate.open: self.open_blocks = 0
                elif self.nblk <= 5: self.floor_db = self.pow_db                       # (5 Nov) see the AM branch: no floor from the retune ramp
                elif not self.carrier: self.floor_db = min(self.floor_db + 0.05, 0.9 * self.floor_db + 0.1 * self.pow_db)
                else:                                                            # (5 Nov) same as AM: creep while open, re-learn after 20 s continuous
                    self.floor_db = min(self.floor_db + 0.02, self.pow_db); self.open_blocks += 1
                    if self.open_blocks >= 200: self.floor_db = self.pow_db; self.open_blocks = 0; self.pinned = not self.gate.open   # (v190) not while somebody is talking
                if not self.carrier: self.open_blocks = 0
                self.carrier = (self.pow_db - self.floor_db) > (self.carrier_margin if not self.carrier else self.carrier_margin - 2.0)
                prev = np.concatenate(([self.last], x[:-1])); self.last = x[-1]
                d = np.angle(x * np.conj(prev))                                          # discriminator, +-pi
                audio = d * (16384.0 / np.pi)
        if self.mode == "am":
            fr = 480                                                                     # 20 ms frames at 24 kHz; 1 s history
            seg = audio[:len(audio) - len(audio) % fr]
            if len(seg) >= fr:
                rms = np.sqrt(np.mean(seg.reshape(-1, fr) ** 2, axis=1)); self.env_hist.extend(rms.tolist()); self.env_hist = self.env_hist[-50:]
                h = np.array(self.env_hist); self.voice_mod = float(h.std() / (h.mean() + 1e-9)) if len(h) >= 20 else 0.0
        raw = np.clip(audio, -32767, 32767).astype(np.int16).tobytes(); self.raw24 = raw
        gated = self.gate.process(raw)                                                   # squelch on the raw discriminator audio
        g = self.gate
        if self.fmq: gated = self._fm_gate(raw)                                          # (v224) scan, squelch automatic: the carrier and speech on it decide
        if self.mode == "am" and g.manual is None:
            # carrier squelch decides for AM. A strong carrier (>= 3 dB over the floor) opens on its own; a weak one (1.5-3 dB,
            # the 5 Nov threshold) also needs the audio noise-squelch to hear voice-like audio, so a noisy channel cannot pin the hop
            zopen = g.open                                             # the ZCR gate's own verdict on this block's audio
            strong = (self.pow_db - (self.floor_db if self.floor_db is not None else self.pow_db)) >= 3.0
            # (5 Nov 02:00) AM opener = carrier present AND speech-like modulation. Measured on tonight's clips: real speech has envelope
            # modulation depth 0.5-1.0 over a second, the noise clips whisper called "Thank you" had 0.06-0.11. The carrier gets 0.6 s to
            # prove itself; once speech is confirmed the channel stays open until the carrier drops (pauses do not close it).
            if self.am_open: self.am_blocks += 1
            else:
                self.am_blocks = 0
                if self.am_hang <= 0: self.voice_ok = False                      # (v178) a 0.1-0.4 s carrier dropout does not un-confirm the call
            if self.am_open and self.am_blocks == 1: self.confirmed = False           # a new open: nothing proven yet
            snr_now = self.pow_db - (self.floor_db if self.floor_db is not None else self.pow_db)
            # (v155 6 Nov) a carrier 8+ dB over the floor is a real transmission (noise blips sit at ~2 dB): it opens at once and the scanner STAYS until it
            # drops - the speech detector alone refused weak-modulation calls (carrier 13 dB up, mod 0.19) after 0.6 s and the scan hopped away mid-call
            # (v178) monitor_opens.log, 8-10 Nov: 94% of 3,312 airband opens were cut at 0.6 s and half of them re-opened within 3 s - weak calls
            # (carrier ~2 dB up, modulation ~0.14) were played in 0.6 s pieces. A carrier 3+ dB up with some modulation, or one that simply
            # lasts 0.8 s at 2.5+ dB, is a transmission too (noise blips do neither); weak carriers get 1.0 s to prove themselves instead of 0.6.
            # (v180) The v178 rule above was wrong and is gone. Live test 10 Nov 21:52-21:55: the opens it let through (133.4, carrier ~3 dB up,
            # modulation 0.05-0.23, up to 11.7 s) all came back from the transcriber empty - weak carriers with no speech, played as hiss. The
            # short 0.6 s opens it was meant to rescue were unconfirmed noise blips that were never played in the first place.
            if self.am_open and (self.voice_mod > 0.3 or snr_now >= 8.0): self.voice_ok = True; self.confirmed = True
            carrier_ok = self.am_open and (self.voice_ok or self.am_blocks <= (12 if snr_now >= 4.0 else 6))
            if carrier_ok and self.voice_ok: self.am_hang = 4                          # confirmed speech: ride through 0.4 s of carrier flutter
            elif not self.am_open and self.am_hang > 0: self.am_hang -= 1
            g.open = g.n > AU.SETTLE and (carrier_ok or (self.am_hang > 0 and not self.am_open))
            self.weak_blocks = 0
            # airband is analog by definition: no digital veto
            g.data = False; g.data_latched = False
            gated = raw if (g.open and self.am_open) else bytes(len(raw))            # during the flutter hang the channel stays open but silent (no hiss burst)
        if g.open and not (g.data or (g.data_latched and g.data_blocks >= 10)):
            if self.open_since is None: self.open_since = t_block; self.cv_max = 0.0; self.data_end = False
            self.last_open = t_block
            if self.mode == "fm": self.tones.feed(raw); self.cv_max = max(self.cv_max, g.voice_cv)
            a = np.frombuffer(gated, dtype=np.int16).astype(np.float64)
            if self.mode != "wbfm":
                a, self.zih = signal.sosfilt(self.sosh, a, zi=self.zih)
                a, self.ziv = signal.sosfilt(self.sosv, a, zi=self.ziv)
            rms = float(np.sqrt(np.mean(a * a))) + 1e-6
            # AGC: never more than 3x (x10 turned a weak, noisy carrier into loud static - measured as hundreds of 'clicks' per second),
            # slow (0.9/0.1), gliding across the block, and a soft knee instead of a hard clip.
            target = 5000.0; want = min(3.0, target / rms); new_agc = 0.9 * self.agc + 0.1 * want
            ramp = np.linspace(self.agc, new_agc, len(a))
            self.agc = new_agc
            y = a * ramp; y = 28000.0 * np.tanh(y / 28000.0)
            out = y.astype(np.int16).tobytes()
            self.last_raw = gated                                        # the un-filtered squelched audio: the live path sends THIS through sox (same chain as a direct listen)
            self.live = gated
            if (self.mode == "am" or self.fmq) and not self.voice_ok:    # (5 Nov) grace period: hold the audio back until the speech detector confirms ((v224) FM in a scan too)
                keep = 15 if self.fmq else 8
                self.pending.append(out); self.pending = self.pending[-keep:]; self.pending_raw.append(gated); self.pending_raw = self.pending_raw[-keep:]
                self.live = b""                                          # nothing to the speakers yet either: no 0.6 s noise burst on a false carrier
            else:
                if self.rec:
                    ro = g.rec_open                                      # (v216) squelch held open by hand: only what the automatic squelch would have opened on is recorded
                    for b in self.pending: self.rec.feed(b, ro)
                    self.rec.feed(out, ro)
                self.live = b"".join(self.pending_raw) + gated           # confirmed: the held 0.6 s plays first, then live
                self.pending = []; self.pending_raw = []
            self.max_mod = max(self.max_mod, self.voice_mod); self.open_n += 1; self.snr_sum += (self.pow_db - (self.floor_db or self.pow_db))
            return out, True
        if self.open_since is not None:
            self.secs_open += (self.last_open - self.open_since) + 0.1; self.open_since = None
            # (v193) The data detector closed this FM opening and the level never once rose and fell the way speech does: a control
            # channel or a data link, not somebody talking. Level variation of speech: 0.24-0.5 (the squelch's earlier measurements);
            # of the P25 control channel on 770.58125: 0.049 at most (capture of 11 Nov). 0.12 is the line the data detector itself
            # draws. A voice call that ends in a flat repeater tail has had its syllables by then and still counts.
            self.data_end = self.mode == "fm" and bool(g.data or (g.data_latched and g.data_blocks >= 10)) and self.cv_max < 0.12
            if self.open_n and OPEN_LOG:                                 # one line per open: tune the speech detector from real data
                try:
                    with open(OPEN_LOG, "a") as f: f.write(f"{dt.datetime.now():%m-%d %H:%M:%S} {self.name} {self.mhz:.4f} {self.mode} {self.open_n/10:.1f}s max_mod {self.max_mod:.2f} mean_snr {self.snr_sum/self.open_n:.1f} voice {'yes' if (self.voice_ok or (self.fmq and self.confirmed)) else 'no'}\n")
                except Exception: pass
            self.max_mod = 0.0; self.open_n = 0; self.snr_sum = 0.0
        self.pending = []; self.pending_raw = []; self.live = b""
        if self.rec: self.rec.feed(b"", False)
        return None, False

    def idle(self):
        """(v198) Nothing on this channel in this block and it was not demodulated: keep the books as an empty block would."""
        self.nblk += 1; self.gate.n += 1; self.x24 = None
        self.carrier = False; self.am_open = False; self.gate.open = False; self.gate.level = 0.0; self.live = b""
        return None, False

    def _airband(self, x, t_block):
        """(v196) One AM channel listened to on its own. airband.AmRx does all of it - the squelch on the carrier line, synchronous
        detection, the voice filter, the keying - and this method keeps the books the rest of the app reads (meter, heard log,
        recorder, tap). Why a separate path: the single-channel listen went through rtl_fm (envelope detector over +-12 kHz),
        an audio squelch that could not hear weak calls, and a compander that lifted the hiss between the words by up to 23 dB;
        tonight's recordings had the voice 3.5 to 7 dB above the noise on signals that deserved 17."""
        rx = self.rx; g = self.gate
        pcm, is_open = rx.process(x)
        self.nblk += 1; g.n += 1
        self.cnr_hist.append(float(rx.cnr_db) if rx.line_db >= rx.LINE_DB else None); del self.cnr_hist[:-10]
        self.pow_db = 10 * np.log10(float(np.mean(np.abs(x) ** 2)) + 1e-12)
        self.floor_db = self.pow_db - max(0.0, rx.cnr_db)                  # the meter's "dB over the noise" is the carrier-to-noise in a 6 kHz channel
        # "carrier" for the scan = one the squelch would open on or stay open for. (A line far under the squelch - Pearson's ATIS
        # arrives 6 dB below the noise here - is a carrier too, but the scan must not wait on it.)
        self.carrier = rx.line_db >= rx.LINE_DB and rx.cnr_db >= rx.threshold - (rx.OPEN_DB - rx.CLOSE_DB); self.am_open = bool(rx.open); self.voice_mod = rx.mod
        if rx.open and not self.rx_was: self.rx_voice = 0; self.confirmed = False; self.rx_n = 0; self.rx_lv = []
        self.rx_was = bool(rx.open)
        # speech on the carrier, not only a carrier: three blocks whose sidebands stand well above what noise alone makes them
        # read. Only then does the opening count as "voice heard" (bank, Last heard, the log's "voice yes").
        if rx.open and rx.mod >= max(0.2, 3.0 * math.sqrt(16.0 / max(10 ** (rx.line_db / 10), 1e-9))): self.rx_voice += 1
        # (v252) ... AND the sound has to rise and fall the way talking does. The three blocks alone were not enough: they are
        # counted over the whole opening, and on a weak carrier with nothing on it noise passes that block test now and then
        # (bench, a bare carrier of 5 or 8 dB held 20 s: taken for speech 40 times in 40). 127.000 has such a carrier; while
        # a call on 128.800 held the scan in their common window it was "confirmed", recorded as hiss (9 to 33 clips a day,
        # transcribed as "Thank you. Thank you.") and, in a Monitor listen, played. So: the level of the receiver's audio in
        # 50 ms steps, over the last 1.5 s of the opening (its first block left out: the key is still coming up), must move
        # 6 dB between its 10th and 90th percentile. Hiss on a levelled carrier moves 2-4 dB, speech 10 and more. On the
        # ten-minute capture of 15 Nov (140 openings): every opening that sounds like speech and was confirmed before still
        # is (57 of 57, the 24 unclear ones too), 0.1 s later at most; the bare carrier is refused, on the bench 0 in 40.
        if rx.open:
            self.rx_n += 1
            if self.rx_n >= 2:
                au = np.frombuffer(pcm, dtype=np.int16).astype(np.float64); h = len(au) // 2
                if h: self.rx_lv += [20.0 * math.log10(math.sqrt(float(np.mean(au[:h] ** 2))) + 1.0), 20.0 * math.log10(math.sqrt(float(np.mean(au[h:] ** 2))) + 1.0)]; del self.rx_lv[:-30]
        if self.rx_voice >= 3 and not self.confirmed and self.rx_n >= 4 and len(self.rx_lv) >= 6:
            if float(np.percentile(self.rx_lv, 90) - np.percentile(self.rx_lv, 10)) >= 6.0: self.confirmed = True
        self.voice_ok = self.confirmed
        g.open = bool(is_open); g.zcr = 0.0; g.data = False; g.data_latched = False
        g.level = float(np.sqrt(np.mean(np.frombuffer(pcm, dtype=np.int16).astype(np.float64) ** 2))) if is_open else 0.0
        self.live = b""
        if is_open:
            if self.open_since is None: self.open_since = t_block
            self.last_open = t_block
            self.max_mod = max(self.max_mod, rx.mod); self.open_n += 1; self.snr_sum += rx.cnr_db
            if self.rx_scan:
                # (v197) In a scan a carrier alone does not get the loudspeaker: a transmitter left keyed or a spur would be played
                # on every lap. What came in is held (1.2 s at most) and played from its first sample once speech shows on it.
                # A carrier that stays up for 20 s without a break (ATIS, a stuck transmitter) is locked out for the session.
                self.open_blocks += 1
                if self.open_blocks >= 200: self.open_blocks = 0; self.pinned = True
                if not self.confirmed:
                    self.pending.append(pcm); self.pending = self.pending[-12:]
                    return bytes(len(pcm)), True
                if self.pending: pcm = b"".join(self.pending) + pcm; self.pending = []
            # (v215) Squelch held open by hand: the loudspeaker gets everything, the recorder only what the automatic squelch would
            # have opened on (open at its threshold, shut after two blocks without a usable carrier). On 13 Nov two listens with
            # the squelch held open - 128.800 for 26 s, 118.200 for 50 s - were each saved whole, as one clip of hiss.
            rec_on = True
            if getattr(rx, "always", False):
                if not self.rec_gate: self.rec_gate = bool(rx.line_db >= rx.LINE_DB and rx.cnr_db >= rx.threshold); self.rec_below = 0
                else:
                    self.rec_below = 0 if self.carrier else self.rec_below + 1
                    if self.rec_below >= 2: self.rec_gate = False
                rec_on = self.rec_gate
            if self.rec: self.rec.feed(pcm, rec_on)
            return pcm, True
        self.open_blocks = 0; self.pending = []
        if self.open_since is not None:
            self.secs_open += (self.last_open - self.open_since) + 0.1; self.open_since = None
            if self.open_n and OPEN_LOG:
                try:
                    with open(OPEN_LOG, "a") as f: f.write(f"{dt.datetime.now():%m-%d %H:%M:%S} {self.name} {self.mhz:.4f} am {self.open_n/10:.1f}s max_mod {self.max_mod:.2f} mean_snr {self.snr_sum/self.open_n:.1f} voice {'yes' if self.confirmed else 'no'}\n")
                except Exception: pass
            self.max_mod = 0.0; self.open_n = 0; self.snr_sum = 0.0
        if self.rec: self.rec.feed(b"", False)
        return None, False

GAINS = (49.6, 44.5, 40.2, 36.4, 32.8, 28.0, 22.9, 19.7, 15.7, 12.5, 8.7, 3.7, 0.9)
GAIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_state", "band_gain.json")
class BandGain:
    """(31 Dec 2026) The most gain a piece of spectrum takes without overloading the converter, learned and remembered per MHz. On the Windows PC everything
    under 175 MHz (CB, airband, VHF) filled the converter to the top at the usual 40 dB: a flat line, nothing to hear, while UHF was perfect."""
    def __init__(self):
        try: self.g = {k: float(v) for k, v in json.load(open(GAIN_FILE)).items()}
        except Exception: self.g = {}
        self.dirty = False
    @staticmethod
    def key(hz): return str(int(round(hz / 1e6)))
    def get(self, hz, nominal): return min(float(nominal), self.g.get(self.key(hz), 99.0))
    def judge(self, iq, hz, now, nominal):
        """the gain to use from here on, given a block taken at gain `now`"""
        clip = float(np.mean((np.abs(iq.real) > 0.985) | (np.abs(iq.imag) > 0.985))); rms = float(np.sqrt(np.mean(np.abs(iq) ** 2))); new = now
        if clip > 0.004: new = next((x for x in GAINS if x < now - 0.5), GAINS[-1])
        if clip > 0.05: new = next((x for x in GAINS if x < now - 7.5), GAINS[-1])
        elif clip == 0.0 and rms < 0.07 and now < float(nominal) - 0.5: new = min(float(nominal), next((x for x in reversed(GAINS) if x > now + 0.5), GAINS[0]))
        if new != now:
            if new >= float(nominal) - 0.5: self.g.pop(self.key(hz), None)
            else: self.g[self.key(hz)] = new
            self.dirty = True
        return new
    def save(self):
        if not self.dirty: return
        try:
            os.makedirs(os.path.dirname(GAIN_FILE), exist_ok=True); tmp = GAIN_FILE + f".{os.getpid()}"
            with open(tmp, "w") as f: json.dump(self.g, f)
            os.replace(tmp, GAIN_FILE); self.dirty = False
        except OSError: pass
def good_gain(mhz, nominal):
    """for rtl_fm, which cannot adjust while it runs: what was learned for this frequency"""
    return f"{BandGain().get(float(mhz) * 1e6, float(nominal)):.1f}"

class RtlTcp:
    """rtl_tcp server + client socket. Commands: 1 freq, 2 rate, 3 gain mode, 4 tuner gain (tenths dB), 8 AGC."""
    def __init__(self, center_hz, gain_tenths=496, log=None):
        self.proc = subprocess.Popen(["rtl_tcp", "-a", "127.0.0.1", "-p", str(TCP_PORT), "-s", str(FS), "-f", str(int(center_hz)), "-g", f"{gain_tenths/10:.1f}", "-b", "16", "-n", "32"],
                                     stdout=log or subprocess.DEVNULL, stderr=subprocess.STDOUT)
        self.sock = None
        for _ in range(60):
            if self.proc.poll() is not None: break             # (24 Dec 2026) rtl_tcp has quit (no dongle): say so now - this loop used to sit out its 15 s first
            try:
                s = socket.create_connection(("127.0.0.1", TCP_PORT), timeout=1); s.settimeout(3); self.sock = s; break
            except OSError: time.sleep(0.25)
        if not self.sock: raise RuntimeError("rtl_tcp did not start (dongle busy or missing?)")
        hdr = self._recv(12)                                         # "RTL0" + tuner type + gain count
        self.cmd(3, 1); self.cmd(4, gain_tenths); self.cmd(8, 0); self.cmd(2, FS); self.cmd(1, int(center_hz))
    def cmd(self, c, v):
        self.sock.sendall(struct.pack(">BI", c, int(v) & 0xFFFFFFFF))
    def retune(self, center_hz): self.cmd(1, int(center_hz))
    def fit(self, center_hz, nominal, bg, flush=1, tries=6):
        """call after a retune and its flush: turns the gain down while the converter overloads (up again, one step a visit, when there is room). Returns the gain in use."""
        g = getattr(self, "gain_now", float(nominal))
        for _ in range(tries):
            new = bg.judge(self.block(), center_hz, g, nominal)
            if new == g: break
            up = new > g; g = self.gain_now = new; self.cmd(4, int(round(g * 10)))
            for _ in range(flush): self.block()
            if up: break
        bg.save(); return g
    def pre_gain(self, center_hz, nominal, bg):
        g = bg.get(center_hz, nominal)
        if abs(g - getattr(self, "gain_now", float(nominal))) > 0.05: self.cmd(4, int(round(g * 10)))
        self.gain_now = g
    def _recv(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk: raise RuntimeError("rtl_tcp closed the stream")
            buf += chunk
        return bytes(buf)
    def block(self, n=BLOCK):
        raw = np.frombuffer(self._recv(2 * n), dtype=np.uint8).astype(np.float32)
        raw = (raw - 127.5) / 127.5
        return (raw[0::2] + 1j * raw[1::2]).astype(np.complex64)
    def close(self):
        try: self.sock.close()
        except Exception: pass
        try: self.proc.terminate(); self.proc.wait(timeout=3)
        except Exception:
            try: self.proc.kill()
            except Exception: pass

class Frozen:
    """(24 Dec 2026) After a USB dropout the dongle can come back sending the same samples over and over: 00:36:47, every channel "70-87 dB over the noise"
    and nothing to hear, with the app calling it fine. Real noise makes the averaged spectrum of two 0.1 s blocks differ by about 0.6 dB per bin;
    a short repeating pattern gives the same spectrum each time. And whatever the length of the repeat: the first 40 samples of a block turning up
    again, exactly, later in the block never happens in noise. seen() is True after five such blocks in a row (every third is looked at: about 1.6 s)."""
    @staticmethod
    def repeats(iq):
        at = np.arange(1, len(iq) - 40)
        for j in range(40):
            at = at[iq[at + j] == iq[j]]
            if not len(at): return False
        return True
    N = 4096; WIN = np.hanning(4096).astype(np.float32); LIMIT_DB = 0.08
    def __init__(self): self.k = 0; self.prev = None; self.same = 0; self.diff = None
    def seen(self, iq):
        self.k += 1
        if self.k % 3: return False
        m = min(len(iq) // self.N, 48)
        P = 10 * np.log10(np.mean(np.abs(np.fft.fft(iq[:m * self.N].reshape(m, self.N) * self.WIN, axis=1)) ** 2, axis=0) + 1e-9)
        if self.prev is not None: self.diff = float(np.median(np.abs(P - self.prev)))
        self.same = self.same + 1 if ((self.diff is not None and self.diff < self.LIMIT_DB) or self.repeats(iq)) else 0
        self.prev = P
        return self.same >= 5

def group_channels(chans):
    """Split [(mhz, mode, name)] into windows <= WINDOW wide; returns [(center_hz, [chan tuples])]."""
    chans = sorted(chans, key=lambda c: c[0]); groups = []
    cur = []
    for c in chans:
        if cur and (c[0] - cur[0][0]) * 1e6 > WINDOW: groups.append(cur); cur = []
        cur.append(c)
    if cur: groups.append(cur)
    out = []
    for g in groups:
        lo, hi = g[0][0] * 1e6, g[-1][0] * 1e6; center = (lo + hi) / 2
        if any(abs(c[0] * 1e6 - center) < 25_000 for c in g): center += 150_000          # keep channels off the DC spike
        if any(abs(c[0] * 1e6 - center) < 8_000 for c in g):
            # (v198) still on a channel (a dense raster - CB's 40 channels put one exactly 150 kHz above their middle). The dongle's
            # spike at its tuned centre is a spectral line, and a line on a channel is what a carrier looks like. Take the nearest
            # centre that is as far from every channel as the raster allows.
            fs = [c[0] * 1e6 for c in g]; mid = (lo + hi) / 2
            center = max((mid + sft for sft in range(-300_000, 300_001, 5_000)), key=lambda c: (min(min(abs(f - c) for f in fs), 25_000), -abs(c - mid)))
        out.append((center, g))
    return out

class Channelizer:
    DWELL = 1.1            # (v151: was 2.5; the retune flush now happens BEFORE this clock starts, so 1.4 s is a full look at a quiet window) # seconds on a group with nothing open before hopping on (5 Nov: 0.9 was too fast - retune flush + gate settle ate most of it)
    FAST_LOOK = 0.25       # (v190) seconds on a quiet window: three 0.1 s blocks, each channel judged against the noise beside it
    HOLD = 6.0             # seconds to stay after the last channel in the group closes: the gap between "go ahead" and the reply is often 3-5 s
    def __init__(self, channels, manual=None, voice=True, gain="49.6", record_dir=None, log_path=None, on_heard=None, trusted=(), refresh=None, tap_dir=None):
        self.refresh = refresh                     # Follow traffic: callable returning a new channel list; read at the start of every lap (no audio cut)
        self.tap = None                            # (v195) keeps the baseband of every transmission when a folder is given (see Tap)
        if tap_dir:
            try: self.tap = Tap(tap_dir)
            except Exception: self.tap = None
        self.sox = None
        self.groups = group_channels([c for c in channels if c[0] > 0] or [(146.52, "fm", "146.52")])
        # (v196) one AM channel: the airband receiver takes it (see Channel._airband). (v197) The same for every session whose
        # channels are all AM - the airport banks and Follow traffic. A bank that mixes AM and FM keeps the old AM path for now:
        # its FM audio goes through sox, and two audio paths into one loudspeaker need their hand-over worked out first.
        self.air = bool(AB is not None and airband_on() and all(c[1] == "am" for _, g in self.groups for c in g))
        self.solo_am = bool(self.air and len(self.groups) == 1 and len(self.groups[0][1]) == 1)
        self.dead_f = {}                           # (v197) per channel: the frequency (Hz from the channel centre) of a carrier that was shut out for carrying nothing
        self.dead_miss = {}                        #        ... and visits in a row on which it was not there any more
        self.manual = manual; self.record_dir = record_dir; self.on_heard = on_heard
        self.gain_tenths = int(round(float(gain) * 10)); self.bg = BandGain()
        self.noise = NoiseLog(self.gain_tenths / 10.0)                                 # (v201) the window's noise floor, one line a minute
        self.log = open(log_path, "a") if log_path else None
        self.alive = True; self.err = ""; self.gi = -1; self.chans = []; self.center = 0.0; self.trusted = set(trusted)
        self.mhz = 0.0; self.mode = "fm"; self.name = ""; self.active = None
        self.hold = False; self.skip_req = False; self.base = 0; self.hotwin = {}; self.visit = {}; self.nvisit = 0; self.lap_t0 = time.time(); self.lap_s = None; self.laps = 0; self.lockout = set()          # (v137) scanner keys: HOLD stays on this window, SKIP hops now, lockout = never stop here
        self.steady = {}                           # (v190) per channel: visits in a row that ended with an unproven carrier still up (a birdie, a stuck transmitter)
        self.datahits = {}                         # (v193) per channel: openings in a row that the data detector ended with no speech in them
        self.bias = {}                             # (v190) per channel: its idle reading against the gaps beside it, learned slowly (dB)
        self.solo = 0.0; self.watch = None; self.stay = None; self.tx = {}        # (31 Dec 2026) walkie.Monitor: told about every transmission (attach); how long a quiet window is stayed on; the transmissions under way
        self.heard = []; self.lock = threading.Lock(); self.q = []; self.qcond = threading.Condition(self.lock)
        self.tcp = None; self.blocks = 0; self.load = 0.0
        self.t_out = 0.0                           # (v206) the time up to which audio has been handed to the listener (see read)
        self.iq = None; self.iq_min = None         # (v206) IQ received / IQ due over the last 5 s, and the lowest such figure this session (1.00 = the dongle delivers everything)
        # (5 Nov) the live audio goes through the SAME sox chain as a direct listen (voice band-pass + compand, 100 ms look-ahead):
        # Monitor sounds exactly like pressing play on the channel. Without sox the old scipy chain is used. (started last: the reader needs qcond/alive)
        try:
            if self.air: raise RuntimeError("the airband receiver delivers finished audio: no sox, no compander")
            self.sox = subprocess.Popen(AU.sox_cmd("fm", voice), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            threading.Thread(target=self._sox_reader, daemon=True).start()
        except Exception: self.sox = None
        self.t = threading.Thread(target=self._run, daemon=True); self.t.start()
    # --- Session-compatible surface
    @property
    def gate(self): return self.active.gate if self.active else AU.ZcrSquelch("fm", self.manual)
    @property
    def tones(self): return self.active.tones if self.active else AU.ToneDecoder()
    @property
    def rtl(self):
        class _P:
            def __init__(s, p): s.p = p
            def poll(s): return s.p.poll() if s.p else None
        return _P(self.tcp.proc if self.tcp else None)
    def _run(self):
        try:
            self.tcp = RtlTcp(self.groups[0][0], self.gain_tenths, self.log)
        except Exception as e:
            self.err = f"channelizer: {e}"; self.alive = False; return
        try:
            while self.alive:
                lap_done = False
                if self.base >= len(self.groups):                                      # (v151) a lap = every window once; hot windows get extra visits in between
                    now = time.time(); self.lap_s = round(now - self.lap_t0, 1); self.lap_t0 = now; self.laps += 1; self.base = 0; lap_done = True
                if self.refresh and lap_done:                   # end of a lap: re-read the list (planes moved)
                    try:
                        new = group_channels([c for c in self.refresh() if c[0] > 0])
                        if new and [g[1] for g in new] != [g[1] for g in self.groups]:
                            self.groups = new; self.gi = -1; self.base = 0; self.hotwin = {}; self.visit = {}
                            if self.log:
                                try: self.log.write(f"follow: {len(new)} windows - " + ", ".join(n for _, cs in new for _, _, n in cs) + "\n"); self.log.flush()
                                except Exception: pass
                    except Exception: pass
                self.nvisit += 1; now = time.time(); ng = len(self.groups)
                hot = [i for i, t in self.hotwin.items() if i < ng and now - t < 300 and i != self.gi]
                if ng > 3 and hot and self.nvisit % 5 == 0:                            # (v151) every 5th stop goes back to the window that was last talking (busy windows are heard sooner)
                    self.gi = min(hot, key=lambda i: self.visit.get(i, 0))
                else:
                    self.gi = self.base % ng; self.base += 1
                self.visit[self.gi] = now
                center, chans = self.groups[self.gi]
                # (v190) a window whose channels can all be judged against the noise beside them needs no settled gain and no learned
                # floor: 0.2 s flush for the samples still in the pipe, then FAST_LOOK. Measured before: 0.4 s flush + 0.5 s blind + 0.6 s
                # of looking per window made a 10 s lap, and only calls that STARTED in those 0.6 s were caught.
                fast = all(mo in ("am", "fm") for _, mo, _ in chans) and all(ref_possible(m * 1e6 - center) for m, _, _ in chans)
                if self.air: fast = True                                               # (v197) a carrier line is there or it is not: one block decides, nothing to learn
                dwell = self.FAST_LOOK if fast else self.DWELL
                if self.stay and len(self.groups) > 1: dwell = self.stay(center, len(self.groups))
                if self.center != center:
                    self.tcp.pre_gain(center, self.gain_tenths / 10.0, self.bg); self.tcp.retune(center); self.center = center
                    for _ in range(1 if fast else 3): self.tcp.block()                  # flush the retune transient (0.5 s: the tuner's gain ramps after a retune)
                    self.tcp.fit(center, self.gain_tenths / 10.0, self.bg)               # (31 Dec 2026) an overloaded converter hears nothing
                try: fm_empty_note(self.chans)                                         # (v239) the visit that just ended: what its FM channels read
                except Exception: pass
                self.chans = [Channel(m, mo, n, center, self.manual, self.record_dir) for m, mo, n in chans if round(m, 4) not in self.lockout] or \
                             [Channel(m, mo, n, center, self.manual, self.record_dir) for m, mo, n in chans[:1]]
                if self.air:
                    for ch in self.chans:
                        if ch.mode == "am":
                            ch.rx = AB.AmRx(RATE, BLOCK // (FS // RATE), manual=self.manual); ch.confirmed = False
                            # (24 Dec 2026) one clicked channel: open at 2 dB, close under 0 (was 4 and 2). On the 118 airband clips in diag/iq that is 410 s of
                            # sound instead of 322, and none in 10 min of simulated noise. A scan keeps 4 / 2, so it does not stop on scraps.
                            if len(self.groups) == 1 and self.manual is None and 108 <= ch.mhz < 137: ch.rx.threshold = 2.0       # ... or one airband group that never hops
                            ch.rx_scan = not self.solo_am; ch.rx.shut = self.dead_f.get(round(ch.mhz, 4))
                for ch in self.chans:
                    ch.gate.n = max(0, AU.SETTLE - 2)          # the settle guard is for rtl_fm's DC filter; our own filters settle in 2 blocks
                    if round(ch.mhz, 4) in self.trusted: ch.gate.set_wide(True)
                for ch in self.chans:                                  # known voice channels are never vetoed as 'data' (repeater tails)
                    if round(ch.mhz, 4) in self.trusted: ch.gate.detect_data = False
                frozen = Frozen()
                t0 = time.time(); last_any = None; opened = {}; graced = {}; grace_until = 0.0; proven_t = {}; nv = 0; tv = 0.0
                while self.alive:
                    iq = self.tcp.block(); tb = time.time(); t_cpu = time.perf_counter()
                    if frozen.seen(iq): raise RuntimeError("the SDR repeats the same samples (frozen)")
                    if nv == 0: tv = tb                                                  # (v206) does the dongle deliver all its samples? Blocks counted against the clock, 5 s at a time
                    elif nv % 50 == 0:
                        self.iq = round(5.0 / max(tb - tv, 0.5), 3); tv = tb
                        if nv > 50: self.iq_min = self.iq if self.iq_min is None else min(self.iq_min, self.iq)   # the first 5 s after a retune hold a start-up burst
                    nv += 1
                    outs = []
                    nar = [c for c in self.chans if c.mode in ("am", "fm")]
                    if nar:                                                             # (v190) every narrow channel's floor, from this very block
                        window_refs.floor_db = None; refs = window_refs(iq, [c.offset for c in nar])
                        try: self.noise.add(self.center, window_refs.floor_db, tb)
                        except Exception: pass
                        for c, r in zip(nar, refs):
                            # a channel that always reads a little high or low against its gaps (tuner ripple, a faint birdie) has that
                            # learned while it is idle and taken off, so only a real change counts as a carrier
                            k = round(c.mhz, 4); b = self.bias.get(k, 0.0)
                            c.ref_db = None if r is None else r - b
                            if r is not None and not c.carrier and abs(r - b) < 1.2: self.bias[k] = max(-1.5, min(1.5, b + 0.03 * (r - b)))
                    if self.air and len(self.chans) > 2:
                        # (v198) Many AM channels in one window (CB: 40 of them): turning every channel to baseband every block is
                        # the expensive part, and nearly all of them are empty. The window's one spectrum already says which
                        # channels have power on them (ref_db, 1 dB over the noise beside them is far under the squelch's 3.6 dB);
                        # only those are demodulated, plus any that were on the air a moment ago. The rest cost nothing.
                        results = [(ch,) + (tuple(ch.process(iq, tb)) if (ch.rx is None or ch.ref_db is None or ch.ref_db >= 1.0 or ch.rx_was or ch.rx.ring > 0) else ch.idle())
                                   for ch in self.chans]
                    else:
                        results = [(ch,) + tuple(ch.process(iq, tb)) for ch in self.chans]
                    if self.tap is not None:
                        try:
                            for ch in self.chans:
                                if ch.mode != "wbfm": self.tap.feed(ch)
                        except Exception: self.tap = None                              # a full disk must never stop the listening
                    if len(self.chans) >= 3:
                        # group floor = the median channel power (most channels are idle): a channel well above it carries a signal,
                        # even on the very first block after a retune (its own floor would otherwise learn the carrier as "quiet")
                        med = float(np.median([c.pow_db for c in self.chans]))
                        for c in self.chans:
                            if c.mode != "am" and c.ref_db is None: c.carrier = (c.pow_db - med) > c.carrier_margin
                        ams = [c for c in self.chans if c.mode == "am"]
                        if len(ams) >= 3:                                              # AM floor = the quiet channels in the window: a transmission already
                            med_am = float(np.median([c.pow_db for c in ams]))        # in progress when we arrive is not learned as "the floor"
                            for c in ams:
                                if c.ref_db is None and c.floor_db is not None and c.floor_db > med_am + 0.5: c.floor_db = med_am
                    if self.watch is not None:
                        try: self._watch(iq, results, tb)
                        except Exception as e:
                            if self.log: self.log.write(f"walkie monitor: {e!r}\n"); self.log.flush()
                            self.watch = None
                    for ch, out, is_open in results:
                        # (v180) Only proven activity earns the 6 s HOLD: an FM channel whose audio gate is open, an AM channel whose speech is
                        # confirmed. A carrier that has not proven itself gets 1.2 s from the moment it appears (enough to confirm), once per
                        # visit for weak ones. Before, every block of any carrier reset the hold: 118.7's noise floor flickering 1.5 dB (62
                        # times in 95 s on 10 Nov) pinned the scanner to that window and the other windows were not visited.
                        proven = is_open and ch.confirmed                               # (v224) "confirmed" is managed for FM too now (it stays True where the old squelch still decides)
                        if ch.carrier and ch.gate.n >= 2 and not proven and self.steady.get(round(ch.mhz, 4), 0) < 6:
                            g0 = graced.get(ch.mhz)
                            strong = ch.mode != "am" or (ch.floor_db is not None and ch.pow_db - ch.floor_db >= 4.0)
                            if g0 is None or (strong and tb - g0[1] > 1.0): graced[ch.mhz] = [tb, tb]; grace_until = max(grace_until, tb + 1.2)
                            else: g0[1] = tb
                        if is_open:
                            outs.append((ch.gate.level, ch, out))
                            if ch.mhz not in opened: opened[ch.mhz] = tb
                        if proven: last_any = tb; proven_t[ch.mhz] = tb
                        elif ch.mhz in opened:
                            secs = round(tb - opened.pop(ch.mhz), 1)
                            if ch.mode == "fm":
                                # (v193) An opening the data detector ended, with no speech in it, was a digital signal: it is not "heard",
                                # it gives back the hold it earned while it looked like a call, and the third one in a row locks the channel
                                # out for this session. Before, a P25 control channel in the list was "heard" every 1.5 s, held the scan
                                # for 6 s each time and was written to the bank as confirmed voice.
                                k = round(ch.mhz, 4)
                                if ch.data_end:
                                    self.datahits[k] = self.datahits.get(k, 0) + 1
                                    proven_t.pop(ch.mhz, None); last_any = max(proven_t.values(), default=None)
                                    if self.datahits[k] >= 3 and k not in self.trusted: ch.pinned = True; ch.pin_why = "data"
                                    continue
                                if secs >= 0.5: self.datahits.pop(k, None)
                            if secs >= 0.5 and ch.confirmed:            # (5 Nov) flickers and refused AM carriers stay out of the heard log
                                self.heard.append({"mhz": ch.mhz, "name": ch.name, "when": dt.datetime.now().strftime("%H:%M:%S"), "secs": secs, "tones": ch.tones.summary()})
                                self.heard = self.heard[-50:]; self.hotwin[self.gi] = time.time()
                            if self.on_heard and secs >= 0.5 and ch.confirmed:     # (v180) refused AM carriers no longer count as "heard" in the bank
                                try: self.on_heard(ch.mhz, ch.name, secs, ch.tones.summary())
                                except Exception: pass
                    self.load = 0.8 * self.load + 0.2 * ((time.perf_counter() - t_cpu) / 0.1)
                    self.blocks += 1
                    if self.solo: outs = [o for o in outs if round(o[1].mhz, 4) == self.solo]      # one channel in the speaker, all of them in the log
                    if outs:
                        # the loudest open channel is what you hear (voice is quieter than noise on FM, so prefer the one that has been open longest)
                        outs.sort(key=lambda o: opened.get(o[1].mhz, tb))
                        lvl, ch, out = outs[0]
                        self.active = ch; self.mhz, self.mode, self.name = ch.mhz, ch.mode, ch.name
                        if self.sox is not None:
                            try:
                                if ch.live: self.sox.stdin.write(ch.live); self.sox.stdin.flush()
                            except Exception: self.sox = None                     # sox died: fall back to the in-process chain
                        if self.sox is None:
                            with self.qcond:
                                self.q.append(out); self.q = self.q[-40:]; self.qcond.notify_all()
                    else:
                        if self.active is None or self.active.gate.open is False:
                            self.mhz, self.mode, self.name = chans[0][0], chans[0][1], f"group {self.gi+1}/{len(self.groups)} ({len(chans)} ch)"
                        self.active = None
                    pinned = [ch for ch in self.chans if ch.pinned]                      # (5 Nov) 20 s of continuous carrier = not voice: lock it out, move on
                    for ch in pinned:
                        self.lockout.add(round(ch.mhz, 4)); ch.pinned = False
                        if self.log:
                            try:
                                why = "digital / data signal, no speech in three openings" if ch.pin_why == "data" else "open 20 s without a break - continuous carrier"
                                self.log.write(f"monitor: {ch.name} {ch.mhz:.4f} {why}, locked out for this session\n"); self.log.flush()
                            except Exception: pass
                        if self.active is ch: self.active = None; last_any = None
                        if ch.rec: ch.rec.close()
                    if pinned and len(self.chans) > len(pinned): self.chans = [c for c in self.chans if c not in pinned]
                    if self.skip_req: self.skip_req = False; break                      # SKIP: hop now, whoever is talking
                    if self.active is not None and round(self.active.mhz, 4) in self.lockout: self.active = None; break   # locked out mid-call: leave
                    if self.stay and len(self.groups) > 1: dwell = self.stay(center, len(self.groups))
                    if len(self.groups) > 1 and not self.hold:                           # HOLD: stay in this window until released
                        if last_any is None and tb - t0 > dwell and tb >= grace_until: break
                        if last_any is not None and tb - last_any > self.HOLD and tb >= grace_until: break
                if self.tap is not None:
                    try: self.tap.end_visit()
                    except Exception: self.tap = None
                if self.watch is not None:
                    try: self._watch(None, [(c, b"", False) for c in self.chans], time.time())
                    except Exception: pass
                for ch in self.chans:                                                  # (v197) a carrier shut out for carrying nothing stays remembered across visits ...
                    if ch.rx is None: continue
                    k = round(ch.mhz, 4)
                    if ch.rx.shut is None: self.dead_f.pop(k, None); self.dead_miss.pop(k, None)      # never shut out, or it spoke
                    elif ch.rx.gone == 0: self.dead_f[k] = ch.rx.shut; self.dead_miss[k] = 0           # still there in the last block
                    else:                                                              # ... until it has not been there on 20 visits in a row
                        self.dead_miss[k] = self.dead_miss.get(k, 0) + 1
                        if self.dead_miss[k] >= 20: self.dead_f.pop(k, None); self.dead_miss.pop(k, None)
                for ch in self.chans:
                    k = round(ch.mhz, 4)                                                # (v190) six visits running with a carrier that never proved itself: no more grace for it
                    self.steady[k] = self.steady.get(k, 0) + 1 if (ch.carrier and not (ch.voice_ok if ch.mode == "am" else ch.gate.open)) else 0
                    if ch.rec: ch.rec.close()
        except Exception as e:
            if self.alive: self.err = f"channelizer: {e!r}"
        finally:
            if self.tap is not None:
                try: self.tap.end_visit()
                except Exception: pass
            if self.tcp: self.tcp.close()
            self.alive = False
            with self.qcond: self.qcond.notify_all()
    def _watch(self, iq, results, tb):
        """(31 Dec 2026) every transmission in the window as one piece: from the squelch opening until it has been shut for 0.4 s."""
        W = self.watch
        if iq is not None: W.on_block(iq, self.center, FS, tb)
        for ch, out, is_open in results:
            k = round(ch.mhz, 4); x = self.tx.get(k)
            if is_open:
                if x is None: x = self.tx[k] = {"t0": tb - 0.1, "raw": [], "seg": [], "out": [], "db": [], "voice": False, "t1": tb}; W.on_open(ch.mhz, tb)
                # the tone is read from the longest stretch of unbroken carrier: a half-second gap between two overs puts noise and a phase jump in the middle
                if ch.fm_q or not ch.fmq: x["seg"].append(ch.raw24) if len(x["seg"]) < 200 else None
                else: x["seg"] = []
                if len(x["seg"]) > len(x["raw"]): x["raw"] = list(x["seg"])
                if len(x["out"]) < 1200: x["out"].append(out)
                x["voice"] = x["voice"] or bool(ch.fm_conf if ch.fmq else ch.voice_ok); x["t1"] = tb
                if ch.ref_db is not None and (ch.fm_q or not ch.fmq): x["db"].append(ch.ref_db); W.on_level(ch.mhz, ch.ref_db, x["voice"])
                if len(x["seg"]) in (9, 16, 30): W.on_part(ch.mhz, b"".join(x["raw"][1:]))
            elif x is not None and (iq is None or tb - x["t1"] > 0.35):
                del self.tx[k]; cut = 3 if x["voice"] else 0                         # the hang after the carrier dropped is silence or noise, not the transmission
                raw = x["raw"][1:]
                t = W.on_close(ch.mhz, x["t0"], x["t1"] - 0.1 * cut, float(np.median(x["db"])) if x["db"] else 0.0, x["voice"], b"".join(raw), b"".join(x["out"]))
                if t and x["voice"] and self.on_tone:
                    try: self.on_tone(ch.mhz, t)
                    except Exception: pass
    on_tone = None
    def _sox_reader(self):
        try:
            while self.alive and self.sox is not None:
                b = self.sox.stdout.read(4800)
                if not b: break
                with self.qcond:
                    self.q.append(b); self.q = self.q[-40:]; self.qcond.notify_all()
        except Exception: pass
    def read(self, n=4800):
        """One piece of audio for the listener: speech while a channel is open, silence otherwise.
        (v206) The silence is handed out by the clock. Until now it was "wait 0.1 s, then give 0.1 s of silence", and the few
        milliseconds the caller spends between two calls belonged to nobody: a quiet channel reached the listener at 95 % of
        real time (measured 13 Nov on 128.8: one piece every 0.105 s while nobody spoke, real time during speech). I read that
        figure on 12 Nov as samples lost on the USB path. It was this line. t_out is the time up to which audio has been handed
        out; a piece of silence waits until the clock has got there, so speech and silence together add up to real time."""
        step = n / (2.0 * RATE)
        with self.qcond:
            now = time.perf_counter(); self.t_out = min(max(self.t_out, now - 0.5), now + 0.5) if self.t_out else now   # a stall is caught up by at most half a second
            if not self.q:
                if self.t_out > now: self.qcond.wait(self.t_out - now)
                if not self.q and self.active is not None: self.qcond.wait(0.3)     # mid-sentence and the DSP is a little behind: wait, do not punch a 100 ms hole
            if self.q:
                b = self.q.pop(0); self.t_out += len(b) / (2.0 * RATE); return b
            self.t_out += step
        return bytes(n) if self.alive else b""
    def stop(self):
        self.alive = False
        try: self.noise.flush()
        except Exception: pass
        with self.qcond: self.qcond.notify_all()
        if self.tcp: self.tcp.close()
        if self.sox is not None:
            try: self.sox.stdin.close(); self.sox.terminate()
            except Exception: pass
        for ch in self.chans:
            try:
                if ch.rec: ch.rec.close()
            except Exception: pass
    def meter(self):
        a = self.active; g = a.gate if a else None
        m = {"open": bool(g and g.open), "zcr": round(g.zcr, 2) if g else 0, "thresh": round(g.thresh, 2) if g else 0, "level": round(g.level) if g else 0,
             "snr_db": round(a.pow_db - a.floor_db, 1) if (a and a.mode == "am" and a.floor_db is not None) else None,
             "tones": a.tones.summary() if a else "", "tone_now": a.tones.last if a else "", "err": self.err, "data": bool(g and (g.data or g.data_latched)),
             "data_secs": 0, "voice_cv": round(g.voice_cv, 2) if g else 0, "iq": self.iq, "iq_min": self.iq_min}
        if self.solo_am:
            # (v196) one airband channel: the same shape of answer as a plain single-channel listen (no "monitor" block - the page
            # would show the scanner), plus what the receiver sees
            c0 = self.chans[0] if self.chans else None; rx = getattr(c0, "rx", None)
            if rx is not None:
                m.update(open=bool(c0.gate.open), level=round(c0.gate.level), snr_db=round(rx.cnr_db, 1))
                # (v200) the figure is the median of the last second and "carrier" means a line in at least half of it (or an open
                # squelch): one 0.1 s block of a carrier 6 dB under the noise jumps about by a dB or two, too restless to move an antenna by
                hist = [v for v in list(c0.cnr_hist) if v is not None]; steady = len(hist) >= max(3, len(c0.cnr_hist) // 2)
                m["air"] = {"cnr_db": round(float(np.median(hist)), 1) if steady else round(rx.cnr_db, 1), "carrier": bool(steady or rx.open),
                            "open": bool(rx.open), "voice": bool(c0.confirmed),
                            "mod": round(rx.mod, 2), "offset_hz": round(rx.f_off), "threshold_db": round(rx.threshold, 1), "held_open": bool(rx.always),
                            "iq": self.iq, "iq_min": self.iq_min}                # (v206) the dashboard passes "air" and "monitor" on to /meter, nothing else
            return m
        n_all = sum(len(c) for _, c in self.groups)
        chans = []
        for ch in list(self.chans):                                              # the window as it is right now (reactive UI)
            try:
                g = ch.gate
                chans.append({"mhz": ch.mhz, "name": ch.name, "mode": ch.mode, "level": round(g.level), "open": bool(g.open), "carrier": bool(ch.carrier),
                              "snr": round(ch.pow_db - ch.floor_db, 1) if (ch.floor_db is not None) else None, "data": bool(g.data or g.data_latched),
                              "pow": round(ch.pow_db, 1), "floor": round(ch.floor_db, 1) if ch.floor_db is not None else None, "n": g.n, "mod": round(ch.voice_mod, 2), "voice": bool(ch.voice_ok)})
            except Exception: pass
        m["monitor"] = {"mhz": self.mhz, "name": self.name, "n": n_all, "idx": (sum(len(c) for _, c in self.groups[:self.gi]) if self.gi >= 0 else 0), "heard": self.heard[-8:],
                        "group": self.gi + 1, "groups": len(self.groups), "load": round(self.load, 2), "engine": "channelizer", "chans": chans,
                        "active": a.mhz if a else None, "center": round((self.center or 0) / 1e6, 4), "blocks": self.blocks, "audio": "sox" if self.sox is not None else "dsp", "iq": self.iq, "iq_min": self.iq_min,
                        "lap_s": self.lap_s, "laps": self.laps, "hot": len([1 for t in list(self.hotwin.values()) if time.time() - t < 300]),
                        "span": ([round(self.groups[self.gi][1][0][0], 3), round(self.groups[self.gi][1][-1][0], 3)] if 0 <= self.gi < len(self.groups) else None)}
        return m

def available():
    try:
        import numpy, scipy  # noqa
        return bool(__import__("shutil").which("rtl_tcp"))
    except Exception:
        return False
