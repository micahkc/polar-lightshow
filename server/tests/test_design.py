"""Plan -> choreographer -> critic pipeline, and the AI director loop (with a fake model)."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lightshow import autodesign, choreo, critic  # noqa: E402
from lightshow.models import Effect, Prop, Setup, Show  # noqa: E402
from lightshow.render import render_show  # noqa: E402


def fake_analysis():
    """64 s at 120 BPM: quiet A, loud B (a drop), quiet A, loud B."""
    beats = list(np.arange(0, 64, 0.5).round(3))
    secs = []
    for i, (a, lvl, g) in enumerate([(0, "low", "A"), (16, "high", "B"), (32, "low", "A"), (48, "high", "B")]):
        secs.append({"index": i, "song": 0, "start": float(a), "end": float(a + 16), "level": lvl, "group": g,
                     "label": "chorus" if lvl == "high" else "verse", "bars": 8,
                     "energy": 0.9 if lvl == "high" else 0.3, "energy_change": 0.6 if lvl == "high" else -0.6})
    return {"duration": 64.0, "tempo": 120.0, "songs": [{"index": 0, "start": 0, "end": 64, "tempo": 120.0}],
            "beats": beats, "downbeats": beats[::4], "onsets": beats, "accents": [17.0, 21.0, 49.0],
            "sections": secs, "envelope_rate": 20, "energy": [0.5] * 1280, "low": [0.5] * 1280,
            "mid": [0.5] * 1280, "high": [0.5] * 1280}


def relay_setup(n=8):
    return Setup(props=[Prop(id=f"r{i}", name=f"Light {i}", kind="relay", start_channel=i + 1,
                             points=[[0.1 + i * 0.1, 0.3 if i % 2 else 0.7]]) for i in range(n)])


PLAN = {
    "looks": {
        "calm": {"parts": [{"props": ["r0", "r2"], "pattern": "steady"}]},
        "big": {"parts": [{"props": ["left_to_right"], "pattern": "chase", "rate": "beat", "width": 2},
                          {"props": ["r0"], "pattern": "blink"}], "hits": True},
    },
    "sections": [{"index": 0, "look": "calm", "transition_in": "build_in"},
                 {"index": 1, "look": "big", "transition_in": "blackout_beat"},
                 {"index": 2, "look": "calm"},
                 {"index": 3, "look": "big", "variation": "reverse", "finale": True}],
}


def test_choreograph_parts_never_share_a_light():
    a, setup = fake_analysis(), relay_setup()
    show = Show(name="t", duration=64)
    effects, problems = choreo.choreograph(show, setup, a, PLAN)
    big = [e for e in effects if 16 <= e.start < 32 and e.layer == 0]
    # the second part only had r0, which the chase already uses -> skipped and reported
    assert len(big) == 1 and big[0].type == "chase" and len(big[0].targets) == 8
    assert any("part 1" in p for p in problems)
    # blackout_beat cuts the section before the drop by one beat
    assert max(e.end for e in effects if e.start < 16) == 15.5
    # build_in: a wipe over the first bar, then the look
    assert effects[0].type == "wipe" and effects[0].end == 2.0
    # finale on the last section; reverse variation flips the chase order
    assert any(e.layer == 2 and e.end == 64 for e in effects)
    last = [e for e in effects if e.start >= 48 and e.type == "chase"][0]
    assert last.targets == big[0].targets[::-1]


def test_rates_are_slowed_for_relays():
    # blink at half_beat would be 0.125 s on at 120 BPM: too fast for relays
    assert choreo.clamp_rate("blink", "half_beat", 0.5, 1, 0.3) == "two_beats"
    assert choreo.clamp_rate("chase", "half_beat", 0.5, 2, 0.3) == "half_beat"


def test_missing_and_unknown_entries_are_reported_not_fatal():
    a, setup = fake_analysis(), relay_setup()
    plan = {"looks": {"x": {"parts": [{"props": ["all"], "pattern": "wiggle"}]}},
            "sections": [{"index": 0, "look": "x"}, {"index": 1, "look": "nope"}]}
    effects, problems = choreo.choreograph(Show(name="t", duration=64), setup, a, plan)
    text = " ".join(problems)
    assert "wiggle" in text and "nope" in text and "section 3 has no plan entry" in text


def test_critic_flags_static_all_on_peaks():
    a, setup = fake_analysis(), relay_setup()
    ids = [p.id for p in setup.props]
    flat = Show(name="flat", duration=64, effects=[Effect(type="solid", targets=ids, start=0, end=64)])
    crit = critic.critique(flat, setup, a)
    checks = {x["check"] for x in crit["issues"]}
    assert "static_peak" in checks and "no_drop_setup" in checks
    assert crit["score"] < 80


def test_rules_design_scores_well_and_keeps_repeats_alike():
    a, setup = fake_analysis(), relay_setup()
    effects, plan, crit = autodesign.design_show(Show(name="t", duration=64), setup, a, seed=1)
    assert crit["score"] >= 90, critic.report(crit)
    looks = {e["index"]: e["look"] for e in plan["sections"]}
    assert looks[0] == looks[2] and looks[1] == looks[3] and looks[0] != looks[1]
    rows = {r["index"]: r for r in crit["sections"]}
    assert rows[1]["activity"] > rows[0]["activity"] + 0.2      # loud sections are busier
    frames = render_show(Show(name="t", duration=64, effects=effects), setup, a)
    assert frames.shape == (64 * 40, 8)


def test_rules_design_with_rgb_and_relays():
    a = fake_analysis()
    effects, plan, crit = autodesign.design_show(Show(name="t", duration=64), Setup.example(), a, seed=3)
    rgb = {"strip1", "strip2"}
    assert any(set(e.targets) & rgb for e in effects) and any("relay1" in e.targets for e in effects)
    assert crit["score"] >= 80, critic.report(crit)


def test_director_revises_plan_from_critic_feedback(monkeypatch):
    import openai
    from lightshow import ai

    a, setup = fake_analysis(), relay_setup()
    ids = [p.id for p in setup.props]
    flat = {"summary": "Everything on.", "looks": {"on": {"parts": [{"props": ids, "pattern": "steady"}]}},
            "sections": [{"index": i, "look": "on"} for i in range(4)]}
    better = {"summary": "Quiet verses, chasing choruses.",
              "looks": {"calm": {"parts": [{"props": ["r0", "r7"], "pattern": "steady"}]},
                        "big": {"parts": [{"props": ["left_to_right"], "pattern": "chase", "rate": "beat",
                                           "width": 2}]}},
              # a revision may send only what changes
              "sections": [{"index": 0, "look": "calm"}, {"index": 1, "look": "big", "transition_in": "blackout_beat"},
                           {"index": 2, "look": "calm"}, {"index": 3, "look": "big", "transition_in": "blackout_beat",
                                                          "finale": True}]}
    replies = iter([json.dumps(flat), "```json\n" + json.dumps(better) + "\n```"])
    seen = []

    class FakeCompletions:
        def create(self, **kw):
            seen.append({**kw, "messages": list(kw["messages"])})
            return NS(choices=[NS(message=NS(content=next(replies)))])

    monkeypatch.setattr(openai, "OpenAI", lambda **kw: NS(chat=NS(completions=FakeCompletions())))
    show = Show(name="x", duration=64)
    logs = []
    out, summary = ai.run_director(show, setup, a, "classic", logs.append, {"openai_api_key": "t"})
    assert len(seen) == 2
    feedback = seen[1]["messages"][-1]["content"]
    assert "static_peak" in feedback and "Score" in feedback
    assert summary.startswith("Quiet verses") and out.plan["looks"].keys() >= {"calm", "big"}
    assert any(e.type == "chase" for e in out.effects)
    assert "Hardware" in seen[0]["messages"][1]["content"] and "Dynamic range" in seen[0]["messages"][0]["content"]


def test_usage_counting_pricing_and_estimates(tmp_path):
    from lightshow import usage

    u = usage.Usage()
    u.add(NS(usage=NS(prompt_tokens=10_000, completion_tokens=2_000, prompt_tokens_details=NS(cached_tokens=4_000))))
    u.add(NS(usage=None))                       # servers that don't report usage are ignored
    tok = u.tokens()
    assert tok == {"input": 10_000, "cached": 4_000, "output": 2_000, "calls": 1}
    p = usage.prices_for("gpt-5.5-2026-01-01")
    assert p["source"] == "default"
    assert usage.cost(tok, p) == (6_000 * 5 + 4_000 * 0.5 + 2_000 * 30) / 1e6
    assert usage.prices_for("some-local-model") is None
    custom = usage.prices_for("x", {"ai_price_input": 1, "ai_price_output": 2})
    assert custom == {"input": 1.0, "output": 2.0, "cached": 1.0, "source": "settings"}

    guess = ({"input": 100, "cached": 0, "output": 50}, {"input": 1000, "cached": 0, "output": 500})
    e = usage.estimate(tmp_path, "design", "gpt-5.5", p, guess)
    assert e["basis"].startswith("rough") and e["tokens_low"] == 150 and e["tokens_high"] == 1500
    usage.record(tmp_path, "design", "gpt-5.5", tok, usage.cost(tok, p))
    e = usage.estimate(tmp_path, "design", "gpt-5.5", p, guess)
    assert e["basis"] == "your last 1 run" and e["tokens_low"] == 12_000
    assert usage.totals(tmp_path, p)["month"]["runs"] == 1


def test_layout_uses_drawn_positions_not_names():
    from lightshow.layout import describe_layout

    # names deliberately misleading; all lights sit in a band at 40-50% of the photo height
    setup = Setup(preview_aspect=4 / 3, props=[
        Prop(id="a", name="Bottom left bush", kind="relay", points=[[0.2, 0.40], [0.8, 0.40]]),
        Prop(id="b", name="Roof", kind="relay", points=[[0.3, 0.50]]),
        Prop(id="c", name="Top right", kind="relay", points=[[0.7, 0.50]]),
        Prop(id="d", name="Somewhere", kind="relay", points=[[0.0, 0.0], [0.0, 0.0]]),
    ])
    L = describe_layout(setup)
    p = {x["id"]: x for x in L["props"]}
    assert p["a"]["position_in_display"].startswith("top") and p["a"]["height_rank"].startswith("1 ")
    assert L["regions"]["upper"] == ["a"] and set(L["regions"]["lower"]) == {"b", "c"}
    assert "unknown" in p["d"]["position"] and "d" not in L["orderings"]["left_to_right"]
    assert any("right of this: c" in n for n in p["b"]["neighbours"])
    assert any("NAMES are just labels" in n for n in L["notes"])


def test_track_labels_reach_the_ai():
    from lightshow import ai
    from lightshow.models import TrackLabel

    a, setup = fake_analysis(), relay_setup()
    show = Show(name="x", duration=64, labels=[TrackLabel(start=18, end=30, text="sleigh bells"),
                                               TrackLabel(start=0, end=4, text="  ")])   # blank ones are ignored
    brief = ai.labels_brief(show, a)
    assert brief == [{"label": "sleigh bells", "start": 18, "end": 30, "sections": [1]}]
    director_user = ai.director_messages(show, setup, a, "")[1]["content"]
    assert '"user_labels"' in director_user and "sleigh bells" in director_user
    chat_user = ai.designer_messages(show, setup, a, "make the sleigh bells twinkle", "edit")[1]["content"]
    assert "sleigh bells" in chat_user and "18" in chat_user
    d = ai.Designer(show, setup, a, lambda m: None)
    assert d.get_song_overview()["user_labels"][0]["label"] == "sleigh bells"
    # round-trips through JSON (what the web app saves)
    assert Show.model_validate_json(show.model_dump_json()).labels[0].text == "sleigh bells"


def test_raw_hardware_test_overrides_and_expires(monkeypatch):
    from lightshow.models import Controller
    from lightshow.outputs import OutputManager

    setup = Setup(controllers=[Controller(id="mega", channels=37, header="~!")],
                  props=[Prop(id="r1", name="L1", kind="relay", controller="mega", start_channel=1)])
    om = OutputManager()
    try:
        om.apply_setup(setup)
        drv = om.drivers["mega"]
        om.send(np.array([255], np.uint8))
        assert drv.frame[0] == 255 and len(drv.frame) == 37
        vals = [0] * 37
        vals[20] = 200                                   # a channel no light uses (strip 2 R)
        om.set_raw("mega", vals)
        om.send(np.array([255], np.uint8))               # the show says light 1 on; the test wins
        assert drv.frame[0] == 0 and drv.frame[20] == 200
        assert om.raw_state() == {"mega": vals}
        monkeypatch.setattr(om, "RAW_HOLD_S", -1)
        om.set_raw("mega", vals)                         # already expired -> back to normal output
        om.send(np.array([255], np.uint8))
        assert drv.frame[0] == 255 and om.raw_state() == {}
    finally:
        om.close()


def test_cut_and_clip_effects():
    from lightshow.models import Effect
    from lightshow import choreo
    es = [Effect(type="on", targets=["a"], start=0, end=10), Effect(type="on", targets=["a"], start=12, end=14),
          Effect(type="on", targets=["a"], start=15, end=30)]
    cut = choreo.cut_effects(es, 5, 20)
    assert [(e.start, e.end) for e in cut] == [(0, 5), (20, 30)]
    assert len({e.id for e in cut}) == 2
    assert [(e.start, e.end) for e in choreo.clip_effects(es, 5, 20)] == [(5, 10), (12, 14), (15, 20)]


def test_director_designs_only_the_selection(monkeypatch):
    import openai
    from lightshow import ai, choreo
    from lightshow.models import Effect

    a, setup = fake_analysis(), relay_setup()
    ids = [p.id for p in setup.props]
    sec = a["sections"][1]
    plan = {"summary": "Chorus only.", "looks": {"big": {"parts": [{"props": ids, "pattern": "chase", "rate": "beat", "width": 2}]}},
            "sections": [{"index": i, "look": "big"} for i in range(4)]}       # plans too much: must be clipped
    seen = []

    class FakeCompletions:
        def create(self, **kw):
            seen.append(kw)
            return NS(choices=[NS(message=NS(content=json.dumps(plan)))])

    monkeypatch.setattr(openai, "OpenAI", lambda **kw: NS(chat=NS(completions=FakeCompletions())))
    keep = Effect(type="on", targets=[ids[0]], start=0, end=64)
    show = Show(name="x", duration=64, effects=[keep], plan={"looks": {"old": {}}, "sections": [{"index": 0, "look": "old"}]})
    sel = (sec["start"] + 1, sec["end"] - 1)
    show.effects = choreo.cut_effects(show.effects, *sel)           # what the API does first
    out, _ = ai.run_director(show, setup, a, "", lambda m: None, {"openai_api_key": "t"}, selection=sel)
    assert "ONLY design" in seen[0]["messages"][1]["content"]
    new = [e for e in out.effects if e.type == "chase"]
    assert new and all(sel[0] - 1e-6 <= e.start and e.end <= sel[1] + 1e-6 for e in new)
    olds = sorted((e.start, e.end) for e in out.effects if e.type == "on")
    assert olds == [(0, sel[0]), (sel[1], 64)]
    assert "old" in out.plan["looks"] and "big" in out.plan["looks"]
