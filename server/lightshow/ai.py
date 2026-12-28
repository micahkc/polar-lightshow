"""AI lighting designer.

An OpenAI tool-calling agent that can inspect the song analysis (sections,
beats, energy, accents) and the hardware, then add / change / remove effects.
It is used both for "design the whole show" and for chat edits like
"make the chorus more intense" or "relays only on downbeats".

Config (environment variables or data/settings.json):
  OPENAI_API_KEY   required
  OPENAI_MODEL     default "gpt-5.5"
  OPENAI_BASE_URL  optional: any OpenAI-compatible server (Azure, a local model, ...)
"""
from __future__ import annotations

import json
import re
import os
from pathlib import Path
from typing import Callable

from . import analysis as an
from .effects import CATALOG, catalog_public
from .layout import describe_layout, resolve_targets, target_groups
from .models import Effect, Setup, Show

MAX_STEPS = 40

PRINCIPLES = (Path(__file__).parent / "design_principles.md").read_text(encoding="utf-8")

SYSTEM = """You are an expert holiday light-show designer. You design shows that are synchronised to music
for a home display, by placing effects on a timeline using the tools provided.

How a show works
- Props are lights:
  * "rgb": a 3-channel RGB LED strip/flood. The whole prop is one colour at a time; it can fade.
  * "relay": a basic light with FIXED bulb colour(s) that can only be ON or OFF - no dimming, no
    fades, no colour changes. Multi-colour basic lights (several bulb colours on one string) switch
    all their bulbs together. Brightness above 50% = on.
  * "pixels" (addressable, per-pixel colour) and "dimmer" (one colour, dimmable) may also appear.
- Light names are only labels the user typed. Never infer where a light is, how big it is or what it is
  from its name; use the layout data. (Use names only to understand which light the user means.)
- The hardware layout (get_props) tells you WHERE each light is on the house: normalised
  coordinates (x 0=left..1=right, y 0=top..1=bottom of the house photo), a position description,
  orientation, and spatial orderings (left_to_right, right_to_left, top_to_bottom, bottom_to_top,
  center_out). Use these orderings as targets for chases/wipes so motion travels across the house.
- An effect has a type, targets (prop ids or group names, in spatial order - chases run in that
  order), start/end seconds, layer (higher on top), blend (max | over | add) and params.
- Effects can be locked to the music with trigger = beat | downbeat | half_beat | onset | accent.
- If the overview has "instruments", the song was split into instruments and effects can also use
  trigger = kick | snare | hihat | bass | vocals | piano | guitar | melody (each hit / note of that
  instrument), only_when = drums | bass | vocals | piano | guitar | melody (lit only while it plays),
  and the audio effect's band = drums | bass | vocals | piano | guitar | melody (follows its loudness).
  Use them to make lights play along with instruments people can hear: e.g. bushes on the kick, roof on
  the snare, a tree only while the singer sings. Section details list each instrument's hits.
  Basic (relay) lights: use kick, snare, bass or vocals, not hihat (too fast).
- Numeric params may be value curves: {"from":0,"to":1} or {"points":[[0,0],[0.5,1],[1,0]]}.
- If the audio is a mix of several songs (see "songs" in the overview), treat each song as its own
  piece: give each song a distinct look, and make the transitions between songs clear.
- Cover the entire song for every prop unless darkness is intentional (and then make it musical).
- Use the show palette unless the user asks for other colours. Basic (relay) lights keep their
  own fixed colour - you cannot change it.

""" + PRINCIPLES + """

Work efficiently: call get_song_overview first, look at sections only if needed, then add effects in
large batches (one add_effects call per section or for the whole song). Give every effect a short
"note" explaining the musical/visual reason. Finish with finish()."""


def _tool(name, desc, props=None, required=None):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": props or {}, "required": required or []}}}


EFFECT_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": list(CATALOG)},
        "targets": {"type": "array", "items": {"type": "string"}, "description": "prop ids or group names"},
        "start": {"type": "number", "description": "seconds (or use section)"},
        "end": {"type": "number"},
        "section": {"type": "integer", "description": "section index; sets start/end to that section"},
        "layer": {"type": "integer"},
        "blend": {"type": "string", "enum": ["max", "over", "add"]},
        "params": {"type": "object"},
        "note": {"type": "string", "description": "short reason, shown to the user"},
    },
    "required": ["type", "targets", "params"],
}

