"""File-based storage. Layout (all plain JSON, easy to back up):

data/
  setup.json            hardware + props + preview layout (the setup in use)
  setups.json           names of the alternate setups and which one is in use
  setups/<id>.json      the alternate setups not in use
  playlists.json
  media/                preview background images
  shows/<id>/show.json  the sequence
  shows/<id>/analysis.json
  shows/<id>/song.mp3   (original upload)
  shows/<id>/history.json  undo snapshots
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

import numpy as np

from .models import Playlist, ScheduleEntry, Setup, Show
from .render import render_show

MAX_HISTORY = 30


def default_data_dir() -> Path:
    env = os.environ.get("LIGHTSHOW_DATA")
    return Path(env) if env else Path(__file__).resolve().parents[2] / "data"


def _write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    os.replace(tmp, path)  # atomic, also on Windows


class Store:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or default_data_dir())
        (self.root / "shows").mkdir(parents=True, exist_ok=True)
        (self.root / "media").mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self._render_cache: dict[str, tuple[tuple, np.ndarray]] = {}
        self._analysis_cache: dict[str, tuple[float, dict]] = {}

    # ---------------------------------------------------------------- setup --
    def get_setup(self) -> Setup:
        p = self.root / "setup.json"
        if not p.exists():
            s = Setup.example()
            self.save_setup(s)
            return s
        return Setup.model_validate_json(p.read_text(encoding="utf-8"))

    def save_setup(self, setup: Setup):
        """Save, keeping the previous versions in data/setup_history/ (last 50) as a safety net."""
        with self.lock:
            cur = self.root / "setup.json"
            if cur.exists():
                hist = self.root / "setup_history"
                hist.mkdir(exist_ok=True)
                old = cur.read_text(encoding="utf-8")
                if old != json.dumps(setup.model_dump(), indent=1):
                    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
                    (hist / f"setup-{stamp}.json").write_text(old, encoding="utf-8")
                    for f in sorted(hist.glob("setup-*.json"))[:-50]:
                        f.unlink(missing_ok=True)
            _write_json(cur, setup.model_dump())

    # ------------------------------------------------ alternate light setups --
    # setup.json always holds the setup in use, so everything else keeps reading get_setup().
    def _setups_index(self) -> dict:
        p = self.root / "setups.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return {"active": "main", "list": [{"id": "main", "name": "Main setup"}]}

    def _setup_file(self, sid: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", sid):
            raise KeyError(sid)
        return self.root / "setups" / f"{sid}.json"

    def list_setups(self) -> dict:
        idx = self._setups_index()
        names = {e["id"] for e in idx["list"]}
        used: dict[str, int] = {}
        for sh in self.list_shows():
            sid = sh.setup_id or "main"
            sid = sid if sid in names else idx["active"]
            used[sid] = used.get(sid, 0) + 1
        out = []
        for e in idx["list"]:
            try:
                n = len(self.setup_by_id(e["id"]).props)
            except (KeyError, ValueError, OSError):
                n = 0
            out.append({**e, "lights": n, "shows": used.get(e["id"], 0)})
        return {"active": idx["active"], "setups": out}

    def setup_by_id(self, sid: str) -> Setup:
        idx = self._setups_index()
        if sid == idx["active"]:
            return self.get_setup()
        if not any(e["id"] == sid for e in idx["list"]):
            raise KeyError(sid)
        return Setup.model_validate_json(self._setup_file(sid).read_text(encoding="utf-8"))

    def active_setup_id(self) -> str:
        return self._setups_index()["active"]

    def setup_names(self) -> dict[str, str]:
        return {e["id"]: e["name"] for e in self._setups_index()["list"]}

    def show_setup_id(self, show: Show) -> str:
        """The show's setup, or the one in use if the show's setup no longer exists."""
        sid = show.setup_id or "main"
        return sid if sid in self.setup_names() else self.active_setup_id()

    def setup_for_show(self, show: Show) -> Setup:
        """The show's lights, with this computer's ports and audio output."""
        from .transfer import merge_setup
        sid = self.show_setup_id(show)
        active = self.get_setup()
        return active if sid == self.active_setup_id() else merge_setup(self.setup_by_id(sid), active)

    def receive_setup(self, sid: str, name: str, setup: Setup) -> bool:
        """Store a setup sent from another computer under its id (keeping this computer's ports and
        audio output). Returns True if it is the setup in use here."""
        from .transfer import merge_setup
        with self.lock:
            f = self._setup_file(sid)
            idx = self._setups_index()
            merged = merge_setup(setup, self.get_setup())
            e = next((e for e in idx["list"] if e["id"] == sid), None)
            if e:
                e["name"] = name or e["name"]
            else:
                idx["list"].append({"id": sid, "name": name or "Received setup"})
            _write_json(self.root / "setups.json", idx)
            if sid == idx["active"]:
                self.save_setup(merged)
                return True
            f.parent.mkdir(exist_ok=True)
            _write_json(f, merged.model_dump())
            return False

    def create_setup(self, name: str, copy_from: str) -> str:
        with self.lock:
            src = self.setup_by_id(copy_from)
            idx = self._setups_index()
            sid = "set_" + secrets.token_hex(4)
            f = self._setup_file(sid)
            f.parent.mkdir(exist_ok=True)
            _write_json(f, src.model_dump())
            idx["list"].append({"id": sid, "name": name.strip() or "New setup"})
            _write_json(self.root / "setups.json", idx)
            return sid

    def rename_setup(self, sid: str, name: str):
        with self.lock:
            idx = self._setups_index()
            e = next((e for e in idx["list"] if e["id"] == sid), None)
            if not e:
                raise KeyError(sid)
            e["name"] = name.strip() or e["name"]
            _write_json(self.root / "setups.json", idx)

    def delete_setup(self, sid: str):
        with self.lock:
            idx = self._setups_index()
            if sid == idx["active"]:
                raise ValueError("Can't delete the setup in use: switch to another one first")
            if not any(e["id"] == sid for e in idx["list"]):
                raise KeyError(sid)
            users = [sh.name for sh in self.list_shows() if (sh.setup_id or "main") == sid]
            if users:
                raise ValueError(f"Used by {len(users)} show(s): {', '.join(users[:3])}"
                                 + ("…" if len(users) > 3 else "") + ". Move them to another setup first")
            idx["list"] = [e for e in idx["list"] if e["id"] != sid]
            _write_json(self.root / "setups.json", idx)
            self._setup_file(sid).unlink(missing_ok=True)

    def activate_setup(self, sid: str) -> Setup:
        """Put another setup in use. Its lights, but this computer's ports and audio output."""
        from .transfer import merge_setup
        with self.lock:
            idx = self._setups_index()
            if sid == idx["active"]:
                return self.get_setup()
            new = self.setup_by_id(sid)
            cur = self.get_setup()
            f_old = self._setup_file(idx["active"])
            f_old.parent.mkdir(exist_ok=True)
            _write_json(f_old, cur.model_dump())          # park the one in use
            merged = merge_setup(new, cur)
            self.save_setup(merged)
            idx["active"] = sid
            _write_json(self.root / "setups.json", idx)
            self._setup_file(sid).unlink(missing_ok=True)  # setup.json is now its home
            return merged

    # ------------------------------------------------------------ playlists --
    def get_playlists(self) -> list[Playlist]:
        p = self.root / "playlists.json"
        if not p.exists():
            return []
        return [Playlist.model_validate(x) for x in json.loads(p.read_text(encoding="utf-8"))]

    def save_playlists(self, pls: list[Playlist]):
        with self.lock:
            _write_json(self.root / "playlists.json", [p.model_dump() for p in pls])

    def get_schedule(self) -> list[ScheduleEntry]:
        p = self.root / "schedule.json"
        if not p.exists():
            return []
        return [ScheduleEntry.model_validate(x) for x in json.loads(p.read_text(encoding="utf-8"))]

    def save_schedule(self, entries: list[ScheduleEntry]):
        with self.lock:
            _write_json(self.root / "schedule.json", [e.model_dump() for e in entries])

    # ---------------------------------------------------------------- shows --
    def show_dir(self, show_id: str) -> Path:
        d = (self.root / "shows" / show_id).resolve()
        if d.parent != (self.root / "shows").resolve():
            raise ValueError("bad show id")
        return d

    def list_shows(self) -> list[Show]:
        out = []
        for d in (self.root / "shows").iterdir():
            f = d / "show.json"
            if f.exists():
                try:
                    out.append(Show.model_validate_json(f.read_text(encoding="utf-8")))
                except Exception:
                    pass
        return sorted(out, key=lambda s: -s.updated)

    def get_show(self, show_id: str) -> Show:
        f = self.show_dir(show_id) / "show.json"
        if not f.exists():
            raise KeyError(show_id)
        return Show.model_validate_json(f.read_text(encoding="utf-8"))

    def save_show(self, show: Show, snapshot: bool = True, label: str = "edit", touch: bool = True):
        with self.lock:
            d = self.show_dir(show.id)
            d.mkdir(parents=True, exist_ok=True)
            f = d / "show.json"
            if snapshot and f.exists():
                self._push_history(show.id, json.loads(f.read_text(encoding="utf-8")), label)
            if touch:                     # received shows keep the sender's time, so both sides can compare
                show.updated = time.time()
            _write_json(f, show.model_dump())
            self._render_cache.pop(show.id, None)

    def delete_show(self, show_id: str):
        with self.lock:
            shutil.rmtree(self.show_dir(show_id), ignore_errors=True)
            self._render_cache.pop(show_id, None)

    def _push_history(self, show_id: str, prev: dict, label: str):
        hf = self.show_dir(show_id) / "history.json"
        hist = json.loads(hf.read_text(encoding="utf-8")) if hf.exists() else []
        hist.append({"label": label, "time": time.time(), "show": prev})
        _write_json(hf, hist[-MAX_HISTORY:])

    def history(self, show_id: str) -> list[dict]:
        hf = self.show_dir(show_id) / "history.json"
        if not hf.exists():
            return []
        return [{"label": h["label"], "time": h["time"]} for h in json.loads(hf.read_text(encoding="utf-8"))]

    def undo(self, show_id: str) -> Show | None:
        with self.lock:
            hf = self.show_dir(show_id) / "history.json"
            if not hf.exists():
                return None
            hist = json.loads(hf.read_text(encoding="utf-8"))
            if not hist:
                return None
            prev = hist.pop()
            _write_json(hf, hist)
            show = Show.model_validate(prev["show"])
            self.save_show(show, snapshot=False)
            return show

    # ------------------------------------------------------------- analysis --
    def analysis_path(self, show_id: str) -> Path:
        return self.show_dir(show_id) / "analysis.json"

    def get_analysis(self, show_id: str) -> dict | None:
        p = self.analysis_path(show_id)
        if not p.exists():
            return None
        mt = p.stat().st_mtime
        c = self._analysis_cache.get(show_id)
        if c and c[0] == mt:
            return c[1]
        a = json.loads(p.read_text(encoding="utf-8"))
        self._analysis_cache[show_id] = (mt, a)
        return a

    def save_analysis(self, show_id: str, a: dict):
        _write_json(self.analysis_path(show_id), a)

    def song_path(self, show: Show) -> Path | None:
        if not show.song_file:
            return None
        p = self.show_dir(show.id) / show.song_file
        return p if p.exists() else None

    # --------------------------------------------------------------- render --
    def frames(self, show_id: str) -> tuple[np.ndarray, int]:
        show = self.get_show(show_id)
        setup = self.setup_for_show(show)
        analysis = self.get_analysis(show_id)
        ap = self.analysis_path(show_id)
        key = (show.updated, setup.model_dump_json(), ap.stat().st_mtime if ap.exists() else 0)
        c = self._render_cache.get(show_id)
        if c and c[0] == key:
            return c[1], setup.fps
        fr = render_show(show, setup, analysis)
        self._render_cache[show_id] = (key, fr)
        return fr, setup.fps
