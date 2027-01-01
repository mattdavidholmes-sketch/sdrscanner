#!/usr/bin/env python3
"""Audio session for the dashboard: rtl_fm -> zero-crossing noise squelch (Python, cheap) -> sox (filter, AGC, resample, C) -> consumer.

Squelch metric: zero-crossing rate of the raw demodulated audio. Measured on this dongle:
  idle hiss  ~0.50 crossings/sample, real signal ~0.10. Level-independent, works mid-transmission.
"""
import signal, array, math, os, subprocess, threading, time, datetime as dt

RATE = 24000
SETTLE = 4           # blocks of 0.1 s muted after tuning (own 100 Hz high-pass settles in ~10 ms)
HP_A = 0.9742        # one-pole high-pass coefficient, 100 Hz at 24 kHz: kills DC / carrier-drop thumps without rtl_fm -E dc
CTCSS = [67.0,69.3,71.9,74.4,77.0,79.7,82.5,85.4,88.5,91.5,94.8,97.4,100.0,103.5,107.2,110.9,114.8,118.8,123.0,127.3,131.8,136.5,141.3,146.2,
         151.4,156.7,159.8,162.2,165.5,167.9,171.3,173.8,177.3,179.9,183.5,186.2,189.9,192.8,196.6,199.5,203.5,206.5,210.7,218.1,225.7,229.1,233.6,241.8,250.3,254.1]

SOX_VOICE = ["highpass", "300", "highpass", "300", "lowpass", "2800", "lowpass", "2800", "compand", "0.05,0.3", "-70,-70,-45,-22,-25,-13,0,-9", "0", "-70", "0.1"]
SOX_WFM   = ["lowpass", "11000", "lowpass", "11000", "lowpass", "11000", "rate", "-q", "24000", "compand", "0.1,0.5", "-70,-70,-40,-22,-15,-11,0,-7", "0", "-70", "0.2"]

