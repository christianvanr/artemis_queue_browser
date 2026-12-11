#!/usr/bin/env bash
# Builds a single-file executable (Linux/macOS) with PyInstaller: dist/artemis-browser
# Build it on the OS you want to run it on (PyInstaller cannot cross-compile).
# config.dat / config.key / exports / backups live next to the executable.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

VENV=.venv
if [ -d .venv/Scripts ] && [ ! -d .venv/bin ]; then
    VENV=.venv-linux
fi
if [ ! -x "$VENV/bin/python" ]; then
    bash ./install.sh
fi

"$VENV/bin/python" -m pip install -q --disable-pip-version-check pyinstaller
"$VENV/bin/python" -m PyInstaller --noconfirm --clean --onefile --name artemis-browser \
    --collect-all textual --collect-all rich --hidden-import cryptography \
    run_artemis_browser.py

echo
echo "Built dist/artemis-browser (copy it to any folder; it keeps config.dat next to itself)."
