import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_song import make  # noqa: E402

from lightshow.models import Controller, Prop, Setup  # noqa: E402
from lightshow.outputs import OutputManager, parse_escapes  # noqa: E402
from lightshow.render import relay_states  # noqa: E402


@pytest.fixture(scope="module")
def song(tmp_path_factory):
    p = tmp_path_factory.mktemp("song") / "song.wav"
    make(str(p), duration=40)
    return p


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTSHOW_DATA", str(tmp_path / "data"))
    from fastapi.testclient import TestClient
    from lightshow.api import app
    with TestClient(app) as c:
        yield c


def wait(fn, timeout=60):
    t = time.time()
    while time.time() - t < timeout:
        r = fn()
        if r:
            return r
        time.sleep(0.2)
    raise TimeoutError


def test_escapes():
    assert parse_escapes("~!") == b"~!"
    assert parse_escapes(r"\xFF\x00") == b"\xff\x00"
    assert parse_escapes("") == b""


def test_relay_min_hold():
    lvl = np.array([0, 1, 0, 1, 0, 0, 0, 0, 0, 1, 1, 1], float)
    s = relay_states(lvl, 0.5, 3)
    # cannot switch again within 3 frames of the last switch
    changes = np.flatnonzero(np.diff(np.r_[0, s]))
    assert all(b - a >= 3 for a, b in zip(changes, changes[1:]))


def test_full_flow(client, song):
    setup = client.get("/api/setup").json()
    assert setup["controllers"][0]["baud"] == 115200

    with open(song, "rb") as f:
        r = client.post("/api/shows", files={"file": ("song.wav", f, "audio/wav")}, data={"name": "Test"})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]

    a = wait(lambda: (lambda j: j if j.get("status") == "ready" else None)(
        client.get(f"/api/shows/{sid}/analysis").json()))
    assert 100 < a["tempo"] < 140 and len(a["sections"]) >= 2

    job = client.post(f"/api/shows/{sid}/autodesign", json={"mode": "rules", "palette": ["#ff0000", "#00ff00"]}).json()
    job = wait(lambda: (lambda j: j if j["status"] != "running" else None)(client.get(f"/api/jobs/{job['id']}").json()))
    assert job["status"] == "done", job
    show = client.get(f"/api/shows/{sid}").json()
    assert len(show["effects"]) > 3

    fr = client.get(f"/api/shows/{sid}/frames").content
    assert fr[:4] == b"LSF1"
    n, c = np.frombuffer(fr[6:14], "<u4")
    assert c == 14 and n == int(np.ceil(show["duration"] * 40))

    # edit + undo
    show["effects"] = show["effects"][:1]
    client.put(f"/api/shows/{sid}", json=show)
    assert len(client.get(f"/api/shows/{sid}").json()["effects"]) == 1
    assert len(client.post(f"/api/shows/{sid}/undo").json()["effects"]) > 3

    # AI without a key gives a clear error
    job = client.post(f"/api/shows/{sid}/chat", json={"message": "more red"}).json()
    job = wait(lambda: (lambda j: j if j["status"] != "running" else None)(client.get(f"/api/jobs/{job['id']}").json()))
    assert job["status"] == "error" and "API key" in job["error"]

    # playback (silent if no audio device) advances
    st = client.post("/api/player/play", json={"show_id": sid}).json()
    assert st["state"] == "playing"
    time.sleep(0.6)
    assert client.get("/api/player").json()["position"] > 0.2
    client.post("/api/player/stop")

    st = client.post("/api/player/test", json={"values": {"strip1": [255, 0, 0]}}).json()
    assert st["state"] == "test"
    client.post("/api/player/test", json={})
    assert client.get("/api/player").json()["state"] == "idle"


@pytest.mark.skipif(os.name == "nt", reason="pty is POSIX only")
def test_vixen_serial_bytes():
    """The Mega should receive exactly: header + channel bytes (mapped by start channel)."""
    import tty
    master, slave = os.openpty()
    tty.setraw(master)
    port = os.ttyname(slave)
    setup = Setup(controllers=[Controller(id="m", port=port, baud=115200, channels=6, header="~!")],
                  props=[Prop(id="s", name="S", kind="rgb", controller="m", start_channel=2),
                         Prop(id="r", name="R", kind="relay", controller="m", start_channel=6, invert=True)])
    om = OutputManager()
    om.apply_setup(setup)
    om.send(np.array([10, 20, 30, 255], np.uint8))
    deadline = time.time() + 6
    buf = b""
    while time.time() < deadline and buf.count(b"~!") < 3:
        try:
            buf += os.read(master, 4096)
        except BlockingIOError:
            pass
        time.sleep(0.05)
    om.close()
    frames = [f for f in buf.split(b"~!") if len(f) == 6]
    assert frames, buf[:50]
    assert frames[-1] == bytes([0, 10, 20, 30, 0, 0])  # relay inverted: on -> 0


