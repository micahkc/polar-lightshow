"""Hardware outputs.

VixenSerialDriver speaks Vixen's "Generic Serial" protocol:
    [header bytes] [one byte per channel] [footer bytes]
sent continuously, so an Arduino sketch written for Vixen works unchanged.
Port, baud, channel count, header and footer are all configurable.
"""
from __future__ import annotations

import codecs
import logging
import threading
import time

import numpy as np

from .models import Controller, Setup
from .render import prop_offsets, total_prop_channels

log = logging.getLogger("lightshow.outputs")


def parse_escapes(s: str) -> bytes:
    r"""'~!' -> b'~!',  '\xFF\x00' -> b'\xff\x00',  '\n' -> newline."""
    if not s:
        return b""
    return codecs.decode(s.encode("latin-1", "backslashreplace"), "unicode_escape").encode("latin-1")


def list_serial_ports() -> list[dict]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        if (p.hwid or "n/a") == "n/a":   # legacy/phantom ports (Linux ttyS*)
            continue
        desc = p.description or ""
        if p.vid in (0x2341, 0x2A03) or "arduino" in desc.lower():
            desc = "Arduino · " + desc
        elif p.vid in (0x1A86, 0x0403, 0x10C4):  # CH340 / FTDI / CP210x clones
            desc = "USB serial (Arduino clone?) · " + desc
        out.append({"device": p.device, "description": desc, "hwid": p.hwid or ""})
    return out


class VixenSerialDriver:
    def __init__(self, ctl: Controller):
        self.ctl = ctl
        self.header = parse_escapes(ctl.header)
        self.footer = parse_escapes(ctl.footer)
        self.frame = bytes(ctl.channels)
        self.status = "starting"
        self.error = ""
        self.frames_sent = 0
        self._stop = threading.Event()
        self._new = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"serial-{ctl.id}", daemon=True)
        self._thread.start()

    @property
    def max_rate(self) -> float:
        """Frames per second the baud rate allows (10 bits per byte on the wire)."""
        size = len(self.header) + self.ctl.channels + len(self.footer)
        return self.ctl.baud / 10 / max(size, 1)

    def set_frame(self, data: bytes):
        self.frame = data
        self._new.set()

    def _run(self):
        import serial

        while not self._stop.is_set():
            if not self.ctl.port:
                self.status, self.error = "no port", "Choose a serial port in Setup"
                self._stop.wait(1)
                continue
            try:
                ser = serial.Serial(self.ctl.port, self.ctl.baud, timeout=0, write_timeout=1)
            except Exception as e:  # port missing / busy
                self.status, self.error = "error", str(e)
                self._stop.wait(2)
                continue
            # Opening the port resets most Arduinos; give the bootloader time.
            self.status, self.error = "connecting", ""
            self._stop.wait(2.0)
            self.status = "connected"
            interval = 1 / max(1.0, min(self.ctl.max_fps, self.max_rate * 0.95))
            try:
                nxt = time.monotonic()
                while not self._stop.is_set():
                    ser.write(self.header + self.frame + self.footer)
                    self.frames_sent += 1
                    nxt += interval
                    delay = nxt - time.monotonic()
                    if delay > 0:
                        self._stop.wait(delay)
                    else:
                        nxt = time.monotonic()
            except Exception as e:
                self.status, self.error = "error", str(e)
            finally:
                try:
                    ser.close()
                except Exception:
                    pass
            self._stop.wait(1)

    def close(self):
        self._stop.set()
        self._thread.join(timeout=3)

    def info(self) -> dict:
        return {"id": self.ctl.id, "name": self.ctl.name, "port": self.ctl.port, "status": self.status,
                "error": self.error, "frames_sent": self.frames_sent,
                "max_fps": round(min(self.ctl.max_fps, self.max_rate), 1)}


