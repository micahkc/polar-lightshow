"""Copy shows (and optionally the light setup) from this computer to the show computer.

A show travels as one zip: manifest.json, show.json, analysis.json and the song. The receiving
server's /api/shows/import unpacks it, replacing that show if it is already there (its old version
goes into undo history). Plain HTTP on the local network, no extra packages.
"""
from __future__ import annotations

import io
import json
import re
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .models import Setup, Show

KIND = "santas-workshop-show"
MAX_IMPORT = 400 * 1024 * 1024
SONG_EXT = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}


class TransferError(Exception):
    pass


# ------------------------------------------------------------------ packing --

def pack_show(store, show_id: str) -> bytes:
    show = store.get_show(show_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:     # songs are already compressed
        song = store.song_path(show)
        sid = store.show_setup_id(show)
        z.writestr("manifest.json", json.dumps({"kind": KIND, "version": 1, "show_id": show.id,
                                                "song_file": song.name if song else "",
                                                "setup_id": sid, "setup_name": store.setup_names().get(sid, "")}))
        show.setup_id = sid
        z.writestr("show.json", show.model_dump_json())
        z.writestr("setup.json", store.setup_by_id(sid).model_dump_json())     # the lights it was made for
        a = store.analysis_path(show_id)
        if a.exists():
            z.write(a, "analysis.json")
        if song:
            z.write(song, "song/" + song.name)
    return buf.getvalue()


def unpack_show(store, data: bytes) -> Show:
    """Save a packed show here, with the light setup it was made for (the caller re-applies the
    setup in use). Keeps its 'updated' time, so both sides can tell they match."""
    if len(data) > MAX_IMPORT:
        raise TransferError("File too large")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        man = json.loads(z.read("manifest.json"))
        if man.get("kind") != KIND:
            raise TransferError("Not a Santa's Workshop show file")
        show = Show.model_validate_json(z.read("show.json"))
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        if isinstance(e, TransferError):
            raise
        raise TransferError(f"Not a Santa's Workshop show file ({e})") from None
    song_name = Path(man.get("song_file") or "").name
    if song_name and Path(song_name).suffix.lower() not in SONG_EXT:
        raise TransferError("Unexpected song file in show")
    try:
        d = store.show_dir(show.id)               # rejects odd ids
    except ValueError:
        raise TransferError("Bad show id") from None
    d.mkdir(parents=True, exist_ok=True)
    if song_name:
        (d / song_name).write_bytes(z.read("song/" + song_name))
        show.song_file = song_name
    if "analysis.json" in z.namelist():
        store.save_analysis(show.id, json.loads(z.read("analysis.json")))
    if "setup.json" in z.namelist() and man.get("setup_id"):
        try:
            store.receive_setup(man["setup_id"], man.get("setup_name", ""),
                                Setup.model_validate_json(z.read("setup.json")))
        except (KeyError, ValueError):
            raise TransferError("Bad light setup in show file") from None
    store.save_show(show, snapshot=True, label="received", touch=False)
    return show


def merge_setup(local: Setup, remote: Setup) -> Setup:
    """This computer's lights and channels, but the show computer's own port and audio output."""
    new = local.model_copy(deep=True)
    theirs = {c.id: c for c in remote.controllers}
    for c in new.controllers:
        if c.id in theirs:
            c.port = theirs[c.id].port
    new.audio_device = remote.audio_device
    new.audio_offset_ms = remote.audio_offset_ms
    return new


# ---------------------------------------------------------- the other server --

def normalize_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url:
        return ""
    if not re.match(r"^https?://", url):
        url = "http://" + url
    if not re.match(r"^https?://[^/]+:\d+", url):
        host, _, rest = url.partition("://")[2].partition("/")
        url = url.split("://")[0] + "://" + host + ":8000" + ("/" + rest if rest else "")
    return url


def _call(url: str, method: str = "GET", body: bytes | None = None, ctype: str = "application/json",
          timeout: float = 10, headers: dict | None = None):
    h = {"Content-Type": ctype} if body else {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail", "")
        except Exception:
            detail = ""
        if e.code == 404 and "/api/shows/import" in url:
            detail = "the show computer runs an older version of the app: copy the new bundle to it"
        raise TransferError(f"Show computer said: {detail or e.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise TransferError(f"Can't reach the show computer at {url.split('/api')[0]} ({reason})") from None


def remote_status(base: str) -> dict:
    """Is it there, and which shows does it have (id -> last change time)?"""
    shows = _call(base + "/api/shows", timeout=6)
    if not isinstance(shows, list):
        raise TransferError(f"{base} doesn't look like Santa's Workshop")
    try:
        ver = _call(base + "/api/version", timeout=4)
    except TransferError:
        ver = None                                  # older app without /api/version
    return {"ok": True, "shows": {s["id"]: s.get("updated", 0) for s in shows}, "version": ver}


def update_remote_app(base: str, wait: float = 120) -> dict:
    """Send this computer's app code to the show computer, then wait until it is back on the new version."""
    import time
    from . import appupdate
    key = appupdate.local_key()
    if not key:
        raise TransferError("No update key on this computer yet: make the Windows bundle once "
                            "(make_windows_bundle.py) and install that on the show computer")
    ver = remote_status(base).get("version")
    if not ver:
        raise TransferError("The show computer runs an older version that can't be updated from here: "
                            "copy a new bundle (make_windows_bundle.py) to it once")
    if not ver.get("accepts_updates"):
        raise TransferError("The show computer has no update key: install a bundle made by make_windows_bundle.py")
    mine = appupdate.version()
    if ver["requirements"] != mine["requirements"]:
        raise TransferError("This version needs different Python packages: copy a new bundle to the show computer")
    if ver["build"] == mine["build"]:
        return {"build": mine["build"], "already": True}
    _call(base + "/api/app/update", "POST", appupdate.pack_app(), "application/zip", timeout=300,
          headers={"X-Update-Key": key})
    t0 = time.time()
    time.sleep(2)
    while time.time() - t0 < wait:                  # it restarts: wait for the new version to answer
        try:
            v = _call(base + "/api/version", timeout=3)
            if v and v.get("build") == mine["build"]:
                return {"build": v["build"], "already": False}
        except TransferError:
            pass
        time.sleep(1.5)
    raise TransferError("The update was sent, but the show computer hasn't come back yet. Check its window")


def send_show(store, base: str, show_id: str) -> dict:
    return _call(base + "/api/shows/import", "POST", pack_show(store, show_id), "application/zip", timeout=600)


def send_setup(store, base: str) -> int:
    """Send every light setup (the show computer keeps its own ports and audio output)."""
    names = store.setup_names()
    for sid, name in names.items():
        body = json.dumps({"id": sid, "name": name, "setup": store.setup_by_id(sid).model_dump()}).encode()
        try:
            _call(base + "/api/setups/receive", "POST", body, timeout=20)
        except TransferError as e:
            if "Not Found" in str(e) or "Method Not Allowed" in str(e):
                raise TransferError("The show computer runs an older version: update its app first "
                                    "(⟳ Update show computer app)") from None
            raise
    return len(names)
