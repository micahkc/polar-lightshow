"""Showtimes: start a playlist at a set time on chosen days, and stop it at the end time.

Uses the clock of the computer the server runs on (the show computer). It only acts when a
showtime begins or ends, so stopping or changing the show by hand in between is left alone.
If the computer starts (or the server restarts) in the middle of a showtime, the show starts.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from .models import ScheduleEntry

log = logging.getLogger("lightshow")
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _minutes(hhmm: str) -> int:
    h, m = hhmm.strip().split(":")[:2]
    return (int(h) % 24) * 60 + int(m) % 60


def window(e: ScheduleEntry, day: datetime) -> tuple[datetime, datetime]:
    """The showtime that begins on this calendar day."""
    base = day.replace(hour=0, minute=0, second=0, microsecond=0)
    s, t = _minutes(e.start), _minutes(e.end)
    start = base + timedelta(minutes=s)
    end = base + timedelta(minutes=t if t > s else t + 24 * 60)   # end <= start: past midnight
    return start, end


def active_at(entries: list[ScheduleEntry], now: datetime) -> tuple[ScheduleEntry, datetime, datetime] | None:
    for e in entries:
        if not e.enabled or not e.playlist_id:
            continue
        for back in (0, 1):                       # today's showtime, or yesterday's running past midnight
            day = now - timedelta(days=back)
            if day.weekday() not in e.days:
                continue
            start, end = window(e, day)
            if start <= now < end:
                return e, start, end
    return None


def next_start(entries: list[ScheduleEntry], now: datetime) -> tuple[ScheduleEntry, datetime] | None:
    best = None
    for e in entries:
        if not e.enabled or not e.playlist_id:
            continue
        for ahead in range(8):
            day = now + timedelta(days=ahead)
            if day.weekday() in e.days:
                start, _ = window(e, day)
                if start > now and (best is None or start < best[1]):
                    best = (e, start)
                    break
    return best


class Scheduler:
    def __init__(self, store, player, clock=datetime.now):
        self.store, self.player, self.clock = store, player, clock
        self.current: tuple[str, datetime] | None = None   # (entry id, start) of the showtime we are in
        self.started_playlist = ""                          # what we started, so we only stop our own show
        self.message = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="schedule", daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:                # never let the schedule thread die
                log.exception("schedule")
                self.message = f"Schedule error: {e}"
            self._stop.wait(5)

    def _ours_playing(self) -> bool:
        p = self.player
        return bool(self.started_playlist) and p.state in ("playing", "paused") and p.playlist_name == self.started_playlist

    def tick(self):
        now = self.clock()
        entries = self.store.get_schedule()
        act = active_at(entries, now)
        key = (act[0].id, act[1]) if act else None
        if key == self.current:
            return
        # a showtime ended (or a different one began): stop the show we started
        if self.current and self._ours_playing():
            self.player.stop()
            self.message = f"Stopped at {now:%H:%M} (end of showtime)"
        self.started_playlist = ""
        self.current = key
        if not act:
            return
        e = act[0]
        if self.player.state == "test":
            self.message = "Showtime began during a light test: not started"
            return
        pl = next((p for p in self.store.get_playlists() if p.id == e.playlist_id), None)
        if not pl or not pl.show_ids:
            self.message = "Showtime began, but its playlist is missing or empty"
            return
        try:
            self.player.play_playlist(pl.name, pl.show_ids, True, pl.gap_seconds)   # loops until the end time
            self.started_playlist = pl.name
            self.message = f"Started “{pl.name}” at {now:%H:%M}"
            log.info("schedule: started %s", pl.name)
        except Exception as ex:
            self.message = f"Could not start “{pl.name}”: {ex}"

    def status(self) -> dict:
        now = self.clock()
        entries = self.store.get_schedule()
        names = {p.id: p.name for p in self.store.get_playlists()}
        act = active_at(entries, now)
        nxt = next_start(entries, now)
        return {
            "now": now.strftime("%a %H:%M"),
            "active": {"playlist": names.get(act[0].playlist_id, "?"), "until": act[2].strftime("%H:%M")} if act else None,
            "next": {"playlist": names.get(nxt[0].playlist_id, "?"),
                     "at": nxt[1].strftime("%a %H:%M") if (nxt[1].date() - now.date()).days else nxt[1].strftime("today %H:%M")} if nxt else None,
            "message": self.message,
        }
