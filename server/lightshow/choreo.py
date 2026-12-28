"""Choreographer: turns a section plan into effects, deterministically.

The designer (AI or rules) decides *what* each section should look like; this
module decides *how*, so the result is always clean:

* A plan defines named **looks**. A look is a set of **parts**, and each part gives
  some props a job (a pattern at a rate). A prop belongs to at most one part, so
  patterns never pile up on the same light (on relays, overlapping effects just
  read as "everything on").
* Props that are not in any part **rest** (stay dark), unless the look asks them
  to punch on accents (``hits``).
* Sections reference looks by name, so repeated music gets the same lighting,
  optionally with a variation.
* Rates are slowed down automatically when they would switch a relay faster
  than it can usefully go.

Plan format::

    {
      "looks": {
        "chorus": {"parts": [{"props": ["upper"], "pattern": "blink", "rate": "two_beats"},
                             {"props": ["lower"], "pattern": "chase", "rate": "beat", "width": 2}],
                   "hits": false, "note": "roof keeps time, lower lights run"}
      },
      "sections": [{"index": 0, "look": "intro", "transition_in": "build_in"},
                   {"index": 5, "look": "chorus", "variation": "faster", "transition_in": "blackout_beat",
                    "finale": true}]
    }
"""
from __future__ import annotations

from .layout import describe_layout, resolve_targets, target_groups
from .models import Effect, Setup, Show, new_id

# rate name -> length in beats
RATES: dict[str, float] = {"half_beat": 0.5, "beat": 1, "two_beats": 2, "bar": 4, "two_bars": 8}
RATE_ORDER = list(RATES)                     # fastest -> slowest
_TRIGGER = {"half_beat": ("half_beat", 1), "beat": ("beat", 1), "two_beats": ("beat", 2),
            "bar": ("downbeat", 1), "two_bars": ("downbeat", 2)}

PATTERNS: dict[str, str] = {
    "steady": "on the whole section",
    "blink": "all the part's lights flash together on each step (on half the step)",
    "alternate": "odd/even lights swap on each step",
    "call_response": "first half vs second half of the part swap on each step (e.g. left vs right)",
    "chase": "a group of `width` lights moves along the props in order, one step per rate",
    "bounce": "like chase but goes back and forth",
    "random": "one random light per step",
    "build": "lights fill on one after another across each step (use bar or two_bars)",
    "glow": "RGB: slow cross-fade through the part's colours, medium brightness (basic lights: steady on)",
    "color_step": "RGB: jump to the next colour on each step, neighbours offset (basic lights: steady on)",
}
COLOR_ONLY = {"glow", "color_step"}
VARIATIONS = {
    "none": "same as the look",
    "reverse": "patterns run the other way",
    "faster": "every part one rate faster",
    "slower": "every part one rate slower",
    "hits": "resting lights punch on the strongest accents",
    "fuller": "resting lights join the busiest part",
}
TRANSITIONS = {
    "none": "",
    "blackout_beat": "all lights dark for the last beat before this section (sets up a drop)",
    "blackout_bar": "all lights dark for the last bar before this section",
    "build_in": "lights fill on across the first bar, then the look starts",
}

# Instruments (when the song has instrument analysis): a part can flash on an instrument's hits
# instead of the beat grid ("follow"), and/or be lit only while an instrument plays ("only_when").
FOLLOW = {"kick": "bass drum hits", "snare": "snare hits (often the backbeat 2 and 4)",
          "hihat": "hi-hat / sleigh-bell ticks (fast: RGB only)", "bass": "bass notes",
          "vocals": "each sung word or note", "piano": "piano notes", "guitar": "guitar notes",
          "melody": "notes of the other melody instruments (strings, horns, bells, synths)"}
ONLY_WHEN = ["drums", "bass", "vocals", "piano", "guitar", "melody"]

MIN_STEP_S = 0.3   # shortest on/off time we allow a relay pattern (also reads better than faster)


class PlanError(ValueError):
    pass


def _song_period(analysis: dict, sec: dict) -> float:
    songs = analysis.get("songs") or [{"tempo": analysis.get("tempo", 120)}]
    song = songs[min(sec.get("song", 0), len(songs) - 1)]
    return 60 / max(float(song.get("tempo") or 120), 1)


