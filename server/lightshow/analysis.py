"""Song analysis: tempo, beats, downbeats, onsets/accents, energy envelopes
and song sections (intro / verse / chorus / bridge / outro).

The result is a plain dict (JSON-serialisable) used by the effect engine,
the rule-based designer, the AI designer, and the timeline UI.
"""
from __future__ import annotations

from pathlib import Path

import librosa
import miniaudio
import numpy as np

SR = 22050
HOP = 512
ENVELOPE_RATE = 20  # samples per second for stored envelopes


def load_audio(path: str | Path, sr: int = SR) -> np.ndarray:
    """Decode mp3/wav/flac/ogg to mono float32 without needing ffmpeg."""
    dec = miniaudio.decode_file(str(path), output_format=miniaudio.SampleFormat.FLOAT32,
                                nchannels=1, sample_rate=sr)
    return np.asarray(dec.samples, dtype=np.float32)


def _norm(x: np.ndarray, lo_pct: float = 5, hi_pct: float = 98) -> np.ndarray:
    lo, hi = np.percentile(x, lo_pct), np.percentile(x, hi_pct)
    if hi - lo < 1e-9:
        return np.zeros_like(x)
    return np.clip((x - lo) / (hi - lo), 0, 1)


def _resample_env(values: np.ndarray, frame_times: np.ndarray, duration: float) -> list[float]:
    t = np.arange(0, duration, 1 / ENVELOPE_RATE)
    return [round(float(v), 3) for v in np.interp(t, frame_times, values)]


def analyze(path: str | Path) -> dict:
    y = load_audio(path)
    duration = len(y) / SR
    if duration < 1:
        raise ValueError("Audio is too short or could not be decoded")

    # --- spectral features -------------------------------------------------
    mel = librosa.feature.melspectrogram(y=y, sr=SR, hop_length=HOP, n_mels=64, fmax=11000)
    mel_freqs = librosa.mel_frequencies(n_mels=64, fmax=11000)
    mel_db = librosa.power_to_db(mel, ref=np.max)
    frame_times = librosa.frames_to_time(np.arange(mel.shape[1]), sr=SR, hop_length=HOP)

    def band(lo, hi):
        idx = (mel_freqs >= lo) & (mel_freqs < hi)
        return _norm(mel_db[idx].mean(axis=0))

    smooth = lambda x, n=5: np.convolve(x, np.ones(n) / n, mode="same")
    low, mid, high = band(0, 250), band(250, 2000), band(2000, 11001)
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    energy = _norm(smooth(librosa.amplitude_to_db(rms, ref=np.max), 9))

    rms_db = librosa.amplitude_to_db(rms, ref=np.max)
    onset_env = librosa.onset.onset_strength(S=mel_db, sr=SR)
    low_onset = librosa.onset.onset_strength(S=mel_db[mel_freqs < 150], sr=SR)
    chroma = librosa.feature.chroma_stft(y=y, sr=SR, hop_length=HOP)

    # --- songs: a mix is split at silences; each part gets its own tempo -----
    songs = []
    beats_all, downbeats_all, sections = [], [], []
    extra = song_changes(y, rms_db, chroma, onset_env, duration) if duration >= MIX_MIN_SECONDS else []
    for a, b in split_songs(rms_db, frame_times, duration, extra_cuts=extra):
        fa, fb = int(a * SR / HOP), min(len(onset_env), int(b * SR / HOP))
        beats, downbeats, tempo = _track_beats(onset_env[fa:fb], low_onset[fa:fb], b - a)
        local_bars = librosa.time_to_frames(downbeats, sr=SR, hop_length=HOP)
        secs = _sections(y[int(a * SR):int(b * SR)], chroma[:, fa:fb], local_bars, downbeats,
                         energy[fa:fb], low[fa:fb], frame_times[fa:fb] - frame_times[fa], b - a)
        for sec in secs:
            sec["start"], sec["end"] = round(sec["start"] + a, 3), round(sec["end"] + a, 3)
            sec["song"] = len(songs)
            sec["index"] = len(sections)
            sections.append(sec)
        beats_all.append(beats + a)
        downbeats_all.append(downbeats + a)
        songs.append({"index": len(songs), "start": round(a, 3), "end": round(b, 3), "tempo": round(tempo, 1)})
    beats = np.concatenate(beats_all)
    downbeats = np.concatenate(downbeats_all)
    tempo = max(songs, key=lambda x: x["end"] - x["start"])["tempo"]

    # Onsets and accents (the strongest hits: good for flashes).
    onset_frames = librosa.onset.onset_detect(onset_envelope=onset_env, sr=SR, hop_length=HOP)
    onsets = librosa.frames_to_time(onset_frames, sr=SR, hop_length=HOP)
    strengths = onset_env[onset_frames] if len(onset_frames) else np.array([])
    accents: list[float] = []
    if len(strengths):
        thresh = np.percentile(strengths, 92)
        last = -1.0
        for t, s in zip(onsets, strengths):
            if s >= thresh and t - last > 0.25:
                accents.append(round(float(t), 3))
                last = t

    return {
        "version": 2,
        "duration": round(duration, 3),
        "tempo": round(tempo, 1),
        "songs": songs,
        "beats": [round(float(b), 3) for b in beats],
        "downbeats": [round(float(b), 3) for b in downbeats],
        "onsets": [round(float(o), 3) for o in onsets],
        "accents": accents,
        "sections": sections,
        "envelope_rate": ENVELOPE_RATE,
        "energy": _resample_env(energy, frame_times, duration),
        "low": _resample_env(smooth(low), frame_times, duration),
        "mid": _resample_env(smooth(mid), frame_times, duration),
        "high": _resample_env(smooth(high), frame_times, duration),
    }


