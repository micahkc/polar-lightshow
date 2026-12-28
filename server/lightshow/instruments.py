"""Instruments: split a song into drums / bass / vocals / piano / guitar / other with Demucs, then
find when each one plays and every hit or note.

Optional: needs torch + demucs (server/requirements-instruments.txt). Without them the rest of the
app works as before. The result goes into the song analysis under "instruments":

    {"version": 1, "model": "htdemucs_6s",
     "present": ["kick", "snare", "vocals", ...],          # what was found in this song
     "hits": {"kick": [t, ...], "snare": [...], "hihat": [...], "bass": [...], "vocals": [...],
              "piano": [...], "guitar": [...], "melody": [...]},      # note / hit start times (s)
     "phrases": {"drums": [[start, end], ...], "vocals": [...], ...},  # when each one is playing
     "envelope_rate": 20, "env": {"drums": [...], "vocals": [...], ...}}  # loudness 0..1

Hits are triggers for effects (trigger = kick, snare, vocals...), phrases let an effect play only
while an instrument does (only_when = vocals), envelopes drive the "audio" effect (band = vocals).
"""
from __future__ import annotations

import importlib.util
import logging
import os
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("lightshow")

MODEL = "htdemucs_6s"
SR = 44100
HOP = 1024                    # ~23 ms per frame
FPS = SR / HOP
ENV_RATE = 20
VERSION = 1
STEM_NAMES = {"other": "melody"}           # what we call Demucs's stems
HIT_NAMES = ["kick", "snare", "hihat", "bass", "vocals", "piano", "guitar", "melody"]
PART_NAMES = ["drums", "bass", "vocals", "piano", "guitar", "melody"]

_model = None
_model_lock = threading.Lock()
_run_lock = threading.Lock()   # one song at a time: it uses every CPU core


def available() -> bool:
    if os.environ.get("LIGHTSHOW_NO_INSTRUMENTS"):      # e.g. the tests
        return False
    return importlib.util.find_spec("torch") is not None and importlib.util.find_spec("demucs") is not None


def _get_model():
    global _model
    with _model_lock:
        if _model is None:
            from demucs.pretrained import get_model
            _model = get_model(MODEL)
            _model.eval()
        return _model


def separate(path: str | Path, log_fn=None) -> dict[str, np.ndarray]:
    """Mono 44.1 kHz track per instrument, plus "mix"."""
    import miniaudio
    import torch
    from demucs.apply import apply_model
    model = _get_model()
    d = miniaudio.decode_file(str(path), output_format=miniaudio.SampleFormat.FLOAT32, nchannels=2, sample_rate=SR)
    wav = torch.from_numpy(np.asarray(d.samples, dtype=np.float32).reshape(-1, 2).T.copy())
    ref = wav.mean(0)
    mu, sd = ref.mean(), ref.std() + 1e-8
    with torch.no_grad():
        out = apply_model(model, ((wav - mu) / sd)[None], device="cpu", shifts=1, split=True,
                          overlap=0.25, progress=False)[0]
    out = out * sd + mu
    stems = {STEM_NAMES.get(n, n): s.mean(0).numpy() for n, s in zip(model.sources, out)}
    stems["mix"] = ref.numpy()
    return stems


# ---------------------------------------------------------------- features --

def _rms(x: np.ndarray) -> np.ndarray:
    import librosa
    return librosa.feature.rms(y=x, frame_length=2 * HOP, hop_length=HOP, center=True)[0]


def _smooth(x: np.ndarray, frames: int) -> np.ndarray:
    if frames <= 1:
        return x
    k = np.ones(frames) / frames
    return np.convolve(x, k, mode="same")


def _regions(active: np.ndarray, gap: float, min_len: float) -> list[list[float]]:
    """[[start, end], ...] of runs of True, joining gaps shorter than `gap` seconds."""
    out: list[list[float]] = []
    idx = np.flatnonzero(np.diff(np.r_[0, active.astype(np.int8), 0]))
    for a, b in zip(idx[::2], idx[1::2]):
        s, e = a / FPS, b / FPS
        if out and s - out[-1][1] < gap:
            out[-1][1] = e
        else:
            out.append([s, e])
    return [[round(float(s), 2), round(float(e), 2)] for s, e in out if e - s >= min_len]


def _in_regions(t: np.ndarray, regions: list[list[float]], pad: float = 0.15) -> np.ndarray:
    keep = np.zeros(len(t), bool)
    for s, e in regions:
        keep |= (t >= s - pad) & (t <= e + pad)
    return keep


