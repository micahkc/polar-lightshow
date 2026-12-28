"""HTTP + WebSocket API, and static hosting of the web app.

Run:  python -m lightshow   (see __main__.py)
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import logging
import shutil
import subprocess
import threading
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ai, appupdate, autodesign, choreo, critic, instruments, reference, transfer, usage, visitor
from .analysis import analyze
from .effects import catalog_public
from .models import Playlist, ScheduleEntry, Setup, Show, new_id
from .schedule import Scheduler
from .outputs import OutputManager, list_serial_ports
from .player import Player, list_audio_devices, preload
from .render import frames_to_bytes, prop_offsets
from .store import Store, _write_json

log = logging.getLogger("lightshow")
AUDIO_EXT = {".mp3", ".wav", ".flac", ".ogg"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


class State:
    store: Store
    outputs: OutputManager
    player: Player
    jobs: dict[str, dict] = {}
    latest_frame: bytes = b""
    analyzing: dict[str, str] = {}  # show_id -> "running" | "error: ..."
    scheduler: Scheduler


S = State()


def settings_path() -> Path:
    return S.store.root / "settings.json"


def load_settings() -> dict:
    p = settings_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def apply_setup(setup: Setup):
    """The setup in use changed. The lights follow it, unless a show made for another setup is playing."""
    route_outputs(S.player.show_id if S.player.state in ("playing", "paused") else None)
    S.player.brightness = setup.master_brightness
    S.player.audio_device = setup.audio_device
    S.player.audio_offset = setup.audio_offset_ms / 1000
    S.player.idle_on = setup.idle_mode == "on"
    hm = lambda s: int(s[:-3]) * 60 + int(s[-2:])
    S.player.idle_hours = ((hm(setup.lights_on_from), hm(setup.lights_on_until))
                           if setup.lights_on_from and setup.lights_on_until else None)


def route_outputs(show_id: str | None):
    """Map the lights to the controllers by the playing show's setup (or the setup in use)."""
    try:
        show = S.store.get_show(show_id) if show_id else None
    except (KeyError, FileNotFoundError, ValueError):
        show = None
    if show:
        S.outputs.apply_setup(S.store.setup_for_show(show))
        S.player.setup_id = S.store.show_setup_id(show)
    else:
        S.outputs.apply_setup(S.store.get_setup())
        S.player.setup_id = S.store.active_setup_id()


def load_for_player(show_id: str):
    show = S.store.get_show(show_id)
    frames, fps = S.store.frames(show_id)
    route_outputs(show_id)
    song = S.store.song_path(show)
    return show.name, str(song) if song else None, frames, fps


@asynccontextmanager
async def lifespan(app: FastAPI):
    S.store = Store()
    S.outputs = OutputManager()

    def on_frame(frame: np.ndarray, bright: float):
        f = frame.astype(np.float32) * (bright if bright < 1 else 1)
        S.latest_frame = f.astype(np.uint8).tobytes()

    S.player = Player(S.outputs, load_for_player, on_frame)
    apply_setup(S.store.get_setup())
    S.scheduler = Scheduler(S.store, S.player)
    S.scheduler.start()
    visitor.V.store, visitor.V.player, visitor.V.settings_path = S.store, S.player, settings_path()
    vport = os.environ.get("LIGHTSHOW_VISITOR_PORT")
    if vport and vport != "0":
        visitor.ensure_code()
        visitor.start_server(os.environ.get("LIGHTSHOW_VISITOR_HOST", "0.0.0.0"), int(vport))
    yield
    visitor.stop_server()
    S.scheduler.close()
    S.player.close()
    S.outputs.close()


app = FastAPI(title="Santa's Workshop", lifespan=lifespan)


def _err(status: int, msg: str):
    raise HTTPException(status_code=status, detail=msg)


# ------------------------------------------------------------------- setup --

@app.get("/api/setup")
def get_setup():
    return S.store.get_setup()


@app.put("/api/setup")
def put_setup(setup: Setup):
    ids = [p.id for p in setup.props]
    if len(ids) != len(set(ids)):
        _err(400, "Prop ids must be unique")
    S.store.save_setup(setup)
    apply_setup(setup)
    return setup


class NewSetup(BaseModel):
    name: str
    copy_from: str


class SetupName(BaseModel):
    name: str


@app.get("/api/setups")
def list_setups():
    return S.store.list_setups()


@app.post("/api/setups")
def create_setup(body: NewSetup):
    try:
        sid = S.store.create_setup(body.name, body.copy_from)
    except KeyError:
        _err(404, "No such setup")
    return {**S.store.list_setups(), "created": sid}


@app.patch("/api/setups/{sid}")
def rename_setup(sid: str, body: SetupName):
    try:
        S.store.rename_setup(sid, body.name)
    except KeyError:
        _err(404, "No such setup")
    return S.store.list_setups()


