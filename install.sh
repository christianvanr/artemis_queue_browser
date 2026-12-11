#!/usr/bin/env bash
# Installs the Artemis Queue Browser (Linux/macOS): creates the venv and installs requirements.txt.
#   ./install.sh            create the venv (if needed) and install/update the packages
#   ./install.sh --clean    remove the venv first and build it from scratch
# Run it again after a "git pull" that changed requirements.txt.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

CLEAN=0
for arg in "$@"; do
    case "$arg" in
        --clean) CLEAN=1 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

# Venv: .venv, unless it holds a Windows venv (shared folder) -> .venv-linux.
VENV=.venv
if [ -d .venv/Scripts ] && [ ! -d .venv/bin ]; then
    VENV=.venv-linux
fi

PY=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
        PY="$candidate"
        break
    fi
done
if [ -z "$PY" ]; then
    echo "Python 3.9 or newer was not found." >&2
    echo "Install it, e.g.: sudo apt install python3 python3-venv  (Debian/Ubuntu)" >&2
    echo "              or: sudo dnf install python3               (Fedora/RHEL)" >&2
    exit 1
fi
echo "Using Python $("$PY" -c 'import sys; print(sys.version.split()[0])')"

if [ "$CLEAN" = 1 ] && [ -d "$VENV" ]; then
    echo "Removing existing $VENV ..."
    rm -rf "$VENV"
fi

# Debian/Ubuntu ship Python without venv/ensurepip: install python3-venv with apt when needed.
if ! "$PY" -c 'import venv, ensurepip' >/dev/null 2>&1 && command -v apt-get >/dev/null 2>&1; then
    PYVER="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    SUDO=""
    if [ "$(id -u)" -ne 0 ]; then SUDO="sudo"; fi
    echo "python3-venv is missing; installing it with apt (may ask for your sudo password) ..."
    $SUDO apt-get update -qq || true
    $SUDO apt-get install -y python3-venv "python$PYVER-venv" ||
        $SUDO apt-get install -y python3-venv || true
fi

if [ ! -x "$VENV/bin/python" ]; then
    echo "Creating virtual environment in $VENV ..."
    if ! "$PY" -m venv "$VENV"; then
        rm -rf "$VENV"
        echo "Could not create the venv. On Debian/Ubuntu install it with: sudo apt install python3-venv" >&2
        exit 1
    fi
fi

echo "Installing packages from requirements.txt ..."
"$VENV/bin/python" -m pip install -q --disable-pip-version-check --upgrade pip
"$VENV/bin/python" -m pip install -q --disable-pip-version-check -r requirements.txt

# Quick check that the app can be imported.
"$VENV/bin/python" -c 'import textual, requests, cryptography, artemis_browser'

chmod +x start.sh install.sh 2>/dev/null || true
echo
echo "Installation complete. Start the browser with ./start.sh"
