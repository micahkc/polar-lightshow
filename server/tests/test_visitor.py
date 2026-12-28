"""Visitor song requests: the separate visitor page, its rules, and the player's request queue."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_song import make  # noqa: E402


@pytest.fixture(scope="module")
def song(tmp_path_factory):
    p = tmp_path_factory.mktemp("song") / "song.wav"
    make(str(p), duration=90)
    return p


@pytest.fixture()
def env(tmp_path, monkeypatch, song):
    monkeypatch.setenv("LIGHTSHOW_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("LIGHTSHOW_VISITOR_PORT", raising=False)
    from fastapi.testclient import TestClient
    from lightshow import visitor
    from lightshow.api import S, app
    visitor.forget_show_cache()
    visitor._last_request.clear()
    with TestClient(app) as owner:
        ids = []
        for name in ("Jingle", "Carol", "Sleigh"):
            with open(song, "rb") as f:
                ids.append(owner.post("/api/shows", files={"file": ("s.wav", f, "audio/wav")}, data={"name": name}).json()["id"])
        vis = TestClient(visitor.app)
        yield owner, vis, ids, S
        S.player.stop()
        t = time.time()       # let the background song analysis finish before the app shuts down
        while any(v == "running" for v in S.analyzing.values()) and time.time() - t < 120:
            time.sleep(0.2)


def ask(vis, show_id, code, who):
    return vis.post("/api/request", json={"show_id": show_id, "k": code}, headers={"X-Visitor": who})


def test_visitor_page_only_has_the_request_api(env):
    owner, vis, ids, S = env
    assert "Pick a song" in vis.get("/").text
    for path in ("/api/shows", "/api/setup", "/api/visitor", "/api/system", "/docs", "/openapi.json", "/assets/x.js"):
        assert vis.get(path).status_code == 404, path
    assert vis.post("/api/player/play", json={"show_id": ids[0]}).status_code in (404, 405)
    assert vis.post("/api/app/update").status_code in (404, 405)


def test_requests_follow_the_rules(env):
    owner, vis, ids, S = env
    info = owner.get("/api/visitor").json()
    code = info["settings"]["code"]
    assert len(code) == 6 and info["settings"]["enabled"] is False

    # without the code from the sign: no songs, no playing
    st = vis.get("/api/state").json()
    assert st["code_ok"] is False and st["shows"] == []
    assert ask(vis, ids[0], "WRONG1", "visitor-aaaa").status_code == 403
    # turned off
    assert ask(vis, ids[0], code, "visitor-aaaa").status_code == 409

    vs = {**info["settings"], "enabled": True, "when": "always", "station": "88.1 FM", "show_ids": ids[:2]}
    owner.put("/api/visitor", json=vs)
    st = vis.get(f"/api/state?k={code.lower()}").json()
    assert st["open"] and st["code_ok"] and st["station"] == "88.1 FM"
    assert [s["name"] for s in st["shows"]] == ["Jingle", "Carol"]          # only the chosen shows
    assert ask(vis, ids[2], code, "visitor-aaaa").status_code == 404           # not one of them

    # the pick starts straight away
    r = ask(vis, ids[0], code, "visitor-aaaa")
    assert r.status_code == 200 and r.json()["you"]["position"] == 0
    assert S.player.state == "playing" and S.player.show_id == ids[0] and S.player.status()["request"]
    # a newer pick cuts it off, also from the same visitor (no waiting by default)
    assert ask(vis, ids[1], code, "visitor-bbbb").status_code == 200
    assert S.player.show_id == ids[1] and S.player.request_now["visitor"] == "v:visitor-bbbb"
    assert ask(vis, ids[0], code, "visitor-bbbb").status_code == 200
    assert S.player.show_id == ids[0]
    st = vis.get(f"/api/state?k={code}", headers={"X-Visitor": "visitor-aaaa"}).json()
    assert st["you"] is None and st["now"]["request"]

    # optional wait between picks
    owner.put("/api/visitor", json={**vs, "cooldown_minutes": 5})
    r = ask(vis, ids[1], code, "visitor-bbbb")
    assert r.status_code == 429 and "another song" in r.json()["detail"]
    assert vis.get(f"/api/state?k={code}", headers={"X-Visitor": "visitor-bbbb"}).json()["cooldown"] > 0
    assert ask(vis, ids[1], code, "visitor-cccc").status_code == 200       # others can still pick

    # stopping by hand clears the requests
    owner.post("/api/player/stop")
    assert S.player.state == "idle" and S.player.requests == []

    # a new code locks out the old sign
    new = owner.post("/api/visitor/new-code").json()["settings"]["code"]
    assert new != code and ask(vis, ids[0], code, "visitor-eeee").status_code == 403


def test_only_during_showtimes(env):
    owner, vis, ids, S = env
    info = owner.get("/api/visitor").json()
    owner.put("/api/visitor", json={**info["settings"], "enabled": True, "when": "showtimes"})
    st = vis.get(f"/api/state?k={info['settings']['code']}").json()
    assert not st["open"] and st["closed_message"]
    assert ask(vis, ids[0], info["settings"]["code"], "visitor-aaaa").status_code == 409
    # testing lights closes requests too
    owner.put("/api/visitor", json={**info["settings"], "enabled": True, "when": "always"})
    S.player.set_test(None)
    owner.post("/api/player/test", json={"values": {}})
    assert not vis.get(f"/api/state?k={info['settings']['code']}").json()["open"]
    owner.post("/api/player/test", json={})


def test_playlist_carries_on_after_a_request(env):
    owner, vis, ids, S = env
    p = S.player
    p.play_playlist("Showtime", ids[:2], loop=True)
    assert p.show_id == ids[0] and p.playlist_index == 0
    p.play_request({"show_id": ids[2], "name": "Sleigh", "duration": 12, "visitor": "v:x"})
    assert p.show_id == ids[2] and p.request_now        # cuts off the playlist's song
    with p._lock:
        p._advance()                                 # request ends: the playlist continues where it was
    assert p.show_id == ids[1] and p.playlist_index == 1 and p.request_now is None and p.playlist_name == "Showtime"
    p.stop()


def test_ai_job_survives_leaving_the_page(env, monkeypatch):
    """The editor can pick up a running AI job after coming back, and the chat is kept on the server."""
    import threading
    from lightshow import api as api_mod
    owner, vis, ids, S = env
    sid = ids[0]
    t = time.time()
    while S.store.get_analysis(sid) is None and time.time() - t < 120:
        time.sleep(0.2)
    go = threading.Event()

    def fake_designer(show, setup, a, message, mode, logf, settings, sel=None, usage=None, inspiration=""):
        logf("thinking")
        go.wait(10)
        return show, "Made the chorus red."
    monkeypatch.setattr(api_mod.ai, "run_designer", fake_designer)

    j = owner.post(f"/api/shows/{sid}/chat", json={"message": "make the chorus red"}).json()
    assert j["status"] == "running"
    # leaving and coming back: the running job is found, and a second one is refused
    assert owner.get(f"/api/shows/{sid}/job").json()["id"] == j["id"]
    assert owner.post(f"/api/shows/{sid}/chat", json={"message": "again"}).status_code == 409
    assert owner.get(f"/api/shows/{ids[1]}/job").json() is None
    go.set()
    t = time.time()
    while owner.get(f"/api/jobs/{j['id']}").json()["status"] == "running" and time.time() - t < 10:
        time.sleep(0.1)
    assert owner.get(f"/api/shows/{sid}/job").json()["status"] == "done"
    chat = owner.get(f"/api/shows/{sid}/chat").json()
    assert [(m["role"], m["text"]) for m in chat] == [("user", "make the chorus red"), ("ai", "Made the chorus red.")]
    assert owner.delete(f"/api/shows/{sid}/chat").json() == [] and owner.get(f"/api/shows/{sid}/chat").json() == []
    assert owner.get("/api/shows/show_nope/chat").status_code == 404


def test_lights_timing_offset(env):
    """The Remote page's timing slider: live while dragging, saved to the setup on release."""
    owner, vis, ids, S = env
    r = owner.post("/api/player/offset", json={"value": -120, "save": False}).json()
    assert r["offset_ms"] == -120 and S.player.audio_offset == -0.12
    assert owner.get("/api/setup").json()["audio_offset_ms"] == 0          # not saved yet
    owner.post("/api/player/offset", json={"value": -150, "save": True})
    assert owner.get("/api/setup").json()["audio_offset_ms"] == -150
    assert owner.post("/api/player/offset", json={"value": 99999, "save": False}).json()["offset_ms"] == 2000
    owner.post("/api/player/offset", json={"value": 0, "save": True})