@app.delete("/api/setups/{sid}")
def delete_setup(sid: str):
    try:
        S.store.delete_setup(sid)
    except KeyError:
        _err(404, "No such setup")
    except ValueError as e:
        _err(400, str(e))
    return S.store.list_setups()


@app.get("/api/setups/{sid}")
def get_setup_by_id(sid: str):
    """A setup's lights (with this computer's ports and audio output)."""
    from .transfer import merge_setup
    try:
        s = S.store.setup_by_id(sid)
    except KeyError:
        _err(404, "No such setup")
    return merge_setup(s, S.store.get_setup())


class ReceivedSetup(BaseModel):
    id: str
    name: str
    setup: Setup


@app.post("/api/setups/receive")
def receive_setup(body: ReceivedSetup):
    """A setup sent from another computer (see transfer.py)."""
    try:
        in_use = S.store.receive_setup(body.id, body.name, body.setup)
    except KeyError:
        _err(400, "Bad setup id")
    if in_use:
        apply_setup(S.store.get_setup())
    return S.store.list_setups()


@app.post("/api/setups/{sid}/activate")
def activate_setup(sid: str):
    try:
        setup = S.store.activate_setup(sid)
    except KeyError:
        _err(404, "No such setup")
    apply_setup(setup)
    return {**S.store.list_setups(), "setup": setup}


@app.get("/api/system")
def system_info():
    st = load_settings()
    cfg = ai.ai_config(st)
    return {
        "serial_ports": list_serial_ports(),
        "audio_devices": list_audio_devices(),
        "outputs": S.outputs.info(),
        "ai": {"configured": bool(cfg["api_key"]), "model": cfg["model"], "base_url": cfg["base_url"] or "",
               "prices": usage.prices_for(cfg["model"], st),
               "spent": usage.totals(S.store.root, usage.prices_for(cfg["model"], st))},
        "palettes": autodesign.PALETTES,
    }


class AISettings(BaseModel):
    openai_api_key: str | None = None
    openai_model: str | None = None
    openai_base_url: str | None = None
    # $ per 1M tokens; send "" to go back to the built-in prices
    ai_price_input: float | str | None = None
    ai_price_cached: float | str | None = None
    ai_price_output: float | str | None = None


@app.put("/api/settings/ai")
def put_ai_settings(body: AISettings):
    st = load_settings()
    for k, v in body.model_dump().items():
        if v is not None:
            if v == "":
                st.pop(k, None)
            elif k.startswith("ai_price_"):
                try:
                    st[k] = max(0.0, float(v))
                except ValueError:
                    _err(400, f"{k} must be a number ($ per 1M tokens)")
            else:
                st[k] = v
    _write_json(settings_path(), st)
    return {"ok": True}


@app.get("/api/effects/catalog")
def effects_catalog():
    return catalog_public()


