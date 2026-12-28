@echo off
REM Start Santa's Workshop (Windows).
REM The Windows bundle has its own Python in .\python (nothing to install). Otherwise the first run
REM sets up a Python environment from an installed Python (needs internet once).
cd /d "%~dp0"
if exist python\python.exe (
  set "PY=%~dp0python\python.exe"
  goto web
)
if not exist .venv (
  where py >nul 2>nul || where python >nul 2>nul || (
    echo Python is not installed. Get Python 3.12 from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" in the installer, then run this again.
    pause
    exit /b 1
  )
  echo Setting up Python environment ^(first run, takes a few minutes^)...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip -q
  .venv\Scripts\pip install -r server\requirements.txt -q || (
    echo Installing failed. Check the internet connection and try again.
    rmdir /s /q .venv
    pause
    exit /b 1
  )
)
set "PY=%~dp0.venv\Scripts\python.exe"
:web
if not exist web\dist\index.html (
  echo Building web app ^(first run, needs Node.js^)...
  pushd web
  call npm install
  call npm run build
  popd
)
cd server
"%PY%" -m lightshow %*
