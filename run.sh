#!/usr/bin/env bash
# Start Santa's Workshop (Linux / macOS). First run installs everything.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Setting up Python environment (first run)…"
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip -q
  .venv/bin/pip install -r server/requirements.txt -q
fi
if [ ! -f web/dist/index.html ]; then
  echo "Building web app (first run, needs Node.js)…"
  (cd web && npm install && npm run build)
fi
cd server && exec ../.venv/bin/python -m lightshow "$@"