MIX_MIN_SECONDS = 300      # longer files are treated as possible mixes of song segments


def song_changes(y: np.ndarray, rms_db: np.ndarray, chroma: np.ndarray, onset_env: np.ndarray,
                 duration: float) -> list[float]:
    """Where a mix switches to another song (segment), beyond long silences: a brief drop to near
    silence, or a big change in sound together with a tempo or key change (hard cuts and crossfades)."""
    fps = SR / HOP
    cuts: list[float] = []
    # 1. a short dip to near silence (a tenth of a second is enough between segments)
    quiet = rms_db < -50
    i = 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]:
                j += 1
            if j - i >= 0.1 * fps and 2 < i / fps < duration - 2:
                cuts.append((i + j) / 2 / fps)
            i = j
        else:
            i += 1
    # 2. change points: compare ~12 s before and after, in 2 s blocks (key, sound, rhythm)
    blk = int(2 * fps)
    mfcc = librosa.feature.mfcc(y=y, sr=SR, hop_length=HOP, n_mfcc=20)[1:]
    tgram = librosa.feature.tempogram(onset_envelope=onset_env, sr=SR, hop_length=HOP, win_length=384)[:96]
    n = min(chroma.shape[1], mfcc.shape[1], tgram.shape[1]) // blk
    if n < 16:
        return sorted(cuts)

    def blocks(F):
        F = F[:, :n * blk].reshape(F.shape[0], n, blk).mean(axis=2)
        F = (F - F.mean(axis=1, keepdims=True)) / (F.std(axis=1, keepdims=True) + 1e-9)
        return F / np.sqrt(F.shape[0])
    X = np.vstack([blocks(librosa.util.normalize(chroma, axis=0)), blocks(mfcc), blocks(tgram)])
    L = 6
    nov = np.zeros(n)
    for k in range(L, n - L):
        a, b = X[:, k - L:k], X[:, k:k + L]
        spread = 0.5 * (np.linalg.norm(a - a.mean(1, keepdims=True), axis=0).mean()
                        + np.linalg.norm(b - b.mean(1, keepdims=True), axis=0).mean())
        nov[k] = np.linalg.norm(a.mean(1) - b.mean(1)) / (spread + 1e-9)
    from scipy.signal import find_peaks
    peaks, _ = find_peaks(nov, distance=6, prominence=0.2)

    def tempo(t0, t1):
        seg = y[int(max(0, t0) * SR):int(min(duration, t1) * SR)]
        return float(librosa.feature.tempo(y=seg, sr=SR)[0]) if len(seg) > 4 * SR else 0.0

    def key(t0, t1):
        return chroma[:, int(max(0, t0) * fps):int(min(duration, t1) * fps)].mean(axis=1)
    for k in peaks:
        if nov[k] < 1.7:
            continue
        t = k * blk / fps
        t1, t2 = tempo(t - 16, t - 1), tempo(t + 1, t + 16)
        ratio = abs(np.log2((t2 + 1e-9) / (t1 + 1e-9))) if t1 and t2 else 0.0
        ratio = min(ratio, abs(ratio - 1))               # half / double time is the same song
        kc = float(np.corrcoef(key(t - 16, t), key(t, t + 16))[0, 1])
        if ratio < 0.17 and kc > 0.1:                    # 12% tempo change ~ 0.17 octaves
            continue
        # cut at the quietest moment within a second and a half
        f0, f1 = int(max(0, t - 1.5) * fps), int(min(duration, t + 1.5) * fps)
        cuts.append((f0 + int(np.argmin(rms_db[f0:f1]))) / fps if f1 > f0 else t)
    cuts.sort()
    out: list[float] = []
    for c in cuts:                                       # one cut per change
        if out and c - out[-1] < 8:
            continue
        out.append(round(float(c), 3))
    return out


