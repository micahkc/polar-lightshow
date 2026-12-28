"""Visitor requests: people who pull up to the house pick a song on their phone and it plays.

The visitor page is a separate little web server on its own port (8001 by default), so it can be
put on the internet (Tailscale Funnel) without exposing the editor, settings or anything else:
this app has only the page, the show list and "play this". The owner sets the rules in
Settings → Visitors:

- a code that is printed in the sign's QR code (stops people who aren't at the house);
- which shows visitors can pick, and whether only during showtimes;
- optionally, a waiting time per visitor between picks.

A request starts straight away, cutting off the song that is playing (the newest pick wins);
a showtime playlist carries on after it (see Player).
"""
from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .schedule import active_at, next_start

log = logging.getLogger("lightshow")
PAGE = Path(__file__).with_name("visitor.html")
CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/I/L


def new_code() -> str:
    return "".join(secrets.choice(CODE_CHARS) for _ in range(6))


class VisitorSettings(BaseModel):
    enabled: bool = False
    title: str = Field("Santa's Workshop", max_length=80)
    station: str = Field("", max_length=40)              # e.g. "88.1 FM"
    message: str = Field("", max_length=300)             # extra line on the page
    code: str = Field(default_factory=new_code, max_length=40)
    show_ids: list[str] = Field(default_factory=list)    # empty = every show
    when: str = Field("showtimes", pattern="^(showtimes|always|hours)$")
    open_from: str = Field("17:30", pattern=r"^([01]?\d|2[0-3]):[0-5]\d$")    # when == "hours"
    open_until: str = Field("23:00", pattern=r"^([01]?\d|2[0-3]):[0-5]\d$")
    cooldown_minutes: float = Field(0, ge=0, le=240)
    max_waiting: int = Field(5, ge=1, le=50)
    public_url: str = Field("", max_length=200)          # what the QR code points at


class VisitorState:
    """Shared with the main app (set up in api.lifespan)."""
    store = None
    player = None
    settings_path: Path | None = None


V = VisitorState()
_lock = threading.Lock()
_last_request: dict[str, float] = {}      # visitor key -> time of their last request
_shows_cache: tuple[float, list[dict]] = (0.0, [])


def load(path: Path | None = None) -> VisitorSettings:
    p = path or V.settings_path
    st = json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else {}
    try:
        return VisitorSettings.model_validate(st.get("visitor") or {})
    except Exception:
        return VisitorSettings()


def save(vs: VisitorSettings, path: Path | None = None):
    from .store import _write_json
    p = path or V.settings_path
    st = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    st["visitor"] = vs.model_dump()
    _write_json(p, st)


def ensure_code(path: Path | None = None) -> VisitorSettings:
    """First use: store the settings so the code stays the same."""
    p = path or V.settings_path
    st = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    vs = load(p)
    if not (st.get("visitor") or {}).get("code"):
        save(vs, p)
    return vs


def tailscale_url() -> str:
    """This computer's Tailscale HTTPS name (what Funnel shares), if Tailscale is installed."""
    exe = shutil.which("tailscale")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=5).stdout
        name = (json.loads(out).get("Self") or {}).get("DNSName", "").rstrip(".")
        return f"https://{name}" if name else ""
    except Exception:
        return ""


def allowed_shows(vs: VisitorSettings) -> list[dict]:
    global _shows_cache
    now = time.monotonic()
    if now - _shows_cache[0] > 20:
        shows = [{"id": s.id, "name": s.name, "duration": round(s.duration or 0)} for s in V.store.list_shows()]
        shows.sort(key=lambda s: s["name"].lower())
        _shows_cache = (now, shows)
    shows = _shows_cache[1]
    if vs.show_ids:
        order = {sid: i for i, sid in enumerate(vs.show_ids)}
        shows = sorted((s for s in shows if s["id"] in order), key=lambda s: order[s["id"]])
    return shows


def forget_show_cache():
    global _shows_cache
    _shows_cache = (0.0, [])


def _hhmm(d: datetime) -> str:
    return d.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ").lower()


