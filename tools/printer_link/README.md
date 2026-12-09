# Infinium Printer Link

Makes one RepRapFirmware (Duet) printer reachable as a network Duet at `http://<this computer>:8195`. It ships with
**Infinium 3idea** (next to the slicer program) and starts and stops with it.

| How the printer is connected | What Printer Link does |
|---|---|
| **USB cable** | The Duet's USB port is a serial port; Printer Link speaks G-code to it (`M409` status, `M20` files, `M28`/`M29` to write a file to the SD card, `M30`, `M32`). To the slicer it still looks like a network Duet. A file is taken at once and written to the printer in the background; a print started meanwhile begins when the file is there. |
| **Ethernet cable / Wi-Fi** | Requests are passed on to the printer's address, so devices that reach this computer but not the printer (a tablet on a USB cable, a PC on another network) can still use it. |

- **In Infinium 3idea**: the printer's connection is **Duet**, address **127.0.0.1:8195** (set once). **Print** sends
  straight to the printer; the **Device** tab shows the control page.
- **Control page**: `http://127.0.0.1:8195/` (status, temperatures, moves, files on the SD card, sending G-code,
  camera) and, under **Connection**, how this computer reaches the printer.
- **Other devices**: the tablet app (printer address `<this computer>:8195`) or any browser (`http://<this computer>:8195`).
- **Direct Ethernet cable**: give the printer a fixed link-local address once (`M552 P169.254.10.2 S1`,
  `M553 P255.255.0.0`, also in `config.g`); Windows and macOS find it with no setting.

Settings: `printer-link.json` in the slicer's settings folder (`%APPDATA%\Infinium3idea`,
`~/Library/Application Support/Infinium3idea`, `~/.config/Infinium3idea`).

```
python3 -m pip install pyserial pyinstaller
python3 tools/printer_link/test_printer_link.py   # against a pretend Duet (USB and network)
python3 tools/printer_link/build.py               # dist/printer-link(.exe)
python3 tools/printer_link/printer_link.py        # run from the source (opens its page)
```