def test_idle_lights_on(env):
    """With idle_mode "on" the player sends full brightness while nothing plays."""
    import numpy as np
    owner, _vis, _ids, S = env
    got, old = [], S.player.on_frame
    S.player.on_frame = lambda f, b: got.append(np.array(f))
    try:
        S.player.stop()
        setup = owner.get("/api/setup").json()
        for mode, want in (("on", 255), ("off", 0)):
            setup["idle_mode"] = mode
            assert owner.put("/api/setup", json=setup).status_code == 200
            time.sleep(0.1); got.clear(); time.sleep(0.3)
            assert got and all(f.size and f.min() == want and f.max() == want for f in got[-3:]), mode
    finally:
        S.player.on_frame = old


def test_lights_on_hours():
    from datetime import datetime
    from lightshow.player import Player
    p = Player.__new__(Player)
    p.idle_on, p.idle_hours = True, (16 * 60 + 30, 23 * 60)
    at = lambda h, m: datetime(2026, 12, 16, h, m)
    assert p.idle_lit(at(16, 30)) and p.idle_lit(at(22, 59))
    assert not p.idle_lit(at(23, 0)) and not p.idle_lit(at(3, 0)) and not p.idle_lit(at(16, 29))
    p.idle_hours = (22 * 60, 2 * 60)                  # past midnight
    assert p.idle_lit(at(1, 0)) and not p.idle_lit(at(12, 0))
    p.idle_hours = None
    assert p.idle_lit(at(12, 0))
    p.idle_on = False
    assert not p.idle_lit(at(17, 0))


def test_request_hours():
    from datetime import datetime
    from lightshow import visitor
    from lightshow.player import Player
    p = Player.__new__(Player); p.state = "idle"
    visitor.V.player = p
    vs = visitor.VisitorSettings(enabled=True, when="hours", open_from="17:30", open_until="23:00")
    at = lambda h, m: datetime(2026, 12, 16, h, m)
    assert visitor.open_state(vs, at(17, 30))[0] and visitor.open_state(vs, at(22, 59))[0]
    ok, msg = visitor.open_state(vs, at(23, 0))
    assert not ok and "5:30" in msg
    assert not visitor.open_state(vs, at(12, 0))[0]


def test_clock_keeps_running_after_the_music():
    """The song must be able to end even when the audio device asks for data after the last sample."""
    import numpy as np
    from lightshow.player import AUDIO_SR, AudioClock
    c = AudioClock(None)
    c.samples = np.zeros((AUDIO_SR, 2), np.int16); c.length = AUDIO_SR      # a 1 s song
    c.device, c.latency = object(), 0.06
    g = c._gen(); next(g)
    for _ in range(40):                       # 40 x 50 ms callbacks = 2 s
        g.send(AUDIO_SR // 20)
    assert c.time() > 1.5
