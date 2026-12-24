"""(24 Dec 2026) Unplug and replug the RTL-SDR in software: libusb's device reset, which on macOS makes the port re-enumerate the stick.
A stick that froze (still on the USB list, no samples) came back only when Matt pulled the plug; this does the same without him.
Prints one line. Exit 0 = the stick is back and its tuner answers, 1 = it is not on USB at all (only a real replug helps), 2 = reset did not help."""
import ctypes as C, subprocess, sys, time
IDS = ((0x0BDA, 0x2838), (0x0BDA, 0x2832))
def on_usb():
    try: return b"NESDR" in (o := subprocess.run(["/usr/sbin/ioreg", "-p", "IOUSB", "-w0"], capture_output=True, timeout=5).stdout) or b"RTL28" in o
    except Exception: return False
def answers():
    try:
        r = subprocess.run(["rtl_sdr", "-f", "120000000", "-s", "2400000", "-n", "480000", "/dev/null"], capture_output=True, timeout=6)
        return r.returncode == 0 and b"No E4000" not in r.stderr and b"Failed" not in r.stderr
    except Exception: return False
def reset():
    u = None
    for p in ("/opt/homebrew/lib/libusb-1.0.dylib", "/usr/local/lib/libusb-1.0.dylib"):
        try: u = C.CDLL(p); break
        except OSError: pass
    if u is None: return "libusb not found"
    u.libusb_open_device_with_vid_pid.restype = C.c_void_p; u.libusb_open_device_with_vid_pid.argtypes = [C.c_void_p, C.c_uint16, C.c_uint16]
    u.libusb_reset_device.argtypes = [C.c_void_p]; u.libusb_close.argtypes = [C.c_void_p]; u.libusb_exit.argtypes = [C.c_void_p]
    ctx = C.c_void_p()
    if u.libusb_init(C.byref(ctx)) != 0: return "libusb did not start"
    try:
        for v, p in IDS:
            h = u.libusb_open_device_with_vid_pid(ctx, v, p)
            if h:
                rc = u.libusb_reset_device(h); u.libusb_close(h)
                return "" if rc in (0, -5) else f"reset error {rc}"          # -5 = the stick came back as a new device: that is the point
        return "stick not on USB"
    finally: u.libusb_exit(ctx)
def replug():
    if not on_usb(): return 1, "the SDR is not on USB - check the plug"
    err = reset()
    for _ in range(12):
        time.sleep(0.5)
        if on_usb(): break
    time.sleep(0.7)
    if answers(): return 0, "SDR restarted over USB and answering"
    return (2 if on_usb() else 1), f"SDR still not answering ({err or 'reset done'})"
if __name__ == "__main__":
    c, m = replug(); print(m); sys.exit(c)
