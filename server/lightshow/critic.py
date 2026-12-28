"""Show critic: renders a show and measures it against the design rules.

The checks turn "does this look choreographed?" into numbers per section:
how many lights are on, how often they switch, whether that follows the
music's energy, whether repeated music looks the same, whether big entrances
get a dark moment first, and so on. The AI designer gets the report back and
revises its plan; the rule-based designer uses the score to pick its best try.
"""
from __future__ import annotations

import numpy as np

from .models import Setup, Show
from .render import prop_offsets, render_show

# how much each kind of issue costs (score starts at 100)
WEIGHTS = {"static_peak": 8, "flat_peak": 6, "busy_quiet": 5, "energy_order": 6, "too_fast": 4,
           "inconsistent_repeat": 3, "no_contrast": 2, "no_drop_setup": 3, "too_dark": 5, "off_beat": 5}


def on_states(frames: np.ndarray, setup: Setup) -> np.ndarray:
    """(frames, props) bool: is each prop visibly lit?"""
    offs = prop_offsets(setup)
    cols = []
    for p in setup.props:
        o, c = offs[p.id]
        level = frames[:, o:o + c].max(axis=1)
        cols.append(level > (127 if p.kind == "relay" else 77))
    return np.stack(cols, axis=1) if cols else np.zeros((len(frames), 0), bool)


def _motion(seg: np.ndarray, fps: int) -> float:
    """Visible changes per second: moments where any light switches (changes within 50 ms count once).
    A chase stepping every beat is as busy as a flash every beat, however few lights it uses."""
    if len(seg) < 2:
        return 0.0
    ch = np.nonzero(np.any(seg[1:] != seg[:-1], axis=1))[0]
    if len(ch) == 0:
        return 0.0
    gap = max(1, int(0.05 * fps))
    n = 1 + int((np.diff(ch) > gap).sum())
    return n / (len(seg) / fps)


def _activity(on_share: float, motion: float) -> float:
    # three visible changes per second counts as fully busy
    return 0.4 * on_share + 0.6 * min(1.0, motion / 3.0)


