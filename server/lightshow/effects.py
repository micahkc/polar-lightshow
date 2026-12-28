"""Effect library.

Every effect renders a block of frames at once:  render(ctx) -> float array
of shape (frames, nodes, 3) with values 0..1.  "Nodes" are the lights the
effect targets laid end to end in target order (an RGB strip is 1 node, an
addressable strip is N nodes, a relay is 1 node).  Chases, wipes and rainbows
therefore run across several props, e.g. a chase over 8 relays.

Any numeric parameter may be a constant or a value curve:
    {"from": 0, "to": 1}                     linear ramp over the effect
    {"points": [[0, 0], [0.5, 1], [1, 0]]}   keyframes (time 0..1 -> value)
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass

import numpy as np


# ------------------------------------------------------------------ helpers --

def hex_to_rgb(h: str) -> np.ndarray:
    h = str(h).strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return np.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)], dtype=np.float32)
    except ValueError:
        return np.ones(3, dtype=np.float32)


@dataclass
class Ctx:
    """Everything an effect needs to render one block."""
    t: np.ndarray            # (F,) absolute times of frames
    u: np.ndarray            # (F,) normalised 0..1 position inside the effect
    start: float
    end: float
    n: int                   # number of nodes
    params: dict
    palette: list[str]
    music: "Music"
    seed: int

    def num(self, key: str, default: float) -> np.ndarray:
        """Numeric param as a per-frame array (supports value curves)."""
        v = self.params.get(key, default)
        if isinstance(v, dict):
            if "points" in v:
                pts = sorted((float(a), float(b)) for a, b in v["points"])
                return np.interp(self.u, [p[0] for p in pts], [p[1] for p in pts]).astype(np.float32)
            a, b = float(v.get("from", default)), float(v.get("to", default))
            return (a + (b - a) * self.u).astype(np.float32)
        try:
            return np.full(len(self.t), float(v), dtype=np.float32)
        except (TypeError, ValueError):
            return np.full(len(self.t), float(default), dtype=np.float32)

    def scalar(self, key: str, default: float) -> float:
        v = self.params.get(key, default)
        try:
            return float(v)
        except (TypeError, ValueError):
            return float(default)

    def colors(self) -> np.ndarray:
        c = self.params.get("colors")
        if not c and self.params.get("color"):
            c = [self.params["color"]]
        if not c:
            c = self.palette or ["#ffffff"]
        if isinstance(c, str):
            c = [c]
        return np.stack([hex_to_rgb(x) for x in c])

    def events(self) -> np.ndarray:
        """Trigger times inside the effect (beat, downbeat, onset, ...)."""
        trig = self.params.get("trigger", "beat")
        every = max(1, int(self.scalar("every", 1)))
        m = self.music
        src = {
            "beat": m.beats, "downbeat": m.downbeats, "bar": m.downbeats,
            "onset": m.onsets, "accent": m.accents, "half_beat": m.half_beats,
            "start": np.array([self.start]),
        }.get(trig)
        if src is None:              # an instrument: kick, snare, vocals... (beats if the song has no such data)
            src = m.hits.get(trig, m.onsets if trig in INSTRUMENT_HITS and len(m.onsets) else m.beats)
        ev = src[(src >= self.start - 1e-3) & (src < self.end)]
        ev = ev[::every]
        if len(ev) == 0 or trig == "start":
            ev = np.array([self.start])
        return ev


class Music:
    """Beat grid + envelopes with helpers for beat-relative time."""

    def __init__(self, analysis: dict | None, duration: float):
        a = analysis or {}
        beats = np.array(a.get("beats") or np.arange(0, max(duration, 1), 0.5), dtype=np.float64)
        if len(beats) < 2:
            beats = np.arange(0, max(duration, 1), 0.5)
        self.period = float(np.median(np.diff(beats)))
        self.beats = beats
        self.downbeats = np.array(a.get("downbeats") or beats[::4], dtype=np.float64)
        self.onsets = np.array(a.get("onsets") or [], dtype=np.float64)
        self.accents = np.array(a.get("accents") or [], dtype=np.float64)
        self.half_beats = np.sort(np.concatenate([beats, beats[:-1] + np.diff(beats) / 2]))
        self.rate = float(a.get("envelope_rate", 20))
        self.env = {k: np.array(a.get(k) or [0.5], dtype=np.float32) for k in ("energy", "low", "mid", "high")}
        ins = a.get("instruments") or {}
        self.hits = {k: np.array(v, dtype=np.float64) for k, v in (ins.get("hits") or {}).items()}
        self.phrases = {k: np.array(v, dtype=np.float64).reshape(-1, 2) for k, v in (ins.get("phrases") or {}).items()}
        self.inst_rate = float(ins.get("envelope_rate", 20))
        self.inst_env = {k: np.array(v, dtype=np.float32) for k, v in (ins.get("env") or {}).items() if v}

    def playing(self, name: str, t: np.ndarray, fade: float = 0.08) -> np.ndarray | None:
        """0..1 per time: is this instrument playing (soft edges). None if the song has no such data."""
        ph = self.phrases.get(name)
        if ph is None:
            return None
        out = np.zeros(len(t), dtype=np.float32)
        for s, e in ph:
            if e < t[0] - fade or s > t[-1] + fade:
                continue
            up = np.clip((t - s + fade) / fade, 0, 1)
            down = np.clip((e + fade - t) / fade, 0, 1)
            out = np.maximum(out, np.minimum(up, down))
        return out

    def beat_pos(self, t: np.ndarray) -> np.ndarray:
        """Continuous beat index (2.5 = halfway between beat 2 and 3)."""
        idx = np.arange(len(self.beats), dtype=np.float64)
        pos = np.interp(t, self.beats, idx)
        before, after = t < self.beats[0], t > self.beats[-1]
        pos[before] = (t[before] - self.beats[0]) / self.period
        pos[after] = idx[-1] + (t[after] - self.beats[-1]) / self.period
        return pos

    def envelope(self, name: str, t: np.ndarray) -> np.ndarray:
        if name in self.inst_env:
            e = self.inst_env[name]
            return np.interp(t * self.inst_rate, np.arange(len(e)), e).astype(np.float32)
        e = self.env.get(name, self.env["energy"])
        return np.interp(t * self.rate, np.arange(len(e)), e).astype(np.float32)


def _since_last(t: np.ndarray, ev: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each frame: seconds since the most recent event, and that event's index."""
    i = np.searchsorted(ev, t, side="right") - 1
    valid = i >= 0
    dt = np.where(valid, t - ev[np.clip(i, 0, None)], 1e9)
    return dt, i


