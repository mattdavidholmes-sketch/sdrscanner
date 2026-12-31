"""Plays 16-bit mono audio from stdin on the PC's default output (what sox's `play` does on the Mac): player.py RATE GAIN_DB VOL"""
import sys, threading, collections
import numpy as np
rate, gain = int(sys.argv[1]), 10 ** (float(sys.argv[2]) / 20) * float(sys.argv[3])
def main():
    import os, sounddevice as sd
    q = bytearray(); lock = threading.Lock(); st = {"eof": False, "run": False}
    lead, cap = rate * 2 * 35 // 100, rate * 2 * 2          # start with 0.35 s in hand; never fall more than 2 s behind
    def cb(out, n, _t, _s):
        need = n * 2
        with lock:
            if not st["run"] and (len(q) >= lead or st["eof"]): st["run"] = True
            if st["run"]:
                take = bytes(q[:need]); del q[:need]
                if len(take) < need: st["run"] = False
            else: take = b""
        out[:] = take + b"\0" * (need - len(take))
    with sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16", callback=cb, latency="high"):
        fd = sys.stdin.fileno(); odd = b""
        while True:
            b = os.read(fd, 4096)
            if not b: break
            b = odd + b; k = len(b) & ~1; odd = b[k:]
            a = np.clip(np.frombuffer(b[:k], "<i2") * gain, -32768, 32767).astype("<i2").tobytes()
            with lock:
                q.extend(a)
                if len(q) > cap: del q[:(len(q) - lead) & ~1]
        st["eof"] = True
        while q and st["eof"]: sd.sleep(50)
if sys.platform == "win32":
    import os, msvcrt; msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
main()
