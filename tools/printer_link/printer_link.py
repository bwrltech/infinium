#!/usr/bin/env python3
"""Infinium Printer Link: one RepRapFirmware (Duet) printer, reachable as a network Duet at http://<computer>:8195.

    printer-link [--port 8195] [--key Infinium3idea] [--parent <pid>]

How the printer is connected (chosen on its page, kept in <settings folder>/printer-link.json):
  usb      a USB cable. The board's USB port is a serial port; usb_duet.py speaks to it. The slicer and other
           devices still see a network Duet here (rr_connect, rr_model, rr_gcode, rr_upload…).
  network  an Ethernet cable (or Wi-Fi) to the printer's address. Requests are passed on, so devices that can reach
           this computer but not the printer (a tablet on a USB cable, a PC on a second network) still can.

What uses it:
  * Infinium 3idea: printer connection "Duet", address 127.0.0.1:8195. "Print" sends the G-code; over USB the file is
    taken at once and written to the printer's SD card in the background, and the print starts when it is there.
  * The Device tab and any browser: http://<computer>:8195/ is a control page (status, temperatures, moves, files).
  * The tablet app: printer address <computer>:8195.
The slicer starts it with --parent <its pid>; it stops when the slicer stops. Started by hand, it opens its page.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from usb_duet import UsbDuet, UsbError, ports

VERSION = "1.0"
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
WEB = HERE / "web"


def settings_dir(key: str) -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / key


def local_addresses() -> list[str]:
    """This computer's IPv4 addresses (what other devices on a cable or Wi-Fi type in)."""
    found = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # nothing is sent; this only picks the outgoing address
            found.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(a for a in found if not a.startswith("127."))