def open_state(vs: VisitorSettings, now: datetime | None = None) -> tuple[bool, str]:
    """(open?, message for visitors when closed)"""
    if not vs.enabled:
        return False, "Song requests are turned off right now."
    if V.player.state == "test":
        return False, "We're working on the lights. Check back in a few minutes!"
    if vs.when == "hours":
        now = now or datetime.now()
        hm = lambda s: int(s.split(":")[0]) * 60 + int(s.split(":")[1])
        m, s, e = now.hour * 60 + now.minute, hm(vs.open_from), hm(vs.open_until)
        if not (s <= m < e if s < e else (m >= s or m < e)):
            start = now.replace(hour=s // 60, minute=s % 60)
            return False, f"Song requests open at {_hhmm(start)}. Come back then!"
    if vs.when == "showtimes":
        now = now or datetime.now()
        entries = V.store.get_schedule()
        if not active_at(entries, now):
            nxt = next_start(entries, now)
            if nxt:
                day = "today" if nxt[1].date() == now.date() else nxt[1].strftime("%A")
                return False, f"The show starts {day} at {_hhmm(nxt[1])}. Come back then!"
            return False, "The show isn't running right now."
    return True, ""


def visitor_key(request: Request) -> str:
    vid = request.headers.get("x-visitor", "")
    if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", vid):
        return "v:" + vid
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return "ip:" + (fwd or (request.client.host if request.client else "?"))


def _queue_info(key: str | None = None) -> dict:
    """What's playing, what's waiting, and where this visitor's song is."""
    p = V.player
    with p._lock:
        playing = p.state in ("playing", "paused")
        left = max(0.0, p.duration - p.position) if playing else 0.0
        now = {"name": p.show_name, "left": round(left), "request": bool(p.request_now)} if playing else None
        waiting = list(p.requests)
        mine_now = bool(p.request_now and key and p.request_now.get("visitor") == key)
        gap = p.gap
    you = None
    if mine_now:
        you = {"name": now["name"], "position": 0, "wait": 0}
    elif key:
        wait = left
        for i, r in enumerate(waiting):
            wait += gap
            if r.get("visitor") == key:
                you = {"name": r["name"], "position": i + 1, "wait": round(wait)}
                break
            wait += r.get("duration", 0)
    return {"now": now, "waiting": len(waiting), "you": you}


def cooldown_left(vs: VisitorSettings, key: str) -> int:
    with _lock:
        last = _last_request.get(key, 0)
    return max(0, round(last + vs.cooldown_minutes * 60 - time.time()))


def code_ok(vs: VisitorSettings, k: str) -> bool:
    return hmac.compare_digest(k.strip().upper().encode(), vs.code.strip().upper().encode())


# ------------------------------------------------------------------ the app --

app = FastAPI(title="Song requests", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def no_cache(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def _ready():
    if V.store is None or V.player is None:
        raise HTTPException(503, "Starting up, try again in a moment")


@app.get("/", response_class=HTMLResponse)
def page():
    return HTMLResponse(PAGE.read_text(encoding="utf-8"))


@app.get("/api/state")
def state(request: Request, k: str = ""):
    _ready()
    vs = load()
    is_open, msg = open_state(vs)
    key = visitor_key(request)
    ok = code_ok(vs, k)
    return {
        "title": vs.title, "station": vs.station, "message": vs.message,
        "open": is_open, "closed_message": msg, "code_ok": ok,
        "shows": allowed_shows(vs) if ok else [],
        "cooldown": cooldown_left(vs, key) if ok else 0,
        **_queue_info(key),
    }


class PlayRequest(BaseModel):
    show_id: str = Field(max_length=60)
    k: str = Field("", max_length=40)


@app.post("/api/request")
def request_song(body: PlayRequest, request: Request):
    _ready()
    vs = load()
    if not code_ok(vs, body.k):
        raise HTTPException(403, "Scan the QR code on the sign to pick a song.")
    is_open, msg = open_state(vs)
    if not is_open:
        raise HTTPException(409, msg)
    show = next((s for s in allowed_shows(vs) if s["id"] == body.show_id), None)
    if not show:
        raise HTTPException(404, "That song isn't available.")
    key = visitor_key(request)
    with _lock:
        last = _last_request.get(key, 0)
        if time.time() < last + vs.cooldown_minutes * 60:
            left = round(last + vs.cooldown_minutes * 60 - time.time())
            raise HTTPException(429, f"You can pick another song in {left // 60}:{left % 60:02d}.")
        _last_request[key] = time.time()
        if len(_last_request) > 5000:            # forget old visitors
            cutoff = time.time() - 6 * 3600
            for kk in [kk for kk, t in _last_request.items() if t < cutoff]:
                del _last_request[kk]
    try:
        V.player.play_request({"show_id": show["id"], "name": show["name"], "duration": show["duration"],
                              "visitor": key, "at": time.time()})
    except ValueError as e:
        with _lock:
            _last_request.pop(key, None)
        raise HTTPException(409, str(e))
    log.info("visitor request: %s", show["name"])
    return _queue_info(key)


# --------------------------------------------------------------- the server --

_server = None


def start_server(host: str, port: int):
    """Run the visitor page on its own port, in a background thread of the main app."""
    global _server
    import uvicorn
    cfg = uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False,
                         proxy_headers=False, server_header=False)
    _server = uvicorn.Server(cfg)

    def run():
        try:
            _server.run()
        except SystemExit:
            log.error("visitor page: could not use port %s (already in use?)", port)
        except Exception:
            log.exception("visitor page")
    threading.Thread(target=run, name="visitor-web", daemon=True).start()


def stop_server():
    if _server:
        _server.should_exit = True