TOOLS = [
    _tool("get_song_overview", "Tempo, duration, sections (label, energy level, group letter, bars) and accent times."),
    _tool("get_section_detail", "Beats, downbeats, accents and energy/bass/treble curves for one section.",
          {"index": {"type": "integer"}}, ["index"]),
    _tool("get_props", "The lights available, their kinds and prop groups."),
    _tool("list_effects", "Effects currently in the show (optionally only those overlapping a time range).",
          {"start": {"type": "number"}, "end": {"type": "number"}}),
    _tool("add_effects", "Add effects to the show. Times snap to the nearest beat.",
          {"effects": {"type": "array", "items": EFFECT_SCHEMA}}, ["effects"]),
    _tool("update_effect", "Change fields of an existing effect.",
          {"id": {"type": "string"}, "changes": {"type": "object"}}, ["id", "changes"]),
    _tool("remove_effects", "Remove effects by id, or everything in a time range (optionally only for some targets).",
          {"ids": {"type": "array", "items": {"type": "string"}}, "start": {"type": "number"},
           "end": {"type": "number"}, "targets": {"type": "array", "items": {"type": "string"}}}),
    _tool("set_palette", "Set the show colour palette (hex colours).",
          {"colors": {"type": "array", "items": {"type": "string"}}}, ["colors"]),
    _tool("finish", "Call when done. Summarise what you designed or changed in 1-4 sentences for the user.",
          {"summary": {"type": "string"}}, ["summary"]),
]


def labels_brief(show: Show, analysis: dict) -> list[dict]:
    """The user's own names for parts of the track, with the sections they overlap."""
    out = []
    for lb in sorted(show.labels, key=lambda x: x.start):
        if not lb.text.strip():
            continue
        secs = [s["index"] for s in analysis.get("sections", []) if s["start"] < lb.end and s["end"] > lb.start]
        out.append({"label": lb.text.strip(), "start": round(lb.start, 2), "end": round(lb.end, 2), "sections": secs})
    return out


LABELS_NOTE = ("user_labels are the user's own names for parts of the track (e.g. 'sleigh bells', 'kids sing', "
               "'big drop'), with times and the sections they overlap. They know the song better than the "
               "analysis: treat them as intent (light those moments to match what the label describes), and "
               "when the user mentions a label by name, they mean exactly that time range.")


class AIError(RuntimeError):
    pass


def ai_config(settings: dict | None = None) -> dict:
    s = settings or {}
    return {
        "api_key": s.get("openai_api_key") or os.environ.get("OPENAI_API_KEY", ""),
        "model": s.get("openai_model") or os.environ.get("OPENAI_MODEL", "gpt-5.5"),
        "base_url": s.get("openai_base_url") or os.environ.get("OPENAI_BASE_URL") or None,
    }