@app.post("/api/media")
async def upload_media(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in IMAGE_EXT:
        _err(400, "Upload a jpg, png, webp or gif image")
    name = new_id("bg_") + ext
    with open(S.store.root / "media" / name, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"file": name}


@app.get("/api/media/{name}")
def get_media(name: str):
    p = (S.store.root / "media" / name).resolve()
    if p.parent != (S.store.root / "media").resolve() or not p.exists():
        _err(404, "not found")
    return FileResponse(p)


# ------------------------------------------------------------------- shows --

def _show_summary(s: Show) -> dict:
    status = S.analyzing.get(s.id) or ("ready" if S.store.analysis_path(s.id).exists() else "missing")
    return {"id": s.id, "name": s.name, "duration": s.duration, "effects": len(s.effects),
            "updated": s.updated, "analysis": status, "setup_id": S.store.show_setup_id(s)}


@app.get("/api/shows")
def list_shows():
    return [_show_summary(s) for s in S.store.list_shows()]


def _run_analysis(show_id: str):
    S.analyzing[show_id] = "running"
    try:
        show = S.store.get_show(show_id)
        old = S.store.get_analysis(show_id)
        a = analyze(S.store.song_path(show))
        # same song analysed again: keep its instruments (they don't depend on the beats or sections)
        if old and old.get("instruments") and abs(old.get("duration", 0) - a["duration"]) < 0.5:
            a["instruments"] = old["instruments"]
        S.store.save_analysis(show_id, a)
        show.duration = a["duration"]
        S.store.save_show(show, snapshot=False)
        S.analyzing.pop(show_id, None)
    except Exception as e:
        log.exception("analysis failed")
        S.analyzing[show_id] = f"error: {e}"
        return
    if instruments.available() and not a.get("instruments"):
        queue_instruments(show_id)


# Instruments: split the song with Demucs (optional, slow: one song at a time, in the background).
_inst_queue: "queue.Queue[str]" = queue.Queue()
_inst_status: dict[str, str] = {}       # show_id -> queued | running | error: ...
_inst_worker: threading.Thread | None = None


def queue_instruments(show_id: str):
    global _inst_worker
    if _inst_status.get(show_id) in ("queued", "running"):
        return
    _inst_status[show_id] = "queued"
    _inst_queue.put(show_id)
    if _inst_worker is None or not _inst_worker.is_alive():
        _inst_worker = threading.Thread(target=_instrument_worker, name="instruments", daemon=True)
        _inst_worker.start()


def _instrument_worker():
    while True:
        show_id = _inst_queue.get()
        _inst_status[show_id] = "running"
        try:
            show = S.store.get_show(show_id)
            a = S.store.get_analysis(show_id)
            song = S.store.song_path(show)
            if a is None or song is None:
                raise RuntimeError("the song isn't analysed yet")
            t0 = time.time()
            ins = instruments.analyze_instruments(song, a["duration"])
            a = dict(S.store.get_analysis(show_id) or a)
            a["instruments"] = ins
            S.store.save_analysis(show_id, a)
            fresh = S.store.get_show(show_id)              # mark it changed (so it gets sent again)
            S.store.save_show(fresh, snapshot=False)
            _inst_status.pop(show_id, None)
            log.info("instruments for %s: %s (%.0f s)", show.name, ", ".join(ins["present"]), time.time() - t0)
        except Exception as e:
            log.exception("instrument analysis failed")
            _inst_status[show_id] = f"error: {e}"


def instruments_state(show_id: str, a: dict | None = None) -> str:
    """ready | queued | running | error: ... | missing | unavailable"""
    st = _inst_status.get(show_id)
    if st:
        return st
    a = a if a is not None else S.store.get_analysis(show_id)
    if a and a.get("instruments"):
        return "ready"
    return "missing" if instruments.available() else "unavailable"


WEB_AUDIO = "song.mp3"
_convert_lock = threading.Lock()
_convert_failed: set[str] = set()     # don't retry a failed conversion on every request


def _to_web_audio(src: Path, dst: Path) -> bool:
    """Re-encode to 44.1 kHz constant-bitrate MP3. Firefox goes silent after seeking in some
    MP3s (48 kHz VBR ones did it every time) while the playhead keeps moving; this plays everywhere.
    Uses ffmpeg when installed, otherwise libsndfile (comes with the soundfile package, e.g. on Windows)."""
    tmp = dst.with_suffix(".tmp.mp3")
    if not shutil.which("ffmpeg"):
        try:
            import librosa
            import soundfile as sf
            y, _ = librosa.load(str(src), sr=44100, mono=False, res_type="soxr_hq")
            y = y.T if y.ndim == 2 else y
            sf.write(str(tmp), y, 44100, format="MP3", subtype="MPEG_LAYER_III",
                     bitrate_mode="CONSTANT", compression_level=0.45)   # 192 kbps
            tmp.replace(dst)
            return True
        except Exception as e:
            tmp.unlink(missing_ok=True)
            log.warning("audio conversion failed: %s", e)
            return False
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-map_metadata", "-1",
                        "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k", str(tmp)], capture_output=True)
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        log.warning("audio conversion failed: %s", r.stderr.decode(errors="replace")[:300])
        return False
    tmp.replace(dst)
    return True


def _ensure_web_audio(show: Show) -> Show:
    """Older shows still play the uploaded file: convert it once (the original is kept)."""
    if show.song_file == WEB_AUDIO or show.id in _convert_failed:
        return show
    with _convert_lock:
        show = S.store.get_show(show.id)
        src, dst = S.store.song_path(show), S.store.show_dir(show.id) / WEB_AUDIO
        if show.song_file != WEB_AUDIO and src and (dst.exists() or _to_web_audio(src, dst)):
            show.song_file = WEB_AUDIO
            S.store.save_show(show, snapshot=False)
        elif show.song_file != WEB_AUDIO:
            _convert_failed.add(show.id)
    return show


@app.post("/api/shows")
async def create_show(file: UploadFile = File(...), name: str = Form("")):
    ext = Path(file.filename or "").suffix.lower()
    show = Show(name=name or Path(file.filename or "Untitled").stem, setup_id=S.store.active_setup_id())
    d = S.store.show_dir(show.id)
    d.mkdir(parents=True)
    raw = d / f"upload{ext}"
    with open(raw, "wb") as f:
        shutil.copyfileobj(file.file, f)
    # always re-encode, so every browser can seek in it (the original is kept)
    if _to_web_audio(raw, d / WEB_AUDIO):
        show.song_file = WEB_AUDIO
    elif ext in AUDIO_EXT:
        show.song_file = raw.name
    else:
        shutil.rmtree(d, ignore_errors=True)
        _err(400, "Please upload mp3, wav, flac or ogg (install ffmpeg to accept other formats)")
    S.store.save_show(show, snapshot=False)
    threading.Thread(target=_run_analysis, args=(show.id,), daemon=True).start()
    return _show_summary(show)


