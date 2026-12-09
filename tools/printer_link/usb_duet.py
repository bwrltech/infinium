"""A Duet board (RepRapFirmware 3) on a USB cable. Its USB port is a serial port (COM3, COM5… on Windows).

The same things Duet Web Control does over the network, done with G-code over the cable:
  status         M409 K"state" F"d99vno"  -> one JSON line, the same object model as rr_model
  run G-code     the G-code itself; what the printer answers is kept for the console (rr_reply)
  file list      M20 S3 P"0:/gcodes"      -> JSON (S2: names only, on older firmware)
  delete         M30 "0:/gcodes/x.gcode"
  send a file    M28 "0:/gcodes/x.gcode", the file's lines, M29   (slower than the network: lines one by one)
One thing at a time on the cable (a lock); a pulled cable is opened again on the next request.
"""
from __future__ import annotations

import json
import threading
import time
from typing import BinaryIO, Callable

DUET_USB_IDS = {(0x1D50, 0x60EC)}  # Duet3D boards (Duet 2 and Duet 3) on USB


class UsbError(IOError):
    pass


def ports() -> list[dict]:
    """The serial ports on this computer; Duet boards first."""
    from serial.tools import list_ports
    out = [{"port": p.device, "name": p.description or p.device, "duet": (p.vid, p.pid) in DUET_USB_IDS}
           for p in list_ports.comports()]
    return sorted(out, key=lambda p: (not p["duet"], p["port"]))


class UsbDuet:
    def __init__(self, port: str, opener: Callable | None = None):
        self.port = port
        self._opener = opener or self._open_serial
        self._ser = None
        self.lock = threading.RLock()
        self.replies: list[str] = []  # what the printer said that wasn't an answer we waited for (the console)

    def _open_serial(self):
        import serial
        return serial.Serial(self.port, 115200, timeout=0.1, write_timeout=10)

    def _conn(self):
        if self._ser is None:
            try:
                self._ser = self._opener()
            except Exception as e:  # noqa: BLE001
                raise UsbError(f"Can't open {self.port}: is the printer's USB cable plugged in and the printer on?") from e
            time.sleep(0.3)
            self._drain(0.2)
        return self._ser

    def close(self) -> None:
        with self.lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:  # noqa: BLE001
                    pass
                self._ser = None

    def _fail(self, e: Exception):
        self.close()
        raise UsbError("The printer's USB cable was unplugged or the printer was switched off.") from e

    def _write(self, text: str) -> None:
        try:
            self._conn().write(text.encode("utf-8", "replace"))
        except UsbError:
            raise
        except Exception as e:  # noqa: BLE001
            self._fail(e)

    def _lines(self, seconds: float, until: Callable[[str], bool] | None = None, quiet: float | None = None) -> list[str]:
        """Lines from the printer for up to `seconds`; stops early at a line `until` likes, or after `quiet` seconds
        without anything new."""
        out, buf = [], b""
        end = time.time() + seconds
        last = time.time()
        ser = self._conn()
        while time.time() < end:
            try:
                chunk = ser.read(4096)
            except Exception as e:  # noqa: BLE001
                self._fail(e)
            if chunk:
                last = time.time()
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    out.append(line)
                    if until and until(line):
                        return out
            elif quiet is not None and time.time() - last > quiet:
                break
        if buf.strip():
            out.append(buf.decode("utf-8", "replace").strip())
        return out

    def _drain(self, seconds: float) -> None:
        for line in self._lines(seconds, quiet=0.1):
            self._keep(line)

    def _keep(self, line: str) -> None:
        if line != "ok" and not line.startswith("{"):
            self.replies.append(line)
            del self.replies[:-200]

    # ------------------------------------------------------------------ what the bridge uses

    def query(self, key: str, flags: str = "d99vno") -> dict | list | None:
        """One part of the object model (M409), like rr_model?key=…"""
        with self.lock:
            self._drain(0.0)
            self._write(f'M409 K"{key}" F"{flags}"\n')

            def answer(line: str) -> bool:
                return line.startswith("{") and '"result"' in line

            lines = self._lines(5.0, until=answer)
            for line in lines:
                if answer(line):
                    try:
                        return json.loads(line).get("result")
                    except ValueError:
                        break
                self._keep(line)
            raise UsbError("The printer did not answer on USB (is it RepRapFirmware 3?).")

    def command(self, gcode: str, listen: float = 0.6) -> str:
        """Runs G-code (one or more lines). Its answer is returned and kept for the console."""
        with self.lock:
            self._drain(0.0)
            lines = [ln.strip() for ln in gcode.replace("\r", "").split("\n") if ln.strip()]
            self._write("".join(ln + "\n" for ln in lines))
            said = [ln for ln in self._lines(listen, quiet=0.3) if ln != "ok"]
            for ln in said:
                self._keep(ln)
            return "\n".join(said)

    def take_replies(self) -> str:
        with self.lock:
            self._drain(0.0)
            text = "\n".join(self.replies)
            self.replies.clear()
            return text

    def filelist(self, folder: str) -> dict:
        with self.lock:
            self._drain(0.0)
            for style in (3, 2):
                self._write(f'M20 S{style} P"{folder}"\n')
                lines = self._lines(5.0, until=lambda ln: ln.startswith("{") and '"files"' in ln)
                for line in lines:
                    if line.startswith("{") and '"files"' in line:
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        files = []
                        for f in d.get("files") or []:
                            if isinstance(f, dict):
                                files.append(f)
                            else:  # S2: names, folders start with *
                                name = str(f)
                                files.append({"type": "d" if name.startswith("*") else "f", "name": name.lstrip("*"),
                                              "size": 0, "date": ""})
                        return {"dir": folder, "first": 0, "files": files, "next": 0}
                    self._keep(line)
            raise UsbError("The printer did not list its files on USB.")

    def delete(self, path: str) -> None:
        self.command(f'M30 "{path}"')

    def upload(self, path: str, data: BinaryIO, length: int | None = None, progress: Callable[[int], None] | None = None) -> None:
        """Writes a G-code file onto the printer's SD card over the cable (M28 … M29)."""
        with self.lock:
            self._drain(0.0)
            self._write(f'M28 "{path}"\n')
            first = self._lines(3.0, quiet=0.5)
            if any("fail" in ln.lower() or "error" in ln.lower() for ln in first):
                raise UsbError("The printer could not make the file (is its SD card in?): " + " ".join(first))
            sent, rest = 0, b""
            while True:
                chunk = data.read(65536)
                if not chunk:
                    break
                sent += len(chunk)
                chunk = (rest + chunk).replace(b"\r", b"")
                cut = chunk.rfind(b"\n") + 1
                rest = chunk[cut:]
                body = b"\n".join(ln for ln in chunk[:cut].split(b"\n") if not ln.strip().upper().startswith(b"M29"))
                if body:
                    self._write(body.decode("utf-8", "replace") + ("\n" if not body.endswith(b"\n") else ""))
                if progress and length:
                    progress(int(100 * sent / length))
            if rest.strip():
                self._write(rest.decode("utf-8", "replace") + "\n")
            self._write("M29\n")
            done = self._lines(20.0, until=lambda ln: "done" in ln.lower() or "error" in ln.lower(), quiet=None)
            if any("error" in ln.lower() for ln in done):
                raise UsbError("The printer could not save the file: " + " ".join(done))