def split_songs(rms_db: np.ndarray, frame_times: np.ndarray, duration: float,
                min_gap: float = 0.8, min_song: float = 20.0, silence_db: float = -45.0,
                extra_cuts: list[float] | None = None) -> list[tuple[float, float]]:
    """Split a mix at silences (and at extra_cuts). Short pieces (quiet passages inside a song) are merged back."""
    quiet = rms_db < silence_db
    cuts = list(extra_cuts or [])
    i = 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]:
                j += 1
            t0, t1 = frame_times[i], frame_times[j - 1]
            if t1 - t0 >= min_gap and t0 > 1 and t1 < duration - 1:
                cuts.append((t0 + t1) / 2)
            i = j
        else:
            i += 1
    edges = [0.0]
    for c in sorted(cuts):
        if c - edges[-1] >= 3 and duration - c >= 3:
            edges.append(c)
    edges.append(duration)
    parts = [[edges[k], edges[k + 1]] for k in range(len(edges) - 1)]
    merged = True
    while merged and len(parts) > 1:  # merge the shortest too-short piece into its shorter neighbour
        merged = False
        short = [k for k, (a, b) in enumerate(parts) if b - a < min_song]
        if short:
            k = min(short, key=lambda k: parts[k][1] - parts[k][0])
            if k == 0:
                n = 1
            elif k == len(parts) - 1:
                n = k - 1
            else:
                n = k - 1 if parts[k - 1][1] - parts[k - 1][0] < parts[k + 1][1] - parts[k + 1][0] else k + 1
            lo, hi = min(k, n), max(k, n)
            parts[lo:hi + 1] = [[parts[lo][0], parts[hi][1]]]
            merged = True
    return [(float(a), float(b)) for a, b in parts]


def _track_beats(onset_env: np.ndarray, low_onset: np.ndarray, duration: float):
    """Beats + downbeats (local times) for one song."""
    tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset_env, sr=SR, hop_length=HOP)
    tempo = float(np.atleast_1d(tempo)[0])
    beats = librosa.frames_to_time(beat_frames, sr=SR, hop_length=HOP)
    if len(beats) < 8:  # no clear beat (ambient music): fake a 120bpm grid
        tempo = 120.0
        beats = np.arange(0, duration, 0.5)
    # Extend the grid into quiet intros/outros so effects stay on-beat everywhere.
    period = float(np.median(np.diff(beats)))
    pre = np.arange(beats[0] - period, 0, -period)[::-1]
    post = np.arange(beats[-1] + period, duration, period)
    beats = np.concatenate([pre, beats, post])
    bf = np.clip(librosa.time_to_frames(beats, sr=SR, hop_length=HOP), 0, len(onset_env) - 1)
    # Downbeats: assume 4/4, pick the phase whose beats carry the most bass onset energy.
    scores = [low_onset[bf[k::4]].mean() + 0.5 * onset_env[bf[k::4]].mean() for k in range(4)]
    phase = int(np.argmax(scores))
    return beats, beats[phase::4], 60 / period


