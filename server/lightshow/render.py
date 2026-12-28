"""Render a show into channel frames.

Output layout ("prop channels"): every prop's channels, in setup.props order,
concatenated.  This one array feeds the browser preview and the hardware
(OutputManager maps prop channels onto controller channels).
"""
from __future__ import annotations

import numpy as np

from .effects import Music, render_effect
from .models import Setup, Show


def prop_offsets(setup: Setup) -> dict[str, tuple[int, int]]:
    """prop id -> (first prop channel, channel count)."""
    out, off = {}, 0
    for p in setup.props:
        out[p.id] = (off, p.channel_count)
        off += p.channel_count
    return out


def total_prop_channels(setup: Setup) -> int:
    return sum(p.channel_count for p in setup.props)


def render_show(show: Show, setup: Setup, analysis: dict | None) -> np.ndarray:
    """Returns uint8 array (frames, total_prop_channels)."""
    fps = setup.fps
    duration = show.duration or (analysis or {}).get("duration", 0) or 1.0
    n_frames = int(np.ceil(duration * fps))
    music = Music(analysis, duration)
    times = np.arange(n_frames) / fps

    # node buffers per prop: (frames, nodes, 3)
    nodes = {p.id: np.zeros((n_frames, p.node_count, 3), dtype=np.float32) for p in setup.props}

    for eff in sorted(show.effects, key=lambda e: e.layer):
        targets = [pid for pid in eff.targets if pid in nodes]
        if not targets or eff.end <= eff.start:
            continue
        f0 = max(0, int(np.floor(eff.start * fps)))
        f1 = min(n_frames, int(np.ceil(eff.end * fps)))
        if f1 <= f0:
            continue
        counts = [nodes[pid].shape[1] for pid in targets]
        block = render_effect(eff.type, times[f0:f1], eff.start, eff.end, sum(counts),
                              eff.params, show.palette, music, eff.id)
        off = 0
        for pid, c in zip(targets, counts):
            part = block[:, off:off + c, :]
            off += c
            dst = nodes[pid][f0:f1]
            if eff.blend == "over":
                # replace where this effect is lit; let darker parts show what is below
                a = part.max(axis=2, keepdims=True)
                dst[:] = part + dst * (1 - a)
            elif eff.blend == "add":
                dst[:] = np.minimum(dst + part, 1.0)
            else:
                np.maximum(dst, part, out=dst)

    return nodes_to_channels(nodes, setup, n_frames)


def nodes_to_channels(nodes: dict[str, np.ndarray], setup: Setup, n_frames: int) -> np.ndarray:
    out = np.zeros((n_frames, total_prop_channels(setup)), dtype=np.uint8)
    offsets = prop_offsets(setup)
    hold = max(1, int(round(setup.relay_min_ms / 1000 * setup.fps)))
    for p in setup.props:
        off, cnt = offsets[p.id]
        rgb = np.clip(nodes[p.id], 0, 1)
        if p.kind in ("rgb", "pixels"):
            if p.gamma and p.gamma != 1.0:
                rgb = rgb ** p.gamma
            order = [("RGB".index(ch) if ch in "RGB" else i) for i, ch in enumerate(p.color_order.upper()[:3])]
            rgb = rgb[:, :, order]
            out[:, off:off + cnt] = np.round(rgb.reshape(n_frames, -1) * 255).astype(np.uint8)
        else:
            level = rgb.max(axis=2)[:, 0]
            if p.kind == "relay":
                out[:, off] = relay_states(level, setup.relay_threshold, hold) * 255
            else:
                if p.gamma and p.gamma != 1.0:
                    level = level ** p.gamma
                out[:, off] = np.round(level * 255).astype(np.uint8)
    return out


def relay_states(level: np.ndarray, threshold: float, hold_frames: int) -> np.ndarray:
    """Threshold to on/off and enforce a minimum time between switches."""
    want = level > threshold
    state = np.zeros(len(level), dtype=np.uint8)
    cur, last = False, -hold_frames
    for i, w in enumerate(want):
        if w != cur and i - last >= hold_frames:
            cur, last = w, i
        state[i] = cur
    return state


def frames_to_bytes(frames: np.ndarray, fps: int) -> bytes:
    """Binary format for the browser: 'LSF1' u16 fps, u32 frames, u32 channels, data."""
    n, c = frames.shape
    header = b"LSF1" + np.array([fps], "<u2").tobytes() + np.array([n, c], "<u4").tobytes()
    return header + np.ascontiguousarray(frames).tobytes()
