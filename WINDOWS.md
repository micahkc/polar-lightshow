# Running the show from a Windows PC

The Windows PC is the **show computer**: it keeps the shows, drives the Arduino over USB, plays the
music out of its headphone/aux jack, and starts and stops the show on a schedule. You make changes from
any other computer or phone on the same Wi-Fi, in a web browser. Nothing to install on those.

## 1. Make the bundle (on the computer you've been using)

```
.venv/bin/python make_windows_bundle.py
```

This writes `SantasWorkshop-windows.zip` (about 190 MB). It contains everything: its own copy of
Python with all the packages, the web app, your shows and your setup. Your OpenAI key is left out on
purpose. Add `--with-key` to include it, or type it in later (step 4).

## 2. Put it on the Windows PC

Copy the zip over (USB stick, shared folder…), right-click → **Extract All…**, and put the
`SantasWorkshop` folder somewhere permanent and writable, e.g. `C:\SantasWorkshop`. Avoid
`Program Files`. Nothing to install: no Python, no Node.js, no internet needed.

It runs on Windows 8.1, 10 and 11 (64-bit). Then double-click `run.bat`. When it's ready, it prints something like:

```
  Santa's Workshop is running.
  On this computer: http://localhost:8000
  On your phone (same Wi-Fi): http://192.168.0.50:8000
```

When Windows asks whether to allow Python on the network, choose **Private networks → Allow**.
Without that, phones and other computers can't connect. If Windows SmartScreen says it "protected your
PC", click **More info → Run anyway** (it does that for files that came from another computer).

If the window instead says a file like `api-ms-win-crt-runtime-l1-1-0.dll` or `VCRUNTIME140.dll` is
missing (older Windows 8.1 that skipped updates), run Windows Update, or install Microsoft's
"Visual C++ Redistributable (x64)" from https://aka.ms/vs/17/release/vc_redist.x64.exe, then try again.

**Windows 8.1 only:** it doesn't recognise the Arduino by itself. Install the Arduino IDE 1.8.x
from https://www.arduino.cc/en/software (it installs the USB driver), or the Arduino's port won't
show up in Settings.

## 3. Start it automatically

Double-click `windows\install-autostart.bat`. From then on, the show computer starts Santa's
Workshop (in a minimized window) every time you log in, and restarts it if it ever crashes.
`windows\remove-autostart.bat` undoes it.

Also, in Windows Settings:

- **System → Power → Screen and sleep:** set *"When plugged in, put my device to sleep after"* to
  **Never**. A sleeping PC can't run the show. The screen turning off is fine.
- **Accounts → Sign-in options:** turn on automatic sign-in if you want the show to come back by itself
  after a power cut (autostart runs when you log in).

## 4. Point it at the hardware (from any browser)

Open the address it printed (e.g. `http://192.168.0.50:8000`) from your phone or laptop:

- **Settings → Controllers:** pick the Arduino's **COM port** (e.g. `COM3`). On Linux it was
  `/dev/ttyACM0`; that name doesn't exist on Windows.
- **Settings → Audio & timing:** pick the headphone/aux output so the music goes to the right place.
- **Settings → AI designer:** paste your OpenAI key if you didn't bundle it.
- **Hardware test** page: check every relay and strip.

## 5. Showtimes

On the **Shows** page, make a playlist, then **+ Add showtime**: pick the playlist, the start and end
time, and the days. The playlist plays on repeat from the start time until the end time, using the
**show computer's clock** (the page shows what time it is there). Stopping the show by hand keeps it
stopped until the next showtime. If the PC restarts in the middle of a showtime, the show starts again
by itself.

## 6. Making shows on your own laptop

You can keep creating and editing shows on your main laptop and send them over when they're ready:

1. On the laptop: **Settings → Show computer**, enter the show computer's address
   (e.g. `192.168.0.50`) and click **Save & test**.
2. On the **Shows** page each show then says whether the show computer has it (✓ on show computer /
   changed since sent / not on show computer). Click **📤 Send** on a show, or **📤 Send … to show
   computer** to send everything new or changed. The song goes along with it.
3. If you change your lights or channels, click **Send light setup** in Settings. The show computer
   keeps its own COM port and audio output.

Playlists and showtimes live on the show computer: set those there (from your phone or the laptop's
browser). Sending a show again replaces the old copy; the show computer's undo can bring it back.
No network? Every show has a **⬇** button that downloads it as a file, and **Import show file** on
the other computer adds it.

## 7. Updating the app on the show computer

When the app itself changes on your laptop (new features, fixes), you don't need a new bundle:
**Settings → Show computer → ⟳ Update show computer app** sends the new version over. The show
computer checks that it loads, installs it, and restarts (about 10 seconds; a show that's playing
stops, and a showtime in progress starts again by itself). Browsers open on it show a **⟳ Reload**
bar. The Shows page also tells you when the show computer's app is out of date.

- Only your laptop can do this: the bundle contains a secret `update.key` that matches the one your
  laptop kept in `build/update.key`. Keep both private, and don't delete `build/update.key`.
- If an update ever misbehaves: close the Santa's Workshop window on the show computer, run
  `windows\rollback-update.bat`, and start it again. That puts the previous version back.
- If an update needs new Python packages, the button says so. Then make and copy a new bundle once;
  copy everything except the `data` folder if the show computer has shows you want to keep.

## Tips

- Bookmark the show computer's address on your phone. The address comes from your router and can
  change; reserve it in the router's settings ("DHCP reservation") so it stays the same.
- Songs you upload are converted so that every browser (including Firefox) can jump around in them,
  and analyzed for beats. On a slow PC, that takes a minute or two for a long song (the very first
  analysis is slower still while it warms up).
- Only the show computer plays the music on the speakers. Other devices play it through their own
  speakers while you edit.
