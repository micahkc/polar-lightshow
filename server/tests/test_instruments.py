"""Instruments: hits and phrases from separated tracks, instrument triggers / gating in effects,
"follow" and "only_when" in plans, and what the AI is told."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lightshow import analysis as an  # noqa: E402
from lightshow import choreo, instruments  # noqa: E402
from lightshow.effects import Music, render_effect  # noqa: E402
from lightshow.models import Controller, Prop, Setup, Show  # noqa: E402

SR = instruments.SR


def _burst(n, t, f, length, amp, sr=SR, noise=False):
    y = np.zeros(n, np.float32)
    i = int(t * sr)
    k = np.arange(int(length * sr))
    env = np.exp(-k / (0.25 * length * sr))
    sig = np.random.default_rng(int(t * 1000)).standard_normal(len(k)) if noise else np.sin(2 * np.pi * f * k / sr)
    y[i:i + len(k)] += (amp * env * sig)[: n - i]
    return y


def fake_stems(duration=20.0):
    n = int(duration * SR)
    kicks = np.arange(1.0, 17.0, 1.0)            # every second (120 bpm: beats 1 and 3)
    snares = kicks + 0.5
    drums = np.zeros(n, np.float32)
    for t in kicks:
        drums += _burst(n, t, 60, 0.25, 0.9)
    for t in snares:
        drums += _burst(n, t, 0, 0.15, 0.5, noise=True)
    vocals = np.zeros(n, np.float32)
    lines = [(2.0, 5.0), (6.0, 9.0), (12.0, 15.0)]
    for s, e in lines:                            # sung lines: notes every half second
        for t in np.arange(s, e, 0.5):
            vocals += _burst(n, t, 440, 0.5, 0.4)
    quiet = np.random.default_rng(1).standard_normal(n).astype(np.float32) * 1e-4   # bleed only
    mix = drums + vocals
    return {"drums": drums, "bass": quiet, "vocals": vocals, "piano": quiet, "guitar": quiet, "melody": quiet,
            "mix": mix}, kicks, snares, lines


def test_features_find_hits_and_phrases():
    stems, kicks, snares, lines = fake_stems()
    f = instruments.features(stems, 20.0)
    assert {"kick", "snare", "vocals"} <= set(f["hits"])
    for name in ("piano", "guitar", "bass"):            # only bleed: left out
        assert name not in f["phrases"] and name not in f["hits"]
    k = np.array(f["hits"]["kick"])
    assert sum(np.abs(k - t).min() < 0.06 for t in kicks) >= len(kicks) - 2
    s = np.array(f["hits"]["snare"])
    assert sum(np.abs(s - t).min() < 0.06 for t in snares) >= len(snares) - 3
    found = f["phrases"]["vocals"]
    assert len(found) == 3
    for (a, b), (s0, e0) in zip(found, lines):
        assert abs(a - s0) < 0.3 and abs(b - e0) < 0.8
    assert len(f["env"]["vocals"]) == int(20 * f["envelope_rate"])
    import json
    json.dumps(f)                                          # plain numbers only


def _analysis_with(ins):
    beats = list(np.arange(0, 20, 0.5))
    return {"duration": 20.0, "tempo": 120, "beats": beats, "downbeats": beats[::4], "onsets": [], "accents": [],
            "songs": [{"index": 0, "start": 0, "end": 20, "tempo": 120}],
            "sections": [{"index": 0, "start": 0, "end": 10, "label": "verse", "level": "medium", "group": "A",
                          "song": 0, "bars": 5, "energy": 0.5, "energy_change": 0.5},
                         {"index": 1, "start": 10, "end": 20, "label": "chorus", "level": "high", "group": "B",
                          "song": 0, "bars": 5, "energy": 0.8, "energy_change": 0.3}],
            "envelope_rate": 20, "energy": [0.5] * 400, "low": [0.5] * 400, "mid": [0.5] * 400, "high": [0.5] * 400,
            "instruments": ins}


INS = {"version": 1, "present": ["kick", "vocals"], "hits": {"kick": [1.0, 2.0, 3.0], "vocals": [2.5, 7.0]},
       "phrases": {"drums": [[0.5, 4.0]], "vocals": [[2.0, 4.0], [6.0, 8.0]]},
       "envelope_rate": 20, "env": {"vocals": [0.0] * 40 + [0.9] * 40 + [0.0] * 320}}


def test_effects_use_instruments():
    a = _analysis_with(INS)
    m = Music(a, 20)
    t = np.arange(0, 10, 0.025)
    # pulse on the kick: lit right after each kick only
    out = render_effect("pulse", t, 0, 10, 1, {"trigger": "kick", "hold": 0.1, "decay": 0.01}, ["#ffffff"], m, "e1")
    lit = t[out[:, 0, 0] > 0.5]
    assert all(min(abs(x - k) for k in (1.0, 2.0, 3.0)) < 0.15 for x in lit) and len(lit) > 0
    # only while the vocals play
    out = render_effect("solid", t, 0, 10, 1, {"only_when": "vocals"}, ["#ffffff"], m, "e2")
    on = out[:, 0, 0] > 0.5
    assert on[(t > 2.2) & (t < 3.8)].all() and on[(t > 6.2) & (t < 7.8)].all()
    assert not on[(t > 4.3) & (t < 5.7)].any() and not on[t < 1.8].any()
    # audio effect following the singer's loudness
    out = render_effect("audio", t, 0, 10, 1, {"band": "vocals", "floor": 0}, ["#ffffff"], m, "e3")
    assert out[(t > 2.2) & (t < 3.8), 0].max() > 0.5 and out[(t > 5) & (t < 9), 0].max() < 0.2
    # songs without instrument data: an instrument trigger falls back, nothing breaks
    plain = Music({k: v for k, v in a.items() if k != "instruments"}, 20)
    out = render_effect("pulse", t, 0, 10, 1, {"trigger": "snare", "only_when": "vocals"}, ["#ffffff"], plain, "e4")
    assert out.max() > 0


def test_plan_follow_and_only_when():
    setup = Setup(controllers=[Controller(id="c")], props=[
        Prop(id="a", name="A", kind="relay", controller="c", start_channel=1, x=0.2, y=0.5),
        Prop(id="b", name="B", kind="relay", controller="c", start_channel=2, x=0.8, y=0.5)])
    a = _analysis_with(INS)
    plan = {"looks": {"x": {"parts": [{"props": ["a"], "pattern": "blink", "rate": "beat", "follow": "kick"},
                                      {"props": ["b"], "pattern": "steady", "only_when": "vocals"}]},
                      "y": {"parts": [{"props": ["a"], "pattern": "blink", "rate": "beat", "follow": "piano"}]}},
            "sections": [{"index": 0, "look": "x"}, {"index": 1, "look": "y"}]}
    effects, problems = choreo.choreograph(Show(name="t"), setup, a, plan)
    ea = next(e for e in effects if e.targets == ["a"] and e.start == 0)
    assert ea.params["trigger"] == "kick" and ea.params["every"] == 1
    eb = next(e for e in effects if e.targets == ["b"])
    assert eb.params["only_when"] == "vocals"
    # no piano in this song: falls back to the rate and says so
    ey = next(e for e in effects if e.targets == ["a"] and e.start == 10)
    assert ey.params["trigger"] == "beat" and any("piano" in p for p in problems)


def test_ai_sees_the_instruments():
    a = _analysis_with(INS)
    s = an.summarize(a)
    assert s["instruments"]["found"] == ["kick", "vocals"]
    sec0 = s["instruments_by_section"][0]
    assert sec0["vocals"]["when"] == [[2.0, 4.0], [6.0, 8.0]] and sec0["drums"]["kick_hits"]["count"] == 3
    d = an.section_detail(a, 0)
    assert d["instruments"]["drums"]["kick_hits"]["times"] == [1.0, 2.0, 3.0]
    from lightshow import ai
    brief = ai._song_brief(a)
    assert "follow_options" in brief and "when" not in brief["instruments_by_section"][0]["vocals"]
    plain = {k: v for k, v in a.items() if k != "instruments"}
    assert "instruments" not in an.summarize(plain) and "instruments" not in ai._song_brief(plain)


def test_api_without_demucs(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTSHOW_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(instruments, "available", lambda: False)
    from fastapi.testclient import TestClient
    from lightshow.api import app, instruments_state
    from make_song import make
    song = tmp_path / "s.wav"
    make(str(song), duration=10)
    with TestClient(app) as c:
        with open(song, "rb") as f:
            sid = c.post("/api/shows", files={"file": ("s.wav", f, "audio/wav")}).json()["id"]
        import time
        t = time.time()
        from lightshow.api import S
        while (c.get(f"/api/shows/{sid}/analysis").json()["status"] != "ready" or sid in S.analyzing) \
                and time.time() - t < 60:
            time.sleep(0.2)
        time.sleep(0.5)                  # let the analysis thread return before the app shuts down
        assert c.get(f"/api/shows/{sid}/analysis").json()["instruments_status"] == "unavailable"
        assert instruments_state(sid) == "unavailable"
        assert c.post(f"/api/shows/{sid}/instruments").status_code == 400
