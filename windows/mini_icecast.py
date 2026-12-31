"""(31 Dec 2026) What Icecast does for the scanner on the Mac, in one small file for Windows: SDRTrunk sends its MP3 stream in (PUT / SOURCE), the web page's
/sdrt_audio reads it out (GET). This computer only (127.0.0.1). mini_icecast.py PORT PASSWORD MOUNT"""
import base64, collections, socket, sys, threading, time
PORT, PASS, MOUNT = int(sys.argv[1]), sys.argv[2], sys.argv[3]
LOCK = threading.Condition(); SRC = [0]; BUF = collections.deque(maxlen=400); SEQ = [0]        # (number, bytes)
OK = b"HTTP/1.1 200 OK\r\nServer: Icecast 2.4.4\r\nConnection: close\r\n"
def head(c):
    b = b""
    while b"\r\n\r\n" not in b and len(b) < 16384:
        x = c.recv(2048)
        if not x: return None, {}, b""
        b += x
    h, _, rest = b.partition(b"\r\n\r\n"); ls = h.decode("latin-1").split("\r\n")
    return ls[0].split(), {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in ls[1:])}, rest
def allowed(hd):
    try: return base64.b64decode(hd.get("authorization", "").split()[-1]).decode().partition(":")[2] == PASS
    except Exception: return False
def source(c, hd, rest):
    if "100-continue" in hd.get("expect", "").lower(): c.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
    c.sendall(b"HTTP/1.0 200 OK\r\n\r\n"); c.settimeout(60)
    with LOCK: SRC[0] += 1; me = SRC[0]; BUF.clear()
    try:
        b = rest
        while SRC[0] == me:
            if b:
                with LOCK: SEQ[0] += 1; BUF.append((SEQ[0], b)); LOCK.notify_all()
            b = c.recv(4096)
            if not b: break
    finally:
        with LOCK:
            if SRC[0] == me: SRC[0] = -me; BUF.clear()
            LOCK.notify_all()
def listen(c):
    if SRC[0] <= 0: c.sendall(b"HTTP/1.0 404 Not Found\r\nConnection: close\r\n\r\n"); return
    c.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: audio/mpeg\r\nConnection: close\r\n\r\n")
    with LOCK: at = max(0, SEQ[0] - 8)
    while True:
        with LOCK:
            if not any(n > at for n, _ in BUF): LOCK.wait(5)
            if SRC[0] <= 0: return
            new = [(n, b) for n, b in BUF if n > at]
        if new: c.sendall(b"".join(b for _, b in new)); at = new[-1][0]
def one(c):
    try:
        c.settimeout(15); c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1); rq, hd, rest = head(c)
        if not rq or len(rq) < 2: return
        path = rq[1].split("?")[0]
        if rq[0] in ("PUT", "SOURCE"):
            if not allowed(hd): c.sendall(b"HTTP/1.0 401 Unauthorized\r\n\r\n"); return
            source(c, hd, rest)
        elif path == MOUNT: listen(c)
        elif path.startswith("/admin/"):
            body = f'<?xml version="1.0"?>\n<icestats>{f"<source mount={chr(34)}{MOUNT}{chr(34)}></source>" if SRC[0] > 0 else ""}</icestats>\n'.encode() if "listmounts" in path else b'<?xml version="1.0"?>\n<iceresponse><message>Metadata update successful</message><return>1</return></iceresponse>\n'
            c.sendall(OK + b"Content-Type: text/xml\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
        else: c.sendall(b"HTTP/1.0 404 Not Found\r\n\r\n")
    except OSError: pass
    finally:
        try: c.close()
        except OSError: pass
for i in range(60):                                        # a stream that has just ended can hold the port for a moment
    s = socket.socket()
    try: s.bind(("127.0.0.1", PORT)); break
    except OSError:
        s.close(); time.sleep(2)
s.listen(20)
while True:
    c, _ = s.accept(); threading.Thread(target=one, args=(c,), daemon=True).start()