def am_bw():
    """(v186) Pre-detection bandwidth for single-channel AM in Hz. rtl_fm's AM output at -s 24000 carries noise from a +-12 kHz slice
    of spectrum although airband speech needs about +-3 kHz; a narrower slice gives the envelope detector a better signal-to-noise
    ratio on weak carriers. Off by default: write 12000 or 16000 into _state/am_bw.txt to use it (the audio stays at RATE)."""
    try: v = int(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_state", "am_bw.txt")).read().strip())
    except (OSError, ValueError): return RATE
    return v if v in (8000, 12000, 16000) else RATE

def rtl_cmd(mhz, mode, gain):
    try: import channelizer as CH; gain = CH.good_gain(mhz, gain)         # (31 Dec 2026) turned down where this spot's converter overloads
    except Exception: pass
    if mode == "wbfm": return ["rtl_fm", "-f", f"{mhz:.4f}M", "-M", "wbfm", "-s", "200k", "-r", "48000", "-g", str(gain), "-"]
    if mode == "am":                                       # (v186) -s is the pre-detection bandwidth; _state/am_bw.txt can narrow it (see am_bw)
        bw = am_bw()
        return ["rtl_fm", "-f", f"{mhz:.4f}M", "-M", "am", "-s", str(bw)] + (["-r", str(RATE)] if bw != RATE else []) + ["-g", str(gain), "-l", "0", "-E", "dc", "-F", "9", "-"]   # -E dc: no zero-IF spike in the AM envelope; -F 9: low-leakage channel filter (less adjacent-channel splatter)
    return ["rtl_fm", "-f", f"{mhz:.4f}M", "-M", "fm", "-s", str(RATE), "-g", str(gain), "-l", "0", "-"]

def sox_cmd(mode, voice=True):
    rin = 48000 if mode == "wbfm" else RATE
    fx = SOX_WFM if mode == "wbfm" else (SOX_VOICE if voice else ["compand", "0.05,0.3", "-70,-70,-45,-22,-25,-13,0,-9", "0", "-70", "0.1"])
    return ["sox", "-q", "--buffer", "7200", "-t", "raw", "-r", str(rin), "-e", "signed", "-b", "16", "-c", "1", "-",
            "-t", "raw", "-r", str(RATE), "-e", "signed", "-b", "16", "-c", "1", "-"] + fx

class _Denoiser:
    """Real-time speex RNN-style noise suppressor, ADDITIVE to the sox filter chain (not a replacement).
    Runs only on audio the squelch has already decided is real signal (gate.open), on the raw demodulated
    PCM before it reaches sox. Lazily creates one NoiseSuppression instance per sample rate actually used
    (24000 Hz for fm/am, 48000 Hz for wbfm), in 10 ms frames. Fails open: any missing package or runtime
    error permanently disables denoising for this process and audio passes through unchanged - this must
    never be able to break the live audio pipe."""
    def __init__(self):
        self._ns = {}
        self._disabled = False
    def _get(self, rate):
        ns = self._ns.get(rate)
        if ns is None:
            from speexdsp_ns import NoiseSuppression       # imported lazily so a missing package only disables this stage
            fs = 480 if rate == 48000 else 240              # 10 ms frame
            ns = NoiseSuppression.create(fs, rate)
            self._ns[rate] = ns
        return ns
    def process(self, b, rate):
        if self._disabled: return b
        try:
            ns = self._get(rate)
            fs = 480 if rate == 48000 else 240
            frame_bytes = fs * 2                             # 16-bit mono samples
            n = len(b) // frame_bytes
            if n == 0: return b
            out = bytearray()
            for i in range(n):
                out += ns.process(b[i * frame_bytes:(i + 1) * frame_bytes])
            rem = len(b) - n * frame_bytes
            if rem: out += b[-rem:]                          # odd remainder (short final read): pass through untouched
            return bytes(out)
        except Exception:
            self._disabled = True                            # one failure disables it for good; never risk the live pipe
            return b

DENOISE = _Denoiser()

FM_N0 = 16384 / math.sqrt(3)     # 9,459: what a polar discriminator scaled to +-16384 puts out on noise alone (every phase step equally
                                 # likely); measured through rtl_fm on 146.985 with no carrier, 13 Nov: 9,200 to 9,700 in every block
class ZcrSquelch:
    """open when smoothed zero-crossing rate < thresh (signal), close when > thresh+0.08; 0.8 s hang. manual: 0 = always open,
    1..60 maps to threshold 0.55..0.22 (1 = most sensitive, 60 = tightest). None = auto: adaptive, idle-noise ZCR minus a margin. Measured: idle hiss ZCR 0.50-0.67,
    strong voice 0.15-0.25, weak voice 0.30-0.45, DC-filter settle ramps 0.03->0.5 over 1.6 s (hence SETTLE)."""
    def __init__(self, mode, manual=None):
        self.mode = mode; self.manual = manual
        self.open = mode == "wbfm"; self.hang = 0; self.n = 0; self.zcr = 0.0; self.level = 0.0
        self.thresh = 0.35 if manual is None else (0.55 - 0.33 * min(60, max(1, manual)) / 60.0)
        self.ema = None
        # adaptive: learn this channel's own idle-noise ZCR (FM ~0.60-0.67, AM ~0.48) and open on anything clearly below it.
        # Much more sensitive than a fixed 0.35 on FM, still no static: the gap to the noise is fixed, not the threshold.
        self.noise = None; self.margin = 0.07 if mode != "am" else 0.05      # (v178: AM 0.06 -> 0.05, weak aircraft were closing between words)
        self.noise_n = 0; self.lvl_max = 0.0                               # (v193) blocks the idle-noise estimate was learned from; the loudest recent block
        self._m0 = self.margin                                              # auto = as open as possible without static (measured hiss ZCR 0.50-0.67, voice 0.10-0.35)
        self.wide = False; self.hang_blocks = 30 if mode == "am" else 15    # (v178) airband: 3 s hang - a pilot/controller exchange stays in one piece; set_wide(): a known / expected voice channel opens on weaker audio and hangs longer
        self.always = (manual == 0) or mode == "wbfm"
        self.hist = []; self.data = False; self.data_blocks = 0; self.mute_data = True; self.data_latched = False
        self.detect_data = True      # False on known voice channels (repeaters, airport, FRS): a repeater tail / courtesy tone is NOT data
        self.open_levels = []; self.gap = 1; self.voice_cv = 0.0; self.open_blocks = 0      # syllable-rhythm detector across bursts
        self.hx = 0.0; self.hy = 0.0; self.hp = mode != "wbfm"           # high-pass state (not for broadcast FM: sox handles it)
        # (v178) look-ahead for AM: the output runs 2 blocks (0.2 s) behind the decision, so when the squelch opens the 0.2 s it
        # needed to make up its mind is played too instead of being lost (the first syllable of every airband call was clipped).
        self.look_n = 2 if mode == "am" else 0; self.look = []; self._aud = b""; self._closed = False
        # (v216) Held open by hand: the loudspeaker gets everything, but a recording of it would be one long clip of hiss (13 Nov:
        # 443.8375 for 20 s, saved whole). A second, automatic squelch listens to the same audio and the recorder goes by that one.
        self.auto = ZcrSquelch(mode, None) if (manual == 0 and mode != "wbfm") else None
        # (v222) FM quieting squelch, off until set_fm_noise() - see there
        self.n0 = None; self.q = False; self.q_open = 0.70 if manual is None else (0.90 - 0.60 * (min(60, max(1, manual)) - 1) / 59.0)
    def set_fm_noise(self, n0=FM_N0):
        """(v222) Turn on the carrier ("quieting") squelch for FM - what every FM radio has. n0 = the level this squelch sees when
        there is no carrier at all. An FM receiver with no signal puts out full-scale noise; any carrier quiets it. On 13 Nov the
        Skywide net on 146.985 could not be heard with the squelch on auto: with the repeater up, the raw audio sat at 1,600-2,500
        against 9,400 without it - 14 dB of quieting, nothing clearer - while its zero-crossing rate was 0.52-0.62, HIGHER than
        the empty channel's 0.50 (no de-emphasis in rtl_fm: what noise is left under a carrier is all treble). The zero-crossing
        squelch, built on "a signal crosses zero less often than noise", opened only on the loudest syllables and cut every
        transmission into pieces. With n0 set the squelch is open while the level is under 0.70 x n0 (3 dB of quieting; 0.75 on a
        known channel; by hand from 0.90 at 1 to 0.30 at 60) and shuts in the block that climbs back over that plus 0.10 x n0,
        so the noise burst when the carrier drops is not played. (v223) Nothing else opens it: see _proc."""
        self.n0 = float(n0) if n0 else None
        if self.auto is not None: self.auto.set_fm_noise(n0)
    @property
    def rec_open(self):
        """what a recorder goes by: this squelch - or, when it is held open by hand, what the automatic squelch makes of the audio"""
        return self.auto.open if self.auto is not None else self.open
    def set_wide(self, on=True):
        """Known or expected transmissions (directory channels, confirmed voice, a channel the user marked 'open more'):
        threshold 0.03 closer to the hiss (opens on weaker, noisier speech) and a 2.5 s hang so the reply is not clipped."""
        self.wide = bool(on); self.margin = (0.04 if self.mode != "am" else 0.03) if on else self._m0
        if self.manual is None: self.q_open = 0.75 if on else 0.70
        if self.auto is not None: self.auto.set_wide(on)
        self.hang_blocks = (40 if on else 30) if self.mode == "am" else (25 if on else 15)
    def process(self, b):
        if self.auto is not None:
            self.auto.detect_data = self.detect_data; self.auto.process(b)
        out = self._proc(b)
        if not self.look_n or self.always or len(b) < 4: return out
        self.look.append([out, self._aud, self._closed])
        if self.open:                                                   # just opened (or still open): release what was held back while closed
            for e in self.look:
                if e[2]: e[0] = e[1]; e[2] = False
        if len(self.look) <= self.look_n: return bytes(len(b))
        return self.look.pop(0)[0]
    def _proc(self, b):
        self._closed = False
        a = array.array("h", b); n = len(a)
        if n < 2: return b
        self.n += 1
        # one-pole high-pass (removes DC / AM carrier steps), then zero crossings and rms, in one pass
        prev = True; z = 0; acc = 0
        if self.hp:
            hx = self.hx; hy = self.hy; A = HP_A
            for i in range(n):
                x = a[i]; hy = A * hy + (x - hx); hx = x
                y = int(hy)
                if y > 32767: y = 32767
                elif y < -32768: y = -32768
                a[i] = y
                s = y >= 0
                if i and s != prev: z += 1
                prev = s; acc += y * y
            self.hx = hx; self.hy = hy
            b = a.tobytes()
        else:
            prev = a[0] >= 0
            for x in a:
                s = x >= 0
                if s != prev: z += 1; prev = s
                acc += x * x
        self.zcr = z / n; self.level = math.sqrt(acc / n)
        if self.always: self.open = True; return b
        if self.n < SETTLE: self.open = False; return bytes(len(b))      # rtl_fm DC filter settling (measured ~1.6 s)
        # smooth the ZCR over ~0.3 s so a weak voice signal (ZCR 0.3-0.45, measured on 444.8) does not chatter
        self.ema = self.zcr if self.ema is None else 0.5 * self.zcr + 0.5 * self.ema
        if self.manual is None:
            # noise estimate: slow EMA of the ZCR while closed (fast at first so it settles within ~1 s)
            # (v193) Learned from blocks that look like noise, and from nothing else. The estimate used to start from the first block
            # whatever was on it: tuning in while somebody was talking, or onto a digital signal, took the SIGNAL for the idle noise.
            # From then on "open" needed something even quieter than that signal, so the squelch chattered through the transmission
            # (open one block, 1.5 s of hang, shut, open again - the hang is silent until the level is known) and stayed deaf to weak
            # voice for the next 10-20 s. A scan visit starts a new squelch every time, so this hit every call already in progress.
            # Until noise has been seen the fixed 0.35 threshold decides, which is what the squelch was before it adapted.
            # FM only: the pause between two words is a quiet carrier - hiss-like but faint (a few hundred, where an empty channel
            # is the loudest thing a discriminator puts out: 9,500 measured on 146.52, 4,800 on 443.9 with a faint carrier under
            # it). Those pauses are not idle noise either; learned as such they left the squelch open on the full hiss after the call.
            self.lvl_max = max(self.level, 0.99 * self.lvl_max)
            if not self.open and self.zcr > self.thresh and (self.mode != "fm" or self.level >= 0.4 * self.lvl_max):
                if self.noise is None: self.noise = self.zcr
                else:
                    a = 0.2 if self.noise_n < 12 else 0.02
                    self.noise = (1 - a) * self.noise + a * self.zcr
                self.noise_n += 1
            if self.noise is not None: self.thresh = min(0.55, max(0.30, self.noise - self.margin))
        if self.open: sig = self.ema < (min(self.thresh + 0.08, self.noise - 0.04) if self.noise is not None else self.thresh + 0.05)   # hysteresis, but always below the hiss
        else:         sig = self.ema < self.thresh
        if self.n0 and self.mode == "fm":                                  # (v222) the carrier itself: see set_fm_noise
            self.q = self.level < (self.q_open + (0.10 if self.q else 0.0)) * self.n0
            # (v223) ... and the carrier ALONE. v222 let the zero-crossing rule open the squelch as well ("as before"). On the air
            # that rule had learned its "noise" from the hiss under the repeater's carrier (0.60), put its threshold at 0.55, and
            # from then on took the empty channel (0.50) for a signal: every time the repeater dropped, full-scale noise was
            # played - 6.5 s of it at 20:15:17. Matt: "squelch is permanently open now". My replay had not shown it: its
            # zero-crossing threshold never got that high. Found in the recording of what was actually played.
            sig = self.q
        # data / digital detector: a real voice signal pulses at syllable rate; data and digital carriers do not.
        if sig:
            self.hist.append((self.level, self.zcr)); self.hist = self.hist[-8:]
            if len(self.hist) >= 6:                                   # 0.6 s is enough: voice never holds a flat envelope that long
                lv = [h[0] for h in self.hist]; zc = [h[1] for h in self.hist]
                mean = sum(lv) / len(lv); cv = (max(lv) - min(lv)) / mean if mean else 0
                zspread = max(zc) - min(zc)
                self.data = self.detect_data and ((cv < 0.15 and zspread < 0.04) or (mean > 3000 and cv < 0.25 and zspread < 0.06))
                if self.data: self.data_latched = True
                if self.data: self.data_blocks += 1
        else:
            self.hist = []; self.data = False
        # digital voice (DMR/P25/NXDN) comes as flat-topped bursts with short gaps; real speech rises and falls every
        # syllable. Track the level of open blocks ACROSS gaps (up to 0.5 s) and look at how much it varies.
        if sig:
            if self.gap == 0:                                   # skip the first block after a gap (burst ramp-up / squelch transition)
                self.open_levels.append((self.level, self.zcr)); self.open_levels = self.open_levels[-20:]
            self.gap = 0; self.open_blocks += 1
        else:
            self.gap += 1
            if self.gap > 5: self.open_levels = []
        if len(self.open_levels) >= 6:
            lv = [x[0] for x in self.open_levels]; zc = [x[1] for x in self.open_levels]; mean = sum(lv) / len(lv)
            self.voice_cv = (sum((x - mean) ** 2 for x in lv) / len(lv)) ** 0.5 / mean if mean else 0
            zspread = max(zc) - min(zc)
            # measured: voice level CV 0.24-0.5 with ZCR spread 0.07-0.10; digital bursts CV < 0.05 within a burst and ZCR spread ~0.02
            if self.detect_data and len(self.open_levels) >= 12 and mean > 1200 and (self.voice_cv < 0.12 or (self.voice_cv < 0.25 and zspread < 0.04)):
                self.data = True; self.data_latched = True; self.data_blocks += 1
        if sig: self.hang = 3 if (self.n0 and self.mode == "fm") else self.hang_blocks   # 1.5 s hang (2.5 s on a known channel): pauses between words stay open. (v223) carrier squelch: 0.3 s, to ride a flutter - the carrier itself spans the pauses
        elif self.hang > 0: self.hang -= 1
        self.open = (sig or self.hang > 0) and not ((self.data or (self.data_latched and self.data_blocks >= 10)) and self.mute_data)
        if self.open and not sig:
            # hang time: keep the audio only if it is still quiet carrier (a pause in speech). When the carrier drops the
            # discriminator output jumps to full-scale noise (~7400 rms) - that burst is the loud "ksssh" tail: mute it.
            ref = (sum(x[0] for x in self.open_levels) / len(self.open_levels)) if self.open_levels else 0
            if ref <= 0 or self.level > 2.5 * ref: return bytes(len(b))
            if self.n0 and self.mode == "fm": return bytes(len(b))        # (v222) with the carrier squelch "no signal" means no carrier: what is left is noise, at any level
        self._aud = b; self._closed = not self.open
        return b if self.open else bytes(len(b))

try:
    import numpy as _np
except Exception:                                # the squelch below needs numpy; without it a listen falls back to ZcrSquelch
    _np = None

class FmSquelch:
    """(v231) The squelch of an FM listen, written new. Matt, 14 Nov 15:55: "the auto squelch while listening to 444.800 is broken.
    I believe the whole auto squelch/open squelch feature needs to be fixed or completely redone."

    What was wrong. v222/v223 opened while the receiver's output level was under 0.70 x "the level of an empty channel" and shut
    above 0.80 x, with that level taken as the constant 9,459 (what a discriminator gives on white noise; 9,164 measured on
    146.985). On 444.800 the empty channel reads 6,450-7,400 through rtl_fm (443.0, 444.7 and 444.9 the same): between the two
    thresholds. Once the repeater had opened the squelch it never shut again, and the hiss of the empty channel was played for as
    long as the listen lasted. A constant where a measurement belonged - and the measurement had only been made on 2 m.

    What it is now. Three things, each from what the receiver itself puts out, block by block (0.1 s):
      empty   the level of the empty channel, MEASURED on the channel being listened to: the highest level the receiver has held
              for a second (nothing is louder than no signal at all on FM). Starts at 6,000 - under every empty channel seen here
              - so nothing counts as a carrier before it is known; follows the channel up at once and down slowly.
      carrier the level is under 0.70 x empty (stays one until it is over 0.80 x): a transmitter has quieted the receiver.
      speech  on that carrier, over the last second, in steps of 20 ms, two things at once:
              - the level of the voice band (350-2,800 Hz) rises and falls the way talking does: (P85 - P15) / P50 is 0.8 or
                more. Speech 1.2 and up; an empty channel, a strong bare carrier, a tone, digital: 0.01-0.4. But a bare carrier
                only 2-5 dB over the noise crackles (clicks) and reaches 1.3 by itself - hence the second:
              - in the loud steps the voice band stands 1.25 x or more above the band next to it (3,500-5,950 Hz), where no
                transmitter puts speech and noise and clicks are as strong as below. Noise alone: 0.45-0.9 on any carrier.
    The three positions of the control:
      auto    plays a carrier once somebody talks on it, from the start of the transmission (the audio runs one second behind
              the decision, so what was needed to decide is not lost), and until that carrier drops. A bare carrier, a kerchunk,
              an empty channel at any level: silence. A carrier nobody has talked on for 8 s is shut again. For a minute
              after speech every new carrier on the channel is played at once (a conversation: the quiet voice counts too).
      1 - 60  the carrier alone decides, no waiting: open under 0.90 x empty at 1 (almost everything) down to 0.30 x at 60
              (strong signals only). For data, tones, anything that is not speech.
      open    everything, always (the recorder still goes by what auto would have done: `rec_open`).
    The block in which a carrier drops is never played (that is the noise burst), 0.3 s of flutter is ridden out, and what is
    played begins and ends with a 5 ms fade."""
    D = 10                       # blocks the audio runs behind the decision on auto
    def __init__(self, manual=None):
        self.mode = "fm"; self.manual = manual; self.always = manual == 0
        self.n = 0; self.open = False; self.level = 0.0; self.zcr = 0.0
        self.empty = 6000.0; self.lv = []                                  # the empty channel's level, and the last ten block levels it is learned from
        self.frac = 0.70 if not manual else (0.90 - 0.60 * (min(60, max(1, manual)) - 1) / 59.0)
        self.thresh = self.frac * self.empty; self.noise = self.empty
        self.carrier = False; self.c_blocks = 0; self.gone = 99           # c_blocks: blocks of this carrier so far; gone: blocks since it was last there
        self.frames = []; self.spread = 0.0; self.loud = 0.0; self.over = 0.0   # the last 50 steps of 20 ms on this carrier: (voice-band level, voice band / band above it)
        self.conf = False; self.quiet = 0; self.warm = 0                  # somebody has talked on this carrier; blocks since the last sign of it; warm: see process
        self.line = []                                                     # auto: [audio, play?] waiting D blocks for the decision
        self.dc = 0.0; self.was_open = False; self.live_open = False; self.rec_hang = 0
        self.auto = FmSquelch(None) if self.always else None
        # what the rest of the app reads off a squelch
        self.data = False; self.data_latched = False; self.data_blocks = 0; self.mute_data = False; self.detect_data = False
        self.voice_cv = 0.0; self.wide = False; self.q = False; self.n0 = None
    def set_fm_noise(self, n0=None): pass
    def set_wide(self, on=True): self.wide = bool(on)
    @property
    def rec_open(self):
        """what a recorder goes by: this squelch - or, held open by hand, what auto makes of the same audio as it comes in"""
        return self.auto.live_open if self.auto is not None else self.open
    def _measure(self, x):
        n = len(x)
        P = _np.abs(_np.fft.rfft(x)) ** 2; hz = RATE / n
        self.level = float(_np.sqrt(2.0 * P[int(100 / hz):].sum()) / n)                       # as the old squelch measured it: everything above 100 Hz
        s = _np.signbit(x); self.zcr = float(_np.count_nonzero(s[1:] != s[:-1])) / n
        k = RATE // 50; m = n // k                                                             # 20 ms steps
        if m:
            F = _np.abs(_np.fft.rfft(x[:m * k].reshape(m, k) * _np.hanning(k), axis=1)) ** 2
            g = 2.0 / (0.375 * k * k)                                                          # 0.375: the window's power gain
            return _np.sqrt(g * F[:, 7:57].sum(axis=1)), _np.sqrt(g * F[:, 70:120].sum(axis=1))    # 350-2,800 Hz, and 3,500-5,950 Hz: no transmitter puts speech there
        return _np.zeros(0), _np.zeros(0)
    def process(self, b):
        if _np is None or len(b) < 200: return b
        x = _np.frombuffer(b, dtype="<i2").astype(_np.float64); n = len(x); self.n += 1
        if self.auto is not None: self.auto.process(b)
        fr, up = self._measure(x)
        # the receiver's DC (its tuning offset) is taken out as a ramp from the last block's to this one's: no step at the join
        m = float(x.mean()); y = x - _np.linspace(self.dc, m, n, endpoint=False); self.dc = m
        if self.n <= SETTLE:
            self.open = self.always; self.live_open = False
            return self._raw(y) if self.always else bytes(len(b))
        # ---- the empty channel
        self.lv = (self.lv + [self.level])[-10:]
        if len(self.lv) == 10:
            med = sorted(self.lv)[5]
            if med > self.empty: self.empty = min(med, 10500.0)
            elif med > 0.85 * self.empty: self.empty = max(5000.0, self.empty + 0.05 * (med - self.empty))
        self.noise = self.empty; self.thresh = self.frac * self.empty
        # ---- carrier
        was = self.carrier
        self.carrier = self.level < (self.frac + (0.10 if was else 0.0)) * self.empty if self.frac <= 0.87 else self.level < min(0.97, self.frac + (0.05 if was else 0.0)) * self.empty
        self.q = self.carrier
        if self.carrier:
            self.c_blocks = self.c_blocks + 1 if self.gone <= 3 else 1; self.gone = 0
        else:
            self.gone += 1
            if self.gone > 3: self.c_blocks = 0; self.frames = []; self.conf = False; self.quiet = 0
        if self.manual:                                                    # ---- by hand: the carrier decides, at once
            play = self.carrier and self.c_blocks >= 1
            self.live_open = self.open = play
            return self._out(y, play, None)
        # ---- speech on the carrier (auto, and auto's twin behind a squelch held open)
        newly = False
        if self.carrier and self.c_blocks == 2 and self.n < self.warm and not self.conf:
            self.conf = True; self.quiet = 0                               # a conversation is going on (speech here within the last minute): its next carrier is played at once,
                                                                           # so the quiet voice in a net is heard as well. The 8 s rule below still shuts a carrier nobody talks on.
        if self.carrier and self.c_blocks >= 2:                            # not the block the carrier came up in: half of it is still noise
            self.frames = (self.frames + [(float(v), float(v) / (float(u) + 1.0)) for v, u in zip(fr, up)])[-50:]
            if len(self.frames) >= 25:
                h = sorted(f[0] for f in self.frames); k = len(h)
                p15, p50, p85 = h[int(0.15 * k)], h[k // 2], h[int(0.85 * k)]
                self.spread = (p85 - p15) / (p50 + 1.0); self.loud = p85; self.voice_cv = self.spread
                self.over = sorted(f[1] for f in self.frames)[int(0.85 * k)]
                talk = self.spread >= 0.8 and self.over >= 1.25 and p85 >= 150.0
                if talk:
                    newly = not self.conf; self.conf = True; self.quiet = 0; self.warm = self.n + 600
                elif self.conf:
                    self.quiet = 0 if self.spread >= 0.5 else self.quiet + 1     # 0.5: a quiet or a weak voice still moves the level that much; a carrier with nothing on it does not
                    if self.quiet >= 80: self.conf = False                # a carrier nobody has talked on for 8 s
        play = self.carrier and self.conf and self.c_blocks >= 2
        self.live_open = play or (self.conf and self.gone <= 10)           # for the recorder behind a held-open squelch: a second past the end
        if self.always: self.open = True; return self._raw(y)
        # ---- auto: one second behind, so the start of a transmission can still be played once somebody has talked
        self.line.append([y, play, self.carrier and self.c_blocks >= 2])
        if newly:
            for e in reversed(self.line[:-1]):                             # back to where this carrier began
                if not e[2]: break
                e[1] = True
        if len(self.line) <= self.D: self.open = False; return bytes(len(b))
        y0, play0, _ = self.line.pop(0)
        self.open = bool(play0)
        return self._out(y0, play0, bool(self.line[0][1]))
    def _raw(self, y): return _np.clip(y, -32768, 32767).astype("<i2").tobytes()
    def _out(self, y, play, nxt):
        """one block out: silence, or the audio with a 5 ms fade where sound begins and (when the next block is known) ends"""
        n = len(y)
        if not play: self.was_open = False; return bytes(2 * n)
        f = min(n // 4, RATE // 200)
        if not self.was_open or nxt is False: y = y.copy()
        if not self.was_open: y[:f] *= _np.linspace(0.0, 1.0, f)
        if nxt is False: y[-f:] *= _np.linspace(1.0, 0.0, f)
        self.was_open = True
        return self._raw(y)

DCS_CODES = [23,25,26,31,32,36,43,47,51,53,54,65,71,72,73,74,114,115,116,122,125,131,132,134,143,145,152,155,156,162,165,172,174,205,212,223,
             225,226,243,244,245,246,251,252,255,261,263,265,266,271,274,306,311,315,325,331,332,343,346,351,356,364,365,371,411,412,413,423,431,
             432,445,446,452,454,455,462,464,465,466,503,506,516,523,526,532,546,565,606,612,624,627,631,632,654,662,664,703,712,723,731,732,734,743,754]
def _golay_encode(data12):
    """(23,12) Golay code word as DCS sends it, least significant bit first: bits 0-11 the data (9 code bits + 100), bits 12-22 the parity.
    (31 Dec 2026) Checked against the published word for code 023, 0x763813, and the published inverse pairs (023 / 047, 226 / 411, 255 / 446 ...).
    The word built here before (0x409FE8 for 023) had the bits in another order, so no real DCS code was ever recognised."""
    r = sum(((data12 >> i) & 1) << (11 - i) for i in range(12)) << 11; w = r
    for i in range(22, 10, -1):
        if r & (1 << i): r ^= GOLAY << (i - 11)
    w |= r & 0x7FF
    return sum(((w >> i) & 1) << (22 - i) for i in range(23))
GOLAY = 0xAE3
_DCS_WORDS = {}
for _c in DCS_CODES:
    _d = int(str(_c), 8) | (0b100 << 9)                       # 9 code bits (octal) + fixed 100
    _w = _golay_encode(_d)
    _DCS_WORDS[_w] = _c
def _rot23(w, k): return ((w << k) | (w >> (23 - k))) & 0x7FFFFF

class ToneDecoder:
    """CTCSS (Goertzel, 2 s Hann windows at 1 kHz) and DCS (134.4 bps Golay words) on the raw discriminator audio while the
    squelch is open. Reports only after two agreeing windows, so a mis-read tone does not reach the CHIRP file."""
    def __init__(self, rate=RATE):
        self.rate = rate; self.dec = rate // 1000; self.buf = []; self.acc = 0; self.k = 0
        self.ctcss = {}; self.dcs = {}; self.last = ""; self._cand = None; self._cand_n = 0
    def feed(self, b):
        a = array.array("h", b); d = self.dec
        for x in a:                                   # decimate 24 -> 1 kHz by averaging (cheap low-pass)
            self.acc += x; self.k += 1
            if self.k == d: self.buf.append(self.acc / d); self.acc = 0; self.k = 0
        if len(self.buf) >= 2000:
            self._analyse(self.buf[:2000]); self.buf = self.buf[1000:]          # 2 s window, 1 s hop
    def _analyse(self, y):
        n = len(y); mean = sum(y) / n; y = [v - mean for v in y]
        # Hann window + Goertzel at every CTCSS tone
        win = [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]
        yw = [a * b for a, b in zip(y, win)]
        def g(f):
            w = 2 * math.pi * f / 1000.0; c = 2 * math.cos(w); s0 = s1 = s2 = 0.0
            for v in yw: s0 = v + c * s1 - s2; s2 = s1; s1 = s0
            return s1 * s1 + s2 * s2 - c * s1 * s2
        p = {f: g(f) for f in CTCSS}
        best = max(p, key=p.get); vals = sorted(p.values()); second = vals[-2] if len(vals) > 1 else 1.0
        total = sum(v * v for v in yw) + 1e-9
        found = None
        if p[best] > 8 * max(second, 1e-9) and p[best] / n > 0.08 * total / n * 4:
            found = ("CTCSS", best)
        else:
            code = self._dcs(y)
            if code: found = ("DCS", code)
        if found and found == self._cand: self._cand_n += 1
        else: self._cand, self._cand_n = found, 1 if found else 0
        if found and self._cand_n >= 2:
            k, v = found
            if k == "CTCSS": self.ctcss[v] = self.ctcss.get(v, 0) + 1; self.last = f"CTCSS {v}"
            else: self.dcs[v] = self.dcs.get(v, 0) + 1; self.last = f"DCS {v:03d}"
    def _dcs(self, y):
        """134.4 bps NRZ sub-audio: slice at the bit rate, try every 23-bit window, accept a known Golay word (either polarity)."""
        n = len(y); spb = 1000.0 / 134.4
        if n < 2 * 23 * spb: return None
        # remove slow drift, then slice
        lp = []; acc = 0.0
        for v in y: acc = 0.98 * acc + 0.02 * v; lp.append(v - acc)
        # find the bit phase that maximises |sample| at bit centres
        best_phase, best_e = 0.0, -1
        for ph in [i * spb / 8 for i in range(8)]:
            idx = [int(ph + i * spb + spb / 2) for i in range(int((n - ph) / spb) - 1)]
            e = sum(abs(lp[i]) for i in idx if i < n)
            if e > best_e: best_e, best_phase = e, ph
        bits = [1 if lp[int(best_phase + i * spb + spb / 2)] > 0 else 0 for i in range(int((n - best_phase) / spb) - 1)]
        if len(bits) < 23: return None
        hits = {}
        for start in range(0, len(bits) - 23):
            w = 0
            for i in range(23): w |= bits[start + i] << i            # LSB first
            for cand in (w, (~w) & 0x7FFFFF):
                if cand in _DCS_WORDS: hits[_DCS_WORDS[cand]] = hits.get(_DCS_WORDS[cand], 0) + 1
        if not hits: return None
        code, cnt = max(hits.items(), key=lambda kv: kv[1])
        return code if cnt >= 3 else None
    def summary(self):
        if self.ctcss:
            t = max(self.ctcss, key=self.ctcss.get); return f"CTCSS {t} ({self.ctcss[t]}s)"
        if self.dcs:
            c = max(self.dcs, key=self.dcs.get); return f"DCS {c:03d} ({self.dcs[c]}s)"
        return ""

class Recorder:
    def __init__(self, folder, mhz, name):
        self.dir = os.path.join(folder, "recordings"); os.makedirs(self.dir, exist_ok=True)
        self.mhz = mhz; self.name = "".join(c if c.isalnum() or c in "-_." else "_" for c in (name or "chan"))[:16]
        self.f = None; self.path = None; self.closed = 0; self.bytes = 0; self.count = 0; self.data = False
    def feed(self, b, open_, data=False):
        if data: self.data = True
        if open_:
            if not self.f:
                self.path = os.path.join(self.dir, f"{self.mhz:.4f}_{self.name}_{dt.datetime.now():%Y%m%d_%H%M%S}.wav")
                self.f = open(self.path, "wb"); self.f.write(wav_header(0)); self.bytes = 0
            self.f.write(b); self.bytes += len(b); self.closed = 0
            if self.bytes >= RATE * 2 * 120: self.close()                # (v225) two minutes a clip: with the carrier squelch a net is one opening for as long as the repeater stays up (a 93 s over was 4.4 MB); the next block starts the next clip
        elif self.f:
            self.closed += 1
            if self.closed > 20: self.close()
    def close(self):
        if not self.f: return
        self.f.seek(0); self.f.write(wav_header(self.bytes)); self.f.close(); self.f = None
        bad = self.bytes < RATE * 2 * 0.7 or self.data
        self.data = False
        if bad:
            try: os.remove(self.path)
            except OSError: pass
        else: self.count += 1

def wav_header(nbytes):
    import struct
    return (b"RIFF" + struct.pack("<I", (nbytes + 36) & 0xFFFFFFFF) + b"WAVE" + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16)
            + b"data" + struct.pack("<I", nbytes & 0xFFFFFFFF))

# (v251) A RECEIVER THAT IS ALIVE AND SILENT. When the dongle drops off USB and comes back, rtl_fm does not end: it holds a handle to
# a device that is gone and sends nothing. read() below waited for it for ever. The app's own files have it for 15 Nov: a
# background check started rtl_fm on 418.500 at 00:02:25, got 3.8 s of audio and then nothing; the check came back at 01:55, when
# Matt pressed play and that killed rtl_fm (verified.csv: "01:55,418.5000,QUIET,1,squelch open 0/38 blocks"). For those 113
# minutes there was no voice check and no audition; the sweep went on only because it has its own way out ("PAUSE flag has had no
# heartbeat for 3 min"). Somebody's own listen has had a watchdog for this since v136 (8 s, in dashboard.py); every other user of
# a Session had none. Now the Session ends its receiver itself after STALL_S without a block, and read() returns the end.
STALL_S = 10.0
class Session:
    """One tuned channel. read() yields 24 kHz processed PCM blocks; stop() tears everything down."""
    def __init__(self, mhz, mode, manual=None, voice=True, gain="49.6", record_dir=None, name="", log_path=None, raw_path=None, listen=False):
        self.mhz = mhz; self.mode = mode; self.tones = ToneDecoder()
        self.gate = FmSquelch(manual) if (listen and mode == "fm" and _np is not None) else ZcrSquelch(mode, manual)      # (v231) listen: somebody's own listen on FM
        self.rawf = open(raw_path, "wb") if raw_path else None
        self.rec = Recorder(record_dir, mhz, name) if record_dir else None
        self.alive = True; self.err = ""; self.last_data = time.time(); self.keep_all = False      # keep_all: a user listen - never mute, never drop a clip as 'data'
        # (v228) Does the receiver deliver all of its audio? One block is 0.1 s of sound; blocks are counted against the clock,
        # 5 s at a time. feed = audio received / audio due over the last 5 s, feed_min = the lowest such figure of this listen,
        # feed_stalls = pauses of more than 1 s between two blocks. 1.00 and 0 on a healthy dongle. A dongle that is dropping
        # off USB shows up here - on 12 Nov that sounded like clicks and was blamed on the page's player (README, 14 Nov).
        # (v229) rtl_fm hands its audio over in lumps of 0.4 s (four blocks at once), so a window is closed only at the START of
        # a lump, 5 s or more after the last one: counted every 50 blocks, as v228 did, a window held 12 or 13 lumps by turns
        # and a healthy receiver read 0.96 and 1.04 (first listen on the real dongle, 14 Nov 01:57).
        self.feed = None; self.feed_min = None; self.feed_stalls = 0; self.feed_longest = 0.0; self._fn = 0; self._ft = 0.0; self._fl = 0.0; self._fb = 0; self._fw = 0
        lf = open(log_path, "a") if log_path else subprocess.DEVNULL
        if log_path:
            with open(log_path, "a") as f: f.write(f"\n=== {dt.datetime.now():%H:%M:%S} {' '.join(rtl_cmd(mhz, mode, gain))}\n")
        self.rtl = subprocess.Popen(rtl_cmd(mhz, mode, gain), stdout=subprocess.PIPE, stderr=lf)
        self.sox = subprocess.Popen(sox_cmd(mode, voice), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=lf)
        self.blk = 9600 if mode == "wbfm" else 4800
        self.denoise_rate = 48000 if mode == "wbfm" else RATE
        self.stall = False
        self.t = threading.Thread(target=self._pump, daemon=True); self.t.start()
        threading.Thread(target=self._guard, daemon=True).start()
    def _guard(self):
        """(v251) ends a receiver that is alive but has sent nothing for STALL_S: stall is set, err says why, read() then ends"""
        while self.alive:
            time.sleep(min(1.0, STALL_S / 4))
            try:
                if self.alive and self.rtl.poll() is None and time.time() - self.last_data > STALL_S:
                    self.stall = True; self.err = f"the receiver sent nothing for {STALL_S:.0f} s (the dongle dropped off USB and came back?)"
                    self.rtl.kill(); return
            except Exception: return
    def _pump(self):
        try:
            while self.alive:
                b = self.rtl.stdout.read(self.blk)
                if not b: self.err = self.err or "rtl_fm stopped"; break
                self.last_data = tb = time.time()
                if self._fn == 0: self._ft = tb
                else:
                    gap = tb - self._fl
                    if gap > 1.0: self.feed_stalls += 1; self.feed_longest = max(self.feed_longest, gap)
                    if gap > 0.05 and tb - self._ft >= 5.0:               # a lump begins: everything before it arrived in the window that ends here
                        self.feed = round((self._fn - self._fb) * 0.1 / (tb - self._ft), 3); self._ft = tb; self._fb = self._fn; self._fw += 1
                        if self._fw > 1: self.feed_min = self.feed if self.feed_min is None else min(self.feed_min, self.feed)   # the first window holds the start-up
                self._fn += 1; self._fl = tb
                out = self.gate.process(b)
                if self.rawf: self.rawf.write(b)
                if self.gate.open and self.mode == "fm": self.tones.feed(b)
                if self.gate.open and self.mode != "am": out = DENOISE.process(out, self.denoise_rate)   # (v178) not on AM: on weak airband the suppressor ate quiet speech along with the hiss; additive: runs on top of the existing sox chain, not instead of it
                self.sox.stdin.write(out); self.sox.stdin.flush()
        except Exception as e:
            if self.alive: self.err = repr(e); self.alive = False     # let the watchdog see it at once
        finally:
            try: self.sox.stdin.close()
            except Exception: pass
            if self.rawf:
                try: self.rawf.close()
                except Exception: pass
    def read(self, n=4800):
        b = self.sox.stdout.read(n)
        if b and self.rec: self.rec.feed(b, self.gate.rec_open, self.gate.data and not self.keep_all)       # (v216) rec_open: see ZcrSquelch
        return b
    def stop(self):
        self.alive = False
        # rtl_fm: SIGINT first (its own handler cancels the USB transfer cleanly - SIGTERM mid-transfer trips libusb's
        # "usbi_mutex_unlock" assertion and can leave the dongle wedged for the next open), then terminate, then kill.
        try: self.rtl.send_signal(signal.SIGINT)
        except Exception: pass
        try: self.rtl.wait(timeout=2)
        except Exception:
            try: self.rtl.terminate()
            except Exception: pass
        try: self.sox.terminate()
        except Exception: pass
        for p in (self.rtl, self.sox):
            try: p.wait(timeout=3)
            except Exception:
                try: p.kill()
                except Exception: pass
        if self.rec: self.rec.close()
    def meter(self):
        g = self.gate
        return {"open": g.open, "zcr": round(g.zcr, 2), "thresh": round(g.thresh, 2), "level": round(g.level), "tones": self.tones.summary(), "tone_now": self.tones.last, "err": self.err,
                "data": g.data or g.data_latched, "data_secs": round(g.data_blocks / 10, 1), "voice_cv": round(g.voice_cv, 2),
                "feed": {"now": self.feed, "min": self.feed_min, "stalls": self.feed_stalls, "longest": round(self.feed_longest, 1)},   # (v228)
                "sq": ({"empty": round(g.empty), "carrier": bool(g.carrier), "speech": bool(g.conf), "spread": round(g.spread, 2), "over": round(g.over, 2), "loud": round(g.loud)} if isinstance(g, FmSquelch) else None),   # (v231)
                "denoise_off": DENOISE._disabled}      # (v169) visibility into the speex denoiser's fail-open state, for diagnostics - never gates playback


class Monitor:
    """One dongle, many channels: hops through a list, dwells ~0.5 s on each, stays while someone is talking (like a
    scanner radio). Same interface as Session (read / stop / meter / gate / mhz / rtl) so the dashboard streams it the
    same way. Each hop restarts rtl_fm (~0.5 s), so 10 channels cycle in roughly 10 s."""
    DWELL = 0.3            # seconds listened per channel when nothing is heard (after the settle)
    HOLD = 6.0             # seconds to stay after the squelch closes before moving on (the reply usually comes within 3-5 s)
    def __init__(self, channels, manual=None, voice=True, gain="49.6", record_dir=None, log_path=None, on_heard=None):
        # channels: [(mhz, mode, name)]
        self.channels = [c for c in channels if c[0] > 0] or [(146.52, "fm", "146.52")]
        self.manual = manual; self.voice = voice; self.gain = gain; self.record_dir = record_dir; self.log_path = log_path
        self.on_heard = on_heard
        self.alive = True; self.err = ""; self.idx = -1; self.ses = None; self.mhz = 0.0; self.mode = "fm"; self.name = ""
        self.heard = []            # (mhz, name, when, secs) history for the UI
        self.lock = threading.Lock(); self.q = []; self.qcond = threading.Condition(self.lock); self.t_out = 0.0
        self.t = threading.Thread(target=self._run, daemon=True); self.t.start()
    @property
    def gate(self): return self.ses.gate if self.ses else ZcrSquelch("fm", self.manual)
    @property
    def tones(self): return self.ses.tones if self.ses else ToneDecoder()
    @property
    def rtl(self):
        class _P:                                  # the monitor restarts its own receiver on every hop: never "dead" to the watchdog
            def poll(self_inner): return None
        return _P()
    def _run(self):
        while self.alive:
            self.idx = (self.idx + 1) % len(self.channels)
            mhz, mode, name = self.channels[self.idx]
            self.mhz, self.mode, self.name = mhz, mode, name
            try:
                ses = Session(mhz, mode, self.manual, self.voice, self.gain, self.record_dir, name, self.log_path)
            except Exception as e:
                self.err = repr(e); time.sleep(1); continue
            self.ses = ses
            t0 = time.time(); opened_at = None; last_open = None
            try:
                while self.alive:
                    b = ses.read(4800)
                    if not b: break
                    g = ses.gate
                    if g.open and not (g.data or g.data_latched):
                        if opened_at is None: opened_at = time.time()
                        last_open = time.time()
                        with self.qcond:
                            self.q.append(b); self.q = self.q[-40:]; self.qcond.notify_all()
                    elif opened_at is None and time.time() - t0 > self.DWELL + SETTLE * 0.1: break
                    elif last_open and time.time() - last_open > self.HOLD: break
                    elif g.data_latched and g.data_blocks >= 10: break
            except Exception as e:
                self.err = repr(e)
            finally:
                if opened_at:
                    secs = round((last_open or time.time()) - opened_at, 1)
                    self.heard.append({"mhz": mhz, "name": name, "when": dt.datetime.now().strftime("%H:%M:%S"), "secs": secs, "tones": ses.tones.summary()})
                    self.heard = self.heard[-50:]
                    if self.on_heard:
                        try: self.on_heard(mhz, name, secs, ses.tones.summary())
                        except Exception: pass
                try: ses.stop()
                except Exception: pass
                self.ses = None
                time.sleep(0.6)                       # let libusb release the dongle before the next hop
    def read(self, n=4800):
        """Audio while someone is talking, silence otherwise. (v206) The silence is handed out by the clock: "wait 0.1 s, give
        0.1 s" left the caller's own few milliseconds out and ran a quiet stream at 95 % of real time (see channelizer.read)."""
        step = n / (2.0 * RATE)
        with self.qcond:
            now = time.perf_counter(); self.t_out = min(max(self.t_out, now - 0.5), now + 0.5) if self.t_out else now
            if not self.q and self.t_out > now: self.qcond.wait(self.t_out - now)
            if self.q:
                b = self.q.pop(0); self.t_out += len(b) / (2.0 * RATE); return b
            self.t_out += step
        return bytes(n) if self.alive else b""
    def stop(self):
        self.alive = False
        ses = self.ses
        if ses:
            try: ses.stop()
            except Exception: pass
        with self.qcond: self.qcond.notify_all()
    def meter(self):
        ses = self.ses
        m = ses.meter() if ses else {"open": False, "zcr": 0, "thresh": 0, "level": 0, "tones": "", "tone_now": "", "err": self.err, "data": False, "data_secs": 0, "voice_cv": 0}
        g = ses.gate if ses else None
        chans = [{"mhz": c[0], "name": c[2], "mode": c[1], "level": round(g.level) if (g and i == self.idx) else 0, "open": bool(g and g.open and i == self.idx), "carrier": False, "snr": None, "data": False}
                 for i, c in enumerate(self.channels)]
        m["monitor"] = {"mhz": self.mhz, "name": self.name, "n": len(self.channels), "idx": self.idx, "heard": self.heard[-8:], "engine": "hop", "chans": chans,
                        "active": self.mhz if (g and g.open) else None, "group": self.idx + 1, "groups": len(self.channels), "load": 0}
        return m