def test_ai_agent_tool_loop(monkeypatch, song):
    """Fake OpenAI client: checks the tool plumbing (overview -> add_effects -> finish)."""
    import json as _json
    from types import SimpleNamespace as NS

    import openai
    from lightshow import ai
    from lightshow.analysis import analyze
    from lightshow.models import Show

    a = analyze(song)
    script = [
        [("get_song_overview", {})],
        [("add_effects", {"effects": [
            {"type": "pulse", "targets": ["all_relays"], "section": 0, "params": {"trigger": "beat", "pattern": "sequence"}},
            {"type": "fade", "targets": ["Strip 1", "strip2"], "start": 0, "end": 10.03, "params": {}},
            {"type": "bogus", "targets": ["all"], "start": 0, "end": 5, "params": {}}]})],
        [("finish", {"summary": "Relay chase plus fades."})],
    ]
    calls = iter(script)

    class FakeCompletions:
        def create(self, **kw):
            assert kw["tools"]
            tcs = [NS(id=f"c{i}", function=NS(name=n, arguments=_json.dumps(args)))
                   for i, (n, args) in enumerate(next(calls))]
            msg = NS(tool_calls=tcs, content=None,
                     model_dump=lambda **k: {"role": "assistant", "tool_calls": []})
            return NS(choices=[NS(message=msg)])

    class FakeClient:
        def __init__(self, **kw):
            self.chat = NS(completions=FakeCompletions())

    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    show = Show(name="x", duration=a["duration"])
    logs = []
    out, summary = ai.run_designer(show, Setup.example(), a, "festive", "design", logs.append,
                                   {"openai_api_key": "test"})
    assert summary == "Relay chase plus fades."
    assert len(out.effects) == 2
    relay = out.effects[0]
    assert relay.targets == [f"relay{i}" for i in range(1, 9)]
    assert relay.start == a["sections"][0]["start"]
    assert out.effects[1].targets == ["strip1", "strip2"]
    assert any("rejected" in l for l in logs)


def test_ai_sees_layout_and_selection(monkeypatch, song):
    """The AI prompt includes spatial layout, design principles and the highlighted range."""
    import json as _json
    from types import SimpleNamespace as NS

    import openai
    from lightshow import ai
    from lightshow.analysis import analyze
    from lightshow.models import Show

    a = analyze(song)
    seen = {}

    class FakeCompletions:
        def create(self, **kw):
            seen["messages"] = kw["messages"]
            tc = NS(id="c0", function=NS(name="finish", arguments=_json.dumps({"summary": "ok"})))
            msg = NS(tool_calls=[tc], content=None, model_dump=lambda **k: {"role": "assistant"})
            return NS(choices=[NS(message=msg)])

    monkeypatch.setattr(openai, "OpenAI", lambda **kw: NS(chat=NS(completions=FakeCompletions())))
    ai.run_designer(Show(name="x", duration=a["duration"]), Setup.example(), a, "make this red", "edit",
                    lambda m: None, {"openai_api_key": "t"}, selection=(10.0, 14.5))
    system, user = seen["messages"][0]["content"], seen["messages"][1]["content"]
    assert "Dynamic range" in system and "on/off" in system
    assert "10.00s-14.50s" in user
    hw = _json.loads(user.split("Hardware:\n", 1)[1])
    assert hw["groups"]["basic_left_to_right"][0] == "relay1"
    assert hw["props"][0]["position"] == "top center"


def test_songs_are_converted_for_browsers(client, song):
    """Uploads (and older shows that still play the raw upload) get a 44.1 kHz CBR MP3:
    Firefox goes silent after seeking in some MP3s while the playhead keeps moving."""
    import shutil as sh
    import subprocess
    if not sh.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    with open(song, "rb") as f:
        sid = client.post("/api/shows", files={"file": ("song.wav", f, "audio/wav")}, data={"name": "T"}).json()["id"]
    show = client.get(f"/api/shows/{sid}").json()
    assert show["song_file"] == "song.mp3"

    # an older show pointing at the original upload is switched over on first play
    show["song_file"] = "upload.wav"
    from lightshow.api import S
    from lightshow.models import Show
    S.store.save_show(Show(**show), snapshot=False)
    (S.store.show_dir(sid) / "song.mp3").unlink()
    r = client.get(f"/api/shows/{sid}/audio")
    assert r.status_code == 200 and r.content[:3] in (b"ID3", b"\xff\xfb")
    assert client.get(f"/api/shows/{sid}").json()["song_file"] == "song.mp3"
    info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate", "-of", "csv=p=0",
                           str(S.store.show_dir(sid) / "song.mp3")], capture_output=True, text=True).stdout.strip()
    assert info == "44100"

    # the editor's stale copy can't point it back at the old file
    show["name"] = "renamed"
    assert client.put(f"/api/shows/{sid}", json=show).json()["song_file"] == "song.mp3"


