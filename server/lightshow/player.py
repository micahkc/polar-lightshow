"""Show playback: plays the song on this computer and streams the matching
light frames to the hardware, kept in sync by the audio clock.

Also handles playlists, test mode (manual channel control from the Setup
page) and blackout.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Callable

import numpy as np

log = logging.getLogger("lightshow.player")

AUDIO_SR = 44100


_decoded: dict[str, tuple[float, np.ndarray]] = {}


def decode_cached(path: str) -> np.ndarray:
    """Decode to 16-bit stereo, keeping the most recent songs in memory so replays start instantly."""
    import os
    import miniaudio
    mtime = os.path.getmtime(path)
    hit = _decoded.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    dec = miniaudio.decode_file(path, output_format=miniaudio.SampleFormat.SIGNED16,
                                nchannels=2, sample_rate=AUDIO_SR)
    samples = np.frombuffer(dec.samples, dtype=np.int16).reshape(-1, 2)
    while len(_decoded) >= 3:                      # ~150 MB per 15-minute mix; keep a few
        _decoded.pop(next(iter(_decoded)))
    _decoded[path] = (mtime, samples)
    return samples


def preload(path: str | None):
    """Decode in the background (called when a show is opened) so the first play is instant too."""
    if path:
        import threading
        threading.Thread(target=lambda: _safe(decode_cached, path), daemon=True).start()


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception:
        pass


class AudioClock:
    """Plays audio with miniaudio and reports the current playback position.
    Falls back to a wall clock (silent) when no audio device is available."""

    def __init__(self, path: str | None, volume: float = 1.0, device_name: str = ""):
        self.device_name = device_name
        self.samples = None
        self.pos = 0                    # frames handed to the device
        self.paused = False
        self.volume = volume
        self.device = None
        self.error = ""
        self._mark = (0, time.monotonic())  # (pos at last callback, time of callback)
        self._wall_start = None
        self._wall_offset = 0.0
        self._lock = threading.Lock()
        self.length = 0
        if path:
            try:
                self.samples = decode_cached(path)
                self.length = len(self.samples)
            except Exception as e:
                self.error = f"decode failed: {e}"

    def start(self, at: float = 0.0):
        self.pos = int(at * AUDIO_SR)
        if self.samples is not None:
            try:
                import miniaudio
                dev_id = None
                if self.device_name:
                    for d in miniaudio.Devices().get_playbacks():
                        if d["name"] == self.device_name:
                            dev_id = d["id"]
                    if dev_id is None:
                        self.error = f"audio device '{self.device_name}' not found; using default"
                self.device = miniaudio.PlaybackDevice(output_format=miniaudio.SampleFormat.SIGNED16,
                                                       nchannels=2, sample_rate=AUDIO_SR, buffersize_msec=60,
                                                       device_id=dev_id)
                gen = self._gen()
                next(gen)
                self.device.start(gen)
                self.latency = 0.06
                return
            except Exception as e:
                self.error = f"no audio device ({e}); running silently"
                log.warning(self.error)
                self.device = None
        self._wall_offset = at
        self._wall_start = time.monotonic()

    def _gen(self):
        required = yield b""
        while True:
            with self._lock:
                if self.paused:
                    chunk = np.zeros((required, 2), np.int16)
                elif self.pos >= self.length:      # song over: silence, but the clock keeps going
                    chunk = np.zeros((required, 2), np.int16)
                    self.pos += required
                else:
                    chunk = self.samples[self.pos:self.pos + required]
                    if self.volume < 0.999:
                        chunk = (chunk * self.volume).astype(np.int16)
                    if len(chunk) < required:
                        chunk = np.vstack([chunk, np.zeros((required - len(chunk), 2), np.int16)])
                    self.pos += required
                self._mark = (self.pos, time.monotonic())
            required = yield chunk.tobytes()

    def time(self) -> float:
        if self.device is not None:
            with self._lock:
                pos, at = self._mark
            if self.paused:
                return max(0.0, pos / AUDIO_SR - self.latency)
            # interpolate between callbacks; subtract device buffer latency
            now = (pos / AUDIO_SR) - self.latency + min(time.monotonic() - at, 0.1)
            return max(0.0, now)
        if self._wall_start is None:
            return 0.0
        if self.paused:
            return self._wall_offset
        return self._wall_offset + time.monotonic() - self._wall_start

    def pause(self, p: bool):
        if self.device is None and self._wall_start is not None:
            if p and not self.paused:
                self._wall_offset = self.time()
            elif not p and self.paused:
                self._wall_start = time.monotonic()
        self.paused = p

    def seek(self, t: float):
        with self._lock:
            self.pos = int(max(0, t) * AUDIO_SR)
            self._mark = (self.pos, time.monotonic())
        self._wall_offset = t
        self._wall_start = time.monotonic()

    def stop(self):
        if self.device is not None:
            try:
                self.device.close()
            except Exception:
                pass
            self.device = None


def list_audio_devices() -> list[str]:
    try:
        import miniaudio
        return [d["name"] for d in miniaudio.Devices().get_playbacks()]
    except Exception:
        return []


class Player:
    """state: idle | playing | paused | test"""

    def __init__(self, outputs, load_show: Callable, on_frame: Callable | None = None):
        self.outputs = outputs
        self.load_show = load_show      # show_id -> (name, audio_path | None, frames uint8, fps)
        self.on_frame = on_frame        # (prop_frame) -> None, for live previews
        self.state = "idle"
        self.audio_device = ""
        self.idle_on = False            # all lights on while nothing plays (and between songs)
        self.idle_hours: tuple[int, int] | None = None   # (from, until) in minutes of the day; None = all day
        self.audio_offset = 0.0         # seconds; positive = lights later
        self.brightness = 1.0
        self.volume = 1.0
        self.show_id: str | None = None
        self.show_name = ""
        self.playlist: list[str] = []
        self.playlist_name = ""
        self.playlist_loop = False
        self.playlist_index = 0
        self.gap = 2.0
        self.duration = 0.0
        self.position = 0.0
        self.message = ""
        self.test_frame: np.ndarray | None = None
        self.blackout = False
        self._clock: AudioClock | None = None
        self._frames: np.ndarray | None = None
        self._fps = 40
        self.setup_id = ""          # light setup of the show playing (set by whoever loads shows)
        # Visitor requests: each plays after the current song, then the playlist carries on.
        self.requests: list[dict] = []       # {"show_id", "name", "duration", "visitor", ...}
        self.request_now: dict | None = None # the request that is playing
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="player", daemon=True)
        self._thread.start()

    # ----------------------------------------------------------- commands --
    def play_show(self, show_id: str):
        with self._lock:
            self.playlist, self.playlist_name = [], ""
            self.request_now = None
            self._start(show_id)

    def add_request(self, req: dict):
        """Queue a visitor's song. Starts it straight away when nothing is playing."""
        with self._lock:
            if self.state == "test":
                raise ValueError("The lights are being tested right now")
            self.requests.append(req)
            if self.state == "idle":
                self._advance()

    def play_request(self, req: dict):
        """Play a visitor's song now, cutting off whatever is playing. A playlist carries on after it."""
        with self._lock:
            if self.state == "test":
                raise ValueError("The lights are being tested right now")
            self.requests = []
            self._start(req["show_id"])
            self.request_now = req

    def clear_requests(self):
        with self._lock:
            self.requests = []

    def _advance(self):
        """A song ended: a waiting request goes first, then the playlist continues."""
        while self.requests:
            r = self.requests.pop(0)
            try:
                self._start(r["show_id"])
            except Exception as e:      # deleted show etc.: skip it
                self.message = f"Could not play request: {e}"
                continue
            self.request_now = r
            return
        self.request_now = None
        if self.playlist:
            self.next()
        else:
            self.stop()

    def play_playlist(self, name: str, show_ids: list[str], loop: bool = True, gap: float = 2.0, start_index=0):
        if not show_ids:
            raise ValueError("Playlist is empty")
        with self._lock:
            self.playlist, self.playlist_name, self.playlist_loop, self.gap = list(show_ids), name, loop, gap
            self.playlist_index = start_index % len(show_ids)
            self.request_now = None
            self._start(self.playlist[self.playlist_index])

    def _start(self, show_id: str, at: float = 0.0):
        name, audio, frames, fps = self.load_show(show_id)
        with self._lock:
            self._stop_clock()
            self.show_id, self.show_name, self._frames, self._fps = show_id, name, frames, fps
            self.duration = len(frames) / fps
            self._clock = AudioClock(audio, self.volume, self.audio_device)
            self._clock.start(at)
            self.message = self._clock.error
            self.blackout = False
            self.state = "playing"

    def next(self):
        with self._lock:
            if self.requests:            # skipping ahead plays the next visitor request first
                self._advance()
                return
            self.request_now = None
            if self.playlist:
                self.playlist_index = (self.playlist_index + 1) % len(self.playlist)
                if self.playlist_index == 0 and not self.playlist_loop:
                    self.stop()
                    return
                self._start(self.playlist[self.playlist_index])
            else:
                self.stop()

    def pause(self):
        with self._lock:
            if self.state == "playing" and self._clock:
                self._clock.pause(True)
                self.state = "paused"

    def resume(self):
        with self._lock:
            if self.state == "paused" and self._clock:
                self._clock.pause(False)
                self.state = "playing"

    def seek(self, t: float):
        with self._lock:
            if self._clock and self.state in ("playing", "paused"):
                self._clock.seek(t)

    def stop(self):
        with self._lock:
            self._stop_clock()
            self.state = "idle"
            self.show_id, self.show_name, self.position = None, "", 0.0
            self.playlist = []
            self.requests, self.request_now = [], None    # stopping by hand also clears visitor requests

    def set_test(self, frame: np.ndarray | None):
        """Manual channel values (Setup page). None leaves test mode."""
        with self._lock:
            if frame is None:
                if self.state == "test":
                    self.state = "idle"
                self.test_frame = None
                return
            if self.state in ("playing", "paused"):
                self.stop()
            self.test_frame = frame
            self.state = "test"

    def idle_lit(self, now: datetime | None = None) -> bool:
        """Should the lights be on while no song plays?"""
        if not self.idle_on:
            return False
        if not self.idle_hours:
            return True
        now = now or datetime.now()
        m, (s, e) = now.hour * 60 + now.minute, self.idle_hours
        return s <= m < e if s < e else (m >= s or m < e)    # until before from: past midnight

    def set_volume(self, v: float):
        self.volume = float(np.clip(v, 0, 1))
        if self._clock:
            self._clock.volume = self.volume

    def _stop_clock(self):
        if self._clock:
            self._clock.stop()
            self._clock = None

    # --------------------------------------------------------------- loop --
    def _loop(self):
        nxt = time.monotonic()
        gap_until = None
        while not self._stop.is_set():
            frame = None
            with self._lock:
                n_ch = len(self.outputs._dim_mask)
                if self.state in ("playing", "paused") and self._clock and self._frames is not None:
                    t = self._clock.time()
                    self.position = min(t, self.duration)
                    # the song ends when the music does; the offset only shifts which light frame shows
                    ended = int(t * self._fps) >= len(self._frames) or t >= self.duration > 0
                    idx = min(int(max(0.0, t - self.audio_offset) * self._fps), len(self._frames) - 1)
                    if ended:      # between songs: dark, or all on when the lights stay on
                        frame = np.full(n_ch, 255 if self.idle_lit() else 0, np.uint8)
                        if self.state == "playing":
                            if self.playlist or self.requests:
                                if gap_until is None:
                                    gap_until = time.monotonic() + self.gap
                                elif time.monotonic() >= gap_until:
                                    gap_until = None
                                    self._advance()
                            else:
                                self.stop()
                    else:
                        frame = self._frames[idx]
                elif self.state == "test" and self.test_frame is not None:
                    frame = self.test_frame
                elif self.state == "idle" and self.idle_lit():
                    frame = np.full(n_ch, 255, np.uint8)
                if frame is None or len(frame) != n_ch:
                    frame = np.zeros(n_ch, np.uint8)
                bright = 0.0 if self.blackout else self.brightness
            self.outputs.send(frame, bright)
            if self.on_frame:
                try:
                    self.on_frame(frame, bright)
                except Exception:
                    pass
            nxt += 1 / 40
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                nxt = time.monotonic()

    def status(self) -> dict:
        return {
            "state": self.state, "show_id": self.show_id, "show_name": self.show_name, "setup_id": self.setup_id,
            "position": round(self.position, 2), "duration": round(self.duration, 2),
            "brightness": self.brightness, "volume": self.volume, "blackout": self.blackout,
            "playlist": self.playlist_name, "playlist_index": self.playlist_index,
            "playlist_length": len(self.playlist), "message": self.message,
            "request": bool(self.request_now), "requests_waiting": len(self.requests),
            "offset_ms": round(self.audio_offset * 1000),
            "idle_lit": self.idle_lit(),
        }

    def close(self):
        self._stop.set()
        self._stop_clock()