def min_on_seconds(setup: Setup) -> float:
    return max(MIN_STEP_S, 2 * setup.relay_min_ms / 1000)


def _on_time(pattern: str, rate: str, period: float, width: int) -> float:
    step = RATES[rate] * period
    if pattern == "blink":
        return step / 2
    if pattern in ("chase", "bounce"):
        return step * max(1, width)
    return step


def clamp_rate(pattern: str, rate: str, period: float, width: int, min_on: float) -> str:
    """Slow the rate down until each light stays on/off long enough."""
    i = RATE_ORDER.index(rate)
    while i < len(RATE_ORDER) - 1 and _on_time(pattern, RATE_ORDER[i], period, width) < min_on:
        i += 1
    return RATE_ORDER[i]


def _shift_rate(rate: str, d: int) -> str:
    return RATE_ORDER[max(0, min(len(RATE_ORDER) - 1, RATE_ORDER.index(rate) + d))]


def allowed_rates(analysis: dict, setup: Setup) -> dict[int, dict[str, str]]:
    """Per song: the fastest usable rate for each pattern (relays), for the designer's information."""
    out = {}
    mo = min_on_seconds(setup)
    for song in analysis.get("songs") or [{"index": 0, "tempo": analysis.get("tempo", 120)}]:
        p = 60 / max(float(song.get("tempo") or 120), 1)
        out[song.get("index", 0)] = {pat: clamp_rate(pat, "half_beat", p, 2 if pat in ("chase", "bounce") else 1, mo)
                                     for pat in ("blink", "alternate", "chase", "random")}
    return out


def _part_effects(pattern: str, targets: list[str], a: float, b: float, rate: str, period: float,
                  width: int, direction: str, colors: list[str] | None, note: str) -> list[Effect]:
    if not targets or b - a < 0.05 or pattern == "off":
        return []
    n = len(targets)
    if direction == "backward":
        targets = targets[::-1]
    params: dict = {"colors": colors} if colors else {}
    trig, every = _TRIGGER[rate]
    step = RATES[rate] * period
    if pattern in COLOR_ONLY and colors:
        if pattern == "glow":
            return [Effect(type="fade", targets=targets, start=a, end=b, note=note,
                           params={**params, "brightness": {"points": [[0, 0.45], [0.5, 0.75], [1, 0.45]]}})]
        return [Effect(type="color_step", targets=targets, start=a, end=b, note=note,
                       params={**params, "trigger": trig, "every": every, "spread": True})]
    if pattern in COLOR_ONLY:
        pattern = "steady"
    # degrade patterns that need more lights than the part has
    if n == 1 and pattern not in ("steady", "build"):
        pattern = "blink"
    if n == 2 and pattern in ("chase", "bounce", "random"):
        pattern = "alternate"
    if pattern == "steady":
        return [Effect(type="solid", targets=targets, start=a, end=b, note=note,
                       params={**params, "brightness": 1, **({"colors": colors[:1]} if colors else {})})]
    if pattern == "blink":
        p = {**params, "trigger": trig, "every": every, "pattern": "all", "hold": step / 2, "decay": 0.02}
    elif pattern in ("alternate", "call_response", "random"):
        p = {**params, "trigger": trig, "every": every, "hold": 1e4, "decay": 0.02,
             "pattern": {"alternate": "alternate", "call_response": "half", "random": "random"}[pattern]}
    elif pattern in ("chase", "bounce"):
        return [Effect(type="chase", targets=targets, start=a, end=b, note=note,
                       params={**params, "steps_per_beat": 1 / RATES[rate], "width": max(1, min(width, n - 1)),
                               "smooth": False, "direction": "bounce" if pattern == "bounce" else "forward"})]
    elif pattern == "build":
        return [Effect(type="wipe", targets=targets, start=a, end=b, note=note,
                       params={**params, "trigger": trig, "every": every})]
    else:
        raise PlanError(f"unknown pattern '{pattern}'")
    return [Effect(type="pulse", targets=targets, start=a, end=b, note=note, params=p)]