def _out(ctx: Ctx, rgb: np.ndarray) -> np.ndarray:
    """Broadcast to (F, N, 3)."""
    if rgb.ndim == 2:  # (F, 3)
        rgb = np.repeat(rgb[:, None, :], ctx.n, axis=1)
    return rgb.astype(np.float32)


# ------------------------------------------------------------------ effects --

def fx_solid(ctx: Ctx):
    c = ctx.colors()
    if len(c) > 1 and ctx.n > 1:  # spread multiple colours across nodes
        per = c[np.arange(ctx.n) % len(c)]
        return np.repeat(per[None], len(ctx.t), axis=0) * ctx.num("brightness", 1)[:, None, None]
    return _out(ctx, c[0][None, :] * ctx.num("brightness", 1)[:, None])


def fx_fade(ctx: Ctx):
    """Cross-fade through the colours over the effect, with a brightness curve."""
    c = ctx.colors()
    if len(c) == 1:
        rgb = np.repeat(c, len(ctx.t), axis=0)
    else:
        x = ctx.u * (len(c) - 1)
        i = np.clip(np.floor(x).astype(int), 0, len(c) - 2)
        f = (x - i)[:, None]
        rgb = c[i] * (1 - f) + c[i + 1] * f
    b = ctx.num("brightness", 1) if "brightness" in ctx.params else \
        ctx.num("from_brightness", 0) + (ctx.num("to_brightness", 1) - ctx.num("from_brightness", 0)) * ctx.u
    return _out(ctx, rgb * b[:, None])


