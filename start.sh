#!/usr/bin/env bash
# Starts the Artemis Queue Browser (Linux/macOS).
#   ./start.sh                     start and pick a profile
#   ./start.sh --profile test      connect directly to a profile
# Profiles are managed in the app; stored encrypted in config.dat (key in config.key).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

# Window size (columns x lines). Works in most (xterm-compatible) terminals.
COLS=154
LINES_=40
printf '\e[8;%d;%dt' "$LINES_" "$COLS" || true

# Venv: .venv, unless it holds a Windows venv (shared folder) -> .venv-linux.
VENV=.venv
if [ -d .venv/Scripts ] && [ ! -d .venv/bin ]; then
    VENV=.venv-linux
fi
if [ ! -x "$VENV/bin/python" ]; then
    echo "Creating virtual environment in $VENV ..."
    python3 -m venv "$VENV"
    "$VENV/bin/python" -m pip install -q -r requirements.txt
fi

exec "$VENV/bin/python" -m artemis_browser "$@"
