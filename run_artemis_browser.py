"""Entry point for the PyInstaller build (build.cmd / build.sh)."""
import sys

from artemis_browser.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