@app.get("/api/shows/{show_id}")
def get_show(show_id: str):
    try:
        return S.store.get_show(show_id)
    except KeyError:
        _err(404, "show not found")


@app.put("/api/shows/{show_id}")
def put_show(show_id: str, show: Show):
    if show.id != show_id:
        _err(400, "id mismatch")
    try:
        show.song_file = S.store.get_show(show_id).song_file   # set by the server, not the editor
    except KeyError:
        pass
    S.store.save_show(show, label="edit")
    return S.store.get_show(show_id)


@app.delete("/api/shows/{show_id}")
def delete_show(show_id: str):
    if S.player.show_id == show_id:
        S.player.stop()
    S.store.delete_show(show_id)
    return {"ok": True}


@app.get("/api/shows/{show_id}/analysis")
def get_analysis(show_id: str):
    a = S.store.get_analysis(show_id)
    status = S.analyzing.get(show_id)
    if a is None:
        return JSONResponse({"status": status or "missing"}, status_code=202 if status == "running" else 200)
    return {"status": "ready", **a, "instruments_status": instruments_state(show_id, a)}


@app.post("/api/shows/{show_id}/instruments")
def find_instruments(show_id: str):
    _show_or_404(show_id)
    if not instruments.available():
        _err(400, "Finding instruments needs the extra Demucs download on this computer "
                  "(.venv/bin/pip install -r server/requirements-instruments.txt)")
    if S.store.get_analysis(show_id) is None:
        _err(409, "Song analysis is not finished yet")
    queue_instruments(show_id)
    return {"instruments_status": instruments_state(show_id)}


@app.post("/api/shows/{show_id}/reanalyze")
def reanalyze(show_id: str):
    threading.Thread(target=_run_analysis, args=(show_id,), daemon=True).start()
    return {"ok": True}


@app.get("/api/shows/{show_id}/audio")
def get_audio(show_id: str):
    show = _ensure_web_audio(S.store.get_show(show_id))
    p = S.store.song_path(show)
    if not p:
        _err(404, "no audio")
    preload(str(p))   # the editor opened this show: get it ready for "Play on lights"
    return FileResponse(p)


@app.get("/api/shows/{show_id}/frames")
def get_frames(show_id: str):
    frames, fps = S.store.frames(show_id)
    return Response(frames_to_bytes(frames, fps), media_type="application/octet-stream")


@app.get("/api/shows/{show_id}/history")
def get_history(show_id: str):
    return S.store.history(show_id)


@app.post("/api/shows/{show_id}/undo")
def undo(show_id: str):
    show = S.store.undo(show_id)
    if show is None:
        _err(400, "Nothing to undo")
    return show


# ------------------------------------------------------------- auto-design --

class DesignRequest(BaseModel):
    mode: str = "rules"            # rules | ai
    prompt: str = ""
    palette: list[str] | None = None
    keep_existing: bool = False
    selection: list[float] | None = None   # [start, end]: design only this part, keep the rest