def _pattern_mask(ctx: Ctx, ev_index: np.ndarray) -> np.ndarray:
    """(F, N) mask of which nodes are lit for the current event."""
    pattern = ctx.params.get("pattern", "all")
    n = ctx.n
    nodes = np.arange(n)
    k = np.clip(ev_index, 0, None)[:, None]
    if pattern == "alternate":   # odd/even nodes swap each event
        return ((nodes[None, :] + k) % 2 == 0).astype(np.float32)
    if pattern == "sequence":    # one node per event, in order (a chase)
        return (nodes[None, :] == k % n).astype(np.float32)
    if pattern == "bounce":
        period = max(1, 2 * n - 2)
        pos = k % period
        pos = np.where(pos >= n, period - pos, pos)
        return (nodes[None, :] == pos).astype(np.float32)
    if pattern == "random":
        rng = np.random.default_rng(ctx.seed)
        picks = rng.integers(0, n, size=int(k.max()) + 1 if len(k) else 1)
        return (nodes[None, :] == picks[k]).astype(np.float32)
    if pattern == "half":        # first half / second half
        return ((nodes[None, :] < n / 2) == (k % 2 == 0)).astype(np.float32)
    return np.ones((len(ctx.t), n), dtype=np.float32)


def fx_pulse(ctx: Ctx):
    """Flash on each trigger and decay. With pattern = alternate / sequence /
    bounce / random / half it becomes a beat-driven chase or swap."""
    ev = ctx.events()
    dt, i = _since_last(ctx.t, ev)
    decay = ctx.scalar("decay", 0.6 * ctx.music.period)
    hold = ctx.scalar("hold", 0.0)
    level = np.where(dt < hold, 1.0, np.exp(-np.maximum(dt - hold, 0) / max(decay, 1e-3) * 2.3))
    level = np.where(i >= 0, level, 0.0)
    floor = ctx.num("floor", 0.0)
    level = floor + (1 - floor) * level
    c = ctx.colors()
    rgb = c[np.clip(i, 0, None) % len(c)]                     # colour changes each pulse
    mask = _pattern_mask(ctx, i)
    lvl = (level * ctx.num("brightness", 1))[:, None] * mask
    lvl = np.maximum(lvl, floor[:, None] * ctx.num("brightness", 1)[:, None])
    return rgb[:, None, :] * lvl[:, :, None]


def fx_color_step(ctx: Ctx):
    """Hold a colour, switch to the next colour on each trigger."""
    ev = ctx.events()
    _, i = _since_last(ctx.t, ev)
    c = ctx.colors()
    k = np.clip(i, 0, None)
    if ctx.params.get("spread", False) and ctx.n > 1:
        idx = (k[:, None] + np.arange(ctx.n)[None, :]) % len(c)
        return c[idx] * ctx.num("brightness", 1)[:, None, None]
    return _out(ctx, c[k % len(c)] * ctx.num("brightness", 1)[:, None])


def fx_chase(ctx: Ctx):
    """A lit segment moving across the nodes, locked to the beat."""
    n = ctx.n
    steps_per_beat = ctx.scalar("steps_per_beat", 1)
    width = max(1.0, ctx.scalar("width", max(1, n / 8)))
    smooth = bool(ctx.params.get("smooth", n > 4))
    direction = ctx.params.get("direction", "forward")
    pos = (ctx.music.beat_pos(ctx.t) - ctx.music.beat_pos(np.array([ctx.start]))[0]) * steps_per_beat
    if not smooth:
        pos = np.floor(pos)
    if direction == "bounce":
        period = max(1, 2 * (n - 1))
        p = np.mod(pos, period)
        pos = np.where(p > n - 1, period - p, p)
    else:
        pos = np.mod(pos, n)
        if direction == "backward":
            pos = (n - 1) - pos
    nodes = np.arange(n)[None, :]
    d = np.abs(nodes - pos[:, None])
    if direction != "bounce":
        d = np.minimum(d, n - d)  # wrap around
    lvl = np.clip(1 - d / width, 0, 1) if smooth else (d < width - 0.5 + 1e-6).astype(np.float32)
    c = ctx.colors()
    cyc = np.floor(pos / max(n, 1)).astype(int) if direction != "bounce" else np.zeros(len(pos), int)
    rgb = c[np.clip(cyc, 0, None) % len(c)]
    bg = ctx.num("background", 0.0)
    lvl = np.maximum(lvl, bg[:, None]) * ctx.num("brightness", 1)[:, None]
    return rgb[:, None, :] * lvl[:, :, None]


