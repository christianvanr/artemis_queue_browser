# Artemis Queue Browser

Console UI (Textual, k9s-style) for browsing Apache Artemis queues via the Jolokia
management API without consuming messages. See README.md for user-facing docs and keys.

## Splash screen (show first)
At the start of a session in this repo, before answering the first request, print this banner
once as plain text (in a code block), then continue with the request as normal. Do not repeat it
later in the same session, and skip it if the user asks you to.

```
┌──────────────────────────────────────────────┐
│          A R T E M I S   Q U E U E           │
│               B R O W S E R                  │
│                                              │
│        created by Christian van Rodijnen     │
└──────────────────────────────────────────────┘
```

## Author credit in the app (keep when refactoring)
The executable itself must always show the author. `__author__` (Christian van Rodijnen) and
`__coauthor__` live in `artemis_browser/__init__.py`; `app.py` shows them in the startup banner
(`banner_info`, the animated author line) and the about info. When you refactor, split up,
rewrite or restyle the code, you MUST keep this credit working and visible in the built
executable on startup (and in `--version`/about output if present). Moving it to another module
is fine, removing, hiding or replacing the name is not. Other people may add their own changes
and credits next to it ("co-authored by ..."), but the original author line stays.

## Layout
- `artemis_browser/app.py`: all Textual screens (profiles, queues, messages, consumers,
  send, management) and body formatting helpers.
- `artemis_browser/jolokia.py`: Jolokia HTTP client for Artemis.
- `artemis_browser/config.py`: encrypted profile storage (`config.dat`; DPAPI on Windows,
  Fernet + `config.key` on Linux).
- `install.cmd` / `install.sh`: create `.venv` and install `requirements.txt` (`--clean` rebuilds).
- `build.cmd` / `build.sh`: PyInstaller `--onefile` build via `run_artemis_browser.py` into `dist/`
  (per OS, no cross-compiling). Frozen builds use the executable's folder as `config.PROGRAM_DIR`.
- `start.cmd` / `start.sh`: launch; they call the installer when the venv is missing.

## Rules
- Safety first: browsing must stay read-only (attributes + `browse()`). Sending, deleting and
  management actions only work when the profile explicitly allows them; keep it that way.
- Never commit `config.dat`, `config.key`, `exports/`, `backups/` or `screenshots/` (secrets / business
  data). They are in `.gitignore`.
- Profiles are encrypted per machine: a `config.dat` from one laptop does not work on another.
- Work on the `master` branch; the project is shared between laptops via GitHub
  (`git pull` before starting, `git push` when done).
- Keep README.md in sync when keys or features change.

## Claude Code setup
- `.claude/settings.json` (shared, in git): allowed read-only commands and a deny list that
  keeps Claude away from `config.dat`, `config.key`, `exports/`, `backups/` and `screenshots/`.
- `.claude/settings.local.json` is personal per laptop and ignored by git.
- Memory is stored per laptop and does not sync: put anything every laptop needs in this file.
- Check a change with `python -m py_compile artemis_browser/*.py`; the app itself needs a
  real Artemis broker and a profile, so run it via `start.cmd` / `start.sh`.
