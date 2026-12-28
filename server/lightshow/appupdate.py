"""Update the app on the show computer from the laptop where it is developed.

The laptop packs the app's code (server + built web app, never data or Python itself) and sends it
with the secret update key. The show computer only accepts updates if it has the same key in its
`update.key` file, which make_windows_bundle.py puts in the bundle (the laptop keeps its copy in
build/update.key). Before switching over, the show computer test-imports the new code; it keeps the
previous version in _update_old/ (windows\\rollback-update.bat puts it back), then restarts itself.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TREES = ["server/lightshow", "web/dist", "arduino"]          # replaced as a whole (stale files removed)
FILES = ["WINDOWS.md", "README.md", "server/requirements.txt",
         "windows/install-autostart.bat", "windows/remove-autostart.bat", "windows/rollback-update.bat"]
# run.bat and windows/keep-running.bat are never replaced: they are running while the update happens.
KIND = "santas-workshop-app"


class UpdateError(Exception):
    pass


def _skip(p: Path) -> bool:
    return "__pycache__" in p.parts or p.suffix == ".pyc"


def _app_files(root: Path):
    for t in TREES:
        base = root / t
        if base.exists():
            for p in sorted(base.rglob("*")):
                if p.is_file() and not _skip(p.relative_to(root)):
                    yield p.relative_to(root).as_posix(), p
    for f in FILES:
        if (root / f).exists():
            yield f, root / f


def build_id(root: Path = ROOT) -> str:
    """Short fingerprint of the app's code: equal on both sides = same version."""
    h = hashlib.sha256()
    for rel, p in _app_files(root):
        if rel.startswith(("server/lightshow/", "web/dist/")):
            h.update(rel.encode()); h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:10]


def requirements_id(root: Path = ROOT) -> str:
    p = root / "server" / "requirements.txt"
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:10] if p.exists() else ""


def version(root: Path = ROOT) -> dict:
    return {"build": build_id(root), "requirements": requirements_id(root),
            "accepts_updates": (root / "update.key").exists()}


# ------------------------------------------------------------- laptop side --

def local_key(root: Path = ROOT) -> str:
    """The laptop's copy of the key (made with the first Windows bundle)."""
    p = root / "build" / "update.key"
    return p.read_text().strip() if p.exists() else ""


def pack_app(root: Path = ROOT) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.txt", f"{KIND}\n{build_id(root)}\n{requirements_id(root)}\n")
        for rel, p in _app_files(root):
            z.write(p, "app/" + rel)
    return buf.getvalue()


# ------------------------------------------------------- show computer side --

def check_key(given: str, root: Path = ROOT) -> bool:
    p = root / "update.key"
    if not p.exists() or not given:
        return False
    return hmac.compare_digest(p.read_text().strip().encode(), given.strip().encode())


def apply_update(data: bytes, root: Path = ROOT, test_import: bool = True) -> str:
    """Check, back up, install. Returns the new build id. Raises UpdateError and changes nothing on failure."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        kind, new_build, new_reqs = (z.read("manifest.txt").decode().split("\n") + ["", ""])[:3]
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise UpdateError("Not an app update") from None
    if kind != KIND:
        raise UpdateError("Not an app update")
    if new_reqs != requirements_id(root):
        raise UpdateError("This update needs different Python packages, so it can't be sent as an update: "
                          "copy a new bundle (make_windows_bundle.py) to the show computer instead")
    names = [n for n in z.namelist() if n.startswith("app/") and not n.endswith("/")]
    for n in names:
        rel = Path(n[4:])
        if rel.is_absolute() or ".." in rel.parts or not (
                any(rel.as_posix().startswith(t + "/") for t in TREES) or rel.as_posix() in FILES):
            raise UpdateError(f"Unexpected file in update: {rel}")

    stage = root / "_update_new"
    shutil.rmtree(stage, ignore_errors=True)
    for n in names:
        dst = stage / n[4:]
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(z.read(n))
    if test_import:
        r = subprocess.run([sys.executable, "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); import lightshow.api",
                            str(stage / "server")], capture_output=True, text=True, timeout=180)
        if r.returncode != 0:
            shutil.rmtree(stage, ignore_errors=True)
            raise UpdateError("The new version failed to load, nothing was changed:\n" + (r.stderr or r.stdout)[-800:])

    # back up the current version, then copy the new one over it
    old = root / "_update_old"
    shutil.rmtree(old, ignore_errors=True)
    for t in TREES:
        if (root / t).exists():
            shutil.copytree(root / t, old / t, ignore=shutil.ignore_patterns("__pycache__"))
    for f in FILES:
        if (root / f).exists():
            (old / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / f, old / f)
    try:
        for t in TREES:
            new_t = stage / t
            if not new_t.exists():
                continue
            keep = {p.relative_to(new_t) for p in new_t.rglob("*") if p.is_file()}
            cur = root / t
            if cur.exists():
                for p in sorted(cur.rglob("*"), reverse=True):     # remove files the new version doesn't have
                    rel = p.relative_to(cur)
                    if p.is_file() and rel not in keep and not _skip(rel):
                        p.unlink()
            for rel in keep:
                (cur / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(new_t / rel, cur / rel)
        for f in FILES:
            if (stage / f).exists():
                (root / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(stage / f, root / f)
    except OSError as e:
        restore(root)
        raise UpdateError(f"Couldn't write the new files ({e}); the old version was put back") from None
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return new_build


def restore(root: Path = ROOT):
    """Put the backed-up version back (also what rollback-update.bat does)."""
    old = root / "_update_old"
    for t in TREES:
        if (old / t).exists():
            shutil.rmtree(root / t, ignore_errors=True)
            shutil.copytree(old / t, root / t)
    for f in FILES:
        if (old / f).exists():
            shutil.copy2(old / f, root / f)


def restart_soon(delay: float = 1.0):
    """Exit after the reply is sent. Under windows\\keep-running.bat (LIGHTSHOW_SUPERVISED=1) the loop
    starts the new version; otherwise start a replacement that waits until this one has let go of the port."""
    def go():
        time.sleep(delay)
        if not os.environ.get("LIGHTSHOW_SUPERVISED"):
            cmd = [sys.executable, "-m", "lightshow", *sys.argv[1:]]
            server_dir = str(ROOT / "server")
            if os.name == "nt":
                subprocess.Popen(["cmd", "/c", "timeout /t 3 /nobreak >nul & " + subprocess.list2cmdline(cmd)],
                                 cwd=server_dir, creationflags=subprocess.CREATE_NEW_CONSOLE)
            else:
                subprocess.Popen(["sh", "-c", "sleep 3; exec " + " ".join(map(lambda a: "'" + a.replace("'", "'\\''") + "'", cmd))],
                                 cwd=server_dir, start_new_session=True)
        os._exit(3)
    threading.Thread(target=go, daemon=True).start()