class Designer:
    def __init__(self, show: Show, setup: Setup, analysis: dict, log: Callable[[str], None]):
        self.show, self.setup, self.analysis, self.log = show, setup, analysis, log
        self.summary = ""
        self.done = False
        self.layout = describe_layout(setup)
        self.groups = target_groups(setup, self.layout)

    # -------------------------------------------------------------- tools --
    def get_song_overview(self):
        out = an.summarize(self.analysis)
        labels = labels_brief(self.show, self.analysis)
        if labels:
            out["user_labels"] = labels
            out["user_labels_note"] = LABELS_NOTE
        return out

    def get_section_detail(self, index: int):
        secs = self.analysis["sections"]
        if not 0 <= index < len(secs):
            return {"error": f"section index must be 0..{len(secs) - 1}"}
        return an.section_detail(self.analysis, index)

    def get_props(self):
        return {
            "props": self.layout["props"],
            "groups": {k: v for k, v in self.groups.items() if v},
            "layout_notes": self.layout["notes"],
            "relay_min_seconds": self.setup.relay_min_ms / 1000,
            "palette": self.show.palette,
        }

    def list_effects(self, start: float | None = None, end: float | None = None):
        out = []
        for e in self.show.effects:
            if start is not None and e.end <= start:
                continue
            if end is not None and e.start >= end:
                continue
            out.append({"id": e.id, "type": e.type, "targets": e.targets, "start": e.start, "end": e.end,
                        "layer": e.layer, "blend": e.blend, "params": e.params, "note": e.note})
        return {"count": len(out), "effects": out[:200]}

    def _targets(self, names):
        return resolve_targets(self.setup, self.groups, names)

    def _snap(self, t: float) -> float:
        beats = self.analysis.get("beats") or []
        if not beats:
            return round(t, 3)
        import bisect
        i = bisect.bisect_left(beats, t)
        cands = [b for b in (beats[i - 1] if i else None, beats[i] if i < len(beats) else None) if b is not None]
        b = min(cands, key=lambda x: abs(x - t))
        return round(b if abs(b - t) < 0.2 else t, 3)

    def add_effects(self, effects: list[dict]):
        added, errors = [], []
        secs = self.analysis["sections"]
        dur = self.show.duration
        for i, e in enumerate(effects):
            try:
                if e.get("section") is not None:
                    s = secs[int(e["section"])]
                    start, end = e.get("start", s["start"]), e.get("end", s["end"])
                else:
                    start, end = float(e["start"]), float(e["end"])
                start, end = max(0.0, self._snap(float(start))), min(dur, self._snap(float(end)))
                if e.get("type") not in CATALOG:
                    raise ValueError(f"unknown effect type {e.get('type')}")
                targets = self._targets(e.get("targets"))
                if not targets:
                    raise ValueError(f"no valid targets in {e.get('targets')}")
                if end - start < 0.05:
                    raise ValueError("effect is too short")
                fx = Effect(type=e["type"], targets=targets, start=start, end=end,
                            layer=int(e.get("layer", 0)), blend=e.get("blend", "max"),
                            params=e.get("params") or {}, note=e.get("note", ""))
                self.show.effects.append(fx)
                added.append(fx.id)
            except Exception as ex:
                errors.append({"index": i, "error": str(ex)})
        self.log(f"Added {len(added)} effects" + (f" ({len(errors)} rejected)" if errors else ""))
        return {"added": added, "errors": errors}

    def update_effect(self, id: str, changes: dict):
        for e in self.show.effects:
            if e.id == id:
                data = e.model_dump()
                if "targets" in changes:
                    changes["targets"] = self._targets(changes["targets"]) or e.targets
                if "params" in changes and isinstance(changes["params"], dict):
                    changes["params"] = {**e.params, **changes["params"]}
                data.update({k: v for k, v in changes.items() if k in data and k != "id"})
                new = Effect.model_validate(data)
                self.show.effects[self.show.effects.index(e)] = new
                self.log(f"Updated {e.type} at {e.start:.1f}s")
                return {"ok": True}
        return {"error": "no such effect"}

    def remove_effects(self, ids=None, start=None, end=None, targets=None):
        before = len(self.show.effects)
        tset = set(self._targets(targets)) if targets else None

        def keep(e: Effect):
            if ids and e.id in ids:
                return False
            if start is not None and end is not None and e.start < end and e.end > start:
                if tset is None or set(e.targets) & tset:
                    return False
            return True

        self.show.effects = [e for e in self.show.effects if keep(e)]
        n = before - len(self.show.effects)
        self.log(f"Removed {n} effects")
        return {"removed": n}

    def set_palette(self, colors: list[str]):
        self.show.palette = colors
        self.log("Palette: " + " ".join(colors))
        return {"ok": True}

    def finish(self, summary: str):
        self.summary, self.done = summary, True
        return {"ok": True}

    def call(self, name: str, args: dict):
        fn = getattr(self, name, None)
        if fn is None or name.startswith("_") or name == "call":
            return {"error": f"unknown tool {name}"}
        try:
            return fn(**args)
        except TypeError as e:
            return {"error": f"bad arguments: {e}"}


def _inspiration_text(inspiration: list[dict] | None) -> str:
    if not inspiration:
        return ""
    from .reference import REFERENCE_NOTE
    return "\n\nInspiration videos:\n" + REFERENCE_NOTE + "\n" + json.dumps(inspiration)


