"""Bring-up test for the Mega + Nano controller (see WIRING.md, section 7).

Lights each relay, then each strip's red, green and blue, one at a time, so you can
check every channel is wired to the right thing. Close Santa's Workshop first:
only one program can use the serial port.

    python test_frames.py /dev/ttyACM0          (Windows: python test_frames.py COM3)
    python test_frames.py /dev/ttyACM0 --step 1.5 --only 17-22

Uses pyserial (already installed in the app's .venv: ../.venv/bin/python test_frames.py ...).
"""
import argparse
import time

import serial

CHANNELS = 37
HEADER = b"~!"
FPS = 40


def names():
    out = {}
    for i in range(16):
        out[i + 1] = f"relay {i + 1} (board {1 if i < 8 else 2}, IN{i % 8 + 1})"
    for s in range(7):
        for c, col in enumerate("RGB"):
            out[17 + s * 3 + c] = f"strip {s + 1} {col}" + (" (Nano)" if s < 2 else "")
    return out


def parse_range(text):
    chans = set()
    for part in text.split(","):
        a, _, b = part.partition("-")
        chans.update(range(int(a), int(b or a) + 1))
    return sorted(c for c in chans if 1 <= c <= CHANNELS)


def hold(ser, frame, seconds):
    """Keep sending the frame (the controller blacks out after 2 s without frames)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ser.write(HEADER + bytes(frame))
        time.sleep(1 / FPS)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("port")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--step", type=float, default=1.0, help="seconds per channel")
    ap.add_argument("--only", default=f"1-{CHANNELS}", help="channels to test, e.g. 1-16 or 17-22,35")
    ap.add_argument("--level", type=int, default=255, help="brightness for strip channels (0-255)")
    args = ap.parse_args()

    label = names()
    with serial.Serial(args.port, args.baud, timeout=0, write_timeout=1) as ser:
        print("Waiting for the Mega to restart…")
        time.sleep(2.5)                      # opening the port resets the Mega
        hold(ser, [0] * CHANNELS, 0.5)
        try:
            for ch in parse_range(args.only):
                frame = [0] * CHANNELS
                frame[ch - 1] = 255 if ch <= 16 else max(0, min(255, args.level))
                print(f"ch {ch:>2}: {label[ch]}")
                hold(ser, frame, args.step)
            print("All on for 3 s…")
            hold(ser, [255] * CHANNELS, 3)
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            hold(ser, [0] * CHANNELS, 0.3)
    print("Done: everything off.")


if __name__ == "__main__":
    main()
