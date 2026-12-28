"""Rule-based auto-design: builds a complete show from the song analysis
without any AI.

It writes a section plan (see choreo.py) the same way the AI director does:
lights get jobs (basic lights carry the movement, colour lights carry colour),
sections with the same music share a look, busier looks go with higher energy,
big entrances get a short blackout first, and each song ends on a final hit.
Several variations are tried and the critic picks the best one.
"""
from __future__ import annotations

import random
from typing import Callable

from . import choreo, critic
from .layout import describe_layout
from .models import Effect, Setup, Show

PALETTES: dict[str, list[str]] = {
    "christmas": ["#ff0000", "#00c000", "#ffffff", "#ffb000"],
    "classic_warm": ["#ffb347", "#ffe0a0", "#ff6a00", "#ffffff"],
    "winter": ["#ffffff", "#7fdfff", "#0050ff", "#b0f0ff"],
    "halloween": ["#ff6a00", "#8000ff", "#30ff00", "#ff0000"],
    "patriotic": ["#ff0000", "#ffffff", "#0030ff"],
    "party": ["#ff00c8", "#00e5ff", "#ffe600", "#7cff00"],
    "rainbow": ["#ff0000", "#ff8000", "#ffff00", "#00ff00", "#0080ff", "#8000ff"],
}


def _roles(setup: Setup) -> tuple[list[str], list[str]]:
    """Two groups of props: X carries colour / keeps time, Y carries movement (both left to right)."""
    lay = describe_layout(setup)
    lr = lay["orderings"].get("left_to_right") or [p.id for p in setup.props]
    kind = {p.id: p.kind for p in setup.props}
    color = [i for i in lr if kind[i] != "relay"]
    basic = [i for i in lr if kind[i] == "relay"]
    if color and basic:
        return color, basic
    # one kind only: top half keeps time, bottom half moves (or left/right if it's all one height)
    cy = {p["id"]: p["center"][1] for p in lay["props"]}
    ys = sorted(cy[i] for i in lr)
    if len(lr) >= 4 and ys[-1] - ys[0] > 0.15:
        mid = ys[len(ys) // 2]
        top = [i for i in lr if cy[i] < mid]
        return top, [i for i in lr if i not in top]
    if len(lr) >= 4:
        return lr[: len(lr) // 3], lr[len(lr) // 3:]
    return [], lr


def _looks(x: list[str], y: list[str]) -> dict[str, dict]:
    w = max(1, round(len(y) / 4))
    wide = max(1, round(len(y) / 3))
    L = {
        # quiet: few lights, slow
        "low_glow": [{"props": x, "pattern": "glow"}] if x else [{"props": y[::2], "pattern": "steady"}],
        "low_drift": [{"props": x, "pattern": "glow"}, {"props": y, "pattern": "chase", "rate": "two_bars", "width": wide}],
        "low_swap": [{"props": y, "pattern": "call_response", "rate": "two_bars"}],
        # medium: movement on the beat or every other beat
        "mid_step_chase": [{"props": x, "pattern": "color_step", "rate": "bar"},
                           {"props": y, "pattern": "chase", "rate": "two_beats", "width": w}],
        "mid_alternate": [{"props": x, "pattern": "glow"}, {"props": y, "pattern": "alternate", "rate": "two_beats"}],
        "mid_call": [{"props": x, "pattern": "color_step", "rate": "two_beats"},
                     {"props": y, "pattern": "call_response", "rate": "two_beats"}],
        # high: everything working, fastest the hardware allows
        "high_drive": [{"props": x, "pattern": "blink", "rate": "two_beats"},
                       {"props": y, "pattern": "chase", "rate": "half_beat", "width": max(2, w)}],
        "high_bounce": [{"props": x, "pattern": "color_step", "rate": "beat"},
                        {"props": y, "pattern": "bounce", "rate": "beat", "width": w}],
        "high_swap": [{"props": x, "pattern": "alternate", "rate": "beat"},
                      {"props": y, "pattern": "alternate", "rate": "beat"}],
    }
    notes = {"low_glow": "calm colour, basic lights rest", "low_drift": "slow drift across the house",
             "low_swap": "slow left/right swap", "mid_step_chase": "colour per bar, chase every other beat",
             "mid_alternate": "odd/even swap every other beat", "mid_call": "left/right call and response",
             "high_drive": "colour flashes, fast chase", "high_bounce": "colour steps, chase bounces",
             "high_swap": "everything swaps on the beat"}
    return {k: {"parts": [p for p in v if p["props"]], "note": notes[k]} for k, v in L.items()}


def rules_plan(setup: Setup, analysis: dict, rng: random.Random) -> dict:
    x, y = _roles(setup)
    looks = _looks(x, y)
    by_level = {lv: [k for k in looks if k.startswith(lv[:3] if lv != "medium" else "mid")]
                for lv in ("low", "medium", "high")}
    secs = analysis.get("sections") or []
    chosen: dict[tuple, str] = {}
    count = {}
    for s in secs:
        key = (s.get("song", 0), s["group"], s["level"])
        count[key] = count.get(key, 0) + 1
    seen: dict[tuple, int] = {}
    entries, prev_look = [], None
    for i, s in enumerate(secs):
        key = (s.get("song", 0), s["group"], s["level"])
        if key not in chosen:
            options = [k for k in by_level[s["level"]] if k != prev_look] or by_level[s["level"]]
            chosen[key] = rng.choice(options)
        seen[key] = seen.get(key, 0) + 1
        first_of_song = i == 0 or secs[i - 1].get("song") != s.get("song")
        last_of_song = i == len(secs) - 1 or secs[i + 1].get("song") != s.get("song")
        e = {"index": s["index"], "look": chosen[key]}
        if s["level"] == "high" and count[key] >= 2 and seen[key] == count[key]:
            e["variation"] = "faster"          # last time round: the payoff
        if first_of_song:
            e["transition_in"] = "build_in"
        elif s["level"] == "high" and s.get("energy_change", 0) >= 0.1:
            e["transition_in"] = "blackout_beat"
        if last_of_song:
            e["finale"] = True
        entries.append(e)
        prev_look = chosen[key]
    return {"looks": looks, "sections": entries}


def design_show(show: Show, setup: Setup, analysis: dict, palette: list[str] | None = None,
                seed: int | None = None, tries: int = 5,
                log: Callable[[str], None] = lambda m: None) -> tuple[list[Effect], dict, dict]:
    """Returns (effects, plan, critique) for the best of a few rule-based variations."""
    show = show.model_copy(update={"palette": palette or show.palette or PALETTES["christmas"]})
    base = seed if seed is not None else random.Random(show.id).randrange(1 << 30)
    best = None
    for k in range(max(1, tries)):
        plan = rules_plan(setup, analysis, random.Random(base + k))
        effects, _ = choreo.choreograph(show, setup, analysis, plan)
        crit = critic.critique(show.model_copy(update={"effects": effects}), setup, analysis, plan=plan)
        log(f"Variation {k + 1}: score {crit['score']}")
        if best is None or crit["score"] > best[2]["score"]:
            best = (effects, plan, crit)
    return best


def design(show: Show, setup: Setup, analysis: dict, palette: list[str] | None = None,
           seed: int | None = None) -> list[Effect]:
    return design_show(show, setup, analysis, palette, seed)[0]