def choreograph(show: Show, setup: Setup, analysis: dict, plan: dict) -> tuple[list[Effect], list[str]]:
    """Plan -> effects. Returns (effects, problems). Problems are things the plan got wrong
    (unknown looks/props/patterns, missing sections); they are worked around, not fatal."""
    problems: list[str] = []
    layout = describe_layout(setup)
    groups = target_groups(setup, layout)
    order = layout["orderings"].get("left_to_right") or [p.id for p in setup.props]
    kinds = {p.id: p.kind for p in setup.props}
    min_on = min_on_seconds(setup)
    secs = analysis.get("sections") or []
    looks = plan.get("looks") or {}
    palette = show.palette or ["#ffffff"]

    by_index: dict[int, dict] = {}
    for entry in plan.get("sections") or []:
        try:
            by_index[int(entry["index"])] = entry
        except (KeyError, TypeError, ValueError):
            problems.append(f"section entry without a valid index: {entry}")
    # sections the plan forgot reuse the look of the same music earlier in the song, else rest
    for s in secs:
        if s["index"] not in by_index:
            prev = next((by_index[o["index"]] for o in secs
                         if o["index"] in by_index and o.get("song") == s.get("song") and o["group"] == s["group"]), None)
            problems.append(f"section {s['index']} has no plan entry" + (", reused its group's look" if prev else ""))
            by_index[s["index"]] = {"index": s["index"], "look": prev["look"] if prev else None}

    # how much to cut off the end of each section for the next section's blackout
    cut_end: dict[int, float] = {}
    for s in secs:
        e = by_index[s["index"]]
        tr = e.get("transition_in") or "none"
        if tr not in TRANSITIONS:
            problems.append(f"section {s['index']}: unknown transition_in '{tr}'")
            continue
        i = s["index"]
        if tr.startswith("blackout") and i > 0 and secs[i - 1].get("song") == s.get("song"):
            cut_end[i - 1] = _song_period(analysis, s) * (1 if tr == "blackout_beat" else 4)

    effects: list[Effect] = []
    for s in secs:
        e = by_index[s["index"]]
        a, b = float(s["start"]), float(s["end"]) - cut_end.get(s["index"], 0.0)
        period = _song_period(analysis, s)
        look_name = e.get("look")
        look = looks.get(look_name) if look_name else None
        if look_name and look is None:
            problems.append(f"section {s['index']}: unknown look '{look_name}'")
        if look is None:
            continue
        variations = [v.strip() for v in str(e.get("variation") or "none").replace(",", "+").split("+") if v.strip()]
        for v in variations:
            if v not in VARIATIONS:
                problems.append(f"section {s['index']}: unknown variation '{v}'")
        label = f"{s.get('label', 'section')} · {look_name}"
        if variations and variations != ["none"]:
            label += f" ({'+'.join(variations)})"
        if look.get("note"):
            label += f": {look['note']}"

        if (e.get("transition_in") or "none") == "build_in":
            bar = 4 * period
            fill = resolve_targets(setup, groups, [pid for part in look.get("parts", [])
                                                   for pid in resolve_targets(setup, groups, part.get("props"))])
            fill = [pid for pid in order if pid in fill] or order
            effects.append(Effect(type="wipe", targets=fill, start=a, end=min(b, a + bar), note=f"{label} · build in"))
            a = min(b, a + bar)

        used: set[str] = set()
        parts = []
        for k, part in enumerate(look.get("parts") or []):
            targets = [t for t in resolve_targets(setup, groups, part.get("props")) if t not in used]
            if not targets:
                problems.append(f"look '{look_name}' part {k}: no props (or all already used by an earlier part)")
                continue
            used.update(targets)
            parts.append({**part, "targets": targets})
        rest = [pid for pid in order if pid not in used]
        if "fuller" in variations and rest and parts:
            busiest = max((p for p in parts if p.get("pattern") != "steady"), key=lambda p: len(p["targets"]),
                          default=parts[0])
            busiest["targets"] = [pid for pid in order if pid in set(busiest["targets"]) | set(rest)]
            rest = []

        for k, part in enumerate(parts):
            pattern = part.get("pattern", "steady")
            if pattern not in PATTERNS and pattern != "off":
                problems.append(f"look '{look_name}' part {k}: unknown pattern '{pattern}'")
                continue
            rate = part.get("rate") or "beat"
            if rate not in RATES:
                problems.append(f"look '{look_name}' part {k}: unknown rate '{rate}', used beat")
                rate = "beat"
            if "faster" in variations:
                rate = _shift_rate(rate, -1)
            if "slower" in variations:
                rate = _shift_rate(rate, 1)
            width = int(part.get("width") or max(1, round(len(part["targets"]) / 4)))
            if any(kinds.get(t) == "relay" for t in part["targets"]):
                rate = clamp_rate(pattern, rate, period, width, min_on)
            direction = part.get("direction", "forward")
            if "reverse" in variations:
                direction = "forward" if direction == "backward" else "backward"
            colors = part.get("colors") or [palette[(k + j) % len(palette)] for j in range(min(3, len(palette)))]
            groups_by_kind = [part["targets"]]
            if pattern in COLOR_ONLY:   # relays in a colour part just stay on
                groups_by_kind = [[t for t in part["targets"] if kinds.get(t) == "relay"],
                                  [t for t in part["targets"] if kinds.get(t) != "relay"]]
            follow = part.get("follow") or None
            have = (analysis.get("instruments") or {}).get("hits", {})
            if follow and (follow not in FOLLOW or follow not in have):
                problems.append(f"look '{look_name}' part {k}: no '{follow}' hits in this song, followed the {rate} instead")
                follow = None
            gate = part.get("only_when") or None
            if gate and (gate not in ONLY_WHEN or gate not in (analysis.get("instruments") or {}).get("phrases", {})):
                problems.append(f"look '{look_name}' part {k}: no '{gate}' in this song, ignored only_when")
                gate = None
            try:
                for tg in groups_by_kind:
                    cols = colors if any(kinds.get(t) != "relay" for t in tg) else None
                    made = _part_effects(pattern, tg, a, b, rate, period, width, direction, cols,
                                         f"{label} · {pattern} @ {follow or rate}" + (f" while {gate} plays" if gate else ""))
                    relay = any(kinds.get(t) == "relay" for t in tg)
                    for ef in made:
                        if follow and "trigger" in ef.params:
                            ef.params = {**ef.params, "trigger": follow, "every": 1}
                            if ef.type == "pulse" and ef.params.get("pattern") == "all":
                                ef.params["hold"] = max(min_on, 0.25) if relay else 0.12
                                ef.params["decay"] = 0.02 if relay else 0.25
                        if gate:
                            ef.params = {**ef.params, "only_when": gate}
                    effects += made
            except PlanError as ex:
                problems.append(f"look '{look_name}' part {k}: {ex}")

        accents = [t for t in analysis.get("accents", []) if a <= t < b]
        if (look.get("hits") or "hits" in variations) and rest and accents:
            effects.append(Effect(type="pulse", targets=rest, start=a, end=b, layer=1, note=f"{label} · accent hits",
                                  params={"trigger": "accent", "pattern": "all", "hold": max(0.25, min_on),
                                          "decay": 0.02}))
        if e.get("finale"):
            last_bar = [d for d in analysis.get("downbeats", []) if a <= d < b]
            fa = last_bar[-1] if last_bar and b - last_bar[-1] > 0.3 else max(a, b - 4 * period)
            effects.append(Effect(type="solid", targets=order, start=fa, end=b, layer=2,
                                  note=f"{label} · finale: everything on for the last bar"))
    return effects, problems


