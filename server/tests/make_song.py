"""Generate a synthetic test song: 120 BPM, quiet/loud sections, bass kick on downbeats."""
import numpy as np, soundfile as sf

def make(path, duration=64.0, sr=22050, bpm=120):
    t = np.arange(int(duration * sr)) / sr
    y = np.zeros_like(t)
    beat = 60 / bpm
    rng = np.random.default_rng(0)
    for i, bt in enumerate(np.arange(0, duration, beat)):
        n = int(bt * sr); seg = np.arange(min(int(0.15 * sr), len(t) - n)) / sr
        loud = 1.0 if (bt // 16) % 2 == 1 else 0.3     # alternate 16s quiet / loud sections
        f = 55 if i % 4 == 0 else 600
        y[n:n + len(seg)] += loud * np.sin(2 * np.pi * f * seg) * np.exp(-seg * 25)
        y[n:n + len(seg)] += loud * 0.2 * rng.standard_normal(len(seg)) * np.exp(-seg * 60)
    chord = np.where((t // 16) % 2 == 1, 0.15, 0.05) * (np.sin(2*np.pi*220*t) + np.sin(2*np.pi*277*t))
    y += chord
    sf.write(path, (y / np.abs(y).max() * 0.8).astype(np.float32), sr)

if __name__ == "__main__":
    import sys; make(sys.argv[1])