def designer_messages(show: Show, setup: Setup, analysis: dict, request: str, mode: str,
                      selection: tuple[float, float] | None = None, log: Callable[[str], None] = lambda m: None,
                      inspiration: list[dict] | None = None):
    d = Designer(show, setup, analysis, log)
    catalog = json.dumps(catalog_public(), indent=0)
    if mode == "design":
        task = ("Design a complete show for this song from scratch (the timeline is empty).\n"
                f"Style request from the user: {request or '(none - use your judgement)'}")
    else:
        task = ("Edit the existing show according to the user's request. Inspect the current effects "
                "with list_effects first; change only what is needed.\n"
                f"User request: {request}")
        labels = labels_brief(show, analysis)
        if labels:
            task += "\n\nThe user's labels for parts of the track (" + LABELS_NOTE + "):\n" + json.dumps(labels)
        if selection:
            task += (f"\n\nThe user has highlighted {selection[0]:.2f}s-{selection[1]:.2f}s on the timeline. "
                     "Unless they say otherwise, 'this', 'here' or 'this part' means that range: only change "
                     "effects inside it (split effects at the range edges if needed).")
    return [
        {"role": "system", "content": SYSTEM + "\n\nEffect catalog:\n" + catalog},
        {"role": "user", "content": task + _inspiration_text(inspiration) + "\n\nHardware:\n" + json.dumps(d.get_props())},
    ]


def run_designer(show: Show, setup: Setup, analysis: dict, request: str, mode: str,
                 log: Callable[[str], None], settings: dict | None = None,
                 selection: tuple[float, float] | None = None, usage=None,
                 inspiration: list[dict] | None = None) -> tuple[Show, str]:
    """mode: 'design' (build a full show) or 'edit' (change the current show)."""
    cfg = ai_config(settings)
    if not cfg["api_key"]:
        raise AIError("No OpenAI API key. Add it on the Setup page (AI section) or set OPENAI_API_KEY.")
    from openai import OpenAI

    client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"])
    d = Designer(show, setup, analysis, log)
    messages = designer_messages(show, setup, analysis, request, mode, selection, log, inspiration)
    log(f"Asking {cfg['model']}…")
    for step in range(MAX_STEPS):
        try:
            resp = client.chat.completions.create(model=cfg["model"], messages=messages, tools=TOOLS,
                                                  tool_choice="auto")
        except Exception as e:
            raise AIError(f"OpenAI request failed: {e}") from e
        if usage is not None:
            usage.add(resp)
        msg = resp.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))
        if not msg.tool_calls:
            if msg.content:
                d.summary = msg.content
            break
        for tc in msg.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            if tc.function.name.startswith("get_") or tc.function.name == "list_effects":
                log(f"Looking at {tc.function.name.replace('get_', '').replace('_', ' ')}"
                    + (f" {args.get('index')}" if "index" in args else ""))
            result = d.call(tc.function.name, args)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)[:20000]})
        if d.done:
            break
    return d.show, d.summary or "Done."


# ------------------------------------------------------------- director --
# The AI plans each section (which lights do what, how fast); plain code places the
# effects (choreo.py) and checks the result (critic.py). The check results go back to
# the AI for a revision. This works much better than letting a model place hundreds of
# raw effects: those tend to pile up on the same lights and blur into "everything on".

DIRECTOR_ROUNDS = 3

