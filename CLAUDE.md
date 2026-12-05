# Artemis Queue Browser

Console UI (Textual, k9s-style) for browsing Apache Artemis queues via the Jolokia
management API without consuming messages. See README.md for user-facing docs and keys.

## Layout
- `artemis_browser/app.py`: all Textual screens (profiles, queues, messages, consumers,
  send, management) and body formatting helpers.
- `artemis_browser/jolokia.py`: Jolokia HTTP client for Artemis.
- `artemis_browser/config.py`: encrypted profile storage (`config.dat`; DPAPI on Windows,
  Fernet + `config.key` on Linux).
- `start.cmd` / `start.sh`: create `.venv`, install `requirements.txt` and launch.

## Rules
- Safety first: browsing must stay read-only (attributes + `browse()`). Sending, deleting and
  management actions only work when the profile explicitly allows them; keep it that way.
- Never commit `config.dat`, `config.key`, `exports/` or `screenshots/` (secrets / business
  data). They are in `.gitignore`.
- Profiles are encrypted per machine: a `config.dat` from one laptop does not work on another.
- Work on the `master` branch; the project is shared between laptops via GitHub
  (`git pull` before starting, `git push` when done).
- Keep README.md in sync when keys or features change.
