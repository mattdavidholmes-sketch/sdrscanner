"""(31 Dec 2026) The scanner on Windows. Same app code as on the Mac: this file, loaded by Python itself before the app starts (it is on PYTHONPATH,
set by windows/run.py), answers the handful of macOS commands the app calls (pkill, pgrep, ps, ioreg, play, open ...) with their Windows equivalent.
Does nothing on any other system."""
import os, sys
if os.name == "nt":
    import io, json, signal, subprocess, time, threading, ctypes as C
    RT = os.environ.get("SDR_RUNTIME") or os.path.join(os.path.expanduser("~"), "SDRScanner-runtime")
    BIN = os.path.join(RT, "bin"); COMPAT = os.path.dirname(os.path.abspath(__file__)); WINDIR = os.path.dirname(COMPAT)
    NOWIN = 0x08000000                                       # CREATE_NO_WINDOW: no black windows popping up
    for n, v in (("SIGKILL", 9), ("SIGUSR1", 30), ("SIGHUP", 1)):
        if not hasattr(signal, n): setattr(signal, n, v)

    # ---- USB: is the stick there, and since when (a new arrival time = it dropped and came back)
    class _GUID(C.Structure): _fields_ = [("a", C.c_uint32), ("b", C.c_uint16), ("c", C.c_uint16), ("d", C.c_ubyte * 8)]
    class _KEY(C.Structure): _fields_ = [("g", _GUID), ("pid", C.c_uint32)]
    _ARRIVAL = _KEY(_GUID(0x83DA6326, 0x97A6, 0x4088, (C.c_ubyte * 8)(0x94, 0x53, 0xA1, 0x92, 0x3F, 0x57, 0x3B, 0x29)), 102)
    def dongle_nodes():
        """[(device id, arrival stamp)] of every RTL-SDR on USB right now"""
        if os.environ.get("SDR_SIM"): return [] if os.path.exists(os.path.join(RT, "sim_unplugged")) else [("USB\\VID_0BDA&PID_2838\\SIM", 1)]
        cm = C.windll.cfgmgr32; n = C.c_ulong(); flags = 0x1 | 0x100               # enumerator filter, present devices only
        if cm.CM_Get_Device_ID_List_SizeW(C.byref(n), "USB", flags) or not n.value: return []
        buf = C.create_unicode_buffer(n.value)
        if cm.CM_Get_Device_ID_ListW("USB", buf, n.value, flags): return []
        out = []
        for d in buf[:n.value].split("\0"):
            u = d.upper()
            if "VID_0BDA&PID_2838" not in u and "VID_0BDA&PID_2832" not in u or "&MI_" in u: continue
            stamp = 1; inst = C.c_ulong()
            try:
                if cm.CM_Locate_DevNodeW(C.byref(inst), d, 0) == 0:
                    t = C.c_uint32(); ft = C.c_uint64(); sz = C.c_ulong(8)
                    if cm.CM_Get_DevNode_PropertyW(inst, C.byref(_ARRIVAL), C.byref(t), C.byref(ft), C.byref(sz), 0) == 0: stamp = ft.value or 1
            except Exception: pass
            out.append((d, stamp))
        return out
    def _ioreg():
        s = "+-o Root  <class IORegistryEntry, id 0x100000100, retain 1>\n  +-o PC USB port  <class AppleUSBHostPort, id 0x100000101, registered>\n"
        for d, st in dongle_nodes(): s += f"    +-o NESDR SMArt v5 RTL2838  <class IOUSBHostDevice, id 0x{st:x}, registered, matched, active>\n"
        return s

    # ---- processes
    def _ps():
        import psutil
        me = os.getpid(); out = []
        for p in psutil.process_iter():
            if p.pid in (0, 4): continue
            try: cl = p.cmdline()
            except Exception: cl = []                                   # another user's or a protected program
            try: name = p.name()
            except Exception: name = cl[0].replace("\\", "/").rsplit("/", 1)[-1] if cl else ""
            cmd = " ".join(cl)
            out.append((p, name or "", cmd, p.pid == me))
        return out
    def _match(a):
        """pkill / pgrep: -x exact program name, -f anywhere in the command line, else in the name. Never this process itself."""
        import re
        full = "-f" in a or "-lf" in a; exact = "-x" in a; pat = [x for x in a if not (x.startswith("-") and len(x) > 1)]
        if not pat: return []
        rx = re.compile(pat[-1], re.I); hits = []
        for p, name, cmd, me in _ps():
            base = name[:-4] if name.lower().endswith(".exe") else name
            if exact:
                if base.lower() == pat[-1].lower() or (pat[-1] == "play" and "player.py" in cmd) or (pat[-1] == "icecast" and "mini_icecast.py" in cmd): hits.append((p, cmd)); continue
            elif rx.search(cmd if full else base) and not me: hits.append((p, cmd))
        return hits
    KILLED = 0x5D4C0DE                                       # exit code of a program stopped from here: reported as -15 like on the Mac, so "stopped" is not taken for "crashed"
    def _end(pid):
        k = C.windll.kernel32; k.OpenProcess.restype = C.c_void_p; h = k.OpenProcess(0x1, False, pid)
        if h: k.TerminateProcess(C.c_void_p(h), KILLED); k.CloseHandle(C.c_void_p(h)); return True
        return False
    def _kill(p):
        try: _end(p.pid) or p.kill()
        except Exception: pass
    def _speaker(): return json.dumps({"SPAudioDataType": [{"_items": [{"_name": "Windows default output", "coreaudio_default_audio_output_device": "spaudio_yes", "coreaudio_output_source": "Default"}]}]})

    def _sdrtrunk_prefs():
        """two audio channels (left + right) and the DMR/P25 voice library, in SDRTrunk's own settings, before every start"""
        try:
            import winreg
            enc = lambda s: "".join("/" + c if c.isupper() else "//" if c == "\\" else "\\" if c == "/" else c for c in s)
            root = "Software\\JavaSoft\\Prefs\\io\\github\\dsheirer\\preference\\"
            def put(node, k, v):
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, root + node, 0, winreg.KEY_READ | winreg.KEY_WRITE) as h:
                    try: cur = winreg.QueryValueEx(h, enc(k))[0]
                    except OSError: cur = None
                    if cur != enc(v): winreg.SetValueEx(h, enc(k), 0, winreg.REG_SZ, enc(v))
            put("playback", "audio.playback.channel.count", "2")
            put("application", "channel.auto.start.timeout", "1")          # as on the Mac: the channel starts after 1 s, not after a 10 s countdown window
            jar = os.path.join(os.path.expanduser("~"), "SDRTrunk", "jmbe", "jmbe-1.0.9.jar")
            if os.path.exists(jar): put("decoder", "path.jmbe.library.1.0.0", jar)
        except Exception: pass

    def _fake(a, cwd=None):
        """(exit code, text) of a macOS command answered here, or None = a real program"""
        n = os.path.basename(a[0]).lower()
        if n == "pgrep":
            h = _match(a[1:]); return (0 if h else 1), "".join(f"{p.pid} {c}\n" if "-l" in "".join(a[1:]) else f"{p.pid}\n" for p, c in h)
        if n in ("pkill", "killall"):
            h = _match(a[1:]); [_kill(p) for p, _ in h]
            if h:
                import psutil; psutil.wait_procs([p for p, _ in h], timeout=3)
            return (0 if h else 1), ""
        if n == "ps":
            import psutil
            if "rss=" in " ".join(a): return 0, f"{psutil.Process(int(a[-1])).memory_info().rss // 1024}\n"
            pid = "pid=" in " ".join(a); return 0, "".join((f"{p.pid} " if pid else "") + c + "\n" for p, _, c, _ in _ps() if c)
        if n == "kill":
            import psutil
            try: _kill(psutil.Process(int(a[-1]))); return 0, ""
            except Exception: return 1, ""
        if n == "ioreg": return 0, _ioreg()
        if n == "system_profiler": return 0, _speaker()
        if n == "sysctl":
            import platform; return 0, platform.processor() + "\n"
        if n == "afplay":
            try: import winsound; winsound.MessageBeep()
            except Exception: pass
            return 0, ""
        if n == "open":
            try:
                if not a[-1].endswith(".command"): os.startfile(a[-1])
                return 0, ""
            except Exception: return 1, ""
        if n in ("osascript", "defaults", "plistbuddy", "caffeinate", "launchctl", "bash", "sh"): return 1, ""
        return None

    _Popen = subprocess.Popen
    class _Done:
        """a finished 'process' that carries the answer above"""
        def __init__(self, args, rc, text, kw):
            self.args = args; self.returncode = rc; self.pid = 0
            t = kw.get("text") or kw.get("universal_newlines") or kw.get("encoding") or kw.get("errors")
            self._o = text if t else text.encode("utf-8", "replace"); self._e = "" if t else b""
            mk = lambda v: io.StringIO(v) if t else io.BytesIO(v)
            self.stdin = mk(self._e) if kw.get("stdin") == subprocess.PIPE else None
            so, se = kw.get("stdout"), kw.get("stderr")
            self.stdout = mk(self._o) if so == subprocess.PIPE else None; self.stderr = mk(self._e) if se == subprocess.PIPE else None
        def poll(self): return self.returncode
        def wait(self, timeout=None): return self.returncode
        def communicate(self, input=None, timeout=None): return (self._o if self.stdout is not None else None), (self._e if self.stderr is not None else None)
        def terminate(self): pass
        kill = terminate
        def send_signal(self, s): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def _real(a):
        """the same command with Windows names"""
        a = [str(x) for x in a]
        n = os.path.basename(a[0]).lower()
        if n == "nice": a = a[3:] if a[1] == "-n" else a[1:]; n = os.path.basename(a[0]).lower()
        if n == "play":
            rate = a[a.index("-r") + 1] if "-r" in a else "24000"; rate = str(int(float(rate[:-1]) * 1000)) if rate.endswith("k") else rate
            db = a[a.index("gain") + 1] if "gain" in a else "0"; vol = a[a.index("vol") + 1] if "vol" in a else "1"
            return [sys.executable, os.path.join(WINDIR, "player.py"), rate, db, vol]
        if n == "icecast":
            sys.path.insert(0, os.path.dirname(WINDIR)); import sdrtrunk_playlist as SP
            return [sys.executable, os.path.join(WINDIR, "mini_icecast.py"), str(SP.ICECAST_PORT), SP.ICECAST_PASS, SP.ICECAST_MOUNT]
        a = [a[0]] + ["NUL" if x == "/dev/null" else x for x in a[1:]]
        if os.path.exists(a[0] + ".bat"):                              # sdr-trunk
            if "sdr-trunk" in a[0]: _sdrtrunk_prefs()
            a[0] = os.path.normpath(a[0] + ".bat")
        elif not os.path.dirname(a[0]):
            own = os.path.join(BIN, a[0] + ".exe")
            if os.path.exists(own): a[0] = own
        return a
    class WinPopen(_Popen):
        def __new__(cls, args=None, *p, **kw):
            if args is not None and not isinstance(args, (str, bytes)) and not kw.get("shell"):
                f = _fake([str(x) for x in args])
                if f is not None: return _Done(args, f[0], f[1], kw)          # not a WinPopen, so __init__ below is not run
            return super().__new__(cls)
        def __init__(self, args, *p, **kw):
            if not isinstance(args, (str, bytes)) and not kw.get("shell"): args = _real(args)
            kw["creationflags"] = kw.get("creationflags", 0) | NOWIN
            super().__init__(args, *p, **kw)
        @property
        def returncode(self): return self.__dict__.get("_rc")
        @returncode.setter
        def returncode(self, v): self.__dict__["_rc"] = -15 if v == KILLED else v
        def terminate(self):
            if self.poll() is None:
                try: _end(self.pid) or super().terminate()
                except OSError: pass
        kill = terminate
        def send_signal(self, sig):
            if sig == signal.SIGTERM or sig == signal.SIGINT or sig == signal.SIGKILL: return self.terminate()
            return super().send_signal(sig)
    subprocess.Popen = WinPopen

    # ---- small differences
    import shutil
    _which = shutil.which
    def which(cmd, *a, **k):
        if cmd == "play": return os.path.join(WINDIR, "player.py")
        return _which(cmd, *a, **k)
    shutil.which = which
    def _execv(path, argv):                                                 # "restart myself": windows/run.py starts the app again
        try: sys.stdout.flush(); sys.stderr.flush()
        except Exception: pass
        os._exit(75)
    os.execv = _execv
    _ppid = 2 if os.environ.get("SDR_SIM") else os.getppid()
    def _getppid():                                                         # 1 = "whoever started me is gone", as on the Mac (a sweep then lets go of the dongle)
        if os.environ.get("SDR_SIM"): return _ppid
        import psutil; return _ppid if psutil.pid_exists(_ppid) else 1
    os.getppid = _getppid
    def _patient(fn):                                                       # another thread has the file open for a moment: Windows refuses, macOS did not
        def go(src, dst, **k):
            for i in range(40):
                try: return fn(src, dst, **k)
                except PermissionError:
                    if i == 39: raise
                    time.sleep(0.05)
        return go
    os.replace = _patient(os.replace); os.rename = _patient(os.rename)
    if os.path.basename(sys.argv[0] if getattr(sys, "argv", None) else "") == "dashboard2.py" or "dashboard2.py" in " ".join(getattr(sys, "orig_argv", [])):
        try: C.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1)     # keep the PC awake while the scanner runs (the screen may still go off)
        except Exception: pass
