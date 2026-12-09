#!/usr/bin/env python3
"""Turns a built copy of Infinium into a single-printer edition (e.g. Infinium 3idea), on Windows, macOS and Linux.

    python3 scripts/make_edition.py --edition editions/3idea --resources <app>/resources \
        [--bin <folder of the slicer executable>] [--printer-link <built printer-link binary>] \
        [--plist <app>/Contents/Info.plist] [--appdir <extracted AppImage folder>]

What it does to that copy (never to the source tree):
  * resources/profiles: only the brands in "keep_profiles" stay (folders, .json and .opc caches); files that are
    not brands (blacklist.json, ...) stay too. The edition still needs "Custom" and the filament library: the app
    loads them, but only the edition's own printer and filaments are installed, so only those are shown.
  * resources/edition.json: names the edition (Edition.hpp reads it: settings folder, title, first-start printer).
  * the printer link next to the slicer executable (USB printers; other devices on the same cable).
  * macOS Info.plist / Linux .desktop: the name shown by the system.
"""
from __future__ import annotations

import argparse
import json
import plistlib
import shutil
import stat
import sys
from pathlib import Path


def prune_profiles(profiles: Path, keep: set[str]) -> list[str]:
    """Removes every brand not in `keep`; returns the brands removed."""
    if not profiles.is_dir():
        sys.exit(f"no profiles folder: {profiles}")
    brands = {p.name for p in profiles.iterdir() if p.is_dir()} | {p.stem for p in profiles.glob("*.opc")}
    missing = keep - brands
    if missing:
        sys.exit(f"the edition needs these brands, not found in {profiles}: {', '.join(sorted(missing))}")
    removed = []
    for brand in sorted(brands - keep):
        for item in (profiles / brand, profiles / f"{brand}.json", profiles / f"{brand}.opc"):
            if item.is_dir():
                shutil.rmtree(item)
            elif item.exists():
                item.unlink()
        removed.append(brand)
    return removed


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--edition", required=True, help="folder with edition.json, e.g. editions/3idea")
    ap.add_argument("--resources", required=True, help="the resources folder of the copy to change")
    ap.add_argument("--bin", help="folder holding the slicer executable (the printer link goes next to it)")
    ap.add_argument("--printer-link", help="the built printer link (printer-link or printer-link.exe)")
    ap.add_argument("--plist", help="macOS: the app's Contents/Info.plist")
    ap.add_argument("--appdir", help="Linux: the AppImage folder (its .desktop files get the edition's name)")
    a = ap.parse_args()

    edition = json.loads((Path(a.edition) / "edition.json").read_text(encoding="utf-8"))
    for field in ("key", "name", "vendor", "model", "keep_profiles"):
        if not edition.get(field):
            sys.exit(f"edition.json needs \"{field}\"")
    resources = Path(a.resources)

    removed = prune_profiles(resources / "profiles", set(edition["keep_profiles"]))
    shipped = {k: v for k, v in edition.items() if k != "keep_profiles"}
    (resources / "edition.json").write_text(json.dumps(shipped, indent=4) + "\n", encoding="utf-8")
    print(f"{edition['name']}: kept {', '.join(edition['keep_profiles'])}; removed {len(removed)} other brands")

    if a.printer_link:
        if not a.bin:
            sys.exit("--printer-link needs --bin")
        src = Path(a.printer_link)
        dest = Path(a.bin) / (edition.get("printer_link", "printer-link") + src.suffix)
        shutil.copy2(src, dest)
        dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print(f"printer link: {dest}")

    if a.plist:
        path = Path(a.plist)
        info = plistlib.loads(path.read_bytes())
        info["CFBundleName"] = edition["name"]
        info["CFBundleDisplayName"] = edition["name"]
        # Its own identity, so macOS keeps it apart from the all-printer app.
        base = str(info.get("CFBundleIdentifier") or "com.infinium.Infinium")
        info["CFBundleIdentifier"] = f"{base}.{edition['key'].lower()}"
        path.write_bytes(plistlib.dumps(info))
        print(f"Info.plist: {info['CFBundleName']} ({info['CFBundleIdentifier']})")

    if a.appdir:
        appdir = Path(a.appdir)
        desktops = list(appdir.glob("*.desktop")) + list((appdir / "usr/share/applications").glob("*.desktop"))
        for d in desktops:
            lines = d.read_text(encoding="utf-8").splitlines()
            lines = [f"Name={edition['name']}" if ln.startswith("Name=") else ln for ln in lines]
            d.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"desktop entries named {edition['name']}: {len(desktops)}")


if __name__ == "__main__":
    main()
