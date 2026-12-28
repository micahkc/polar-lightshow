"""Showtimes start and stop the playlist on the show computer's clock."""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lightshow.models import Playlist, ScheduleEntry  # noqa: E402
from lightshow.schedule import Scheduler, active_at, next_start  # noqa: E402


class FakeStore:
    def __init__(self, entries, playlists):
        self.entries, self.playlists = entries, playlists

    def get_schedule(self):
        return self.entries

    def get_playlists(self):
        return self.playlists


class FakePlayer:
    def __init__(self):
        self.state, self.playlist_name, self.calls = "idle", "", []

    def play_playlist(self, name, ids, loop, gap):
        self.state, self.playlist_name = "playing", name
        self.calls.append(("play", name, loop))

    def stop(self):
        self.state, self.playlist_name = "idle", ""
        self.calls.append(("stop",))


PL = [Playlist(id="pl_x", name="Christmas", show_ids=["show_a"])]
# Monday 2026-12-07 is weekday 0
FRI = datetime(2026, 12, 11)


def at(day, hh, mm):
    return day.replace(hour=hh, minute=mm)


def test_window_and_overnight():
    e = ScheduleEntry(playlist_id="pl_x", days=[4], start="17:30", end="01:00")   # Fridays, past midnight
    assert active_at([e], at(FRI, 17, 29)) is None
    assert active_at([e], at(FRI, 17, 30))
    sat = FRI.replace(day=12)
    assert active_at([e], at(sat, 0, 59))           # still Friday's showtime
    assert active_at([e], at(sat, 1, 0)) is None
    assert active_at([e], at(sat, 17, 45)) is None  # Saturday not chosen
    nxt = next_start([e], at(sat, 2, 0))
    assert nxt and nxt[1] == at(FRI.replace(day=18), 17, 30)


def test_starts_stops_and_leaves_manual_control_alone():
    now = [at(FRI, 17, 0)]
    e = ScheduleEntry(playlist_id="pl_x", days=[4], start="17:30", end="22:00")
    p = FakePlayer()
    s = Scheduler(FakeStore([e], PL), p, clock=lambda: now[0])
    s.tick()
    assert p.calls == []
    now[0] = at(FRI, 17, 30); s.tick()
    assert p.calls == [("play", "Christmas", True)]      # loops for the whole showtime
    # stopped by hand mid-show: the schedule doesn't restart it
    p.stop(); p.calls.clear()
    now[0] = at(FRI, 18, 0); s.tick()
    assert p.calls == []
    # restarted by hand, then the end time stops it
    p.play_playlist("Christmas", ["show_a"], True, 2); p.calls.clear()
    now[0] = at(FRI, 22, 0); s.tick()
    assert p.calls == [("stop",)]


def test_something_else_playing_at_end_is_not_stopped():
    now = [at(FRI, 17, 30)]
    e = ScheduleEntry(playlist_id="pl_x", days=[4], start="17:30", end="22:00")
    p = FakePlayer()
    s = Scheduler(FakeStore([e], PL), p, clock=lambda: now[0])
    s.tick()
    p.play_playlist("My test show", ["show_b"], False, 2); p.calls.clear()
    now[0] = at(FRI, 22, 1); s.tick()
    assert p.calls == []


def test_restart_mid_showtime_starts_the_show():
    e = ScheduleEntry(playlist_id="pl_x", days=list(range(7)), start="17:30", end="22:00")
    p = FakePlayer()
    Scheduler(FakeStore([e], PL), p, clock=lambda: at(FRI, 20, 15)).tick()
    assert p.calls == [("play", "Christmas", True)]


def test_disabled_or_empty_playlist_does_nothing():
    p = FakePlayer()
    empty = [Playlist(id="pl_x", name="Empty", show_ids=[])]
    s = Scheduler(FakeStore([ScheduleEntry(playlist_id="pl_x", start="00:00", end="23:59")], empty), p,
                  clock=lambda: at(FRI, 12, 0))
    s.tick()
    assert p.calls == [] and "empty" in s.message
    s2 = Scheduler(FakeStore([ScheduleEntry(playlist_id="pl_x", enabled=False, start="00:00", end="23:59")], PL), p,
                   clock=lambda: at(FRI, 12, 0))
    s2.tick()
    assert p.calls == []


def test_schedule_api(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTSHOW_DATA", str(tmp_path / "data"))
    from fastapi.testclient import TestClient
    from lightshow.api import app
    with TestClient(app) as c:
        r = c.put("/api/schedule", json=[{"playlist_id": "nope", "days": [0, 6], "start": "18:00", "end": "23:00"}])
        assert r.status_code == 200
        j = c.get("/api/schedule").json()
        assert j["entries"][0]["days"] == [0, 6] and "now" in j["status"]
        assert c.put("/api/schedule", json=[{"start": "24:00"}]).status_code == 422
