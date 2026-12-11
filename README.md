# Artemis Queue Browser

A console UI (Textual, k9s-style) for **viewing messages in Apache Artemis queues without
consuming them**. It talks to the Jolokia management API of the web console and only uses
read-only operations (reading attributes and `browse()`): nothing is ever removed, moved or
consumed. Sending and deleting messages is possible, but only for profiles where you
explicitly allow it (see [Sending messages](#sending-messages) and
[Deleting messages](#deleting-messages)).

## Files

| File | Purpose |
|---|---|
| `install.cmd` / `install.sh` | create the virtual environment and install packages |
| `start.cmd` / `start.sh` | start on Windows / Linux |
| `build.cmd` / `build.sh` | build a single-file executable in `dist/` (PyInstaller) |
| `artemis_browser/` | the program code |
| `requirements.txt` | Python packages |
| `config.dat` (+ `config.key` on Linux) | your profiles, encrypted (created automatically) |
| `ui.json` | UI preferences such as the chosen theme (per laptop, not in git) |
| `.venv/` | Python environment (created automatically) |
| `exports/` | message bodies you export with `e` |
| `backups/` | backups of address/queue definitions (`b`) |
| `.gitignore` | keeps secrets and generated files out of git |

## Installing

Requires Python 3.9 or newer (Windows: python.org or `winget install Python.Python.3.12`;
Debian/Ubuntu: `sudo apt install python3`; `install.sh` installs `python3-venv` itself with apt
when it is missing, asking for your sudo password).

Windows: double-click `install.cmd`. Linux: `bash install.sh`. This creates the virtual
environment (`.venv`) and installs `requirements.txt`. Run it again after a `git pull` that
changed `requirements.txt`; add `--clean` to rebuild the environment from scratch.
`start.cmd` / `start.sh` also run the installer automatically if the environment is missing.

## Building an executable

`build.cmd` (Windows) or `./build.sh` (Linux) builds one file with PyInstaller:
`dist\artemis-browser.exe` / `dist/artemis-browser`. Build it on the OS you want to run it on
(no cross-compiling). The executable needs no Python; `config.dat` (+ `config.key`), `ui.json`,
`exports/` and `backups/` are created next to it. Profiles stay encrypted per machine, so
copying the executable to another laptop starts with an empty profile list. An unsigned
`.exe` may trigger a SmartScreen/antivirus warning, and start-up is a little slower than
`start.cmd` because a single-file build unpacks itself first. Run it from a terminal
(or Windows Terminal); it takes the same options as `start` (`--profile test`).

## Starting

Windows: double-click `start.cmd`. Linux: `./start.sh` (after copying, run
`chmod +x start.sh` once).

`start.cmd` restarts itself as administrator and opens Windows Terminal; the window size is
set at the top of the script (`COLS` / `LINES`, the same in `start.sh`).

## Profiles (production, test, ...)

On start-up you pick a profile. Each profile has its own URL, username, password and
(optional) broker name. Everything is managed inside the app:

`Enter` connect · `a` add · `e` edit · `c` copy · `d` delete · `q` quit.
In the form: `F5` (or `ctrl+t`) test connection · `F2` (or `ctrl+s`) save · `Esc` cancel.
The checkboxes **Allow sending messages**, **Allow deleting messages** and **Allow management**
are off by default.
When editing, leave the password empty to keep the current one.
Copy takes over everything (including the password) under a new name, e.g. `production-copy`.
From the queue list, press `p` to go back to the profiles.

Profiles with "prod" in their name get a red title bar. To open a profile directly:
`start.cmd --profile production` or `./start.sh --profile test`.

Profiles are stored **encrypted** in `config.dat` in this folder:
- **Windows**: DPAPI. Only your Windows account on this PC can read it.
- **Linux**: Fernet (`cryptography`), with the key in `config.key`; both `chmod 600`.
  Keep `config.key` as secret as an SSH key.
- A `config.dat` from Windows does not work on Linux (and vice versa): create the profiles per
  machine.

Ad hoc without a profile is also possible: `--url ... --user ...` (the password is prompted).
`--page-size N` sets the number of messages per page (default 50).

## Keys

**Help**: `F1` (or `?` outside input fields) opens an overview of the hotkeys of the current
screen; `Esc`, `F1` or `?` closes it. `F1 Help` is also always shown in the footer.

**Broker configuration** (`x` in management): search with `/`, `Ctrl+F` or `F4` (works from
the text as well), `Enter`/`n`/`F3` next match, `N`/`Shift+F3` previous, `Esc` back.

**Filter** (`/`): "contains" match on queue and address name, case-insensitive. Multiple words
must all match (`boomi out`), `*` is a wildcard (`sap*retry`). Matches are highlighted.

**Queue list**: `↑/↓` select · `Enter` open · `/` filter · `Esc` clear filter ·
`i` show/hide internal queues · `c` consumers of the queue · `m` management (only when allowed) ·
`b` backup/restore ·
`p` profiles · `r` refresh · `q` quit

**Messages**: `↑/↓` message · `n`/`PgDn` next page · `p`/`PgUp` previous ·
`g`/`G` first/last page · `Enter` or `Tab` switches between table and detail pane
(scroll the detail pane with `↑/↓`) · `r` refresh · `c` copy body to clipboard ·
`e` export the body to `exports/` (`.json`, `.xml` or `.txt`, by content) · `C` (shift+c) consumers ·
`o` toggle order (newest first by default) · `N` new message · `R` resend (only when sending
is allowed) · `D`/`Delete` delete message (only when deleting is allowed) · `Esc` back

The `#` column is the position in the queue (1 = oldest, next in line).

The detail pane shows the body first, then properties and headers. JSON and XML bodies are
pretty-printed with syntax highlighting.

**Consumers**: per consumer the type (durable / non-durable subscription, queue consumer or
browser; derived from the queue's routing type, durable and temporary flags), client ID, user, protocol, remote address (IP:port), since when,
messages in transit / delivered / acknowledged and last delivery; all fields of the selected
consumer are shown below, plus the queue's routing type, durability and subscription name · `Enter`/`Tab` switch pane · `r` refresh · `Esc` back

**Copying**: drag with the mouse over text in a detail pane (message or consumer) and press
`Ctrl+C`. Without a selection, `Ctrl+C` copies the highlighted table row (tab-separated);
in input fields and text areas it copies their own selection. On Windows the text goes straight
onto the clipboard; elsewhere through the terminal (OSC 52, works in most terminals). To use
the terminal's own selection instead, hold `Shift` while dragging (Windows Terminal and most
Linux terminals). For a complete, unwrapped body use `c` in the message list.

**Themes**: `Ctrl+P` opens the command palette; choose "Theme" to switch (k9s is the default).
Besides the built-in Textual themes there is `midnight-commander`: blue panels with double-line
borders, a black-on-cyan cursor, a cyan menu bar and an MC-style key bar.
All colours follow the theme, including body highlighting on light themes. The choice is
remembered in `ui.json`.

## Sending messages

Off by default. Enable it per profile with the checkbox **Allow sending messages** (the
profile list shows `Send: allowed`). When it is off, the keys below are hidden.

- `N` (queue list or message screen): new message to the queue.
- `R` (message screen): resend the selected message. Body, user properties and durable flag
  are copied; Artemis-internal properties (`_AMQ…`, e.g. the duplicate-detection ID) are not.
  The **Target queue** dropdown defaults to the current queue; pick another queue to send the
  copy there instead (e.g. to move a message from a DLQ back to its original queue).
- In the send form: edit the properties (JSON object, values are sent as strings) and body,
  `F3` (or `ctrl+o`) load from file, `F2` (or `ctrl+s`) send, `Esc` cancel. Every send asks
  for confirmation;
  production profiles are marked **PRODUCTION**.
- **Load from file** (`F3`): pick a `.json`, `.xml` or `.txt` file. An exported body (`e`, in
  `exports/`) loads as the body. Older exports (headers + properties + body in one JSON file)
  are still recognised: their properties and body are used. Any other file becomes the body.
- **Truncated bodies**: when the body you resend was truncated by Artemis (see Notes), sending
  is blocked until you load or paste the full body, so a partial message can never be sent.
- Messages are sent as TEXT via `QueueControl.sendMessage`, using the profile's user and
  password (that user needs `send` permission on the address).

## Deleting messages

Off by default. Enable it per profile with the checkbox **Allow deleting messages** (the
profile list shows `Delete: allowed` in red). It is separate from sending, so you can e.g.
allow sending on production but not deleting.

- `D` (shift+d) or `Delete` in the message screen deletes the selected message via
  `QueueControl.removeMessage(messageID)`.
- A confirmation shows the message ID, queue, profile (**PRODUCTION** in red), timestamp and
  the start of the body. **No** is selected by default, so a stray `Enter` never deletes;
  press `y` to confirm. Deleting cannot be undone.
- If the message is already gone (e.g. consumed in the meantime) you get a warning.

## Management (addresses and queues)

Off by default. Enable it per profile with the checkbox **Allow management** (the profile list
shows `Manage: allowed` in red). Press `m` in the queue list to open the management screen:
every address with its queues indented below it.

- `a` new address: name plus ANYCAST and/or MULTICAST.
- `n` new queue: name, address (prefilled from the selection; created when it does not exist),
  multicast/anycast, durable, purge on no consumers, filter (JMS selector) and max consumers.
  Queue names are unique on the whole broker, also across addresses: the same name cannot be
  used on two addresses. The form says on which address a name is already in use.
- `c` copy the selected address or queue. The name is prefixed with `copy_` and can be changed.
  - Copying a **queue** takes over its address, routing type, filter, durable flag, max consumers
    and purge setting. Anycast queues on the same address share the messages, so give the copy
    its own address if you want to keep them apart.
  - Copying an **address** takes over its routing types and can also copy its queues; the queue
    name prefix (default `copy_`) can be changed.
  - Messages are never copied.
- `D`/`Delete` delete the selected address or queue. Deleting an address also deletes its queues
  and their messages; the confirmation shows how many. Deleting a queue disconnects its
  consumers.
- `x` broker configuration: read-only view of the active configuration (all attributes of the
  broker MBean plus the default address settings). Artemis does not expose the `broker.xml` file
  itself over Jolokia, so this is the running configuration, not the raw XML.
  `/` searches in it (case-insensitive, live while typing); `Enter`/`n` jumps to the next match, `N` to the previous, `Esc` leaves the search box.
- `i` show/hide internal addresses · `r` refresh · `F2` save in the forms · `Esc` back.
- Every change asks for confirmation (**PRODUCTION** in red, **No** selected by default). The
  profile's user needs the management permissions (`createAddress`, `createDurableQueue`, ...).

## Backup and restore (addresses and queues)

Press `b` in the queue list or the management screen. The window has two tabs, `1` Backup and
`2` Restore (switch with those keys). Every address is listed with its queues indented below
it, each with a checkbox (`space` toggles, `a` all, `n` none, `i` show/hide internal
addresses). Toggling an address toggles its queues as well. `Tab` moves top to bottom between
the backup file (restore tab) and the list.

- **Export (backup)**: writes the selected address and queue *definitions* to
  `backups/<profile>_<date-time>.json` (routing types, filter, durable, max consumers, purge on
  no consumers). Messages are not included. Export only reads, so it works on every profile.
  Internal and temporary addresses/queues are not selected by default. Press `e` to export.
- **Import (restore)**: choose a file from `backups/` at the top. Press `R` (shift+r); a
  confirmation lists what will be created (**PRODUCTION** in red). Restore needs
  **Allow management** in the profile.
  - A missing queue on an existing address is restored (the address is left as it is); a
    missing address is created first. Queue names are unique per broker in Artemis, so a queue
    whose name is already used on *another* address cannot be restored and is tagged
    *ignored (name already used on address …)*. If the broker refuses a queue, the restore
    reports it and continues with the rest; afterwards it checks that every queue really exists.
  - Existing addresses and queues stay visible, tagged *ignored (already exists)*; they cannot
    be selected and are never changed.

Backups are plain JSON and contain no passwords, so you can copy them to another laptop or
use them to set up another environment.

## Notes

- **Truncated body**: Artemis truncates message attributes in management responses to
  `management-message-attribute-size-limit` (default 256 characters). This is an
  **address setting**. In `broker.xml` inside `<address-settings>`, e.g. in
  `<address-setting match="#">`:
  ```xml
  <management-message-attribute-size-limit>-1</management-message-attribute-size-limit>
  ```
  Address settings are reloaded automatically (`configuration-file-refresh-period`), so no
  restart is needed. At runtime it can also be set with the broker operation
  `addAddressSettings(String,String)` (Jolokia or web console), preferably only for the address
  you are looking at. The UI shows a warning when a body is truncated.
- **403 Forbidden**: the user has no management role (see `management.xml`) or the Origin is
  rejected by `etc/jolokia-access.xml`. The tool sends the host of the profile URL as Origin.
- `browse()` shows messages that have not yet been delivered to a consumer; messages that are
  "in delivery" at a consumer at that moment may be missing.
- Broker with a different Jolokia URL: enter the full URL in the profile, e.g.
  `https://host:8161/console/jolokia`.
