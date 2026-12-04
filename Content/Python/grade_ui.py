"""Grade Contact Sheet - window process (runs OUTSIDE Unreal).
Started by grade_panel.py. Serves grade_ui.html on 127.0.0.1 and shows it in a
chromeless Edge/Chrome app window. Talks to Unreal through JSON files in
<project>/Saved/GradeCaptures (state.json in, cmd/*.json out).
"""
import os, sys, json, time, threading, subprocess, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CAP_DIR = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
CMD_DIR = os.path.join(CAP_DIR, "cmd")
HERE = os.path.dirname(os.path.abspath(__file__))
os.makedirs(CMD_DIR, exist_ok=True)
sys.path.insert(0, HERE)
import grade_log as glog
import grade_diag as gdiag
glog.setup(CAP_DIR, "window")
PORT = 8765
started = time.time()
last_ping = [0.0]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):          # pythonw has no console
        pass

    def send_bytes(self, data, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                self.send_bytes(f.read(), ctype)
        except Exception:
            self.send_bytes(b"not found", "text/plain", 404)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self.send_file(os.path.join(HERE, "grade_ui.html"), "text/html; charset=utf-8")
        elif path == "/state":
            self.send_file(os.path.join(CAP_DIR, "state.json"), "application/json")
        elif path == "/shapes":
            self.send_file(os.path.join(CAP_DIR, "shapes.json"), "application/json")
        elif path == "/ping":
            last_ping[0] = time.time()
            self.send_bytes(b"ok", "text/plain")
        elif path.startswith("/img/"):
            name = os.path.basename(path)
            if name.lower().endswith(".png"):
                self.send_file(os.path.join(CAP_DIR, name), "image/png")
            else:
                self.send_bytes(b"not found", "text/plain", 404)
        else:
            self.send_bytes(b"not found", "text/plain", 404)

    def do_POST(self):
        try:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.path == "/log":                         # a message from the page (errors, lost connection)
                d = json.loads(body.decode("utf-8") or "{}")
                glog.write(str(d.get("level", "INFO"))[:5].upper(), str(d.get("msg", ""))[:4000], "page")
                return self.send_bytes(b"ok", "text/plain")
            if self.path == "/openlog":                     # the window's Log button
                ok = glog.open_in_editor()
                return self.send_bytes(b"ok" if ok else b"no log yet", "text/plain")
            if self.path == "/diag":                        # the window's Diagnostics button: one zip to send
                glog.info("diagnostics requested from the window")
                out = gdiag.bundle(CAP_DIR)
                glog.info("diagnostics saved: " + out)
                gdiag.show_file(out)
                return self.send_bytes(os.path.basename(out).encode("utf-8"), "text/plain")
            if self.path == "/shapes":                      # the drawn shapes, kept so they can be edited later
                with open(os.path.join(CAP_DIR, "shapes.json"), "wb") as f:
                    f.write(body)
                return self.send_bytes(b"ok", "text/plain")
            if self.path.startswith("/ref/"):               # reference image (PNG) for one camera of one setup
                rid = "".join(ch for ch in self.path[5:] if ch.isalnum() or ch in "_-")
                with open(os.path.join(CAP_DIR, "ref_%s.png" % rid), "wb") as f:
                    f.write(body)
                return self.send_bytes(b"ok", "text/plain")
            if self.path.startswith("/mask/"):              # rasterised shape mask (PNG) for one camera
                cam = "".join(ch for ch in self.path[6:] if ch.isalnum() or ch in "_-")
                tmp = os.path.join(CAP_DIR, "mask_%s.png.tmp" % cam)
                with open(tmp, "wb") as f:
                    f.write(body)
                os.replace(tmp, os.path.join(CAP_DIR, "mask_%s.png" % cam))
                cmd = {"op": "mask", "cam": cam}
            elif self.path == "/cmd":
                cmd = json.loads(body.decode("utf-8"))
                if cmd.get("op") not in ("set", "shapes", "preview"):
                    glog.info("sent to Unreal: %s" % cmd.get("op"))
            else:
                return self.send_bytes(b"not found", "text/plain", 404)
            name = "%d.json" % time.time_ns()
            tmp = os.path.join(CMD_DIR, name + ".tmp")
            with open(tmp, "w") as f:
                json.dump(cmd, f)
            os.replace(tmp, os.path.join(CMD_DIR, name))
            self.send_bytes(b"ok", "text/plain")
        except Exception as e:
            glog.error("request %s failed" % self.path)
            self.send_bytes(str(e).encode("utf-8"), "text/plain", 400)


class Server(ThreadingHTTPServer):
    request_queue_size = 64             # the page asks for every picture at once; the default of 5 can refuse some


def observer():
    """Watches Unreal from outside during a capture. This process keeps running when Unreal stops ticking, so the
    log shows whether Unreal went quiet, what window was in front and what the GPU was doing at that moment."""
    path, last_status, quiet_logged, next_line = os.path.join(CAP_DIR, "state.json"), None, False, 0.0
    back_to = [None]                                    # the window to put back in front after the capture
    nudged = None                                       # window to put back after a command Unreal was slow to take
    tick = 0
    while True:
        time.sleep(0.5)
        # A command (Save grades, Done, ...) that Unreal has not picked up within 1.5 s: Unreal is asleep in the
        # background (it only runs properly while it is the window in front). Bring it to the front until the
        # command is taken and done, then put the Grade Sheet window back.
        try:
            waiting = [f for f in os.listdir(CMD_DIR) if f.endswith(".json")
                       and time.time() - os.path.getmtime(os.path.join(CMD_DIR, f)) > 1.5]
        except Exception:
            waiting = []
        try:
            with open(os.path.join(CAP_DIR, "state.json")) as f:
                st0 = json.load(f)
        except Exception:
            st0 = {}
        if waiting and nudged is None and not back_to[0]:
            ue = gdiag.window_of(st0.get("pid"))
            fg = gdiag.foreground_hwnd()
            if ue and fg and fg != ue:
                nudged = fg
                glog.info("observer: Unreal was slow to take a command; brought to the front: %s"
                          % gdiag.bring_to_front(ue))
        elif nudged is not None and not waiting and not st0.get("busy"):
            time.sleep(1.0)                             # let it finish the command it just took
            glog.info("observer: Grade Sheet window back in front: %s" % gdiag.bring_to_front(nudged))
            nudged = None
        tick += 1
        if tick % 4:
            continue
        try:
            with open(path) as f:
                st = json.load(f)
            age = time.time() - os.path.getmtime(path)
            alive = os.path.join(CAP_DIR, "alive.txt")         # Unreal touches it every 5 s while capturing
            if os.path.exists(alive):
                age = min(age, time.time() - os.path.getmtime(alive))
        except Exception:
            continue
        if not st.get("busy"):
            if last_status is not None:
                glog.info("observer: capture over (%s)" % st.get("status", ""))
                if back_to[0]:                          # put the Grade Sheet window back in front
                    glog.info("observer: Grade Sheet window back in front: %s" % gdiag.bring_to_front(back_to[0]))
                    back_to[0] = None
            last_status, quiet_logged = None, False
            continue
        now = time.time()
        if last_status is None:                         # a capture just started: what else is using the GPU
            glog.info("observer: capture started | " + gdiag.gpu_summary())
            # Unreal only draws the pictures properly while it is the window in front (its 'use less CPU in
            # background' cannot be switched off from Python in 5.6), so bring Unreal to the front for the capture
            ue = gdiag.window_of(st.get("pid"))
            fg = gdiag.foreground_hwnd()
            if ue and fg and fg != ue:
                back_to[0] = fg
                glog.info("observer: Unreal brought to the front for the capture: %s" % gdiag.bring_to_front(ue))
        if st.get("status") != last_status:
            last_status, quiet_logged = st.get("status"), False
        if now >= next_line:
            next_line = now + 10
            glog.info("observer: '%s' | %s | Unreal last wrote %.0f s ago | in front: %s" % (
                st.get("status", ""), "%d/%d done" % tuple(st.get("progress", [0, 0])), age, gdiag.foreground_text()))
        if age > 20 and not quiet_logged:
            quiet_logged = True
            glog.warn("observer: Unreal has given no sign of life for %.0f s during a capture (it has probably stopped running)\n"
                      "%s\nwindow in front: %s\nUnreal's own log, last lines:\n%s" % (
                          age, gdiag.gpu_summary(), gdiag.foreground_text(), gdiag.unreal_log_tail(CAP_DIR, 40)))


def watchdog():
    """Quit when the window has been closed (no ping for a while)."""
    while True:
        time.sleep(2)
        now = time.time()
        if (last_ping[0] and now - last_ping[0] > 60) or (not last_ping[0] and now - started > 60):
            glog.info("window closed (no ping for %d s); helper stops" % (now - (last_ping[0] or started)))
            os._exit(0)


def open_window(url):
    pf = [os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
          os.path.join(os.environ.get("LOCALAPPDATA", ""), "")]
    exes = [os.path.join(p, r"Microsoft\Edge\Application\msedge.exe") for p in pf] + \
           [os.path.join(p, r"Google\Chrome\Application\chrome.exe") for p in pf]
    for exe in exes:
        if os.path.exists(exe):
            glog.info("window opened with " + exe)
            subprocess.Popen([exe, "--app=" + url, "--window-size=1760,1000"])
            return
    glog.warn("Edge / Chrome not found; opening the default browser")
    webbrowser.open(url)


if __name__ == "__main__":
    try:
        try:
            server = Server(("127.0.0.1", PORT), Handler)
        except OSError:
            server = Server(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        glog.info("helper started on port %d (Python %s)" % (port, sys.version.split()[0]))
        with open(os.path.join(CAP_DIR, "ui_port.txt"), "w") as f:
            f.write(str(port))
        threading.Thread(target=watchdog, daemon=True).start()
        threading.Thread(target=observer, daemon=True).start()
        if "--no-window" not in sys.argv:
            open_window("http://127.0.0.1:%d/" % port)
        server.serve_forever()
    except Exception:
        glog.error("helper crashed")
        raise
