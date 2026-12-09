#!/usr/bin/env python3
"""Builds Printer Link as one program file for this system: dist/printer-link (dist/printer-link.exe on Windows).

    python3 -m pip install pyserial pyinstaller
    python3 tools/printer_link/build.py
"""
import os
import sys
from pathlib import Path

import PyInstaller.__main__

HERE = Path(__file__).resolve().parent

args = [
    str(HERE / "printer_link.py"),
    "--name", "printer-link",
    "--onefile",
    "--noconfirm",
    "--clean",
    "--distpath", str(HERE / "dist"),
    "--workpath", str(HERE / "build"),
    "--specpath", str(HERE / "build"),
    "--add-data", f"{HERE / 'web'}{os.pathsep}web",
    "--hidden-import", "serial.tools.list_ports",
]
if sys.platform == "win32":
    args.append("--noconsole")  # started by the slicer: no black window
PyInstaller.__main__.run(args)
print("built:", next((HERE / "dist").glob("printer-link*")))