def fmt_t(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def _selection(sel: list[float] | None, duration: float) -> tuple[float, float] | None:
    if not sel or len(sel) < 2:
        return None
    a, b = max(0.0, float(sel[0])), min(float(sel[1]), duration or float(sel[1]))
    return (a, b) if b - a >= 1.0 else None


class ChatRequest(BaseModel):
    message: str
    selection: list[float] | None = None   # [start, end] highlighted on the timeline


def _show_job(show_id: str) -> dict | None:
    """The AI job running for this show, or else the last one that finished in the past 30 minutes."""
    mine = [j for j in S.jobs.values() if j.get("show_id") == show_id]
    running = [j for j in mine if j["status"] == "running"]
    if running:
        return running[-1]
    recent = [j for j in mine if time.time() - j.get("ended", 0) < 1800]
    return max(recent, key=lambda j: j["ended"]) if recent else None


def _start_job(kind: str, fn, show_id: str | None = None) -> dict:
    if show_id and any(j.get("show_id") == show_id and j["status"] == "running" for j in S.jobs.values()):
        _err(409, "The AI is still working on this show. Wait for it to finish.")
    job_id = new_id("job_")
    job = {"id": job_id, "kind": kind, "status": "running", "log": [], "result": None, "error": "",
           "started": time.time(), "show_id": show_id}
    S.jobs[job_id] = job

    def runner():
        try:
            job["result"] = fn(lambda m: job["log"].append(m))
            job["status"] = "done"
        except ai.AIError as e:
            job["status"], job["error"] = "error", str(e)
        except Exception as e:
            log.error(traceback.format_exc())
            job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"
        finally:
            job["ended"] = time.time()

    threading.Thread(target=runner, daemon=True).start()
    return job


def _need_analysis(show_id: str) -> dict:
    a = S.store.get_analysis(show_id)
    if a is None:
        _err(409, "Song analysis is not finished yet")
    return a


def _with_usage(kind: str, logf, call):
    """Run an AI call, count its tokens, log and record the cost. Returns (result, usage summary)."""
    st = load_settings()
    model = ai.ai_config(st)["model"]
    prices = usage.prices_for(model, st)
    u = usage.Usage()
    ok = False
    try:
        result = call(u)
        ok = True
    finally:
        tok = u.tokens()
        dollars = usage.cost(tok, prices)
        usage.record(S.store.root, kind, model, tok, dollars, ok)
        if tok["calls"]:
            logf("Used " + usage.describe(tok, dollars))
    return result, {**tok, "cost": dollars, "model": model, "text": usage.describe(tok, dollars)}


@app.get("/api/shows/{show_id}/ai-estimate")
def ai_estimate(show_id: str):
    """Expected tokens and cost of the next AI design / chat message for this show."""
    show = S.store.get_show(show_id)
    a = _need_analysis(show_id)
    setup = S.store.setup_for_show(show)
    st = load_settings()
    model = ai.ai_config(st)["model"]
    prices = usage.prices_for(model, st)
    out = {"model": model, "prices": prices}
    for kind in ("design", "chat"):
        out[kind] = usage.estimate(S.store.root, kind, model, prices,
                                   ai.estimate_tokens(show, setup, a, kind, reference.brief(S.store.root, show.references)))
    return out


@app.post("/api/shows/{show_id}/autodesign")
def auto_design(show_id: str, req: DesignRequest):
    show = S.store.get_show(show_id)
    a = _need_analysis(show_id)
    setup = S.store.setup_for_show(show)
    if req.palette:
        show.palette = req.palette

    sel = _selection(req.selection, a["duration"])

    def work(logf):
        if not req.keep_existing:
            show.effects = choreo.cut_effects(show.effects, *sel) if sel else []
        used = None
        if req.mode == "ai":
            (new, summary), used = _with_usage("design", logf, lambda u: ai.run_director(
                show, setup, a, req.prompt, logf, load_settings(), usage=u,
                inspiration=reference.brief(S.store.root, show.references), selection=sel))
        else:
            logf("Building show from song structure…")
            effects, plan, crit = autodesign.design_show(show, setup, a, show.palette, seed=int(time.time()), log=logf)
            n_secs = len(a["sections"])
            if sel:
                effects = choreo.clip_effects(effects, *sel)
                ra = choreo.range_analysis(a, *sel)
                n_secs = len(ra["sections"])
                crit = critic.critique(show.model_copy(update={"effects": effects}), setup, ra, plan=plan)
                plan = ai._merge_plan(show.plan, {**plan, "sections": [
                    e for e in plan.get("sections", []) if e.get("index") in {s["index"] for s in ra["sections"]}]})
            show.effects += effects
            show.plan = plan
            new, summary = show, (f"Created {len(effects)} effects across {n_secs} sections"
                                  + (f" ({fmt_t(sel[0])}–{fmt_t(sel[1])})" if sel else "")
                                  + f" (check score {crit['score']}/100).")
        S.store.save_show(new, label="auto-design")
        return {"summary": summary, "usage": used}

    return _start_job("design", work, show_id)


@app.get("/api/shows/{show_id}/critique")
def get_critique(show_id: str):
    """How the show measures up against the design rules (see critic.py)."""
    show = S.store.get_show(show_id)
    return critic.critique(show, S.store.setup_for_show(show), _need_analysis(show_id), plan=show.plan)


@app.post("/api/shows/{show_id}/chat")
def ai_chat(show_id: str, req: ChatRequest):
    show = S.store.get_show(show_id)
    a = _need_analysis(show_id)
    setup = S.store.setup_for_show(show)

    sel = _selection(req.selection, a["duration"])

    def work(logf):
        before = [e.model_copy(deep=True) for e in show.effects]
        try:
            (new, summary), used = _with_usage("chat", logf, lambda u: ai.run_designer(
                show, setup, a, req.message, "edit", logf, load_settings(), sel, usage=u,
                inspiration=reference.brief(S.store.root, show.references)))
        except Exception as e:
            _chat_add(show_id, {"role": "error", "text": str(e)})
            raise
        if sel:          # with a part highlighted, nothing outside it may change
            new.effects = choreo.cut_effects(before, *sel) + choreo.clip_effects(new.effects, *sel)
        S.store.save_show(new, label="AI: " + req.message[:40])
        _chat_add(show_id, {"role": "ai", "text": summary, "cost": (used or {}).get("text", "")})
        return {"summary": summary, "usage": used}

    job = _start_job("chat", work, show_id)
    _chat_add(show_id, {"role": "user", "text": req.message,
                        "range": [round(sel[0], 1), round(sel[1], 1)] if sel else None})
    return job


def _show_or_404(show_id: str):
    try:
        return S.store.get_show(show_id)
    except (KeyError, ValueError):
        _err(404, "show not found")


# The chat with the AI is kept per show (chat.json in the show's folder), so it survives leaving the page.
_chat_lock = threading.Lock()


def _chat_file(show_id: str) -> Path:
    return S.store.show_dir(show_id) / "chat.json"


def _chat_load(show_id: str) -> list[dict]:
    f = _chat_file(show_id)
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
    except (OSError, ValueError):
        return []


def _chat_add(show_id: str, msg: dict):
    with _chat_lock:
        msgs = _chat_load(show_id)
        msgs.append({**msg, "at": time.time()})
        _write_json(_chat_file(show_id), msgs[-200:])


@app.get("/api/shows/{show_id}/chat")
def get_chat(show_id: str):
    _show_or_404(show_id)
    return _chat_load(show_id)


@app.delete("/api/shows/{show_id}/chat")
def clear_chat(show_id: str):
    _show_or_404(show_id)
    f = _chat_file(show_id)
    if f.exists():
        f.unlink()
    return []


@app.get("/api/shows/{show_id}/job")
def show_job(show_id: str):
    """So the editor can pick up an AI job that is still running after you left the page and came back."""
    return _show_job(show_id)


# ---------------------------------------------------------- inspiration videos --

class ReferenceRequest(BaseModel):
    url: str


def _reference_job(meta: dict, get_video):
    """Download/receive the video, measure it, describe it with the AI; the video itself is then deleted."""
    root = S.store.root

    def work(logf):
        d = reference.ref_dir(root, meta["id"])
        try:
            video, title = get_video(d, logf)
            if title and meta["name"] in ("", "Inspiration video"):
                meta["name"] = title
                reference.save_meta(root, meta)
            cfg = ai.ai_config(load_settings())
            prof, used = _with_usage("reference", logf, lambda u: reference.analyze_video(
                root, meta, video, logf, cfg if cfg["api_key"] else None, usage=u))
            meta["status"], meta["error"] = "ready", ""
            return {"summary": f"Learned {len(prof['sections'])} sections from “{meta['name']}”.",
                    "reference": meta["id"], "usage": used}
        except Exception as e:
            meta["status"], meta["error"] = "error", str(e)
            if isinstance(e, reference.ReferenceError):
                raise ai.AIError(str(e)) from None          # shown to the user as-is
            raise
        finally:
            if meta["status"] == "error":
                reference.delete_ref(root, meta["id"])      # the job shows the error; don't keep a dud
            else:
                for f in d.glob("video.*"):
                    f.unlink(missing_ok=True)
                reference.save_meta(root, meta)

    return _start_job("reference", work)


@app.get("/api/references")
def list_references():
    return reference.list_refs(S.store.root)


@app.post("/api/references")
def add_reference(req: ReferenceRequest):
    url = req.url.strip()
    if not re.match(r"^https?://", url):
        _err(400, "Paste a link that starts with https://")
    meta = reference.new_ref(S.store.root, "Inspiration video", url)
    return {"job": _reference_job(meta, lambda d, logf: reference.download(url, d, logf)), "reference": meta}


@app.post("/api/references/upload")
async def upload_reference(file: UploadFile = File(...)):
    name = Path(file.filename or "video").stem
    meta = reference.new_ref(S.store.root, name, "file: " + (file.filename or ""))
    d = reference.ref_dir(S.store.root, meta["id"])
    ext = (Path(file.filename or "").suffix.lower() or ".mp4")[:6]
    dst = d / f"video{ext}"
    with open(dst, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"job": _reference_job(meta, lambda d, logf: (dst, "")), "reference": meta}


@app.get("/api/references/{rid}")
def get_reference(rid: str):
    try:
        prof = reference.get_profile(S.store.root, rid)
    except KeyError:
        _err(404, "No such inspiration video")
    if prof is None:
        _err(404, "Not analysed yet")
    return prof


@app.get("/api/references/{rid}/frames/{name}")
def reference_frame(rid: str, name: str):
    try:
        d = reference.ref_dir(S.store.root, rid) / "frames"
    except KeyError:
        _err(404, "not found")
    if not re.fullmatch(r"s\d+_\d\.jpg", name) or not (d / name).exists():
        _err(404, "not found")
    return FileResponse(d / name)


@app.delete("/api/references/{rid}")
def delete_reference(rid: str):
    try:
        reference.delete_ref(S.store.root, rid)
    except KeyError:
        _err(404, "No such inspiration video")
    for sh in S.store.list_shows():                 # forget it in shows that used it
        if rid in sh.references:
            sh.references = [r for r in sh.references if r != rid]
            S.store.save_show(sh, snapshot=False, touch=False)
    return reference.list_refs(S.store.root)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = S.jobs.get(job_id)
    if not job:
        _err(404, "no such job")
    return job


# -------------------------------------------------------------- playlists --

@app.get("/api/playlists")
def get_playlists():
    return S.store.get_playlists()


@app.put("/api/playlists")
def put_playlists(pls: list[Playlist]):
    S.store.save_playlists(pls)
    return pls


# ------------------------------------------- send shows to the show computer --

@app.get("/api/shows/{show_id}/export")
def export_show(show_id: str):
    try:
        show = S.store.get_show(show_id)
    except KeyError:
        _err(404, "show not found")
    safe = re.sub(r"[^\w\- ]+", "", show.name).strip() or "show"
    return Response(transfer.pack_show(S.store, show_id), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{safe}.lightshow.zip"'})


@app.post("/api/shows/import")
async def import_show(request: Request):
    """Receive a show packed by /export (sent by the other computer, or uploaded by hand)."""
    data = await request.body()
    try:
        show = await asyncio.to_thread(transfer.unpack_show, S.store, data)
    except transfer.TransferError as e:
        _err(400, str(e))
    apply_setup(S.store.get_setup())           # in case the setup in use came along with it
    if S.player.show_id == show.id and S.player.state in ("playing", "paused"):
        S.player.message = f"“{show.name}” was updated; it plays the new version next time"
    return _show_summary(show)


class RemoteSettings(BaseModel):
    url: str


@app.get("/api/remote")
def remote_get():
    url = load_settings().get("remote_url", "")
    mine = appupdate.version()
    if not url:
        return {"url": "", "ok": False, "error": "", "shows": {}, "version": None, "my_version": mine}
    try:
        return {"url": url, **transfer.remote_status(url), "error": "", "my_version": mine}
    except transfer.TransferError as e:
        return {"url": url, "ok": False, "error": str(e), "shows": {}, "version": None, "my_version": mine}


@app.put("/api/remote")
def remote_put(body: RemoteSettings):
    st = load_settings()
    url = transfer.normalize_url(body.url)
    if url:
        st["remote_url"] = url
    else:
        st.pop("remote_url", None)
    _write_json(settings_path(), st)
    return remote_get()


@app.get("/api/version")
def app_version():
    return appupdate.version()


@app.post("/api/app/update")
async def app_update(request: Request):
    """Receive a new app version from the laptop (needs the update key), install it, restart."""
    if not appupdate.check_key(request.headers.get("x-update-key", "")):
        _err(403, "Wrong or missing update key (this computer only accepts updates from the laptop that made its bundle)")
    data = await request.body()
    try:
        build = await asyncio.to_thread(appupdate.apply_update, data)
    except appupdate.UpdateError as e:
        _err(400, str(e))
    log.info("app updated to %s, restarting", build)
    appupdate.restart_soon()
    return {"build": build, "restarting": True}


@app.post("/api/remote/update")
def remote_update():
    url = load_settings().get("remote_url", "")
    if not url:
        _err(400, "Set the show computer's address first (Settings → Show computer)")
    try:
        r = transfer.update_remote_app(url)
    except transfer.TransferError as e:
        _err(400, str(e))
    return {**r, **remote_get()}


class SendRequest(BaseModel):
    show_ids: list[str] = []
    setup: bool = False


@app.post("/api/remote/send")
def remote_send(req: SendRequest):
    url = load_settings().get("remote_url", "")
    if not url:
        _err(400, "Set the show computer's address first (Settings → Show computer)")
    done, errors = [], []
    try:
        if req.setup:
            transfer.send_setup(S.store, url)
            done.append("light setup")
        for sid in req.show_ids:
            try:
                name = S.store.get_show(sid).name
            except KeyError:
                errors.append(f"{sid}: not found"); continue
            transfer.send_show(S.store, url, sid)
            done.append(name)
    except transfer.TransferError as e:
        errors.append(str(e))
    return {"sent": done, "errors": errors, **remote_get()}


# ---------------------------------------------------------------- visitors --

def _visitor_info() -> dict:
    vs = visitor.load()
    is_open, msg = visitor.open_state(vs)
    port = os.environ.get("LIGHTSHOW_VISITOR_PORT", "")
    return {"settings": vs.model_dump(), "open": is_open, "closed_message": msg,
            "port": int(port) if port.isdigit() else 0,
            "tailscale_url": visitor.tailscale_url(),
            "waiting": [{"name": r["name"]} for r in S.player.requests]}


@app.get("/api/visitor")
def get_visitor():
    visitor.ensure_code()
    return _visitor_info()


@app.put("/api/visitor")
def put_visitor(vs: visitor.VisitorSettings):
    vs.code = vs.code.strip().upper() or visitor.new_code()
    vs.public_url = vs.public_url.strip().rstrip("/")
    if vs.public_url and not re.match(r"^https?://", vs.public_url):
        vs.public_url = "https://" + vs.public_url
    visitor.save(vs)
    visitor.forget_show_cache()
    return _visitor_info()


@app.post("/api/visitor/new-code")
def visitor_new_code():
    vs = visitor.load()
    vs.code = visitor.new_code()
    visitor.save(vs)
    return _visitor_info()


@app.post("/api/visitor/clear")
def visitor_clear():
    S.player.clear_requests()
    return _visitor_info()


# --------------------------------------------------------------- schedule --

@app.get("/api/schedule")
def get_schedule():
    return {"entries": S.store.get_schedule(), "status": S.scheduler.status()}


@app.put("/api/schedule")
def put_schedule(entries: list[ScheduleEntry]):
    S.store.save_schedule(entries)
    S.scheduler.tick()            # a showtime that covers right now starts straight away
    return {"entries": entries, "status": S.scheduler.status()}


# ------------------------------------------------------------------ player --

class PlayRequest(BaseModel):
    show_id: str | None = None
    playlist_id: str | None = None


class ValueRequest(BaseModel):
    value: float


class RawTestRequest(BaseModel):
    controller: str
    channels: list[int] | None = None   # one value per controller channel; None = stop testing


@app.get("/api/hardware/test")
def hardware_test_state():
    """Raw channel values currently being forced (hardware test page)."""
    return S.outputs.raw_state()


@app.post("/api/hardware/test")
def hardware_test(req: RawTestRequest):
    """Force raw controller channels, bypassing lights and channel numbers (for wiring checks).
    Stops any show that is playing. Values expire 15 s after the last call, so keep sending."""
    if req.channels is not None:
        if S.player.state in ("playing", "paused", "test"):
            S.player.stop()
            S.player.set_test(None)
    S.outputs.set_raw(req.controller, req.channels)
    return S.outputs.raw_state()


class TestRequest(BaseModel):
    # prop id -> list of channel values (0..255); missing props are off
    values: dict[str, list[int]] | None = None


@app.get("/api/player")
def player_status():
    return S.player.status()


@app.post("/api/player/play")
def player_play(req: PlayRequest):
    try:
        if req.playlist_id:
            pl = next((p for p in S.store.get_playlists() if p.id == req.playlist_id), None)
            if not pl:
                _err(404, "playlist not found")
            S.player.play_playlist(pl.name, pl.show_ids, pl.loop, pl.gap_seconds)
        elif req.show_id:
            S.player.play_show(req.show_id)
        else:
            _err(400, "show_id or playlist_id required")
    except KeyError:
        _err(404, "show not found")
    return S.player.status()


@app.post("/api/player/{action}")
def player_action(action: str, body: dict[str, Any] | None = None):
    p = S.player
    body = body or {}
    if action == "stop":
        p.stop()
    elif action == "pause":
        p.pause()
    elif action == "resume":
        p.resume()
    elif action == "next":
        p.next()
    elif action == "seek":
        p.seek(float(body.get("value", 0)))
    elif action == "brightness":
        p.brightness = float(np.clip(body.get("value", 1), 0, 1))
    elif action == "volume":
        p.set_volume(float(body.get("value", 1)))
    elif action == "blackout":
        p.blackout = bool(body.get("value", not p.blackout))
    elif action == "offset":
        # lights timing (ms, + = lights later, - = earlier): live while dragging, saved on release
        ms = int(np.clip(round(float(body.get("value", 0))), -2000, 2000))
        p.audio_offset = ms / 1000
        if body.get("save"):
            setup = S.store.get_setup()
            if setup.audio_offset_ms != ms:
                setup.audio_offset_ms = ms
                S.store.save_setup(setup)
    elif action == "test":
        values = body.get("values")
        if values is None:
            p.set_test(None)
        else:
            route_outputs(None)
            setup = S.store.get_setup()
            offs = prop_offsets(setup)
            frame = np.zeros(sum(c for _, c in offs.values()), np.uint8)
            for pid, vals in values.items():
                if pid in offs:
                    o, c = offs[pid]
                    v = np.clip(np.array(vals[:c], dtype=int), 0, 255)
                    frame[o:o + len(v)] = v
            p.set_test(frame)
    else:
        _err(404, "unknown action")
    return p.status()


@app.websocket("/ws")
async def ws_live(ws: WebSocket):
    """Pushes player status (JSON text, 4/s) and the live frame (binary, 20/s)."""
    await ws.accept()
    last_status = 0.0
    last_frame = b""
    try:
        while True:
            now = time.monotonic()
            if now - last_status > 0.25:
                await ws.send_text(json.dumps(S.player.status()))
                last_status = now
            f = S.latest_frame
            if f and f != last_frame:
                await ws.send_bytes(f)
                last_frame = f
            await asyncio.sleep(0.05)
    except (WebSocketDisconnect, RuntimeError):
        pass


# --------------------------------------------------------------- web app --

if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = (WEB_DIST / path).resolve()
        if path and f.is_file() and WEB_DIST.resolve() in f.parents:
            return FileResponse(f)
        return FileResponse(WEB_DIST / "index.html")
