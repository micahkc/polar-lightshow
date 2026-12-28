"""Data model: hardware setup, shows (sequences) and effects.

Everything is plain JSON on disk so it is easy to back up, diff, and edit.
"""
from __future__ import annotations

import time
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:8]


# ---------------------------------------------------------------- hardware --

class Controller(BaseModel):
    """A device that receives channel data. Currently: Vixen-style generic serial
    (one byte per channel, optional header/footer), e.g. an Arduino Mega."""
    id: str = Field(default_factory=lambda: new_id("ctl_"))
    name: str = "Arduino Mega"
    type: Literal["vixen_serial"] = "vixen_serial"
    port: str = ""                 # "COM3" on Windows, "/dev/ttyACM0" on Linux
    baud: int = 115200
    channels: int = 16             # bytes sent per frame (must match the sketch)
    header: str = ""               # sent before each frame; supports escapes like \xFF or ~!
    footer: str = ""               # sent after each frame
    max_fps: int = 40              # cap send rate (also limited by baud)
    enabled: bool = True


PropKind = Literal["rgb", "pixels", "dimmer", "relay"]


class Prop(BaseModel):
    """Something you can see: an RGB strip (3 channels), an addressable strip
    (3 channels per pixel), a dimmable single-colour light, or an on/off relay."""
    id: str = Field(default_factory=lambda: new_id("prop_"))
    name: str
    kind: PropKind = "rgb"
    controller: str = ""           # Controller.id
    start_channel: int = 1         # 1-based, like Vixen
    pixel_count: int = 1           # only used by kind == "pixels"
    color_order: str = "RGB"       # e.g. GRB for many WS2812 strips
    gamma: float = 1.0             # 2.2 makes LED fades look smoother
    color: str = "#ffe8b0"         # bulb colour of basic (relay) / dimmer lights
    colors: list[str] = Field(default_factory=list)  # multi-colour basic lights: bulbs cycle through these
    invert: bool = False           # for active-low relay boards (255 = off)
    # Preview layout (Vixen-style): normalised 0..1 coordinates over the background image.
    shape: Literal["line", "bulb", "arc"] = "line"
    x: float = 0.1
    y: float = 0.1
    x2: float = 0.4                # end point for line/arc
    y2: float = 0.1
    size: float = 1.0              # bulb / pixel size multiplier
    preview_nodes: int = 0         # how many bulbs to draw (0 = auto from length)
    # The light's path on the house photo: a polyline of nodes, normalised 0..1.
    # One node = a single light/flood; several nodes = a strip or string along that path.
    points: list[list[float]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _migrate_points(self):
        if not self.points:  # older setups stored line/bulb endpoints
            self.points = [[self.x, self.y]] if self.shape == "bulb" else [[self.x, self.y], [self.x2, self.y2]]
        return self

    @property
    def node_count(self) -> int:
        return max(1, self.pixel_count) if self.kind == "pixels" else 1

    @property
    def channel_count(self) -> int:
        if self.kind in ("rgb", "pixels"):
            return 3 * self.node_count
        return 1


class Setup(BaseModel):
    controllers: list[Controller] = Field(default_factory=list)
    props: list[Prop] = Field(default_factory=list)
    fps: int = 40                  # render resolution of shows
    relay_min_ms: int = 150        # minimum time a relay holds a state (protects mechanical relays)
    relay_threshold: float = 0.5   # brightness above which a relay turns on
    master_brightness: float = 1.0
    idle_mode: Literal["off", "hold", "on"] = "off"   # "on": all lights on when no show is playing
    # with idle_mode "on": only between these times (HH:MM, show computer's clock; both "" = all day)
    lights_on_from: str = Field("", pattern=r"^$|^([01]?\d|2[0-3]):[0-5]\d$")
    lights_on_until: str = Field("", pattern=r"^$|^([01]?\d|2[0-3]):[0-5]\d$")
    audio_device: str = ""         # playback device name ("" = system default), e.g. headphone jack -> FM transmitter
    audio_offset_ms: int = 0       # + delays the lights, - makes them earlier (to match radio/Bluetooth latency)
    preview_background: str = ""   # uploaded image file name (photo of your house)
    preview_aspect: float = 16 / 9

    def prop(self, prop_id: str) -> Prop | None:
        return next((p for p in self.props if p.id == prop_id), None)

    @staticmethod
    def example() -> "Setup":
        ctl = Controller(id="mega", name="Arduino Mega", channels=16)
        props = [
            Prop(id="strip1", name="Strip 1", kind="rgb", controller="mega", start_channel=1, gamma=2.2,
                 points=[[0.1, 0.35], [0.5, 0.12], [0.9, 0.35]]),
            Prop(id="strip2", name="Strip 2", kind="rgb", controller="mega", start_channel=4, gamma=2.2,
                 points=[[0.1, 0.5], [0.9, 0.5]]),
        ]
        for i in range(8):
            props.append(Prop(id=f"relay{i + 1}", name=f"Relay {i + 1}", kind="relay",
                              controller="mega", start_channel=7 + i, shape="bulb",
                              points=[[0.1 + i * (0.8 / 7), 0.78]]))
        return Setup(controllers=[ctl], props=props)


# ------------------------------------------------------------------- shows --

class Effect(BaseModel):
    id: str = Field(default_factory=lambda: new_id("fx_"))
    type: str
    targets: list[str]             # prop ids, in spatial order (chases run in this order)
    start: float                   # seconds
    end: float
    layer: int = 0                 # higher layers composite over lower ones
    blend: Literal["max", "over", "add"] = "max"
    params: dict[str, Any] = Field(default_factory=dict)
    note: str = ""                 # why this effect is here (written by the designer / AI)


class TrackLabel(BaseModel):
    """A user's name for a stretch of the song ("sleigh bells", "kids sing", "big drop").
    Shown on the timeline and given to the AI so you can refer to parts by name."""
    id: str = Field(default_factory=lambda: new_id("lbl_"))
    start: float
    end: float
    text: str = ""


class Show(BaseModel):
    id: str = Field(default_factory=lambda: new_id("show_"))
    name: str
    song_file: str = ""            # file name inside the show folder
    duration: float = 0.0
    palette: list[str] = Field(default_factory=lambda: ["#ff0000", "#00ff00", "#ffffff"])
    effects: list[Effect] = Field(default_factory=list)
    labels: list[TrackLabel] = Field(default_factory=list)
    plan: dict[str, Any] | None = None   # the section plan auto-design built the effects from (choreo.py)
    setup_id: str = ""             # the light setup this show is made for ("" = the original "main" setup)
    references: list[str] = Field(default_factory=list)   # inspiration videos the AI imitates (reference.py)
    created: float = Field(default_factory=time.time)
    updated: float = Field(default_factory=time.time)


class Playlist(BaseModel):
    id: str = Field(default_factory=lambda: new_id("pl_"))
    name: str
    show_ids: list[str] = Field(default_factory=list)
    loop: bool = True
    gap_seconds: float = 2.0


class ScheduleEntry(BaseModel):
    """Play a playlist every chosen day between two times (end before start = runs past midnight)."""
    id: str = Field(default_factory=lambda: new_id("sch_"))
    playlist_id: str = ""
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(default_factory=lambda: list(range(7)))   # 0 = Monday
    start: str = Field("17:30", pattern=r"^([01]?\d|2[0-3]):[0-5]\d$")   # HH:MM, show computer's local time
    end: str = Field("22:00", pattern=r"^([01]?\d|2[0-3]):[0-5]\d$")
    enabled: bool = True