def fx_rainbow(ctx: Ctx):
    speed = ctx.num("speed", 0.25)          # hue cycles per beat-period scaled: cycles per bar
    spread = ctx.scalar("spread", 1.0)      # how many rainbows across the nodes
    sat = ctx.scalar("saturation", 1.0)
    beats = ctx.music.beat_pos(ctx.t) - ctx.music.beat_pos(np.array([ctx.start]))[0]
    base = np.cumsum(np.gradient(beats) * speed / 4) if len(beats) > 1 else beats * 0
    hues = (base[:, None] + np.arange(ctx.n)[None, :] / max(ctx.n, 1) * spread) % 1.0
    rgb = _hsv_to_rgb(hues, sat, 1.0)
    return rgb * ctx.num("brightness", 1)[:, None, None]


def _hsv_to_rgb(h: np.ndarray, s: float, v: float) -> np.ndarray:
    i = np.floor(h * 6).astype(int) % 6
    f = h * 6 - np.floor(h * 6)
    p, q, t_ = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
    v = np.full_like(h, v)
    p = np.full_like(h, p)
    r = np.choose(i, [v, q, p, p, t_, v])
    g = np.choose(i, [t_, v, v, q, p, p])
    b = np.choose(i, [p, p, t_, v, v, q])
    return np.stack([r, g, b], axis=-1).astype(np.float32)


def fx_twinkle(ctx: Ctx):
    """Random sparkles. density = sparkles per node per second."""
    rng = np.random.default_rng(ctx.seed)
    density = ctx.scalar("density", 0.6)
    fade = ctx.scalar("fade", 0.4)
    dur = ctx.end - ctx.start
    c = ctx.colors()
    out = np.zeros((len(ctx.t), ctx.n, 3), dtype=np.float32)
    base = ctx.num("base", 0.15)
    for k in range(ctx.n):
        count = rng.poisson(max(density * dur, 0.0)) + 1
        ev = np.sort(rng.uniform(ctx.start, ctx.end, count))
        dt, i = _since_last(ctx.t, ev)
        lvl = np.where(i >= 0, np.exp(-dt / max(fade, 1e-3) * 2.3), 0)
        lvl = np.maximum(lvl, base)
        col = c[rng.integers(0, len(c), size=count)][np.clip(i, 0, None)]
        out[:, k, :] = col * lvl[:, None]
    return out * ctx.num("brightness", 1)[:, None, None]


def fx_strobe(ctx: Ctx):
    """Fast flashing. rate in flashes per beat (default 4)."""
    rate = ctx.scalar("rate", 4)
    duty = ctx.scalar("duty", 0.3)
    ph = np.mod((ctx.music.beat_pos(ctx.t)) * rate, 1.0)
    lvl = (ph < duty).astype(np.float32) * ctx.num("brightness", 1)
    c = ctx.colors()
    return _out(ctx, c[0][None, :] * lvl[:, None])


