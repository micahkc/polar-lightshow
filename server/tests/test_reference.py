import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from make_song import make  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def make_video(path: Path, wav: Path, duration=64.0, fps=20):
    """Quiet 16 s: three lights on the left stay on. Loud 16 s: a light chases left->right, one step per beat."""
    w, h = 320, 180
    xs = np.linspace(30, 290, 8).astype(int)
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                          "-r", str(fps), "-i", "-", "-i", str(wav), "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                          "-c:a", "aac", str(path)], stdin=subprocess.PIPE)
    for i in range(int(duration * fps)):
        t = i / fps
        img = np.full((h, w, 3), 12, np.uint8)
        loud = (t // 16) % 2 == 1
        on = [int(t * 2) % 8, (int(t * 2) + 1) % 8] if loud else [0, 1, 2]     # 120 BPM: 2 beats/s
        for k in on:
            img[80:100, xs[k] - 10:xs[k] + 10] = (255, 30, 30) if loud else (40, 255, 40)
        p.stdin.write(img.tobytes())
    p.stdin.close()
    assert p.wait() == 0


def test_reference_profile(tmp_path):
    from lightshow import reference
    wav = tmp_path / "s.wav"
    make(str(wav))
    vid = tmp_path / "v.mp4"
    make_video(vid, wav)
    meta = reference.new_ref(tmp_path, "test", "file")
    prof = reference.analyze_video(tmp_path, meta, vid, log=print)
    secs = prof["sections"]
    assert len(secs) >= 2
    loud = [s for s in secs if s["level"] == "high"]
    quiet = [s for s in secs if s["level"] == "low"]
    assert loud and quiet
    for s in loud:
        assert s["movement"].startswith("left→right"), s
        assert 0.5 <= s["switches_per_beat"] <= 1.6, s
        assert s["colours"][0].startswith("red"), s
    for s in quiet:
        assert s["movement"] == "none" and s["switches_per_beat"] < 0.2, s
        assert s["colours"][0].startswith("green"), s
    assert all(s.get("frames") for s in secs)
    b = reference.brief(tmp_path, [meta["id"], "ref_00000000"])
    assert len(b) == 1 and b[0]["sections"][0]["switching"]


def test_reference_api(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTSHOW_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from fastapi.testclient import TestClient
    from lightshow.api import app
    import time
    wav = tmp_path / "s.wav"
    make(str(wav), duration=40)
    vid = tmp_path / "v.mp4"
    make_video(vid, wav, duration=40)
    with TestClient(app) as c:
        with open(vid, "rb") as f:
            r = c.post("/api/references/upload", files={"file": ("my show.mp4", f, "video/mp4")}).json()
        rid, job = r["reference"]["id"], r["job"]["id"]
        for _ in range(240):
            j = c.get(f"/api/jobs/{job}").json()
            if j["status"] != "running":
                break
            time.sleep(0.5)
        assert j["status"] == "done", j
        refs = c.get("/api/references").json()
        assert refs[0]["status"] == "ready" and refs[0]["name"] == "my show"
        prof = c.get(f"/api/references/{rid}").json()
        frame = prof["sections"][0]["frames"][0]
        assert c.get(f"/api/references/{rid}/frames/{frame}").headers["content-type"] == "image/jpeg"
        assert '"source"' not in c.get(f"/api/references/{rid}/frames/..%2Fmeta.json").text
        assert c.get(f"/api/references/{rid}/frames/meta.json").status_code == 404
        assert not list((tmp_path / "data" / "references" / rid).glob("video.*"))    # video deleted
        assert c.post("/api/references", json={"url": "file:///etc/passwd"}).status_code == 400
        assert c.delete(f"/api/references/{rid}").json() == []