def critique(show: Show, setup: Setup, analysis: dict, frames: np.ndarray | None = None,
             plan: dict | None = None) -> dict:
    """plan (optional): sections the plan deliberately varies are not held to their repeat's look."""
    fps = setup.fps
    if frames is None:
        frames = render_show(show, setup, analysis)
    on = on_states(frames, setup)
    n_props = max(1, on.shape[1])
    secs = analysis.get("sections") or []
    issues: list[dict] = []

    def issue(check, section, msg):
        issues.append({"check": check, "section": section, "message": msg})

    # ---- per-section metrics
    rows = []
    for s in secs:
        i0, i1 = int(s["start"] * fps), min(len(on), int(s["end"] * fps))
        seg = on[i0:i1]
        dur = max((i1 - i0) / fps, 1e-3)
        toggles = float(np.abs(np.diff(seg.astype(np.int8), axis=0)).sum() / dur / n_props) if len(seg) > 1 else 0.0
        on_share = float(seg.mean()) if seg.size else 0.0
        motion = _motion(seg, fps)
        rows.append({"index": s["index"], "song": s.get("song", 0), "label": s.get("label"), "level": s.get("level"),
                     "group": s.get("group"), "start": s["start"], "seconds": round(dur, 1),
                     "on_share": round(on_share, 2), "switches_per_light_per_s": round(toggles, 2),
                     "changes_per_s": round(motion, 2), "activity": round(_activity(on_share, motion), 2),
                     "per_light_on": seg.mean(axis=0) if seg.size else np.zeros(n_props)})

    level_rank = {"low": 0, "medium": 1, "high": 2}
    by_song: dict[int, list[dict]] = {}
    for r in rows:
        by_song.setdefault(r["song"], []).append(r)

    for r in rows:
        i, lvl = r["index"], r["level"]
        if lvl == "high" and r["seconds"] > 6 and r["on_share"] > 0.85 and r["switches_per_light_per_s"] < 0.15:
            issue("static_peak", i, f"high-energy {r['label']} has nearly every light on and not moving "
                                    f"for {r['seconds']:.0f}s; it reads as flat, not big")
        if lvl in ("medium", "high") and r["on_share"] < 0.08:
            issue("too_dark", i, f"{lvl}-energy {r['label']} is almost dark ({r['on_share']:.0%} on)")
        if r["switches_per_light_per_s"] > 3.5:
            issue("too_fast", i, f"lights switch {r['switches_per_light_per_s']:.1f}x per second; too fast for "
                                 "relays and tiring to watch")

    # ---- activity follows energy (within each song)
    for song, rs in by_song.items():
        mean = {lv: float(np.mean([r["activity"] for r in rs if r["level"] == lv]))
                for lv in level_rank if any(r["level"] == lv for r in rs)}
        lv_sorted = sorted(mean, key=level_rank.get)
        for lo, hi in zip(lv_sorted, lv_sorted[1:]):
            if mean[hi] < mean[lo] - 0.03:
                issue("energy_order", None, f"song {song + 1}: {hi}-energy sections are calmer on average "
                                            f"({mean[hi]:.2f}) than {lo}-energy ones ({mean[lo]:.2f})")
        for r in rs:
            if r["level"] == "low" and "high" in mean and r["activity"] > mean["high"] + 0.05:
                issue("busy_quiet", r["index"], f"low-energy {r['label']} (activity {r['activity']:.2f}) is busier "
                                                f"than this song's high-energy sections ({mean['high']:.2f})")
            if r["level"] == "high" and "low" in mean and r["activity"] < mean["low"] + 0.05:
                issue("flat_peak", r["index"], f"high-energy {r['label']} (activity {r['activity']:.2f}) is no busier "
                                               f"than this song's quiet sections ({mean['low']:.2f})")

    # ---- repeated music should look the same
    varied = {int(e["index"]) for e in (plan or {}).get("sections", [])
              if isinstance(e, dict) and "index" in e and (str(e.get("variation") or "none") != "none"
                                                         or e.get("transition_in") == "build_in")}
    first: dict[tuple, dict] = {}
    for r in rows:
        key = (r["song"], r["group"], r["level"])
        if r["index"] in varied:
            continue
        if key not in first:
            first[key] = r
            continue
        f = first[key]
        if np.abs(r["per_light_on"] - f["per_light_on"]).mean() > 0.25 or \
                abs(r["switches_per_light_per_s"] - f["switches_per_light_per_s"]) > max(0.4, 0.5 * f["switches_per_light_per_s"]):
            issue("inconsistent_repeat", r["index"], f"repeats section {f['index']} (same music, group {r['group']}) "
                                                     "but looks quite different")

    # ---- neighbours with different music should look different
    for prev, r in zip(rows, rows[1:]):
        if prev["song"] != r["song"] or (prev["group"] == r["group"] and prev["level"] == r["level"]):
            continue
        if np.abs(r["per_light_on"] - prev["per_light_on"]).mean() < 0.08 and \
                abs(r["changes_per_s"] - prev["changes_per_s"]) < 0.25:
            issue("no_contrast", r["index"], f"{r['label']} looks the same as the {prev['label']} before it, "
                                             "although the music changes")

    # ---- a dark moment before big entrances
    for s, prev in zip(secs[1:], secs):
        if s.get("song") != prev.get("song") or s.get("level") != "high" or s.get("energy_change", 0) < 0.1:
            continue
        t = int(s["start"] * fps)
        tail = on[max(0, t - fps // 2):t].mean() if t > 0 else 0.0
        head = on[t:t + 2 * fps].mean()
        if tail > 0.5 and tail >= head - 0.1:
            issue("no_drop_setup", s["index"], f"the {s.get('label')} entrance at {s['start']:.0f}s has no dip "
                                               "before it (try blackout_beat)")

    # ---- lights switch on with the music
    beats = np.asarray(analysis.get("beats") or [], dtype=float)
    sync = None
    if len(beats) > 1:
        grid = np.sort(np.concatenate([beats, beats[:-1] + np.diff(beats) / 2, analysis.get("accents") or []]))
        rises = np.nonzero(np.diff(on.astype(np.int8), axis=0) > 0)[0] + 1
        if len(rises):
            t = rises / fps
            j = np.clip(np.searchsorted(grid, t), 1, len(grid) - 1)
            err = np.minimum(np.abs(t - grid[j - 1]), np.abs(t - grid[j]))
            sync = float((err < 0.06).mean())
            if sync < 0.7:
                issue("off_beat", None, f"only {sync:.0%} of light switch-ons land on a beat")

    score = 100.0
    for k in WEIGHTS:
        n = sum(1 for x in issues if x["check"] == k)
        score -= WEIGHTS[k] * min(n, 3) * (1 if n <= 1 else 0.8)
    for r in rows:
        del r["per_light_on"]
    return {"score": round(max(0.0, score)), "issues": issues, "sections": rows, "sync": sync}


def report(crit: dict, limit: int = 40) -> str:
    """Plain-text report for the AI (and logs)."""
    lines = [f"Score {crit['score']}/100, {len(crit['issues'])} issue(s)."]
    for x in crit["issues"][:limit]:
        where = f"section {x['section']}" if x["section"] is not None else "show"
        lines.append(f"- [{x['check']}] {where}: {x['message']}")
    lines.append("Per section (on = share of lights on, changes = visible changes per second, "
                 "switches = per light per second, activity 0..1):")
    for r in crit["sections"]:
        lines.append(f"  {r['index']:>3} song {r['song'] + 1} {r['label']:<7} {r['level']:<6} group {r['group']} "
                     f"on {r['on_share']:.2f} changes {r['changes_per_s']:.2f} "
                     f"switches {r['switches_per_light_per_s']:.2f} activity {r['activity']:.2f}")
    return "\n".join(lines)
