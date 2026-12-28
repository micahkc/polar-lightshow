# Santa's Workshop

Music-synced light shows for a home display. Design a show in your browser (by hand, with rules, or with AI help), then run it from your phone. The app drives an Arduino over USB and plays the music through the computer's audio output.

![The timeline editor](grid.png)

## Contents

- [What you need](#what-you-need)
- [Install and start](#install-and-start)
- [Set it up (once)](#set-it-up-once)
- [Make your first show](#make-your-first-show)
- [Run the show](#run-the-show)
- [Hardware](#hardware)
- [Optional extras](#optional-extras)
- [Troubleshooting](#troubleshooting)
- [Safety and security](#safety-and-security)
- [For developers](#for-developers)

## What you need

**To try the app (no lights needed):**

- A computer running Linux, Windows or macOS.
- [Python](https://www.python.org/downloads/) 3.10 or newer.
- [Node.js](https://nodejs.org/) (a current LTS version). It is only used once, to build the web app.

Without any hardware you can still add songs, design shows and watch them in the on-screen preview.

**To run real lights:**

- An Arduino that accepts Vixen "Generic Serial" frames. If you already have a Vixen sketch on an Arduino Mega, it works as it is. Otherwise use one of the sketches in `arduino/` (see [Hardware](#hardware)).
- Lights the Arduino can switch: relays for on/off lights, MOSFETs for dimmable RGB strips.
- Something to play the music: speakers, or an FM transmitter on the headphone jack so visitors can listen in their cars.

**For the AI features (optional):** an OpenAI API key, or any OpenAI-compatible server. Each AI design costs a small amount; the app shows an estimate before you run one. *Quick design* is rule-based, free, and works offline.

## Install and start

```
git clone https://github.com/micahkc/polar-lightshow.git
cd polar-lightshow
```

Then start it:

| System | Command |
|---|---|
| Linux / macOS | `./run.sh` |
| Windows | double-click `run.bat` |

The first run takes a few minutes: it creates a Python environment, installs the packages and builds the web app. Later starts are quick. When it is ready it prints:

```
Santa's Workshop is running.
On this computer: http://localhost:8000
On your phone (same Wi-Fi): http://192.168.x.x:8000
Song requests for visitors: http://192.168.x.x:8001
```

Open the first address in a browser on the same computer. Use the second one from a phone or another computer on the same Wi-Fi.

On Windows, choose **Private networks → Allow** when the firewall asks about Python, or phones can't connect.

To stop the app, press Ctrl+C in its window (or close the window).

**Want a dedicated Windows PC that runs the show unattended on a schedule?** See [WINDOWS.md](WINDOWS.md).

## Set it up (once)

The pages are listed across the top of the app: **Shows**, **Light Setup**, **Hardware test**, **Settings**, **Remote**.

### 1. Connect the Arduino

Go to **Settings → Controllers**.

1. Choose the Arduino's port: something like `COM3` on Windows, `/dev/ttyACM0` on Linux, `/dev/cu.usbmodem…` on macOS.
2. Set the **baud rate**, **channel count** and **header** to match your sketch. For the sketches in this repo, the values are in the comment at the top of each `.ino` file.
3. Click **Save**. The status dot turns green when the Arduino is connected.

Only one program can use the port at a time, so close Vixen and the Arduino IDE's serial monitor first.

### 2. Draw your lights

Go to **Light Setup**.

1. Upload a photo of your house.
2. Click **+ RGB LED (3 ch)** or **+ Basic light (on/off, fixed colour)**, then click on the photo to place the light. Click several times (or click and drag) to draw a strip or string along a path. **Right-click** when you're done with that light.
3. In the list on the right, give each light its **channel**, or click **Auto-number**. Drag ⠿ to reorder.
4. Turn on **Test mode** to check that each light on screen switches the right light on the house.

To change a light later, click it. Drag a node to move it, click the line to add a node, and press **Delete** to remove the selected node. Click a light's line to select the whole light, then drag to move it or press **Delete** to remove it.

Basic lights are treated as relays: on or off, with a minimum hold time so they don't chatter. If your relay board switches on when the pin is LOW, tick **Invert** for those lights, unless your sketch already handles that.

### 3. Choose the audio output

Go to **Settings → Audio & timing** and pick where the music should come out (for an FM transmitter on the headphone jack, choose the headphones output). If the lights run ahead of or behind the music, adjust the **offset**.

### 4. Add an AI key (optional)

Go to **Settings → AI designer** and paste your OpenAI API key. Alternatively, copy `.env.example` to `.env`, put the key after `OPENAI_API_KEY=`, and restart the app. The key stays on your computer: `.env` and `data/` are never committed to git.

## Make your first show

1. Go to **Shows → New show from a song** and choose an audio file (mp3, wav, flac or ogg). The app finds the tempo, beats, loud and quiet parts, and sections such as verse and chorus. This takes a few seconds.
2. Click **Quick design** for an instant rule-based show, or choose a palette, optionally describe a style, and click **AI design**.
3. Press ▶ to watch it in the preview on your house photo.
4. Change what you don't like:
   - **AI chat:** ask in plain words, e.g. "make the choruses more intense" or "relays only on downbeats". If you highlight a range first, only that part changes.
   - **Timeline:** double-click a lane to add an effect. Drag effects to move them, and drag their edges to resize them; they snap to the beat. Ctrl+C / Ctrl+V copies and pastes, Ctrl+D duplicates, Ctrl+Z undoes.
   - **Loop a part:** drag on the time ruler to highlight a range, then press 🔁 (or L).
5. Click **💡 Play on lights** to play it on the real hardware and audio output.

Both design buttons write a plan for each section of the song (which lights do what, how fast, which sections repeat). The app turns the plan into effects and checks the result: busier when the music is louder, repeated sections look alike, nothing switches too fast for relays. The AI sees that report and revises its plan. You can edit the rules it follows in `server/lightshow/design_principles.md`.

### Effects

| Effect | What it does | Good for relays? |
|---|---|---|
| solid, fade | steady colour, cross-fades | yes |
| pulse | flash on the beat, downbeat or accent; patterns: all, alternate, sequence (chase), bounce, random | very |
| color_step | jump to the next colour on each beat or bar | no |
| chase | a moving segment locked to the beat | yes (not smooth) |
| wipe | fill across the lights | yes |
| audio | brightness follows loudness, bass or treble; VU meter mode | ok |
| rainbow, twinkle, flicker | for pixels and RGB | no |
| strobe | fast flashes for peaks | never |

## Run the show

- **Remote:** open the phone address and go to **Remote** for play, pause, next, brightness, volume, blackout and playlists.
- **Playlists:** on the **Shows** page, group shows into a playlist.
- **Showtimes:** on the **Shows** page, click **+ Add showtime** and pick a playlist, start and end time, and days. The playlist repeats between those times, using the clock of the computer running the app.
- **Song requests for visitors:** in **Settings → Visitors**, choose which shows visitors may pick and print the sign with its QR code. The request page runs on its own port (8001), separate from the editor. To let people use it from the street without joining your Wi-Fi, give that one port a public HTTPS address and enter it under **Public address**. Tailscale Funnel is one way to do that, and the app suggests the address if Tailscale is installed, but it is not required.

## Hardware

The app sends Vixen "Generic Serial" frames about 40 times a second: a header (default `~!`) followed by one byte per channel, 0 to 255. Relays switch on at 128 or more.

Sketches in `arduino/`:

| Sketch | Board | What it drives |
|---|---|---|
| `lightshow_mega/` | Arduino Mega | A simple starting point: 2 RGB strips and 8 relays, 14 channels. Edit the pin table at the top to match your wiring. |
| `mega_controller/` + `nano_strips/` | Mega + Nano | A larger build: 16 relays (channels 1–16) and 7 RGB strips (channels 17–37). The Mega is on USB; the Nano drives strips 1–2 and is linked to the Mega over I²C. |

The pin for every channel, and the app settings each sketch expects, are in the comments at the top of the `.ino` files. The Mega + Nano sketches turn everything off if no data arrives for 2 seconds.

Upload a sketch with the [Arduino IDE](https://www.arduino.cc/en/software). Then check the wiring one channel at a time:

- In the app: the **Hardware test** page (made for the Mega + Nano build), or **Test mode** on the Light Setup page.
- Without the app (Mega + Nano build): close the app, then run `.venv/bin/python arduino/test_frames.py <port>`. It lights every channel in turn.

## Optional extras

- **Other audio formats:** install [ffmpeg](https://ffmpeg.org/) and the app can read formats beyond mp3, wav, flac and ogg.
- **Inspiration videos:** in a show's editor, add a video of a light show you like (a YouTube link or a file). The app measures how it lights each part of its song and passes that to the AI designer. Needs ffmpeg.
- **Find instruments:** splits a song into drums, bass, vocals and so on, so effects can follow one instrument. This is a large download (1–2 GB). Install it with:

  ```
  .venv/bin/pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
  .venv/bin/pip install -r server/requirements-instruments.txt
  ```

- **A different port:** `./run.sh --port 9000`. Add `--visitor-port 0` to turn the visitor page off.

## Troubleshooting

| Problem | Try this |
|---|---|
| Phone can't open the address | Check the phone is on the same Wi-Fi. On Windows, allow Python through the firewall (Private networks). |
| Controller dot stays red | Close Vixen and the Arduino serial monitor. Check the port. On Linux, add yourself to the `dialout` group (`sudo usermod -aG dialout $USER`) and log in again. |
| Lights flicker or show the wrong colours | The baud rate, channel count or header doesn't match the sketch. |
| Relays are on when they should be off | Tick **Invert** on those lights, or set `RELAY_ACTIVE_LOW` in the sketch. Don't do both. |
| Lights and music are out of step | Adjust the offset in **Settings → Audio & timing**. |
| "No OpenAI API key" | Add the key in **Settings → AI designer**, or use **Quick design**. |
| First run fails while building the web app | Install Node.js, then run the start command again. |

## Safety and security

- **Mains electricity is dangerous.** Relays that switch household voltage must be wired, enclosed and fused properly, and outdoor connections must be weatherproof. If you're not sure, ask an electrician. You build and run your display at your own risk.
- **Strobe and fast flashing** can affect people with photosensitive epilepsy. Use them sparingly.
- **The editor has no login.** Anyone on your Wi-Fi can open it and change your shows. Don't forward port 8000 to the internet. Only the visitor page (port 8001) is meant to be shared.
- **Your data** is in the `data/` folder: setup, shows and songs, stored as plain files. Back it up.

## For developers

- `server/`: the Python backend (FastAPI). Main parts: `analysis.py` (song analysis), `autodesign.py` (rule-based plans), `ai.py` (AI designer and chat edits), `choreo.py` (plan → effects), `critic.py` (show checks, also at `GET /api/shows/{id}/critique`), `effects.py` and `render.py` (effects → channel values), `outputs.py` (serial), `player.py`, `schedule.py` (showtimes), `visitor.py` (song requests), `transfer.py` and `appupdate.py` (send shows and app updates to a show computer).
- `web/`: the React app. For development, run `npm run dev` in `web/` with the server running.
- `arduino/`: firmware and a bring-up script.
- `make_windows_bundle.py`, `windows/`: pack the app for a Windows show computer ([WINDOWS.md](WINDOWS.md)).

Run the tests (pytest is not in `requirements.txt`, so install it once):

```
.venv/bin/pip install pytest
cd server && ../.venv/bin/python -m pytest tests
```