def fx_audio(ctx: Ctx):
    """Brightness follows the music. band = energy | low | mid | high.
    With mode = meter, nodes fill up like a VU meter."""
    band = ctx.params.get("band", "energy")
    level = ctx.music.envelope(band, ctx.t)
    gain = ctx.num("gain", 1.0)
    floor = ctx.num("floor", 0.0)
    level = np.clip(level ** ctx.scalar("curve", 1.5) * gain, 0, 1)
    level = floor + (1 - floor) * level
    c = ctx.colors()
    # colour moves from first to last colour as the level rises
    x = level * (len(c) - 1)
    i = np.clip(np.floor(x).astype(int), 0, max(len(c) - 2, 0))
    f = (x - i)[:, None]
    rgb = c[i] * (1 - f) + c[np.minimum(i + 1, len(c) - 1)] * f
    if ctx.params.get("mode") == "meter" and ctx.n > 1:
        nodes = (np.arange(ctx.n) + 0.5) / ctx.n
        lit = (nodes[None, :] <= level[:, None]).astype(np.float32)
        return rgb[:, None, :] * lit[:, :, None] * ctx.num("brightness", 1)[:, None, None]
    return _out(ctx, rgb * level[:, None] * ctx.num("brightness", 1)[:, None])


def fx_wipe(ctx: Ctx):
    """Fill across the nodes over the effect (or over each trigger if trigger is set)."""
    if "trigger" in ctx.params:
        ev = ctx.events()
        dt, i = _since_last(ctx.t, ev)
        nxt = np.append(ev[1:], ctx.end)
        span = np.maximum(nxt[np.clip(i, 0, None)] - ev[np.clip(i, 0, None)], 1e-3)
        prog = np.clip(dt / span, 0, 1)
    else:
        prog = ctx.u
    nodes = (np.arange(ctx.n) + 0.5) / ctx.n
    if ctx.params.get("direction") == "backward":
        nodes = 1 - nodes
    if ctx.params.get("direction") == "center":
        nodes = np.abs(nodes - 0.5) * 2
    lit = np.clip((prog[:, None] - nodes[None, :]) * max(ctx.n, 1) + 1, 0, 1)
    if ctx.params.get("reverse_fill"):      # un-fill instead
        lit = 1 - lit
    c = ctx.colors()
    return c[0][None, None, :] * lit[:, :, None] * ctx.num("brightness", 1)[:, None, None]


def fx_flicker(ctx: Ctx):
    """Candle / fire flicker."""
    rng = np.random.default_rng(ctx.seed)
    amount = ctx.scalar("amount", 0.5)
    speed = ctx.scalar("speed", 8.0)
    c = ctx.colors()
    out = np.zeros((len(ctx.t), ctx.n, 3), dtype=np.float32)
    knots_t = np.arange(ctx.start, ctx.end + 1 / speed, 1 / speed)
    for k in range(ctx.n):
        knots = 1 - amount * rng.random(len(knots_t))
        lvl = np.interp(ctx.t, knots_t, knots)
        out[:, k, :] = c[k % len(c)] * lvl[:, None]
    return out * ctx.num("brightness", 1)[:, None, None]


# ------------------------------------------------------------------ catalog --

COMMON = {
    "brightness": "0..1 (or value curve)",
    "fade_in": "seconds to fade in at the start",
    "fade_out": "seconds to fade out at the end",
    "colors": "list of hex colours (defaults to the show palette)",
    "only_when": "drums | bass | vocals | piano | guitar | melody: lit only while that instrument plays",
}

INSTRUMENT_HITS = ["kick", "snare", "hihat", "bass", "vocals", "piano", "guitar", "melody"]
INSTRUMENT_PARTS = ["drums", "bass", "vocals", "piano", "guitar", "melody"]
TRIGGER_DOC = "beat | downbeat | half_beat | onset | accent | start | " + " | ".join(INSTRUMENT_HITS)

