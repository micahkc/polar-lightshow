"""Inspiration videos: learn how another light show lights each part of its song.

A reference is a video of someone else's light show (a YouTube link, or a video file). We
1. analyse its music with the same beat/section analysis as our songs,
2. measure the lights in the picture, section by section: how much of the display is lit,
   how often lights switch per beat, which way things move, the main colours, blackouts,
3. optionally show a few still frames of each section to the AI, which describes the look in words.
The result (profile.json) goes into the AI designer's brief: "light your chorus like their chorus".

data/references/<id>/
  meta.json        name, source, status
  analysis.json    beats and sections of the video's music
  profile.json     per-section measurements + descriptions
  frames/*.jpg     the still frames (shown in the app, sent to the AI)
The downloaded video and its audio are deleted once analysed.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

import numpy as np

FPS = 10                    # frames per second measured
W, H = 128, 72              # measuring resolution (enough to see which lights are on)
MAX_SECONDS = 20 * 60
MAX_IMAGES = 24             # still frames sent to the AI
Log = Callable[[str], None]


class ReferenceError(RuntimeError):
    pass


# --------------------------------------------------------------- storage --

def ref_root(data_root: Path) -> Path:
    return data_root / "references"


def ref_dir(data_root: Path, rid: str) -> Path:
    if not re.fullmatch(r"ref_[a-f0-9]{8}", rid):
        raise KeyError(rid)
    return ref_root(data_root) / rid


def new_ref(data_root: Path, name: str, source: str) -> dict:
    rid = "ref_" + secrets.token_hex(4)
    d = ref_dir(data_root, rid)
    d.mkdir(parents=True)
    meta = {"id": rid, "name": name, "source": source, "status": "working", "error": "", "created": time.time()}
    save_meta(data_root, meta)
    return meta


def save_meta(data_root: Path, meta: dict):
    (ref_dir(data_root, meta["id"]) / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


def list_refs(data_root: Path) -> list[dict]:
    out = []
    root = ref_root(data_root)
    if root.exists():
        for d in root.iterdir():
            m = d / "meta.json"
            if m.exists():
                try:
                    out.append(json.loads(m.read_text(encoding="utf-8")))
                except ValueError:
                    pass
    return sorted(out, key=lambda m: m.get("created", 0))


def get_profile(data_root: Path, rid: str) -> dict | None:
    p = ref_dir(data_root, rid) / "profile.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def delete_ref(data_root: Path, rid: str):
    shutil.rmtree(ref_dir(data_root, rid), ignore_errors=True)


# ---------------------------------------------------------- getting video --

def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ReferenceError("Inspiration videos need ffmpeg (on Linux: sudo apt install ffmpeg)")
    return exe


def download(url: str, dest: Path, log: Log) -> tuple[Path, str]:
    """Download a small copy of the video (YouTube or any site yt-dlp knows). Returns (file, title)."""
    try:
        import yt_dlp
    except ImportError:
        raise ReferenceError("The YouTube downloader isn't installed (pip install yt-dlp)") from None
    last = [0.0]

    def hook(d):
        if d.get("status") == "downloading" and time.time() - last[0] > 3:
            last[0] = time.time()
            log(f"Downloading… {d.get('_percent_str', '').strip()}")

    def too_long(info, *, incomplete=False):
        dur = info.get("duration")
        return "Video is longer than 20 minutes" if dur and dur > MAX_SECONDS else None

    opts = {
        # small is plenty: we look at lights at 96x54; prefer one file with audio and video
        # YouTube usually serves picture and sound separately: take small ones and let ffmpeg join them
        "format": "bv*[height<=360]+ba/bv*[height<=480]+ba/b[height<=480]/bv*+ba/b",
        "merge_output_format": "mp4", "ffmpeg_location": _ffmpeg(),
        "outtmpl": str(dest / "video.%(ext)s"), "noplaylist": True, "quiet": True, "no_warnings": True,
        "progress_hooks": [hook], "noprogress": True, "match_filter": too_long, "max_filesize": 500 * 1024 * 1024,
    }
    log("Getting the video…")
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
    except Exception as e:
        msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
        raise ReferenceError(f"Couldn't download that video: {msg[:300]}") from None
    files = [p for p in dest.glob("video.*") if p.suffix not in (".part", ".ytdl")]
    if not files:
        raise ReferenceError("Couldn't download that video (it may be too long, private or region-locked)")
    return files[0], (info or {}).get("title") or "Inspiration video"


def extract_audio(video: Path, wav: Path):
    r = subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "22050", str(wav)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not wav.exists():
        raise ReferenceError("This video has no usable sound: the music is needed to line the lights up with the song")


def read_frames(video: Path) -> np.ndarray:
    """All frames at FPS, W x H, RGB uint8: shape (n, H, W, 3)."""
    p = subprocess.run([_ffmpeg(), "-v", "error", "-i", str(video), "-an", "-vf", f"fps={FPS},scale={W}:{H}",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    if p.returncode != 0:
        raise ReferenceError("Couldn't read the video's picture")
    n = len(p.stdout) // (W * H * 3)
    if n < FPS:
        raise ReferenceError("The video is too short")
    return np.frombuffer(p.stdout[:n * W * H * 3], np.uint8).reshape(n, H, W, 3)


def still(video: Path, t: float, out: Path, width: int = 512):
    subprocess.run([_ffmpeg(), "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale={width}:-2", "-q:v", "4", str(out)], capture_output=True)


# ------------------------------------------------------------- measuring --

COLOR_BINS = [("red", 345, 15), ("orange", 15, 40), ("warm yellow", 40, 70), ("green", 70, 165),
              ("cyan", 165, 200), ("blue", 200, 260), ("purple/pink", 260, 345)]


def frame_features(fr: np.ndarray) -> dict:
    """Per-frame measurements of the lights. fr: (n, H, W, 3) uint8 (or floats 0..1)."""
    if fr.dtype != np.uint8:
        fr = (np.clip(fr, 0, 1) * 255).astype(np.uint8)
    n = len(fr)
    v = fr.max(axis=3)
    # "lit" = among the brightest spots of the whole video (night videos: the bulbs, not their glow)
    thr = int(np.clip(0.42 * np.percentile(v, 99.5), 70, 200))
    lit = v >= thr
    # lights that are on all the time (porch light, street lamp) aren't part of the show
    lit &= ~(lit.mean(axis=0) > 0.9)[None]
    lit_frac = lit.reshape(n, -1).mean(axis=1)
    # switching: share of lit pixels that turned on or off since the previous frame
    changed = np.zeros(n)
    changed[1:] = (lit[1:] != lit[:-1]).reshape(n - 1, -1).sum(axis=1) / np.maximum(
        np.maximum(lit[1:], lit[:-1]).reshape(n - 1, -1).sum(axis=1), 1)
    # movement: where lights turn on vs where they turn off (x and y, -1..1 of the picture)
    xs = np.linspace(-1, 1, W)[None, None, :]
    ys = np.linspace(-1, 1, H)[None, :, None]
    dx = np.zeros(n); dy = np.zeros(n); mv_ok = np.zeros(n, bool)
    colors = np.zeros((n, len(COLOR_BINS) + 1))
    for a in range(0, n, 200):                      # in chunks: keeps memory small on a weak PC
        b = min(n, a + 200)
        if b - a > 1 or a:
            c0 = max(a - 1, 0)
            on = lit[c0 + 1:b] & ~lit[c0:b - 1]
            off = lit[c0:b - 1] & ~lit[c0 + 1:b]
            n_on, n_off = on.sum(axis=(1, 2)), off.sum(axis=(1, 2))
            ok = (n_on > 3) & (n_off > 3)
            with np.errstate(invalid="ignore", divide="ignore"):
                dx[c0 + 1:b] = np.where(ok, (on * xs).sum(axis=(1, 2)) / n_on - (off * xs).sum(axis=(1, 2)) / n_off, 0)
                dy[c0 + 1:b] = np.where(ok, (on * ys).sum(axis=(1, 2)) / n_on - (off * ys).sum(axis=(1, 2)) / n_off, 0)
            mv_ok[c0 + 1:b] = ok
        # colours: a bulb's centre often looks white in video, its colour shows in the glow around it
        f = fr[a:b].astype(np.float32) / 255
        vv = f.max(axis=3)
        sat = (vv - f.min(axis=3)) / np.maximum(vv, 1e-6)
        hue = _hue(f)
        near = _grow(lit[a:b], 2)                    # the bulbs and the few pixels around them
        glow = near & (vv >= thr / 255 * 0.35) & (sat >= 0.4)
        for i, (_, h0, h1) in enumerate(COLOR_BINS):
            inb = (hue >= h0) | (hue < h1) if h0 > h1 else (hue >= h0) & (hue < h1)
            colors[a:b, i] = (glow & inb).reshape(b - a, -1).sum(axis=1)
        colors[a:b, -1] = (lit[a:b] & (sat < 0.25)).reshape(b - a, -1).sum(axis=1)    # white / warm white
    return {"lit": lit_frac, "changed": changed, "dx": dx, "dy": dy, "moving": mv_ok, "colors": colors,
            "brightness": v.reshape(n, -1).mean(axis=1) / 255}


def _grow(m: np.ndarray, r: int) -> np.ndarray:
    """Grow a (n, H, W) mask by r pixels."""
    out = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dy or dx:
                out |= np.roll(np.roll(m, dy, axis=1), dx, axis=2)
    return out


def _hue(fr: np.ndarray) -> np.ndarray:
    r, g, b = fr[..., 0], fr[..., 1], fr[..., 2]
    mx, mn = fr.max(axis=3), fr.min(axis=3)
    d = np.maximum(mx - mn, 1e-6)
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4))
    return h * 60


def _flashes(changed: np.ndarray, t0: int, t1: int) -> list[float]:
    """Times (s) when a good share of the display switched at once."""
    out, last = [], -9.0
    seg = changed[t0:t1]
    if not len(seg):
        return out
    thr = max(0.25, float(np.percentile(changed, 75)))
    for i in range(1, len(seg) - 1):
        c = seg[i]
        if c >= thr and c >= seg[i - 1] and c >= seg[i + 1] and (t0 + i) / FPS - last > 0.12:
            last = (t0 + i) / FPS
            out.append(last)
    return out


def _rate_words(per_beat: float) -> str:
    if per_beat >= 1.6:
        return "faster than the beat (about 2 per beat)"
    if per_beat >= 0.75:
        return "about once per beat"
    if per_beat >= 0.38:
        return "about every 2 beats"
    if per_beat >= 0.18:
        return "about once a bar"
    if per_beat >= 0.06:
        return "slowly (every few bars)"
    return "rarely"


def section_profile(feat: dict, analysis: dict) -> list[dict]:
    beats = np.array(analysis.get("beats", []))
    lit_max = max(float(np.percentile(feat["lit"], 98)), 1e-3)
    n = len(feat["lit"])
    out = []
    for s in analysis.get("sections", []):
        a, b = int(s["start"] * FPS), min(int(s["end"] * FPS), n)
        if b - a < 3:
            continue
        lit = feat["lit"][a:b] / lit_max
        nb = int(((beats >= s["start"]) & (beats < s["end"])).sum()) or max(1, round((s["end"] - s["start"]) * 2))
        fl = _flashes(feat["changed"], a, b)
        on_beat = 0.0
        if fl and len(beats):
            near = [np.min(np.abs(beats - t)) for t in fl]
            on_beat = float(np.mean(np.array(near) < 0.09))
        mv = feat["moving"][a:b]
        dx, dy = feat["dx"][a:b][mv], feat["dy"][a:b][mv]
        motion = "none"
        if len(dx) > max(3, (b - a) * 0.08):
            # typical step (a chase jumping back to its start each round must not cancel it out)
            mx, my = float(np.median(dx)), float(np.median(dy))
            main = dx if abs(mx) >= abs(my) else dy
            steady = float(np.mean(np.sign(main) == np.sign(mx if main is dx else my)))
            if max(abs(mx), abs(my)) > 0.06 and steady >= 0.6:
                motion = ("left→right" if mx > 0 else "right→left") if abs(mx) >= abs(my) else \
                         ("upward" if my < 0 else "downward")
                motion += " sweeps/chases"
        cols = feat["colors"][a:b].sum(axis=0)
        names = [c[0] for c in COLOR_BINS] + ["white/warm white"]
        tot = cols.sum()
        colours = [f"{names[i]} {cols[i] / tot:.0%}" for i in np.argsort(-cols)[:3] if tot and cols[i] / tot >= 0.08]
        per_beat = len(fl) / nb
        out.append({
            "index": s["index"], "label": s.get("label"), "level": s.get("level"), "group": s.get("group"),
            "start": s["start"], "end": s["end"],
            "lit_share": round(float(np.mean(lit)), 2),          # of the display's fullest moment
            "lit_range": [round(float(np.percentile(lit, 10)), 2), round(float(np.percentile(lit, 90)), 2)],
            "dark_moments": round(float(np.mean(lit < 0.1)), 2),
            "switches_per_beat": round(per_beat, 2), "switching": _rate_words(per_beat),
            "on_the_beat": round(on_beat, 2),
            "movement": motion, "colours": colours,
        })
    return out


# ---------------------------------------------------------------- the AI --

VISION_PROMPT = """These are still frames from a video of a home Christmas light show synchronised to music,
two frames per section of the song, with measurements made from the video. For each section, describe in one
or two short sentences what the lights do: which parts of the display are lit (roofline, windows, trees,
bushes, arches, mega-tree, whole house…), how much of it, colours, and (using the measurements) how it moves
and how fast it changes. Then sum up the show's style in 2-4 sentences, and give 3-6 concrete "how they do it"
tips a designer could copy (e.g. "verses only use the trees, choruses light the whole house and flash on the beat",
"big blackout right before each chorus").
Reply with JSON: {"overall": "...", "tips": ["..."], "sections": [{"index": <n>, "description": "..."}]}"""


def describe_with_ai(sections: list[dict], frames: dict[int, list[Path]], cfg: dict, usage=None) -> dict:
    from openai import OpenAI
    client = OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"])
    content: list[dict] = [{"type": "text", "text": VISION_PROMPT}]
    for s in sections:
        content.append({"type": "text", "text": f"Section {s['index']}: " + json.dumps(
            {k: s[k] for k in ("label", "level", "start", "end", "lit_share", "switching", "on_the_beat", "movement", "colours")})})
        for p in frames.get(s["index"], []):
            if p.exists():
                b64 = base64.b64encode(p.read_bytes()).decode()
                content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "low"}})
    resp = client.chat.completions.create(model=cfg["model"], messages=[{"role": "user", "content": content}],
                                          response_format={"type": "json_object"})
    if usage is not None:
        usage.add(resp)
    from .ai import _parse_json
    return _parse_json(resp.choices[0].message.content or "{}")


# -------------------------------------------------------------- pipeline --

def analyze_video(data_root: Path, meta: dict, video: Path, log: Log, ai_cfg: dict | None = None, usage=None) -> dict:
    """Measure a downloaded/uploaded video; writes analysis.json, profile.json and frames/. Returns the profile."""
    from .analysis import analyze
    d = ref_dir(data_root, meta["id"])
    wav = d / "audio.wav"
    log("Listening to the music…")
    extract_audio(video, wav)
    try:
        analysis = analyze(wav)
    finally:
        wav.unlink(missing_ok=True)
    (d / "analysis.json").write_text(json.dumps(analysis), encoding="utf-8")
    log(f"Found {len(analysis['sections'])} sections at {analysis['tempo']:.0f} BPM. Watching the lights…")
    feat = frame_features(read_frames(video))
    sections = section_profile(feat, analysis)

    # still frames: two per section (fewer if the song has many sections)
    fdir = d / "frames"
    fdir.mkdir(exist_ok=True)
    per = 2 if len(sections) * 2 <= MAX_IMAGES else 1
    step = max(1, int(np.ceil(len(sections) * per / MAX_IMAGES)))
    frames: dict[int, list[Path]] = {}
    for k, s in enumerate(sections):
        if k % step:
            continue
        frames[s["index"]] = []
        for j, f in enumerate([0.35, 0.75][:per] if per == 2 else [0.5]):
            p = fdir / f"s{s['index']:02d}_{j}.jpg"
            still(video, s["start"] + (s["end"] - s["start"]) * f, p)
            if p.exists():
                frames[s["index"]].append(p)
                s.setdefault("frames", []).append(p.name)

    profile = {"tempo": analysis["tempo"], "duration": analysis["duration"], "sections": sections,
               "overall": "", "tips": [], "described": False}
    if ai_cfg and ai_cfg.get("api_key"):
        log("Asking the AI to describe each part…")
        try:
            desc = describe_with_ai(sections, frames, ai_cfg, usage)
            by = {int(x.get("index", -1)): x.get("description", "") for x in desc.get("sections", []) if isinstance(x, dict)}
            for s in sections:
                if by.get(s["index"]):
                    s["description"] = by[s["index"]]
            profile["overall"] = desc.get("overall", "")
            profile["tips"] = [t for t in desc.get("tips", []) if isinstance(t, str)][:8]
            profile["described"] = True
        except Exception as e:                       # the measurements alone are still useful
            log(f"The AI couldn't describe the frames ({str(e)[:160]}); using the measurements only")
    else:
        log("No OpenAI key: using the measurements only")
    (d / "profile.json").write_text(json.dumps(profile, indent=1), encoding="utf-8")
    return profile


def brief(data_root: Path, ref_ids: list[str]) -> list[dict]:
    """What the AI designer is told about the inspiration videos chosen for a show."""
    out = []
    names = {m["id"]: m["name"] for m in list_refs(data_root)}
    for rid in ref_ids:
        try:
            prof = get_profile(data_root, rid)
        except KeyError:
            continue
        if not prof:
            continue
        keep = ("index", "label", "level", "group", "lit_share", "dark_moments", "switching", "on_the_beat",
                "movement", "colours", "description")
        out.append({"name": names.get(rid, rid), "tempo": prof.get("tempo"), "overall": prof.get("overall", ""),
                    "tips": prof.get("tips", []),
                    "sections": [{k: s[k] for k in keep if k in s} for s in prof.get("sections", [])]})
    return out


REFERENCE_NOTE = """The user chose these videos of other light shows (set to similar songs) as inspiration.
Each lists, per section of ITS song, what its lights do: lit_share = how much of that display is lit (1 = its
fullest moment), switching = how often lights change relative to the beat, on_the_beat = share of changes that
land on a beat, movement, colours, and a description.
Use them as the style guide: light each kind of section of THIS song the way the inspiration lights the same
kind (match by label and energy level: their quiet intro -> this intro, their choruses -> these choruses, their
drops/blackouts -> these big entrances). Copy the feel: how much of the house is on, the speed relative to the
beat, movement direction, how the energy builds, where it goes dark. This house has different lights, so map
their roles onto these props (e.g. their roofline -> the highest props here). Use the show palette for colours
unless the user asked otherwise."""