DIRECTOR_SYSTEM = """You are the director of a music-synchronised holiday light show for a home display.
You do not place individual effects. You write a PLAN: a few named looks, and which look each
section of the song uses. Code turns the plan into effects, then measures the result and sends
you a report so you can improve the plan.

How the hardware works
- "relay" props are basic on/off lights with a fixed bulb colour: no dimming, no colour change.
- "rgb" props are one colour at a time and can fade; "pixels" are addressable; "dimmer" dims one colour.
- Prop positions come from where each light is drawn on the house photo (x 0=left..1=right, y 0=top..1=bottom),
  with neighbours, height rank and focal candidates. Light names are only labels the user typed: never infer
  a light's position, size or role from its name.

""" + PRINCIPLES + """

## How to direct (most important first)
1. Give each prop a job, like instruments in a band. Typically some props keep time (blink /
   alternate on the beat), some carry movement (chase / bounce across the house in spatial order),
   colour props carry colour (glow / color_step), and the rest REST (dark). Keep jobs consistent
   through a song: the same props keep time in every chorus.
2. Not everything plays all the time. Quiet sections: few props, slow rates (bar / two_bars),
   steady or glow. Medium: more props, two_beats. High: most props, beat or half_beat. The number
   of active props and the speed must rise and fall with the section's energy level.
3. Repeated music gets repeated lighting: sections with the same song + group + level use the SAME
   look. Use a variation (e.g. "faster", "hits", "fuller") only for the payoff, typically the last chorus.
4. Different parts move at different speeds (e.g. colour per bar, chase per beat).
5. Change looks at section boundaries; set up big entrances with transition_in "blackout_beat".
   If the user labelled parts of the track (user_labels), honour them: give a labelled moment a look
   that matches its label, and reuse that look wherever the same label appears.
6. Start each song on purpose (transition_in "build_in" on its first section) and end it on purpose
   (finale: true on its last section).

## Plan format (reply with ONE JSON object, nothing else)
{
  "summary": "1-3 sentences for the user describing the concept",
  "looks": {
    "<look name>": {
      "note": "short reason",
      "parts": [ {"props": [<prop ids, prop names or group names>], "pattern": "<pattern>",
                  "rate": "<rate>", "width": <int, chase/bounce only>, "direction": "forward|backward",
                  "colors": [<hex>, ... optional, rgb props only],
                  "follow": "<instrument, optional: step on its hits instead of the rate>",
                  "only_when": "<instrument part, optional: lit only while it plays>"} ],
      "hits": <true = resting props punch on the strongest accents>
    }
  },
  "sections": [ {"index": <section index>, "look": "<look name>", "variation": "<variation>",
                 "transition_in": "<transition>", "finale": <bool>} ]   // one entry for EVERY section
}
A prop is used by at most one part of a look (later parts skip props already used); props in no
part rest. List props in spatial order for chases (use the left_to_right etc. groups).

## Instruments (when the song analysis has "instruments")
The song was split into drums (kick / snare / hi-hat), bass, vocals, piano, guitar and melody (other
instruments), with when each one plays and its hits per section. Use it to make lights PLAY ALONG:
- Give props instrument jobs that people can recognise: e.g. one group "follow": "kick", another
  "follow": "snare", a focal prop "only_when": "vocals" (on while the singer sings, dark between lines),
  RGB props "follow": "melody" or "piano" with color_step.
- "follow" works with blink, alternate, call_response, random, color_step and build (chase/bounce/steady
  ignore it). Prefer kick, snare, bass and vocals for basic (relay) lights; hihat is too fast for them.
- When an instrument enters or drops out, the lighting should change with it.
Keep the rest of the rules: jobs stay consistent, repeated music gets the same look.
"""


def _director_reference(setup: Setup, analysis: dict) -> str:
    from . import choreo
    return json.dumps({
        "patterns": choreo.PATTERNS,
        "rates": {k: f"{v} beat(s) per step" for k, v in choreo.RATES.items()},
        "variations": choreo.VARIATIONS,
        "transitions": {k: v for k, v in choreo.TRANSITIONS.items() if v},
        "fastest_usable_rate_for_basic_lights_per_song": choreo.allowed_rates(analysis, setup),
        "note": "Rates that are too fast for basic (relay) lights are slowed down automatically.",
    }, indent=1)


def _follow_options() -> dict:
    from .choreo import FOLLOW
    return FOLLOW


