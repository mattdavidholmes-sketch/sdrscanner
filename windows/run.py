"""(31 Dec 2026) Runs the scanner on Windows: no window, restarts it if it stops, log in dashboard.log (the job run_hidden.sh does on the Mac).
   run.py          start it (or do nothing when it is already running) and open the app in the browser
   run.py --quiet  the same without the browser (used at sign-in)
   run.py --stop   stop it"""
import os, subprocess, sys, time, urllib.request, webbrowser
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); URL = "http://localhost:8765"
RT = os.environ.get("SDR_RUNTIME") or os.path.join(os.path.expanduser("~"), "SDRScanner-runtime")
STOP = os.path.join(HERE, "stop_loop"); LOG = os.path.join(HERE, "dashboard.log")
def up():
    try: return urllib.request.urlopen(urllib.request.Request(URL + "/meter"), timeout=4).status == 200
    except Exception: return False
def ours(pat):
    import psutil
    for p in psutil.process_iter():
        try:
            cl = p.cmdline()
            if p.pid != os.getpid() and cl and "python" in cl[0].lower() and pat in " ".join(cl): yield p
        except Exception: pass
def stop():
    import psutil
    open(STOP, "w").write("stop")
    for p in list(ours("dashboard2.py")) + list(ours("sdr_scan.py")) + list(ours("fastscan.py")):
        try: p.kill()
        except Exception: pass
    for p in psutil.process_iter():
        try:
            cl = p.cmdline(); x = os.path.normpath(cl[0]).lower() if cl else ""
            if os.path.basename(x) in ("rtl_fm.exe", "rtl_tcp.exe", "rtl_power.exe", "sox.exe") and x.startswith(RT.lower()): p.kill()
        except Exception: pass
def main():
    if "--stop" in sys.argv: return stop()
    show = "--quiet" not in sys.argv
    if up():
        if show: webbrowser.open(URL)
        return
    if any(True for _ in ours("run.py")) and any(True for _ in ours("dashboard2.py")):
        for _ in range(40):                                            # still starting
            if up(): break
            time.sleep(1)
        if show: webbrowser.open(URL)
        return
    if os.path.exists(STOP): os.remove(STOP)
    env = dict(os.environ); sysdir = env.get("SystemRoot", r"C:\Windows")
    env["PATH"] = ";".join([os.path.join(RT, "none"), os.path.join(RT, "bin"), env.get("PATH", sysdir + r"\System32")])     # first entry: the app puts "/opt/homebrew/bin:" in front of PATH
    env.update(PYTHONPATH=os.path.join(HERE, "windows", "compat"), PYTHONUTF8="1", PYTHONUNBUFFERED="1", SDR_RESTARTED="1", SDR_HIDDEN="1", SDR_RUNTIME=RT)
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    opened = not show; fails = 0
    while True:
        try:
            if os.path.getsize(LOG) > 20_000_000: os.replace(LOG, LOG + ".old")
        except OSError: pass
        t0 = time.time()
        with open(LOG, "ab") as lg:
            p = subprocess.Popen([py, os.path.join(HERE, "dashboard2.py")], cwd=HERE, env=env, stdin=subprocess.DEVNULL, stdout=lg, stderr=subprocess.STDOUT, creationflags=0x08000000)
            while p.poll() is None:
                if not opened and up(): opened = True; webbrowser.open(URL)
                time.sleep(1)
        if os.path.exists(STOP): os.remove(STOP); return
        fails = fails + 1 if time.time() - t0 < 20 and p.returncode != 75 else 0
        with open(LOG, "a") as lg: lg.write(f"{time.strftime('%m-%d %H:%M:%S')}  dashboard exited (code {p.returncode}) - restarting\n")
        time.sleep(1 if p.returncode == 75 else min(60, 3 * (fails + 1)))
main()