def test_alternate_setups(client):
    base = client.get("/api/setup").json()
    base["controllers"][0]["port"] = "/dev/ttyMINE"
    base["audio_device"] = "jack"
    client.put("/api/setup", json=base)
    lst = client.get("/api/setups").json()
    assert lst["active"] == "main" and [s["name"] for s in lst["setups"]] == ["Main setup"]
    r = client.post("/api/setups", json={"name": "Small yard", "copy_from": "main"}).json()
    alt = r["created"]
    assert len(r["setups"]) == 2 and r["setups"][1]["lights"] == len(base["props"])
    # switch, change the alternate, switch back: each keeps its own lights, the computer keeps its port
    r = client.post(f"/api/setups/{alt}/activate").json()
    assert r["active"] == alt and r["setup"]["controllers"][0]["port"] == "/dev/ttyMINE"
    s = client.get("/api/setup").json()
    s["props"] = s["props"][:1]
    s["controllers"][0]["port"] = "/dev/ttyNEW"
    client.put("/api/setup", json=s)
    assert client.post("/api/setups", json={"name": "x", "copy_from": "nope"}).status_code == 404
    assert client.delete(f"/api/setups/{alt}").status_code == 400          # in use
    r = client.post("/api/setups/main/activate").json()
    assert len(r["setup"]["props"]) == len(base["props"])
    assert r["setup"]["controllers"][0]["port"] == "/dev/ttyNEW" and r["setup"]["audio_device"] == "jack"
    assert {x["id"]: x["lights"] for x in r["setups"]}[alt] == 1
    client.patch(f"/api/setups/{alt}", json={"name": "Porch only"})
    r = client.delete(f"/api/setups/{alt}").json()
    assert [x["name"] for x in r["setups"]] == ["Main setup"]
    assert client.post("/api/setups/../activate").status_code in (404, 405)


def test_show_keeps_its_setup(client, song):
    with open(song, "rb") as f:
        sh = client.post("/api/shows", files={"file": ("s.wav", f, "audio/wav")}).json()
    assert sh["setup_id"] == "main"
    alt = client.post("/api/setups", json={"name": "Big", "copy_from": "main"}).json()["created"]
    client.post(f"/api/setups/{alt}/activate")
    s = client.get("/api/setup").json()
    s["props"] = s["props"] + [dict(s["props"][0], id="extra", name="Extra", start_channel=30)]
    client.put("/api/setup", json=s)
    # the old show still renders with the main setup's lights; a new show gets the setup in use
    n_main = len(client.get("/api/setups/main").json()["props"])
    show = client.get(f"/api/shows/{sh['id']}").json()
    assert (show.get("setup_id") or "main") == "main"
    assert client.delete("/api/setups/main").status_code == 400           # used by a show
    show["setup_id"] = alt
    client.put(f"/api/shows/{sh['id']}", json=show)
    assert {x["id"]: x["setup_id"] for x in client.get("/api/shows").json()}[sh["id"]] == alt
    assert n_main == len(s["props"]) - 1
    # a packed show carries its setup; receiving it on a computer without that setup adds it
    from lightshow import transfer
    from lightshow.api import S
    from lightshow.store import Store
    data = transfer.pack_show(S.store, sh["id"])
    other = Store(S.store.root.parent / "other")
    got = transfer.unpack_show(other, data)
    assert got.setup_id == alt and alt in other.setup_names()
    assert len(other.setup_for_show(got).props) == len(s["props"])


def test_quick_design_only_selection(client, song):
    with open(song, "rb") as f:
        sh = client.post("/api/shows", files={"file": ("s.wav", f, "audio/wav")}).json()
    wait(lambda: (lambda j: j if j.get("status") == "ready" else None)(client.get(f"/api/shows/{sh['id']}/analysis").json()))
    show = client.get(f"/api/shows/{sh['id']}").json()
    pid = client.get("/api/setup").json()["props"][0]["id"]
    show["effects"] = [{"type": "on", "targets": [pid], "start": 0, "end": show["duration"]}]
    client.put(f"/api/shows/{sh['id']}", json=show)
    job = client.post(f"/api/shows/{sh['id']}/autodesign", json={"mode": "rules", "selection": [10, 25]}).json()
    job = wait(lambda: (lambda j: j if j["status"] != "running" else None)(client.get(f"/api/jobs/{job['id']}").json()))
    assert job["status"] == "done", job
    assert "0:10–0:25" in job["result"]["summary"]
    effs = client.get(f"/api/shows/{sh['id']}").json()["effects"]
    outside = sorted((e["start"], e["end"]) for e in effs if e["type"] == "on" and e["targets"] == [pid] and (e["end"] <= 10 or e["start"] >= 25))
    assert outside[0] == (0, 10) and outside[-1][0] == 25
    assert all(10 - 1e-6 <= e["start"] and e["end"] <= 25 + 1e-6 for e in effs if not (e["end"] <= 10 or e["start"] >= 25))
    assert len(effs) > 2
