"""Pack Santa's Workshop for the Windows show computer.

    .venv/bin/python make_windows_bundle.py              -> SantasWorkshop-windows.zip
    .venv/bin/python make_windows_bundle.py --with-key   also copies .env (your OpenAI key)

The zip has its own copy of Python with every package already in it (nothing to install on that
PC, no internet needed), the web app already built, the server, the Arduino sketches, and your
current data folder (shows, songs, setup, playlists, showtimes).
Unzip it on the Windows PC and follow WINDOWS.md.

Python 3.11 is used because it is the newest Python that still runs on Windows 8.1 (it also runs
on 10 and 11). It comes from python.org (the official "embeddable package"); the packages are the
Windows builds from PyPI, pinned to windows/pins-py311.txt (the versions the tests were run with on
Python 3.11). They are cached in build/win-py311/, so later bundles don't download again.
"""
import argparse
import re
import secrets
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY_VERSION = "3.11.9"          # last 3.11 release with Windows downloads; 3.11 = last Python for Windows 8.1
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
CACHE = ROOT / "build" / "win-py311"
PINS = ROOT / "windows" / "pins-py311.txt"
PTH = """python311.zip
.
Lib\\site-packages
..\\server
import site
"""


def prepare_python(refresh: bool) -> Path:
    """build/win-py311/python: embeddable Python + Windows packages in Lib/site-packages."""
    py = CACHE / "python"
    stamp = py / "bundle-requirements.txt"
    reqs = (ROOT / "server" / "requirements.txt").read_text()
    # environment markers are judged on THIS machine, so name the Windows-side extras explicitly
    reqs = re.sub(r"(?m)^uvicorn\[standard\].*$", "uvicorn>=0.30\nwebsockets>=12\nhttptools>=0.6\nwatchfiles>=0.21\ncolorama>=0.4", reqs)
    want = reqs + PINS.read_text()
    if not refresh and stamp.exists() and stamp.read_text() == want:
        return py
    CACHE.mkdir(parents=True, exist_ok=True)
    embed = CACHE / f"python-{PY_VERSION}-embed-amd64.zip"
    if not embed.exists():
        print(f"Downloading Python {PY_VERSION} for Windows from python.org…")
        urllib.request.urlretrieve(PY_URL, embed)
    shutil.rmtree(py, ignore_errors=True)
    zipfile.ZipFile(embed).extractall(py)
    (py / "python311._pth").write_text(PTH.replace("\n", "\r\n"))
    (CACHE / "requirements-windows.txt").write_text(reqs)
    print("Downloading the Windows builds of the packages from PyPI…")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(py / "Lib" / "site-packages"),
                    "--platform", "win_amd64", "--python-version", "3.11", "--implementation", "cp",
                    "--only-binary=:all:", "-r", str(CACHE / "requirements-windows.txt"),
                    "-c", str(PINS)], check=True)
    # numba (beat analysis) needs MSVCP140.dll from the PC; older Windows may lack it. scikit-learn ships
    # Microsoft's redistributable copy: put it next to python.exe, where Windows looks first.
    crt = py / "Lib" / "site-packages" / "sklearn" / ".libs" / "msvcp140.dll"
    if crt.exists():
        shutil.copy2(crt, py / "msvcp140.dll")
    stamp.write_text(want)
    return py


SKIP_DIRS = {"__pycache__", ".venv", "node_modules", ".pytest_cache", "setup_history"}
SKIP_FILES = {".env"}


def files(base: Path):
    for p in sorted(base.rglob("*")):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS) and p.name not in SKIP_FILES \
                and p.suffix != ".pyc":
            yield p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--with-key", action="store_true", help="include .env (your OpenAI API key)")
    ap.add_argument("--no-data", action="store_true", help="leave out your shows and setup")
    ap.add_argument("--no-python", action="store_true", help="leave out Python (the PC then needs Python installed)")
    ap.add_argument("--refresh-python", action="store_true", help="download Python and the packages again")
    ap.add_argument("-o", "--out", default=str(ROOT / "SantasWorkshop-windows.zip"))
    args = ap.parse_args()
    py = None if args.no_python else prepare_python(args.refresh_python)

    print("Building the web app…")
    subprocess.run(["npm", "run", "build"], cwd=ROOT / "web", check=True, stdout=subprocess.DEVNULL)

    parts = [ROOT / "server", ROOT / "web" / "dist", ROOT / "arduino", ROOT / "windows"]
    if not args.no_data:
        parts.append(ROOT / "data")
    singles = ["run.bat", "README.md", "WINDOWS.md", ".env.example"] + ([".env"] if args.with_key else [])

    # the secret that lets this computer (and only it) send app updates to the show computer
    key_file = ROOT / "build" / "update.key"
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(secrets.token_urlsafe(32))

    out = Path(args.out)
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for base in parts:
            if base.exists():
                for p in files(base):
                    z.write(p, Path("SantasWorkshop") / p.relative_to(ROOT)); n += 1
        if py:
            print("Adding Python…")
            for p in sorted(py.rglob("*")):
                if p.is_file() and p.name != "bundle-requirements.txt" and "__pycache__" not in p.parts:
                    z.write(p, Path("SantasWorkshop") / "python" / p.relative_to(py)); n += 1
        z.write(key_file, "SantasWorkshop/update.key"); n += 1
        for name in singles:
            p = ROOT / name
            if p.exists():
                z.write(p, Path("SantasWorkshop") / name); n += 1
            elif name == ".env":
                sys.exit("--with-key: there is no .env file")
    print(f"Wrote {out} ({n} files, {out.stat().st_size / 1e6:.0f} MB)."
          + ("" if args.with_key else " Your OpenAI key is NOT included: add it on the Windows PC (see WINDOWS.md).")
          + "\nLater app changes don't need a new bundle: Settings → Show computer → Update show computer app.")


if __name__ == "__main__":
    main()
