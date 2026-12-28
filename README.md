# Santa's Workshop

Music-synced light shows for a home display: design on a laptop with AI help, run the show from your phone.

- **Song analysis:** tempo, beats, downbeats, accents, energy per band, and sections (intro / verse / chorus / bridge / outro).
- **Auto-design:** *Quick design* (rule-based, works offline) or *AI design*. Both write a section plan (which lights do what, how fast, which sections repeat). Code turns the plan into effects and then checks the result: busier when the music is louder, repeats look alike, a dip before big entrances, nothing too fast for relays. The AI gets that report back and revises its plan.
- **AI chat edits:** e.g. “make the choruses more intense” or “relays only on downbeats”. Every change can be undone.
- **Timeline editor:** drag and resize effects with beat snapping, layered effects, and value curves.
- **Vixen-style preview:** put your lights on a photo of your house and watch the show.
- **Hardware:** Vixen “Generic Serial” output, so your existing Arduino Mega sketch keeps working. Port, baud rate, channel count and header/footer are all configurable.
- **Relays:** treated as on/off. A minimum hold time stops them chattering, and there's an *Invert* option for active-low relay boards.
- **Audio:** plays through any output device (e.g. the headphone jack into an FM transmitter), with a lights/audio sync offset.
- **Phone remote:** play, pause, next, brightness, volume, blackout, and playlists.
- Runs on Linux, Windows and macOS.

## Start it

**Windows:** double-click `run.bat`.  **Linux / macOS:** `./run.sh`

**Dedicated show computer (Windows, runs unattended on a schedule):** see [WINDOWS.md](WINDOWS.md).

The first run installs everything. You need Python 3.10+ and Node.js; Node is only used to build the web app once. The server then prints two addresses:

```
On this computer: http://localhost:8000
On your phone (same Wi-Fi): http://192.168.x.x:8000
```

On Windows, allow Python through the firewall when asked, or phones can't connect.

## First-time setup

1. **Settings → Controllers:** choose the Arduino's port (`COM3` on Windows, `/dev/ttyACM0` on Linux). Set the **baud rate, channel count and header** to match your sketch (the values Vixen used), then click **Save**. The status dot turns green when connected. Close Vixen first: only one program can use the port at a time.
2. **Light Setup:** upload a photo of your house, then draw each light on it:
   - **+ RGB LED (3 ch)** or **+ Basic light (on/off, fixed colour)**, then click (or click-and-drag) to place nodes. **Right-click** when you're done.
   - One node is a single light or flood. Several nodes make a strip or string along that path.
   - Click a node to edit the light again: drag nodes to move them, click the line to insert a node, and press **Delete** to remove the selected node. Select a light by clicking its line: drag to move it, or press **Delete** to remove the whole light.
   - In the list on the right, set each light's **channel**, drag ⠿ to **reorder**, or use **Auto-number**. Turn on **Test mode** to check each light on the real hardware.
3. **Settings → Audio:** if an FM transmitter is on the headphone jack, choose “Headphones”. Adjust the **offset** if the lights and the radio don't line up.
4. **AI:** put `OPENAI_API_KEY=…` in `.env` and restart.

## Making a show

**Shows → New show from a song** (mp3, wav, flac or ogg; other formats work if ffmpeg is installed). Wait for the analysis (a few seconds), then:

- **Auto-design:** choose a palette, optionally describe a style, then click *AI design* or *Quick design*.
- **AI chat:** ask for changes in plain words.
- **Timeline:** ⏮ ▶ ■ 🔁 transport and an overview bar. Drag on the time ruler to highlight a range, then 🔁 (or L) loops it. Beat and bar grid lines run across the lanes. Double-click a lane to add an effect (it fills the highlighted range if you click inside it). Drag to move effects and drag their edges to resize them. Ctrl+C/V copies and pastes, Ctrl+D duplicates, Ctrl+Z undoes.
- **AI chat** only changes the highlighted part if a range is selected. The AI knows where every light is on your house and follows the design principles in `server/lightshow/design_principles.md`, which you can edit.
- **💡 Play on lights:** plays through the real hardware and audio output.

## Effects

| effect | what it does | relays? |
|---|---|---|
| solid, fade | steady colour, cross-fades | yes |
| pulse | flash on beat/downbeat/accent; patterns: all, alternate, sequence (chase), bounce, random | great |
| color_step | jump to the next colour on each beat or bar | – |
| chase | moving segment locked to the beat | yes (not smooth) |
| wipe | fill across the lights | yes |
| audio | brightness follows loudness/bass/treble; VU meter mode | ok |
| rainbow, twinkle, flicker | pixels and RGB | – |
| strobe | fast flashes for peaks | never |

## Files

- `server/`: Python backend (FastAPI): `analysis.py`, `effects.py`, `render.py`, `autodesign.py` (rule-based plans), `ai.py` (AI director + chat edits), `choreo.py` (plan → effects), `critic.py` (show checks; also at `GET /api/shows/{id}/critique`), `outputs.py` (serial), `player.py`.
- `web/`: React UI. For development, run `npm run dev` here with the server running.
- `arduino/mega_controller/` + `arduino/nano_strips/`: firmware for the 16-relay + 7-strip controller in WIRING.md (Mega on USB, Nano on I²C). `arduino/test_frames.py <port>` lights every channel in turn for bring-up.
- `arduino/lightshow_mega/`: a simpler single-board reference sketch.
- `server/lightshow/schedule.py`: showtimes (start/stop a playlist on the show computer's clock).
- `make_windows_bundle.py`, `windows/`: pack the app for the Windows show computer, autostart scripts (WINDOWS.md).
- `server/lightshow/transfer.py`, `appupdate.py`: send shows / app updates from this laptop to the show computer.
- `data/`: your setup, shows and songs, stored as plain JSON. Back up this folder.

Tests: `cd server && ../.venv/bin/python -m pytest tests`