# ------------------------------------------------------- designing a range --

def clip_effects(effects: list[Effect], a: float, b: float) -> list[Effect]:
    """The parts of the effects that fall inside [a, b] (trimmed at the edges)."""
    out = []
    for e in effects:
        s, t = max(e.start, a), min(e.end, b)
        if t - s > 1e-3:
            out.append(e.model_copy(update={"start": s, "end": t}))
    return out


def cut_effects(effects: list[Effect], a: float, b: float) -> list[Effect]:
    """The effects with [a, b] cut out (an effect spanning the range is split in two)."""
    out = []
    for e in effects:
        if e.end <= a or e.start >= b:
            out.append(e)
            continue
        if e.start < a - 1e-3:
            out.append(e.model_copy(update={"end": a}))
        if e.end > b + 1e-3:
            out.append(e.model_copy(update={"id": new_id("fx_"), "start": b}))
    return out


def range_analysis(analysis: dict, a: float, b: float) -> dict:
    """The analysis with only the sections overlapping [a, b], trimmed to it (for checking a partial design)."""
    secs = []
    for s in analysis.get("sections") or []:
        st, en = max(s["start"], a), min(s["end"], b)
        if en - st > 0.5:
            secs.append({**s, "start": st, "end": en})
    return {**analysis, "sections": secs}