CATALOG: dict[str, dict] = {
    "solid": {"fn": fx_solid, "desc": "Steady colour. Several colours are spread across nodes.",
              "params": {}, "relays": "good"},
    "fade": {"fn": fx_fade, "desc": "Cross-fade through colours over the effect; from_brightness/to_brightness ramp.",
             "params": {"from_brightness": "0..1", "to_brightness": "0..1"}, "relays": "ok (on above 50%)"},
    "pulse": {"fn": fx_pulse, "desc": "Flash on each trigger then decay; colour advances each flash. "
                                     "pattern=sequence/bounce makes a beat chase, alternate swaps odd/even.",
              "params": {"trigger": TRIGGER_DOC, "every": "use every Nth trigger", "decay": "seconds",
                         "hold": "seconds fully on", "floor": "0..1 minimum level",
                         "pattern": "all | alternate | sequence | bounce | random | half"},
              "relays": "great (use decay >= 0.3 and trigger beat/downbeat)"},
    "color_step": {"fn": fx_color_step, "desc": "Hold a colour, jump to the next colour on each trigger.",
                   "params": {"trigger": TRIGGER_DOC, "every": "N", "spread": "true = offset colours per node"},
                   "relays": "poor"},
    "chase": {"fn": fx_chase, "desc": "Moving segment across the target nodes, locked to the beat.",
              "params": {"steps_per_beat": "nodes moved per beat", "width": "nodes lit",
                         "direction": "forward | backward | bounce", "smooth": "true/false",
                         "background": "0..1 dim level for unlit nodes"},
              "relays": "good with smooth=false and steps_per_beat <= 2"},
    "rainbow": {"fn": fx_rainbow, "desc": "Rolling rainbow (best on pixels or several RGB props).",
                "params": {"speed": "hue cycles per bar", "spread": "rainbows across nodes", "saturation": "0..1"},
                "relays": "no"},
    "twinkle": {"fn": fx_twinkle, "desc": "Random sparkles fading out.",
                "params": {"density": "sparkles per node per second", "fade": "seconds", "base": "0..1 background"},
                "relays": "no"},
    "strobe": {"fn": fx_strobe, "desc": "Fast flashing locked to the beat. Use briefly, for big moments.",
               "params": {"rate": "flashes per beat", "duty": "0..1 on fraction"},
               "relays": "never (wears out relays)"},
    "audio": {"fn": fx_audio, "desc": "Brightness follows the music loudness; colour moves first->last colour as it gets louder.",
              "params": {"band": "energy | low | mid | high | " + " | ".join(INSTRUMENT_PARTS), "gain": "multiplier", "floor": "0..1",
                         "curve": "exponent", "mode": "level | meter"},
              "relays": "ok for 'low' band on downbeat-heavy music"},
    "wipe": {"fn": fx_wipe, "desc": "Fill colour across the nodes over the effect, or over each trigger.",
             "params": {"trigger": "optional " + TRIGGER_DOC, "direction": "forward | backward | center",
                        "reverse_fill": "true = empty instead of fill"},
             "relays": "good (lights turn on one after another)"},
    "flicker": {"fn": fx_flicker, "desc": "Candle / fire flicker.",
                "params": {"amount": "0..1", "speed": "changes per second"}, "relays": "no"},
}


def catalog_public() -> dict:
    return {k: {"description": v["desc"], "params": {**v["params"], **COMMON}, "relays": v["relays"]}
            for k, v in CATALOG.items()}


def render_effect(effect_type: str, t: np.ndarray, start: float, end: float, n: int,
                  params: dict, palette: list[str], music: Music, effect_id: str) -> np.ndarray:
    spec = CATALOG.get(effect_type)
    if spec is None or len(t) == 0 or n == 0:
        return np.zeros((len(t), n, 3), dtype=np.float32)
    u = np.clip((t - start) / max(end - start, 1e-6), 0, 1)
    ctx = Ctx(t=t, u=u, start=start, end=end, n=n, params=params or {}, palette=palette,
              music=music, seed=zlib.crc32(effect_id.encode()))
    out = np.clip(np.asarray(spec["fn"](ctx), dtype=np.float32), 0, 1)
    fi, fo = ctx.scalar("fade_in", 0), ctx.scalar("fade_out", 0)
    env = np.ones(len(t), dtype=np.float32)
    if fi > 0:
        env *= np.clip((t - start) / fi, 0, 1)
    if fo > 0:
        env *= np.clip((end - t) / fo, 0, 1)
    out *= env[:, None, None]
    gate = params.get("only_when")
    if isinstance(gate, str) and gate:
        g = music.playing(gate, t)
        if g is not None:
            out *= g[:, None, None]
    intensity = float(params.get("intensity", 1.0)) if isinstance(params.get("intensity", 1.0), (int, float)) else 1.0
    return out * intensity