def _band_flux(S_db: np.ndarray, freqs: np.ndarray, lo: float, hi: float) -> np.ndarray:
    band = S_db[(freqs >= lo) & (freqs < hi)]
    flux = np.maximum(0, np.diff(band, axis=1, prepend=band[:, :1])).mean(axis=0)
    return flux


def _peaks(env: np.ndarray, level: np.ndarray, min_gap: float, k: float, min_level: float) -> np.ndarray:
    """Peak times of an onset envelope: above a local adaptive threshold and with enough level."""
    import librosa
    if env.max() <= 0:
        return np.array([])
    e = env / (np.percentile(env, 99.5) + 1e-9)
    wait = max(1, int(min_gap * FPS))
    pk = librosa.util.peak_pick(e, pre_max=3, post_max=3, pre_avg=int(0.5 * FPS), post_avg=int(0.2 * FPS),
                                delta=k, wait=wait)
    # the onset frame can be just before the sound gets loud: look at the next few frames too
    lv = np.array([level[i:i + 4].max() if i < len(level) else 0 for i in pk])
    pk = pk[lv >= min_level]
    return pk / FPS


def features(stems: dict[str, np.ndarray], duration: float) -> dict:
    import librosa
    mix_rms = _rms(stems["mix"])
    ref = float(np.percentile(mix_rms, 98)) + 1e-9            # one loudness scale for every instrument
    env: dict[str, list[float]] = {}
    phrases: dict[str, list[list[float]]] = {}
    hits: dict[str, list[float]] = {}
    levels: dict[str, np.ndarray] = {}
    t_env = np.arange(0, duration, 1 / ENV_RATE)

    for name in PART_NAMES:
        x = stems.get(name)
        if x is None:
            continue
        r = _rms(x)
        lvl = np.clip(r / ref, 0, 1.5)
        levels[name] = lvl
        own = float(np.percentile(lvl, 95))
        if own < 10 ** (-30 / 20):                    # only bleed from the other instruments
            continue
        # playing = within 15 dB of this instrument's own loud parts (and not lost under the mix)
        thresh = max(own * 10 ** (-15 / 20), 10 ** (-38 / 20))
        sm = _smooth(lvl, int((0.12 if name == "vocals" else 0.3) * FPS))
        on = sm > thresh
        reg = _regions(on, gap=0.3 if name == "vocals" else 1.2, min_len=0.4 if name == "vocals" else 0.8)
        total = sum(e - s for s, e in reg)
        if total < max(4.0, 0.03 * duration):        # barely there: leave it out
            continue
        phrases[name] = reg
        frame_t = np.arange(len(lvl)) / FPS
        env[name] = [round(float(v), 3) for v in np.interp(t_env, frame_t, np.clip(np.sqrt(lvl), 0, 1))]

    # drums: kick / snare / hi-hat from the drum track's frequency bands
    if "drums" in phrases:
        x = stems["drums"]
        S = np.abs(librosa.stft(x, n_fft=2048, hop_length=HOP))
        S_db = librosa.amplitude_to_db(S, ref=np.max)
        freqs = librosa.fft_frequencies(sr=SR, n_fft=2048)
        def band_level(lo, hi):
            b = S[(freqs >= lo) & (freqs < hi)]
            v = np.sqrt((b ** 2).mean(axis=0))
            return v / (np.percentile(v, 99) + 1e-9)
        for name, lo, hi, gap in (("kick", 30, 150, 0.12), ("snare", 1000, 5000, 0.1), ("hihat", 7000, 16000, 0.07)):
            flux = _band_flux(S_db, freqs, lo, hi)
            t = _peaks(flux, band_level(lo, hi), gap, 0.35 if name != "hihat" else 0.25, 0.15)
            t = t[_in_regions(t, phrases["drums"])]
            if len(t) >= 8:
                hits[name] = [round(float(v), 3) for v in t]
        # the kick also rings in the snare band and the other way round: a snare hit right on a kick
        # that is much stronger in the low band is the kick
        if "kick" in hits and "snare" in hits:
            k, s = np.array(hits["kick"]), np.array(hits["snare"])
            lowl, midl = band_level(30, 150), band_level(1000, 5000)
            keep = []
            for v in s:
                near = np.abs(k - v).min() < 0.03
                f = min(int(v * FPS), len(lowl) - 1)
                keep.append(not near or midl[f] > 0.6 * lowl[f])
            hits["snare"] = [round(float(v), 3) for v, ok in zip(s, keep) if ok]

    # notes: onsets of each pitched instrument, only while it plays
    for name, fmax, gap in (("bass", 400, 0.1), ("vocals", 8000, 0.12), ("piano", 8000, 0.08),
                            ("guitar", 8000, 0.08), ("melody", 8000, 0.08)):
        if name not in phrases:
            continue
        x = stems[name]
        o = librosa.onset.onset_strength(y=x, sr=SR, hop_length=HOP, fmax=fmax)
        t = _peaks(o, levels[name], gap, 0.3, 0.08)
        t = t[_in_regions(t, phrases[name], pad=0.05)]
        if len(t):
            hits[name] = [round(float(v), 3) for v in t]

    present = [n for n in HIT_NAMES if n in hits] + [n for n in PART_NAMES if n in phrases and n not in hits]
    return {"version": VERSION, "model": MODEL, "present": present, "hits": hits, "phrases": phrases,
            "envelope_rate": ENV_RATE, "env": env}