class OutputManager:
    """Maps prop channels onto controllers and applies brightness / inversion."""

    def __init__(self):
        self.drivers: dict[str, VixenSerialDriver] = {}
        self.lock = threading.Lock()
        self.setup: Setup | None = None
        self._maps: list[tuple[str, np.ndarray, np.ndarray]] = []
        self._dim_mask = np.zeros(0, bool)
        self._invert_mask = np.zeros(0, bool)
        # Hardware test: raw controller channel values that bypass the lights / channel mapping.
        # controller id -> (bytes, expires at). Expire so lights never stay on if the test page is closed.
        self._raw: dict[str, tuple[bytes, float]] = {}

    RAW_HOLD_S = 15.0

    def set_raw(self, cid: str, values: list[int] | None):
        """Send exactly these bytes to one controller (None = back to normal)."""
        with self.lock:
            if values is None:
                self._raw.pop(cid, None)
                return
            drv = self.drivers.get(cid)
            n = drv.ctl.channels if drv else len(values)
            buf = bytes(max(0, min(255, int(v))) for v in list(values)[:n]) + bytes(max(0, n - len(values)))
            self._raw[cid] = (buf, time.monotonic() + self.RAW_HOLD_S)

    def raw_state(self) -> dict[str, list[int]]:
        now = time.monotonic()
        with self.lock:
            return {cid: list(b) for cid, (b, exp) in self._raw.items() if exp > now}

    def apply_setup(self, setup: Setup):
        with self.lock:
            old = {k: d.ctl for k, d in self.drivers.items()}
            wanted = {c.id: c for c in setup.controllers if c.enabled}
            for cid in list(self.drivers):
                if cid not in wanted or wanted[cid] != old[cid]:
                    self.drivers.pop(cid).close()
            for cid, ctl in wanted.items():
                if cid not in self.drivers:
                    self.drivers[cid] = VixenSerialDriver(ctl.model_copy())
            self.setup = setup
            n = total_prop_channels(setup)
            offs = prop_offsets(setup)
            maps = []
            for cid, ctl in wanted.items():
                src, dst = [], []
                for p in setup.props:
                    if p.controller != cid:
                        continue
                    o, c = offs[p.id]
                    for k in range(c):
                        ch = p.start_channel - 1 + k
                        if 0 <= ch < ctl.channels:
                            src.append(o + k)
                            dst.append(ch)
                maps.append((cid, np.array(src, int), np.array(dst, int)))
            self._maps = maps
            self._dim_mask = np.zeros(n, bool)      # channels affected by master brightness
            self._invert_mask = np.zeros(n, bool)
            for p in setup.props:
                o, c = offs[p.id]
                if p.kind != "relay":
                    self._dim_mask[o:o + c] = True
                if p.invert:
                    self._invert_mask[o:o + c] = True

    def send(self, prop_frame: np.ndarray, brightness: float = 1.0):
        with self.lock:
            if self.setup is None:
                return
            f = prop_frame.astype(np.float32)
            if len(f) != len(self._dim_mask):
                return
            if brightness < 0.999:
                f[self._dim_mask] *= brightness
                if brightness <= 0.001:
                    f[:] = 0
            f = np.clip(np.round(f), 0, 255).astype(np.uint8)
            f[self._invert_mask] = 255 - f[self._invert_mask]
            now = time.monotonic()
            for cid, src, dst in self._maps:
                drv = self.drivers.get(cid)
                if drv is None:
                    continue
                raw = self._raw.get(cid)
                if raw is not None:
                    if raw[1] > now:
                        drv.set_frame(raw[0])
                        continue
                    self._raw.pop(cid, None)          # test page stopped refreshing: back to normal
                buf = np.zeros(drv.ctl.channels, np.uint8)
                if len(src):
                    buf[dst] = f[src]
                drv.set_frame(buf.tobytes())

    def info(self) -> list[dict]:
        return [d.info() for d in self.drivers.values()]

    def close(self):
        for d in self.drivers.values():
            d.close()