def _sections(y, chroma, bar_frames, downbeats, energy, low, frame_times, duration) -> list[dict]:
    """Segment the song on bar boundaries and give each section a musical label."""
    n_bars = len(bar_frames)
    k = int(np.clip(round(duration / 18), 3, 12))
    bounds_t: list[float]
    if n_bars >= k * 2:
        mfcc = librosa.feature.mfcc(y=y, sr=SR, hop_length=HOP, n_mfcc=13)
        n = min(chroma.shape[1], mfcc.shape[1], len(energy))
        # loudness matters a lot for lighting, so weight it heavily
        feat = np.vstack([chroma[:, :n], librosa.util.normalize(mfcc[:, :n], axis=1),
                          np.tile(energy[:n] * 2, (4, 1)), np.tile(low[:n], (2, 1))])
        sync = librosa.util.sync(feat, list(bar_frames), aggregate=np.median)
        # sync column 0 is audio before the first downbeat; columns 1.. map to bars
        bound_idx = librosa.segment.agglomerative(sync, k)
        bounds_t = sorted({0.0} | {float(downbeats[i - 1]) for i in bound_idx if 1 <= i <= n_bars})
    else:
        bounds_t = list(np.linspace(0, duration, k + 1)[:-1])

    # merge tiny sections (< 6s) into the previous one
    merged = [bounds_t[0]]
    for b in bounds_t[1:]:
        if b - merged[-1] >= 6:
            merged.append(b)
    if duration - merged[-1] < 6 and len(merged) > 1:
        merged.pop()
    edges = merged + [duration]

    secs = []
    for i in range(len(edges) - 1):
        a, b = edges[i], edges[i + 1]
        m = (frame_times >= a) & (frame_times < b)
        e = float(energy[m].mean()) if m.any() else 0.0
        # timbre/harmony fingerprint used to find repeats (verse/chorus)
        secs.append({"start": round(a, 3), "end": round(b, 3), "energy": round(e, 3)})

    # Find repeating sections with a chroma similarity between sections.
    ct = librosa.frames_to_time(np.arange(chroma.shape[1]), sr=SR, hop_length=HOP)
    vecs = []
    for s in secs:
        m = (ct >= s["start"]) & (ct < s["end"])
        v = chroma[:, m].mean(axis=1) if m.any() else np.zeros(12)
        vecs.append(v / (np.linalg.norm(v) + 1e-9))
    letters: list[int] = []
    reps: list[np.ndarray] = []
    for v in vecs:
        sims = [float(v @ r) for r in reps]
        if sims and max(sims) > 0.95:
            letters.append(int(np.argmax(sims)))
        else:
            reps.append(v)
            letters.append(len(reps) - 1)

    energies = np.array([s["energy"] for s in secs])
    e_lo, e_hi = energies.min(), energies.max()
    lo_t = max(e_lo + (e_hi - e_lo) * 0.35, float(np.percentile(energies, 25)))
    hi_t = max(e_lo + (e_hi - e_lo) * 0.7, float(np.percentile(energies, 60)))
    group_energy = {g: energies[[i for i, l in enumerate(letters) if l == g]].mean() for g in set(letters)}
    repeating = [g for g in group_energy if letters.count(g) >= 2]
    chorus_g = max(repeating, key=lambda g: group_energy[g]) if repeating else None
    verse_g = None
    others = [g for g in repeating if g != chorus_g]
    if others:
        verse_g = max(others, key=lambda g: letters.count(g))

    med = float(np.median(energies))
    for i, s in enumerate(secs):
        g = letters[i]
        s["group"] = chr(ord("A") + g)
        s["level"] = "high" if s["energy"] >= hi_t else ("low" if s["energy"] <= lo_t else "medium")
        if i == 0 and s["energy"] < med and len(secs) > 2:
            label = "intro"
        elif i == len(secs) - 1 and s["energy"] < med and len(secs) > 2:
            label = "outro"
        elif g == chorus_g and s["energy"] >= med:
            label = "chorus"
        elif g in (chorus_g, verse_g):
            label = "verse"
        elif chorus_g is None or len(set(letters)) == 1:
            label = "chorus" if s["level"] == "high" else "verse"
        else:
            label = "bridge"
        s["label"] = label
        bars = [d for d in downbeats if s["start"] <= d < s["end"]]
        s["bars"] = len(bars)
        s["index"] = i
    # energy change into each section (big jumps are "drops")
    for i, s in enumerate(secs):
        s["energy_change"] = round(s["energy"] - (secs[i - 1]["energy"] if i else 0.0), 3)
    return secs


def summarize(a: dict) -> dict:
    """Compact overview for the AI (no huge arrays)."""
    return {
        "duration": a["duration"],
        "tempo_bpm": a["tempo"],
        "beat_count": len(a["beats"]),
        "bar_count": len(a["downbeats"]),
        "songs": a.get("songs", []),
        "note": "This file is a mix of several songs; each song has its own tempo." if len(a.get("songs", [])) > 1 else "",
        "sections": a["sections"],
        "accents": a["accents"][:80],
        **({"instruments": _ins().overview(a),
            "instruments_by_section": [{"index": i, **_ins().section_summary(a, sec["start"], sec["end"])}
                                       for i, sec in enumerate(a["sections"])]} if a.get("instruments") else {}),
    }


def _ins():
    from . import instruments
    return instruments


def section_detail(a: dict, index: int) -> dict:
    s = a["sections"][index]
    rate = a["envelope_rate"]
    i0, i1 = int(s["start"] * rate), int(s["end"] * rate)
    step = max(1, (i1 - i0) // 24)

    def samp(key):
        return a[key][i0:i1:step]

    return {
        **s,
        "beats": [b for b in a["beats"] if s["start"] <= b < s["end"]],
        "downbeats": [b for b in a["downbeats"] if s["start"] <= b < s["end"]],
        "accents": [t for t in a["accents"] if s["start"] <= t < s["end"]],
        "energy_curve": samp("energy"),
        "bass_curve": samp("low"),
        "treble_curve": samp("high"),
        "curve_step_seconds": round(step / rate, 3),
        **({"instruments": _ins().section_summary(a, s["start"], s["end"], detail=True)} if a.get("instruments") else {}),
    }