def analyze_instruments(path: str | Path, duration: float, log_fn=None) -> dict:
    with _run_lock:
        stems = separate(path, log_fn)
    return features(stems, duration)


# ------------------------------------------------------------- for the AI --

def _bar_slots(hits: np.ndarray, beats: np.ndarray, downbeats: np.ndarray) -> str:
    """Where in the bar the hits land, e.g. 'beats 1 and 3' or 'every 8th note'."""
    if len(hits) < 4 or len(beats) < 4 or len(downbeats) < 2:
        return ""
    idx = np.arange(len(beats), dtype=float)
    pos = np.interp(hits, beats, idx)                     # beat index (fractional)
    first = np.interp(downbeats, beats, idx)
    bar_of = np.searchsorted(first, pos, side="right") - 1
    ok = bar_of >= 0
    rel = pos[ok] - first[np.clip(bar_of[ok], 0, None)]
    beats_per_bar = int(round(np.median(np.diff(first)))) or 4
    slot = np.round(rel * 4).astype(int) % (beats_per_bar * 4)  # 16th-note slots
    n_bars = max(1, len(np.unique(bar_of[ok])))
    counts = np.bincount(slot, minlength=beats_per_bar * 4) / n_bars
    names = []
    for s in np.flatnonzero(counts >= 0.5):
        b, sub = divmod(int(s), 4)
        names.append(f"{b + 1}{['', 'e', '&', 'a'][sub]}")
    per_bar = len(hits) / n_bars
    if not names:
        return f"about {per_bar:.1f} per bar, no steady pattern"
    if len(names) > 8:
        return f"about {per_bar:.0f} per bar (steady {'16th' if per_bar > 10 else '8th'} notes)"
    return f"about {per_bar:.1f} per bar, mostly on {', '.join(names)}"


def section_summary(a: dict, start: float, end: float, detail: bool = False, compact: bool = False) -> dict:
    """What each instrument does between start and end (for the AI)."""
    ins = a.get("instruments")
    if not ins:
        return {}
    beats = np.array(a.get("beats") or [])
    downbeats = np.array(a.get("downbeats") or [])
    out = {}
    length = max(end - start, 1e-6)
    for name in PART_NAMES:
        regs = [[max(s, start), min(e, end)] for s, e in ins["phrases"].get(name, []) if e > start and s < end]
        if not regs:
            continue
        playing = sum(e - s for s, e in regs) / length
        info: dict = {"playing": f"{playing:.0%} of the time"}
        if not compact and (name == "vocals" or playing < 0.9):
            info["when"] = [[round(s, 2), round(e, 2)] for s, e in regs][:30]
        out[name] = info
    for name in HIT_NAMES:
        t = np.array([v for v in ins["hits"].get(name, []) if start <= v < end])
        if len(t) == 0:
            continue
        part = name if name in out else "drums"
        info = out.setdefault(part, {})
        key = "hits" if name == part else f"{name}_hits"
        h: dict = {"count": len(t)}
        pattern = _bar_slots(t, beats, downbeats)
        if pattern:
            h["pattern"] = pattern
        if detail:
            h["times"] = [round(float(v), 2) for v in t[:48]]
        info[key] = h
    return out


def overview(a: dict) -> dict:
    ins = a.get("instruments")
    if not ins:
        return {}
    first = {}
    for name in PART_NAMES:
        regs = ins["phrases"].get(name)
        if regs:
            first[name] = round(regs[0][0], 2)
    return {"found": ins.get("present", []), "first_plays_at": first}