class Link:
    """The printer behind this computer: settings, the USB board or the network address, file sends over USB."""

    def __init__(self, key: str):
        self.file = settings_dir(key) / "printer-link.json"
        self.settings = {"mode": "usb", "port": "", "address": "", "password": "", "camera": ""}
        try:
            self.settings.update(json.loads(self.file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        self.usb: UsbDuet | None = None
        self.cache: dict[str, object] = {}       # last answers over USB, served while a file is being sent
        self.sending: dict | None = None          # {"name", "progress", "error"} while a file goes over USB
        self.start_after: dict[str, str] = {}     # file -> G-code that starts it once it is on the SD card
        self.session: dict = {"key": None, "at": 0.0}
        self.lock = threading.Lock()

    def save(self, new: dict) -> None:
        with self.lock:
            for k in ("mode", "port", "address", "password", "camera"):
                if k in new:
                    self.settings[k] = str(new[k] or "").strip()
            self.settings["address"] = self.settings["address"].replace("http://", "").replace("https://", "").strip("/")
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(self.settings, indent=1), encoding="utf-8")
            if self.usb:
                self.usb.close()
            self.usb, self.cache, self.session = None, {}, {"key": None, "at": 0.0}

    def board(self) -> UsbDuet:
        if self.settings["mode"] != "usb":
            raise UsbError("The printer is set to the network, not USB.")
        if not self.settings["port"]:
            auto = [p["port"] for p in ports() if p["duet"]]
            if not auto:
                raise UsbError("No Duet board found on USB. Plug in the printer's USB cable and switch the printer on.")
            self.settings["port"] = auto[0]
        if self.usb is None or self.usb.port != self.settings["port"]:
            self.usb = UsbDuet(self.settings["port"])
        return self.usb

    # ---------------------------------------------------------------- USB: the network Duet requests, emulated

    def usb_request(self, cmd: str, q: dict, body: bytes | None) -> tuple[int, object]:
        if cmd == "rr_connect":
            self.board()
            return 200, {"err": 0, "sessionTimeout": 8000, "boardType": "usb", "apiLevel": 1}
        if cmd == "rr_disconnect":
            return 200, {"err": 0}
        if cmd == "rr_upload":
            return 200, self.usb_upload(q.get("name", ""), body or b"")
        busy = self.sending is not None
        board = self.board()
        if cmd == "rr_model":
            k = q.get("key", "")
            if busy or not board.lock.acquire(timeout=1.0):
                return 200, {"key": k, "flags": q.get("flags", ""), "result": self.cache.get(k)}
            try:
                result = board.query(k, q.get("flags") or "d99vno")
            finally:
                board.lock.release()
            self.cache[k] = result
            return 200, {"key": k, "flags": q.get("flags", ""), "result": result}
        if cmd == "rr_gcode" and self.start_when_sent(q.get("gcode", "")):
            return 200, {"buff": 255}  # the file is still on its way: the print starts when it is there
        if busy:
            return 503, {"error": f"Sending {self.sending['name']} to the printer over USB ({self.sending['progress']}%). Wait a moment."}
        if cmd == "rr_gcode":
            board.command(q.get("gcode", ""))
            return 200, {"buff": 255}
        if cmd == "rr_reply":
            return 200, board.take_replies()
        if cmd in ("rr_filelist", "rr_files"):
            listing = board.filelist(q.get("dir", "0:/gcodes"))
            if cmd == "rr_files":
                listing["files"] = [("*" if f.get("type") == "d" else "") + f["name"] for f in listing["files"]]
            return 200, listing
        if cmd == "rr_delete":
            board.delete(q.get("name", ""))
            return 200, {"err": 0}
        return 404, {"error": f"{cmd} is not available over USB."}

    def start_when_sent(self, code: str) -> bool:
        """M32/M37 "file": if that file is still on its way over USB, it starts when it arrives."""
        c = code.strip()
        if not (c.upper().startswith("M32") or c.upper().startswith("M37")) or '"' not in c:
            return False
        name = c.split('"')[1]
        with self.lock:
            if self.sending and self.sending["path"] == name:
                self.start_after[name] = c
                return True
        return False

    def usb_upload(self, name: str, body: bytes) -> dict:
        if not name:
            return {"err": 1}
        if self.sending:
            return {"err": 1, "error": "Another file is being sent over USB."}
        tmp = tempfile.NamedTemporaryFile(prefix="printer-link-", suffix=".gcode", delete=False)
        tmp.write(body)
        tmp.close()
        self.sending = {"path": name, "name": name.split("/")[-1], "progress": 0, "error": None}
        threading.Thread(target=self._send_over_usb, args=(name, tmp.name, len(body)), daemon=True).start()
        return {"err": 0}

    def _send_over_usb(self, name: str, path: str, size: int) -> None:
        self.last_error = None
        try:
            board = self.board()
            with open(path, "rb") as f:
                board.upload(name, f, size, progress=lambda p: self.sending.update(progress=p))
            with self.lock:
                start = self.start_after.pop(name, None)
            self.sending = None
            if start:
                board.command(start)
        except Exception as e:  # noqa: BLE001 — shown on the page; the next send tries again
            with self.lock:
                self.start_after.pop(name, None)
            self.last_error = str(e)
            self.sending = None
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    # ---------------------------------------------------------------- network: passed on to the printer

    def network_request(self, method: str, path: str, query: str, headers: dict, body: bytes | None) -> tuple[int, bytes, str, dict]:
        address = self.settings["address"]
        if not address:
            return 503, json.dumps({"error": "Set the printer's address on this page first."}).encode(), "application/json", {}
        own_session = "X-Session-Key" not in headers and not path.startswith("/rr_connect")
        for attempt in (0, 1):
            h = {k: v for k, v in headers.items() if k in ("Content-Type", "X-Session-Key")}
            if own_session and self.session["key"]:
                h["X-Session-Key"] = self.session["key"]
            req = urllib.request.Request(f"http://{address}{path}" + (f"?{query}" if query else ""), data=body, headers=h, method=method)
            try:
                with urllib.request.urlopen(req, timeout=300 if body else 10) as r:
                    return r.status, r.read(), r.headers.get("Content-Type", "application/json"), {}
            except urllib.error.HTTPError as e:
                if e.code == 401 and own_session and attempt == 0 and self.connect():
                    continue
                return e.code, e.read(), e.headers.get("Content-Type", "text/plain"), {}
            except OSError as e:
                return 502, json.dumps({"error": f"Can't reach the printer at {address} ({e.__class__.__name__})."}).encode(), "application/json", {}
        return 401, b'{"error":"The printer refused the password."}', "application/json", {}

    def connect(self) -> bool:
        """This computer's own session with the printer (for its page and devices that don't make one)."""
        pw = urllib.parse.quote(self.settings["password"] or "reprap")
        try:
            with urllib.request.urlopen(f"http://{self.settings['address']}/rr_connect?password={pw}", timeout=5) as r:
                d = json.loads(r.read() or b"{}")
            if d.get("err", 0) != 0:
                return False
            self.session = {"key": str(d["sessionKey"]) if "sessionKey" in d else None, "at": time.time()}
            return True
        except (OSError, ValueError):
            return False

    def status(self) -> dict:
        s = dict(self.settings)
        s["password"] = "set" if s.get("password") else ""
        return {"settings": s, "sending": self.sending, "error": getattr(self, "last_error", None),
                "addresses": local_addresses(), "version": VERSION}


class Handler(BaseHTTPRequestHandler):
    link: Link
    server_version = "InfiniumPrinterLink/" + VERSION

    def log_message(self, *a):
        pass

    def reply(self, code: int, body, ctype: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
        if isinstance(body, str):
            ctype = "text/plain"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def body(self) -> bytes | None:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else None

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_PUT(self):
        self.handle_any("PUT")

    def handle_any(self, method: str) -> None:
        u = urllib.parse.urlparse(self.path)
        path = u.path
        if path.startswith("/printer/"):  # the control page and the tablet app say /printer/rr_…
            path = path[len("/printer"):]
        try:
            if path == "/infinium-gateway":
                return self.reply(200, {"infinium": "printer-link", "mode": self.link.settings["mode"], "version": VERSION})
            if path == "/api/link":
                if method == "POST":
                    self.link.save(json.loads(self.body() or b"{}"))
                return self.reply(200, self.link.status())
            if path == "/api/ports":
                return self.reply(200, {"ports": ports()})
            if path.startswith("/rr_") or path.startswith("/machine/"):
                return self.printer(method, path, u.query)
            return self.static(path)
        except UsbError as e:
            return self.reply(502, {"error": str(e)})
        except Exception as e:  # noqa: BLE001 — the page shows why; the link keeps running
            return self.reply(500, {"error": f"{e.__class__.__name__}: {e}"})

    def printer(self, method: str, path: str, query: str) -> None:
        link, body = self.link, self.body()
        if link.settings["mode"] == "network":
            headers = {k: v for k, v in self.headers.items()}
            code, data, ctype, _ = link.network_request(method, path, query, headers, body)
            return self.reply(code, data, ctype)
        if path.startswith("/machine/"):
            return self.reply(404, {"error": "not found"})
        q = dict(urllib.parse.parse_qsl(query, keep_blank_values=True))
        code, result = link.usb_request(path[1:], q, body)
        return self.reply(code, result)

    def static(self, path: str) -> None:
        name = "index.html" if path in ("", "/") else path.lstrip("/")
        f = (WEB / name).resolve()
        if WEB.resolve() not in f.parents or not f.is_file():
            return self.reply(404, "not found")
        self.reply(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")


def parent_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main() -> None:
    ap = argparse.ArgumentParser(description="Infinium Printer Link")
    ap.add_argument("--port", type=int, default=8195)
    ap.add_argument("--key", default="Infinium3idea", help="settings folder name (the slicer's)")
    ap.add_argument("--parent", type=int, help="stop when this process (the slicer) stops")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()

    Handler.link = Link(a.key)
    try:
        server = ThreadingHTTPServer(("0.0.0.0", a.port), Handler)
    except OSError:
        print(f"Printer Link is already running on port {a.port}.")
        if not a.parent and not a.no_browser:
            webbrowser.open(f"http://127.0.0.1:{a.port}/")
        return
    server.daemon_threads = True
    if a.parent:
        def watch():
            while parent_alive(a.parent):
                time.sleep(3)
            server.shutdown()
        threading.Thread(target=watch, daemon=True).start()
    elif not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://127.0.0.1:{a.port}/")).start()
    print(f"Infinium Printer Link {VERSION}: http://127.0.0.1:{a.port}/ (also {', '.join(local_addresses()) or 'no network'})")
    server.serve_forever()


if __name__ == "__main__":
    main()