def _song_brief(analysis: dict, show: Show | None = None) -> dict:
    keep = ("index", "song", "start", "end", "bars", "label", "level", "group", "energy", "energy_change")
    labels = labels_brief(show, analysis) if show else []
    return {
        **({"user_labels": labels, "user_labels_note": LABELS_NOTE} if labels else {}),
        "duration": analysis["duration"],
        "songs": analysis.get("songs", []),
        "sections": [{k: s.get(k) for k in keep} for s in analysis.get("sections", [])],
        "note": "group letters are per song: (song, group) identifies repeated music",
        **({"instruments": an._ins().overview(analysis),
            "instruments_by_section": [{"index": sec["index"], **an._ins().section_summary(
                analysis, sec["start"], sec["end"], compact=True)} for sec in analysis.get("sections", [])],
            "follow_options": _follow_options()}
           if analysis.get("instruments") else {}),
    }


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        a, b = text.find("{"), text.rfind("}")
        if a >= 0 and b > a:
            return json.loads(text[a:b + 1])
        raise


def _merge_plan(old: dict | None, new: dict) -> dict:
    """A revision may send only the looks/sections it changes."""
    if not old:
        return new
    secs = {int(e["index"]): e for e in old.get("sections", []) if isinstance(e, dict) and "index" in e}
    for e in new.get("sections", []) or []:
        if isinstance(e, dict) and "index" in e:
            secs[int(e["index"])] = e
    return {"summary": new.get("summary") or old.get("summary", ""),
            "looks": {**old.get("looks", {}), **(new.get("looks") or {})},
            "sections": [secs[k] for k in sorted(secs)]}


def director_messages(show: Show, setup: Setup, analysis: dict, request: str,
                      inspiration: list[dict] | None = None) -> list[dict]:
    layout = describe_layout(setup)
    hardware = {"props": layout["props"],
                "groups": {k: v for k, v in target_groups(setup, layout).items() if v},
                "layout_notes": layout["notes"]}
    return [
        {"role": "system", "content": DIRECTOR_SYSTEM + "\n\nReference:\n" + _director_reference(setup, analysis)},
        {"role": "user", "content": (
            f"Style request from the user: {request or '(none - use your judgement)'}\n"
            f"Show palette (for rgb props): {show.palette}\n\n"
            "Song analysis:\n" + json.dumps(_song_brief(analysis, show)) + _inspiration_text(inspiration)
            + "\n\nHardware:\n" + json.dumps(hardware))},
    ]


