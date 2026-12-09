"""Printer Link against a pretend Duet: over USB (a fake serial port answering like RepRapFirmware 3) and over the
network (a fake board answering rr_* requests). Requests go through Printer Link's HTTP server as the slicer, the
control page and the tablet app send them.

    python3 tools/printer_link/test_printer_link.py
"""
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import printer_link  # noqa: E402
import usb_duet  # noqa: E402

MODEL = {"state": {"status": "idle"}, "heat": {"bedHeaters": [-1], "heaters": [{"current": 25.0, "active": 0, "state": "off"}]}}


class FakeSerialDuet:
    """Answers G-code like a Duet's USB port: M409 JSON lines, M20 S3, M28 ... M29, "ok" after commands."""

    def __init__(self):
        self.out = b""
        self.files = {}
        self.writing = None
        self.codes = []
        self.lock = threading.Lock()
        self.status = "idle"

    def write(self, data):
        for line in data.decode().split("\n"):
            if line == "" and not self.writing:
                continue
            self.line(line)
        return len(data)

    def line(self, line):
        if self.writing is not None:
            if line.strip() == "M29":
                self.say("Done saving file.")
                self.writing = None
            elif line:
                self.files[self.writing] += line + "\n"
            return
        self.codes.append(line)
        if line.startswith("M409"):
            key = line.split('"')[1]
            model = dict(MODEL, state={"status": self.status})
            self.say(json.dumps({"key": key, "flags": "d99vno", "result": model.get(key)}))
        elif line.startswith("M20"):
            files = [{"type": "f", "name": n.split("/")[-1], "size": len(c), "date": "2026-12-09T10:00:00"} for n, c in self.files.items()]
            self.say(json.dumps({"dir": "0:/gcodes/", "first": 0, "files": files, "next": 0}))
        elif line.startswith("M28"):
            self.writing = line.split('"')[1]
            self.files[self.writing] = ""
            self.say("Writing to file: " + self.writing)
        elif line.startswith("M32"):
            self.status = "processing"
            self.say("ok")
        elif line.startswith("M30"):
            self.files.pop(line.split('"')[1], None)
            self.say("ok")
        else:
            self.say("ok")

    def say(self, text):
        with self.lock:
            self.out += (text + "\n").encode()

    def read(self, n):
        with self.lock:
            chunk, self.out = self.out[:n], self.out[n:]
        if not chunk:
            time.sleep(0.01)
        return chunk

    def close(self):
        pass


class FakeNetworkDuet(BaseHTTPRequestHandler):
    seen = []
    uploads = {}

    def log_message(self, *a):
        pass

    def answer(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        FakeNetworkDuet.seen.append((u.path, q))
        if u.path == "/rr_connect":
            return self.answer({"err": 0, "sessionKey": 77})
        if self.headers.get("X-Session-Key") != "77":
            self.send_response(401)
            self.end_headers()
            return
        if u.path == "/rr_model":
            return self.answer({"key": q["key"], "result": MODEL.get(q["key"])})
        return self.answer({"buff": 255})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        n = int(self.headers.get("Content-Length") or 0)
        FakeNetworkDuet.uploads[q.get("name")] = self.rfile.read(n)
        return self.answer({"err": 0})


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def call(base, path, body=None, method=None):
    req = urllib.request.Request(base + path, data=body, method=method or ("POST" if body is not None else "GET"))
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read()
    try:
        return json.loads(data)
    except ValueError:
        return data.decode()


class PrinterLinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        printer_link.settings_dir = lambda key: Path(self.tmp.name)
        self.link = printer_link.Link("test")
        printer_link.Handler.link = self.link
        self.server = serve(printer_link.Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def use_fake_usb(self):
        board = FakeSerialDuet()
        self.link.save({"mode": "usb", "port": "COM9"})
        self.link.usb = usb_duet.UsbDuet("COM9", opener=lambda: board)
        return board

    def test_usb_looks_like_a_network_duet_to_the_slicer(self):
        board = self.use_fake_usb()
        self.assertEqual(call(self.base, "/rr_connect?password=reprap&time=2026-12-09T10:00:00")["err"], 0)
        model = call(self.base, "/rr_model?key=heat&flags=d99vno")
        self.assertEqual(model["result"]["heaters"][0]["current"], 25.0)
        gcode = b"G28\nG1 X10 Y10 Z0.2 F3000\nG1 X20 E1\n"
        self.assertEqual(call(self.base, "/rr_upload?name=0:/gcodes/cube.gcode&time=x", body=gcode)["err"], 0)
        call(self.base, "/rr_gcode?gcode=" + urllib.parse.quote('M32 "0:/gcodes/cube.gcode"'))
        for _ in range(200):  # the file goes over USB in the background; the print starts when it is there
            if board.status == "processing":
                break
            time.sleep(0.05)
        self.assertEqual(board.files["0:/gcodes/cube.gcode"], gcode.decode())
        self.assertEqual(board.status, "processing")
        self.assertIn('M32 "0:/gcodes/cube.gcode"', board.codes)

    def test_usb_control_page_requests(self):
        board = self.use_fake_usb()
        board.files["0:/gcodes/a.gcode"] = "G28\n"
        listing = call(self.base, "/printer/rr_filelist?dir=0:/gcodes")
        self.assertEqual([f["name"] for f in listing["files"]], ["a.gcode"])
        call(self.base, "/printer/rr_gcode?gcode=" + urllib.parse.quote("M106 S0.5"))
        self.assertIn("M106 S0.5", board.codes)
        call(self.base, "/printer/rr_delete?name=" + urllib.parse.quote("0:/gcodes/a.gcode"))
        self.assertNotIn("0:/gcodes/a.gcode", board.files)

    def test_network_passes_requests_on_with_its_own_session(self):
        fake = serve(FakeNetworkDuet)
        self.link.save({"mode": "network", "address": f"127.0.0.1:{fake.server_address[1]}"})
        model = call(self.base, "/printer/rr_model?key=state&flags=d99vno")  # no session yet: 401, connect, again
        self.assertEqual(model["result"]["status"], "idle")
        self.assertEqual(call(self.base, "/rr_upload?name=0:/gcodes/b.gcode", body=b"G28\n")["err"], 0)
        self.assertEqual(FakeNetworkDuet.uploads["0:/gcodes/b.gcode"], b"G28\n")
        fake.shutdown()

    def test_status_page_and_settings(self):
        page = call(self.base, "/")
        self.assertIn("Infinium", page)
        status = call(self.base, "/api/link", body=json.dumps({"mode": "network", "address": "http://169.254.10.2/", "password": "x"}).encode())
        self.assertEqual(status["settings"]["address"], "169.254.10.2")
        self.assertEqual(status["settings"]["password"], "set")  # never sent back
        self.assertEqual(call(self.base, "/infinium-gateway")["infinium"], "printer-link")


if __name__ == "__main__":
    unittest.main(verbosity=2)