def run_director(show: Show, setup: Setup, analysis: dict, request: str,
                 log: Callable[[str], None], settings: dict | None = None, usage=None,
                 inspiration: list[dict] | None = None,
                 selection: tuple[float, float] | None = None) -> tuple[Show, str]:
    """Design a whole show (or only the part in `selection`; the caller clears that part first): AI plan -> choreographer -> critic -> revised plan (a few rounds)."""
    from . import choreo, critic

    cfg = ai_config(settings)
    if not cfg["api_key"]:
        raise AIError("No OpenAI API key. Add it on the Setup page (AI section) or set OPENAI_API_KEY.")
    from openai import OpenAI

    client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"])
    messages = director_messages(show, setup, analysis, request, inspiration)
    check_analysis = analysis
    if selection:
        a, b = selection
        check_analysis = choreo.range_analysis(analysis, a, b)
        idx = [s["index"] for s in check_analysis["sections"]]
        if not idx:
            raise AIError("The highlighted part is too short to design")
        messages[1]["content"] += (
            f"\n\nONLY design the highlighted part of the track, {a:.2f}s to {b:.2f}s (sections {idx[0]}-{idx[-1]}"
            f" of song {check_analysis['sections'][0].get('song', 0) + 1}). Send plan entries only for those sections. "
            "The rest of the show is kept as it is; anything outside the highlighted part is discarded.")
        log(f"Designing only {idx[0]}-{idx[-1]} ({len(idx)} section(s))")
    if inspiration:
        log("Using inspiration: " + ", ".join(i["name"] for i in inspiration))
    use_json_mode = True
    plan: dict | None = None
    best = None   # (score, effects, plan, crit)
    for rnd in range(DIRECTOR_ROUNDS):
        log(f"Asking {cfg['model']} for a plan…" if rnd == 0 else f"Revising the plan (round {rnd + 1})…")
        kw = {"model": cfg["model"], "messages": messages}
        try:
            resp = client.chat.completions.create(**kw, **({"response_format": {"type": "json_object"}}
                                                           if use_json_mode else {}))
        except Exception as e:
            if not use_json_mode:
                raise AIError(f"OpenAI request failed: {e}") from e
            use_json_mode = False          # some compatible servers don't support JSON mode
            try:
                resp = client.chat.completions.create(**kw)
            except Exception as e2:
                raise AIError(f"OpenAI request failed: {e2}") from e2
        if usage is not None:
            usage.add(resp)
        text = resp.choices[0].message.content or ""
        messages.append({"role": "assistant", "content": text})
        try:
            plan = _merge_plan(plan, _parse_json(text))
        except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
            log("The plan was not valid JSON")
            messages.append({"role": "user", "content": "That was not a valid JSON object. Reply with the plan JSON only."})
            continue
        effects, problems = choreo.choreograph(show, setup, analysis, plan)
        if selection:
            effects = choreo.clip_effects(effects, *selection)
            idx_set = {s["index"] for s in check_analysis["sections"]}
            problems = [p for p in problems if not re.match(r"section (\d+) has no plan entry", p)
                        or int(re.match(r"section (\d+)", p).group(1)) in idx_set]
        crit = critic.critique(show.model_copy(update={"effects": effects}), setup, check_analysis, plan=plan)
        log(f"Plan: {len(plan.get('looks', {}))} looks, {len(effects)} effects, score {crit['score']}/100"
            + (f", {len(crit['issues'])} issue(s)" if crit["issues"] else ""))
        if best is None or crit["score"] > best[0] or (crit["score"] == best[0] and not problems):
            best = (crit["score"], effects, plan, crit)
        if not crit["issues"] and not problems:
            break
        if rnd < DIRECTOR_ROUNDS - 1:
            fb = "Results of your plan:\n"
            if problems:
                fb += "Plan problems:\n" + "\n".join(f"- {p}" for p in problems[:30]) + "\n"
            fb += critic.report(crit)
            fb += ("\n\nRevise the plan to fix these issues while keeping what works. Reply with the plan JSON; "
                   "you may send only the looks and sections you change.")
            messages.append({"role": "user", "content": fb})

    if best is None:
        raise AIError("The AI did not return a usable plan. Try again, or use Quick design.")
    score, effects, plan, crit = best
    show.effects = show.effects + effects
    show.plan = _merge_plan(show.plan, plan) if selection else plan
    summary = (plan.get("summary") or "Designed the show.").strip()
    summary += f" (Check score {score}/100"
    summary += f"; {len(crit['issues'])} issue(s) left)" if crit["issues"] else ")"
    return show, summary


# ------------------------------------------------------------- estimates --

def _tok(text: str) -> int:
    return len(text) // 4 + 1          # ~4 characters per token for English/JSON


def estimate_tokens(show: Show, setup: Setup, analysis: dict, kind: str,
                    inspiration: list[dict] | None = None) -> tuple[dict, dict]:
    """(low, high) token guesses for one AI design or one chat message, from the real prompt size.
    Output includes the model's hidden reasoning, which is billed as output."""
    n_secs = len(analysis.get("sections") or [])
    if kind == "design":
        base = sum(_tok(m["content"]) for m in director_messages(show, setup, analysis, "", inspiration))
        plan = 60 * n_secs + 1200                       # the plan JSON
        reasoning = 2 * plan
        report = 30 * n_secs + 300                      # critic report sent back each revision
        low = {"input": base, "cached": 0, "output": plan + reasoning}
        high_in = base + (base + plan + report) + (base + 2 * plan + 2 * report)   # three rounds
        return low, {"input": high_in, "cached": 0, "output": 3 * (plan + reasoning)}
    base = sum(_tok(m["content"]) for m in designer_messages(show, setup, analysis, "x", "edit", inspiration=inspiration))
    base += _tok(json.dumps(TOOLS))
    effects = _tok(json.dumps(Designer(show, setup, analysis, lambda m: None).list_effects())) // 2
    low_steps, high_steps = 3, 10                       # each step resends the conversation so far
    low_in = sum(base + i * 400 for i in range(low_steps))
    high_in = sum(base + effects + i * 900 for i in range(high_steps))
    return ({"input": low_in, "cached": 0, "output": 1500},
            {"input": high_in, "cached": 0, "output": 8000})
