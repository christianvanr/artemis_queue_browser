"""Textual TUI for browsing Apache Artemis queues (read-only)."""

from __future__ import annotations

import html
import json
import math
import colorsys
import re
import sys
import xml.dom.minidom
from datetime import datetime
from pathlib import Path
from typing import Any

import urllib3

from rich.console import Group
from rich.markup import escape
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.theme import Theme
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    DirectoryTree,
    Footer,
    Header,
    Input,
    Label,
    Select,
    SelectionList,
    Static,
    TabbedContent,
    TabPane,
    Tabs,
    TextArea,
)
from textual.content import Content
from textual.widgets.selection_list import Selection
from textual.widgets.text_area import Selection as TASelection

from . import __author__, __coauthor__, __version__, config
from .jolokia import (TRUNCATED_RE, JolokiaClient, JolokiaError, MessageInfo, QueueInfo,
                      to_epoch_ms)


def make_client(s: dict[str, Any]) -> JolokiaClient:
    if s.get("insecure"):
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    return JolokiaClient(s["url"], s.get("user") or None, s.get("password"),
                         broker=s.get("broker") or None, verify_tls=not s.get("insecure"))


def is_prod(name: str | None) -> bool:
    return bool(name) and "prod" in name.lower()


K9S_BLACK = "#000000"
K9S_DARK = "#1C1C1C"
K9S_AQUA = "#00FFFF"
K9S_BLUE = "#1E90FF"
K9S_ORANGE = "#FFA500"
K9S_FUCHSIA = "#FF00FF"
K9S_PAPAYA = "#FFEFD5"
K9S_WHITE = "#F0F0F0"
K9S_RED = "#FF4500"
K9S_YELLOW = "#FFFF00"

# Midnight Commander (classic DOS palette).
MC_BLUE = "#0000AA"
MC_CYAN = "#00AAAA"
MC_BLACK = "#000000"
MC_YELLOW = "#FFFF55"
MC_THEME = "midnight-commander"

# Colour roles used in Rich text, taken from the active Textual theme (k9s values as fallback,
# e.g. when nothing is running yet). "status-fg" is our own variable, see get_css_variables.
_ROLE_FALLBACK = {
    "primary": K9S_BLUE,
    "secondary": K9S_AQUA,
    "accent": K9S_FUCHSIA,
    "warning": K9S_ORANGE,
    "error": K9S_RED,
    "foreground": K9S_WHITE,
    "status-fg": K9S_PAPAYA,
}


def tc(role: str) -> str:
    """Theme colour for a role, as #RRGGBB for Rich styles."""
    from textual._context import active_app
    from textual.color import Color

    try:
        return Color.parse(active_app.get().theme_variables[role]).hex6
    except Exception:  # noqa: BLE001 - no app / unknown variable / unparsable value
        return _ROLE_FALLBACK[role]


def syntax_theme() -> str:
    """Pygments style for body highlighting that is readable on the current theme."""
    from textual._context import active_app

    try:
        return "monokai" if active_app.get().current_theme.dark else "friendly"
    except Exception:  # noqa: BLE001
        return "monokai"


# Banner logo (figlet "graffiti" font), shown on the profile selection screen.
LOGO = r"""
   _____          __                 .__
  /  _  \________/  |_  ____   _____ |__| ______
 /  /_\  \_  __ \   __\/ __ \ /     \|  |/  ___/
/    |    \  | \/|  | \  ___/|  Y Y  \  |\___ \
\____|__  /__|   |__|  \___  >__|_|  /__/____  >
        \/                 \/      \/        \/
""".strip("\n")


def rainbow(value: str, bold: bool = True) -> Text:
    """Colour every letter with the next hue of the rainbow (spaces are skipped)."""
    text = Text(no_wrap=True)
    letters = sum(1 for ch in value if not ch.isspace()) or 1
    i = 0
    for ch in value:
        if ch.isspace():
            text.append(ch)
            continue
        r, g, b = colorsys.hsv_to_rgb(0.83 * i / max(letters - 1, 1), 0.85, 1.0)
        colour = f"#{int(r * 255):02X}{int(g * 255):02X}{int(b * 255):02X}"
        text.append(ch, style=f"bold {colour}" if bold else colour)
        i += 1
    return text


SHINE_TRAIL = ("#FFFFFF", "#FFFFD0", "#FFFF80")  # centre of the light sweep, then fading out
ANIM_STEP = 0.1       # seconds per animation frame
SHINE_SPEED = 2       # columns the light sweep moves per frame
SHINE_PAUSE = 80      # frames between two sweeps (~8 s)
SPARKLES = 5          # stars/hearts visible at the same time
HEART_SHARE = 0.65    # share of sparkles that are hearts
# Each sparkle shows these frames in turn (two animation steps per frame): it pops up,
# turns around and fades out again.
STAR_FRAMES = ("·", "+", "×", "✦", "×", "+", "·")
HEART_FRAMES = ("·", "♡", "♥", "♥", "♡", "·")
STAR_COLOURS = ("#FFFFFF", K9S_AQUA, "#FFFFD0", "#87CEFA")
HEART_COLOURS = (K9S_FUCHSIA, "#FF69B4", "#FF4D6D")
LOGO_LINES = LOGO.splitlines()
LOGO_WIDTH = max(len(line) for line in LOGO_LINES)
# Empty cells inside the logo where a sparkle may appear: blank on both sides, so a sparkle
# never sticks to a letter and looks like part of it.
_PADDED = [f" {line.ljust(LOGO_WIDTH)} " for line in LOGO_LINES]
LOGO_GAPS = [(r, c - 1) for r, line in enumerate(_PADDED)
             for c in range(1, len(line) - 1) if line[c - 1:c + 2] == "   "]


class Sparkle:
    def __init__(self, rng) -> None:
        self.row, self.col = rng.choice(LOGO_GAPS)
        heart = rng.random() < HEART_SHARE
        self.frames = HEART_FRAMES if heart else STAR_FRAMES
        self.colour = rng.choice(HEART_COLOURS if heart else STAR_COLOURS)
        self.age = -rng.randint(0, 12)  # random start delay, so they don't blink in sync

    @property
    def glyph(self) -> str | None:
        idx = self.age // 2
        return self.frames[idx] if 0 <= idx < len(self.frames) else None

    @property
    def done(self) -> bool:
        return self.age // 2 >= len(self.frames)


def logo_text(shine: int | None = None, sparkles: list[Sparkle] | None = None) -> Text:
    """The yellow logo with an optional slanted light sweep and twinkling sparkles."""
    marks = {(s.row, s.col): s for s in sparkles or [] if s.glyph}
    text = Text(no_wrap=True)
    for row, line in enumerate(LOGO_LINES):
        if row:
            text.append("\n")
        for col, ch in enumerate(line.ljust(LOGO_WIDTH)):
            spark = marks.get((row, col))
            if spark:
                text.append(spark.glyph, style=f"bold {spark.colour}")
                continue
            style = f"bold {K9S_YELLOW}"
            if shine is not None and not ch.isspace():
                dist = abs(col + row - shine)  # slanted: lower rows light up a bit later
                if dist < len(SHINE_TRAIL):
                    style = f"bold {SHINE_TRAIL[dist]}"
            text.append(ch, style=style)
    return text


# KITT-style scanner on the author name: a light running back and forth, with a fading trail.
KITT_HEAD = "#FFFFFF"
KITT_TRAIL = ("#FFFFC0", "#FFFF60", "#FFE000")  # white fading into yellow
KITT_BASE = "#8A7A00"                           # LEDs that are "off" (dim yellow)


def kitt_head(n: int, frame: int) -> tuple[int, int]:
    """Position of the scanner light in a name of n letters, and its direction."""
    period = max(1, 2 * (n - 1))
    p = frame % period
    return (p, 1) if p < n - 1 else (period - p, -1)


def kitt(value: str, frame: int | None) -> Text:
    """`value` with the scanner at the position for animation `frame` (None = rainbow, no scan)."""
    if frame is None:
        return rainbow(value)
    head, step = kitt_head(len(value), frame)
    trail = {head - step * (i + 1): colour for i, colour in enumerate(KITT_TRAIL)}
    text = Text(no_wrap=True)
    for i, ch in enumerate(value):
        if i == head:
            text.append(ch, style=f"bold {KITT_HEAD} on #4A4000")
        else:
            text.append(ch, style=f"bold {trail.get(i, KITT_BASE)}")
    return text


def banner_logo(shine: int | None = None, sparkles: list | None = None,
                scan: int | None = None) -> Text:
    text = logo_text(shine, sparkles)
    text.append("\n")
    prefix = "Browser  ·  by "
    text.append(" " * max(0, 48 - len(prefix) - len(__author__)))
    text.append(prefix, style=f"bold {tc('secondary')}")
    text.append_text(kitt(__author__, scan))
    text.append("\n")
    text.append_text(coauthor_box(scan))
    return text


# Rounded box around the co-author line, with two stars running around its border in
# opposite directions. Each orbiter: (direction 1 = clockwise / -1 = counter-clockwise,
# start offset on the ring, star, fading trail behind it).
BOX_COLOUR = "#5F5F87"
ORBITERS = (
    (1, 0, ("✦", "#FFFFFF"), (("•", "#FFD75F"), ("·", "#AF875F"))),
    (-1, 0, ("✦", K9S_AQUA), (("•", "#5FAFFF"), ("·", "#5F5FAF"))),
)


def coauthor_box(frame: int | None, width: int = 48) -> Text:
    """Three lines: a box around 'co-authored by ...' with two stars orbiting its border."""
    co = f"co-authored by {__coauthor__}"
    w = len(co) + 4                      # box width incl. corners: "│ " + text + " │"
    pad = " " * max(0, width - w)
    # Border cells clockwise: top row, right side, bottom row (right to left), left side.
    ring = ([(0, c) for c in range(w)] + [(1, w - 1)]
            + [(2, c) for c in range(w - 1, -1, -1)] + [(1, 0)])
    marks: dict[tuple[int, int], tuple[str, str]] = {}
    if frame is not None:
        n = len(ring)
        # Stars first, so where they cross a star is drawn over the other one's trail.
        for direction, offset, star, _trail in ORBITERS:
            marks.setdefault(ring[(offset + direction * frame) % n], star)
        for direction, offset, _star, trail in ORBITERS:
            head = offset + direction * frame
            for i, mark in enumerate(trail, start=1):
                marks.setdefault(ring[(head - direction * i) % n], mark)
    rows = ["╭" + "─" * (w - 2) + "╮", "│" + " " * (w - 2) + "│", "╰" + "─" * (w - 2) + "╯"]
    text = Text(no_wrap=True)
    for r, line in enumerate(rows):
        if r:
            text.append("\n")
        text.append(pad)
        for c, ch in enumerate(line):
            if (r, c) in marks:
                glyph, colour = marks[(r, c)]
                text.append(glyph, style=f"bold {colour}")
            elif r == 1 and 2 <= c < 2 + len(co):
                text.append(co[c - 2], style=f"italic {K9S_PAPAYA}")
            else:
                text.append(ch, style=BOX_COLOUR)
    return text


def banner_info(profiles: int) -> Table:
    import textual

    grid = Table.grid(padding=(0, 1))
    grid.add_column(style=f"bold {tc('foreground')}", no_wrap=True)
    grid.add_column(style=tc("foreground"))
    grid.add_row("App:", f"Artemis Browser v{__version__}")
    grid.add_row("Author:", rainbow(__author__))
    grid.add_row("Co-author:", Text(__coauthor__, style=f"italic {tc('status-fg')}"))
    grid.add_row("Profiles:", str(profiles))
    grid.add_row("Config:", str(config.default_path()))
    grid.add_row("Mode:", "read-only browse · send/delete/manage per profile")
    grid.add_row("Runtime:", f"Python {sys.version.split()[0]} · Textual {textual.__version__}")
    return grid


def filter_patterns(text: str) -> list[re.Pattern[str]]:
    """Every word must occur somewhere (contains, case-insensitive); * is a wildcard."""
    patterns = []
    for term in text.split():
        rx = ".*?".join(re.escape(part) for part in term.split("*"))
        if rx:
            patterns.append(re.compile(rx, re.IGNORECASE))
    return patterns


def fmt_ts(ms: int | None) -> str:
    if not ms:
        return ""
    try:
        return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    except (OverflowError, OSError, ValueError):
        return str(ms)


def one_line(text: str, width: int = 80) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= width else flat[: width - 1] + "…"


ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);")


def display_body(body: str) -> str:
    """The body for display, with HTML/XML entities (&quot; &lt; &amp; &#233; ...) decoded when
    the whole body is escaped: it then has entities but no raw quote or '<' of its own. Real XML
    and JSON that merely contain an entity are left alone (in XML they are meaningful; the XML
    pretty-printer already shows text nodes readably). Also used for copy, export and resend."""
    if "&" not in body or not ENTITY_RE.search(body) or '"' in body or "<" in body:
        return body
    return html.unescape(body)


def pretty_body(body: str) -> tuple[str, str]:
    """Return (formatted text, lexer). For display: entities inside JSON strings are decoded."""
    stripped = body.strip()
    if stripped[:1] in "{[":
        try:
            data = decode_json_strings(json.loads(stripped))
            return json.dumps(data, indent=2, ensure_ascii=False), "json"
        except ValueError:
            pass
    if stripped.startswith("<"):
        return pretty_xml(stripped), "xml"
    return body, "text"


def decode_json_strings(value: Any) -> Any:
    """Decode entities (&lt; &quot; ...) in every string of parsed JSON; for display only."""
    if isinstance(value, str):
        return html.unescape(value) if ENTITY_RE.search(value) else value
    if isinstance(value, list):
        return [decode_json_strings(v) for v in value]
    if isinstance(value, dict):
        return {k: decode_json_strings(v) for k, v in value.items()}
    return value


EMBED_MAX = 12  # at most this many embedded sections per message


def embedded_parts(body: str) -> list[tuple[str, str, str]]:
    """Content carried inside the body as text: JSON in an XML element, XML in a JSON string,
    and so on, nested (often entity-escaped). Returns [(title, pretty text, lexer)], shown as
    extra sections under the body in the detail pane."""
    found: list[tuple[str, str, str]] = []

    def check(text: str, path: str, depth: int) -> None:
        if len(found) >= EMBED_MAX or depth > 4:
            return
        t = text.strip()
        if t[:1] in "{[":
            try:
                data = json.loads(t)
            except ValueError:
                data = None
            if isinstance(data, (dict, list)):
                if path:
                    found.append((f"Embedded JSON ({path})",
                                  json.dumps(decode_json_strings(data), indent=2,
                                             ensure_ascii=False), "json"))
                walk_json(data, path, depth)
                return
            if path:  # looks like JSON but does not parse (truncated?): show it readable
                found.append((f"Embedded JSON ({path}, not valid JSON)", t, "json"))
                return
        if t.startswith("<") and len(t) > 2:
            if path:
                found.append((f"Embedded XML ({path})", pretty_xml(t), "xml"))
            walk_xml(t, path, depth)

    def join(path: str, name: str) -> str:
        return f"{path} › {name}" if path else name

    def walk_json(value: Any, path: str, depth: int) -> None:
        if isinstance(value, str):
            if ENTITY_RE.search(value) or value.strip()[:1] in "<{[":
                check(html.unescape(value), path, depth + 1)
        elif isinstance(value, list):
            for i, v in enumerate(value):
                walk_json(v, f"{path}[{i}]", depth)
        elif isinstance(value, dict):
            for k, v in value.items():
                walk_json(v, join(path, str(k)), depth)

    def walk_xml(text: str, path: str, depth: int) -> None:
        stack: list[str] = []
        for tok in XML_TOKEN_RE.findall(text):
            if tok.startswith("</"):
                if stack:
                    stack.pop()
            elif tok.startswith("<![CDATA["):
                check(tok[9:-3], join(path, "/".join(stack) or "text"), depth + 1)
            elif tok.startswith("<") and len(tok) > 1:
                if not (tok.endswith("/>") or tok[1:2] in "?!"):
                    name = re.match(r"<\s*([^\s/>]+)", tok)
                    stack.append(name.group(1) if name else "?")
            elif tok.strip()[:1] in "{[" or "&lt;" in tok:
                # text node: XML-escaped once, so unescape once to get the real content
                check(html.unescape(tok), join(path, "/".join(stack) or "text"), depth + 1)

    check(body, "", 0)
    return found


def pretty_xml(text: str) -> str:
    """Pretty-print XML; when it is not strictly valid (a '<' in an attribute value, a truncated
    body) fall back to a tolerant indenter instead of one long line."""
    try:
        pretty = xml.dom.minidom.parseString(text).toprettyxml(indent="  ")
        lines = [ln for ln in pretty.splitlines() if ln.strip()]
        if lines and lines[0].startswith("<?xml") and not text.startswith("<?xml"):
            lines = lines[1:]
        result = "\n".join(lines)
    except Exception:  # noqa: BLE001 - not valid XML
        result = indent_xml(text)
    return readable_xml(result)


# A tag (quoted attribute values may contain < and >), a comment/CDATA, or the text between tags.
XML_TOKEN_RE = re.compile(
    r"""<!--.*?-->|<!\[CDATA\[.*?\]\]>|<(?:[^<>'"]|'[^']*'|"[^"]*")*>|[^<]+|<""", re.S)


def indent_xml(text: str) -> str:
    """Indent XML without parsing it; `<a>text</a>` stays on one line."""
    rows: list[list] = []  # [depth, text, kind] with kind open/close/text/other
    depth = 0
    for tok in XML_TOKEN_RE.findall(text.strip()):
        if tok.startswith("</"):
            depth = max(0, depth - 1)
            if rows and rows[-1][2] == "open" and rows[-1][0] == depth:
                rows[-1][1] += tok
                rows[-1][2] = "other"
            elif (len(rows) > 1 and rows[-1][2] == "text" and rows[-2][2] == "open"
                  and rows[-2][0] == depth):
                rows[-2][1] += rows[-1][1] + tok
                rows[-2][2] = "other"
                rows.pop()
            else:
                rows.append([depth, tok, "close"])
        elif tok.startswith("<") and len(tok) > 1:
            single = tok.endswith("/>") or tok[1:2] in "?!"
            rows.append([depth, tok, "other" if single else "open"])
            if not single:
                depth += 1
        elif tok.strip():
            rows.append([depth, " ".join(tok.split()), "text"])
    return "\n".join("  " * d + t for d, t, _ in rows)


def readable_xml(text: str) -> str:
    """For display only: decode entities in XML (&quot; &amp; &#233; ...), except &lt; and &gt;
    so text can never be mistaken for a tag."""
    return ENTITY_RE.sub(
        lambda m: m.group(0) if m.group(0) in ("&lt;", "&gt;") else html.unescape(m.group(0)),
        text)


def preview_body(body: str) -> str:
    """Body for the one-line previews: entities decoded, also inside real XML."""
    shown = display_body(body)
    return html.unescape(shown) if ENTITY_RE.search(shown) else shown


# ------------------------------------------------------------- selectable text
class SelectableStatic(Static):
    """A Static whose Rich tables and syntax highlighting are rendered to plain styled text, so
    the details can be selected with the mouse and copied with ctrl+c (Textual can only select
    text, not Rich renderables). Re-rendered when the width changes."""

    _source: Any = None

    def update(self, content: Any = "", *, layout: bool = True) -> None:
        self._source = content
        super().update(self._as_text(content), layout=layout)

    def on_resize(self) -> None:
        if self._source is not None and not isinstance(self._source, (str, Text)):
            super().update(self._as_text(self._source))

    def _as_text(self, content: Any) -> Any:
        if isinstance(content, (str, Text)):
            return content
        from rich.console import Console

        width = self.content_size.width or max(20, self.app.size.width // 2)
        console = Console(width=width, color_system="truecolor", force_terminal=True,
                          legacy_windows=False, file=None)
        lines = console.render_lines(content, console.options.update_width(width), pad=False)
        text = Text(no_wrap=True, end="")
        for i, line in enumerate(lines):
            if i:
                text.append("\n")
            row = Text(end="")
            for segment in line:
                if not segment.control:
                    row.append(segment.text.rstrip("\n"), segment.style)
            row.rstrip()  # no padding spaces in what gets copied
            text.append_text(row)
        return text


# --------------------------------------------------------------------- queues
class QueueScreen(Screen):
    BINDINGS = [
        Binding("r", "refresh", "Refresh"),
        Binding("i", "toggle_internal", "Internal queues"),
        Binding("c", "consumers", "Consumers"),
        Binding("N", "send_new", "Send msg"),
        Binding("m", "management", "Management"),
        Binding("b", "backup", "Backup/restore"),
        Binding("/", "focus_filter", "Filter"),
        Binding("escape", "clear_filter", "Clear filter", show=False),
        Binding("p", "app.profiles", "Profiles"),
        Binding("q", "app.quit", "Afsluiten"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.queues: list[QueueInfo] = []
        self.show_internal = False

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(
            placeholder="/ filter: contains match on queue/address · multiple words = all must match · * = wildcard",
            id="filter",
        )
        yield DataTable(id="queues", cursor_type="row", zebra_stripes=False)
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#queues", DataTable)
        table.add_column("Queue", key="name")
        table.add_column("Address", key="address")
        table.add_column("Routing", key="routing")
        table.add_column("Messages", key="count")
        table.add_column("Consumers", key="consumers")
        table.focus()
        self.action_refresh()

    def on_screen_resume(self) -> None:
        self.action_refresh()

    @property
    def client(self) -> JolokiaClient:
        return self.app.client  # type: ignore[attr-defined]

    def set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def action_refresh(self) -> None:
        self.set_status("Loading queues…")
        self.load_queues()

    @work(thread=True, exclusive=True, group="queues")
    def load_queues(self) -> None:
        try:
            queues = self.client.list_queues()
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]Error:[/] {exc}")
            return
        self.app.call_from_thread(self._set_queues, queues)

    def _set_queues(self, queues: list[QueueInfo]) -> None:
        self.queues = queues
        self.render_table()

    def retheme(self) -> None:
        if self.queues:
            self.render_table()

    def render_table(self) -> None:
        table = self.query_one("#queues", DataTable)
        selected = None
        if table.row_count:
            try:
                selected = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
            except Exception:  # noqa: BLE001
                selected = None
        table.clear()
        patterns = filter_patterns(self.query_one("#filter", Input).value)
        shown = 0
        for idx, q in enumerate(self.queues):
            if q.internal and not self.show_internal:
                continue
            if not all(p.search(q.name) or p.search(q.address) for p in patterns):
                continue
            name, address = Text(q.name), Text(q.address)
            for p in patterns:
                name.highlight_regex(p, f"bold {tc('accent')}")
                address.highlight_regex(p, f"bold {tc('accent')}")
            count = Text(f"{q.message_count:,}", justify="right")
            if q.message_count:
                count.stylize(f"bold {tc('warning')}")
            table.add_row(
                name,
                address,
                q.routing_type,
                count,
                Text(str(q.consumer_count), justify="right"),
                key=str(idx),
            )
            shown += 1
        if selected is not None:
            try:
                table.move_cursor(row=table.get_row_index(selected))
            except Exception:  # noqa: BLE001
                pass
        table.border_title = f" queues[{shown}] "
        hidden = sum(1 for q in self.queues if q.internal) if not self.show_internal else 0
        extra = f"  ({hidden} internal hidden, press i)" if hidden else ""
        self.set_status(
            f"Broker [b]{self.client.broker}[/]  ·  {shown} of {len(self.queues)} queues{extra}"
            "  ·  Enter = open"
        )

    @on(Input.Changed, "#filter")
    def _filter_changed(self) -> None:
        self.render_table()

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self) -> None:
        self.query_one("#queues", DataTable).focus()

    def action_focus_filter(self) -> None:
        self.query_one("#filter", Input).focus()

    def action_clear_filter(self) -> None:
        self.query_one("#filter", Input).value = ""
        self.query_one("#queues", DataTable).focus()

    def action_toggle_internal(self) -> None:
        self.show_internal = not self.show_internal
        self.render_table()

    @on(DataTable.RowSelected, "#queues")
    def _open_queue(self, event: DataTable.RowSelected) -> None:
        queue = self.queues[int(event.row_key.value)]
        self.app.push_screen(MessagesScreen(queue))

    def selected_queue(self) -> QueueInfo | None:
        table = self.query_one("#queues", DataTable)
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return self.queues[int(key)]

    def action_consumers(self) -> None:
        queue = self.selected_queue()
        if queue:
            self.app.push_screen(ConsumersScreen(queue))

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "send_new":
            return self.app.allow_send  # type: ignore[attr-defined]
        if action == "management":
            return self.app.allow_manage  # type: ignore[attr-defined]
        return True

    def action_backup(self) -> None:
        self.app.push_screen(BackupScreen())

    def action_management(self) -> None:
        if self.app.allow_manage:  # type: ignore[attr-defined]
            queue = self.selected_queue()
            self.app.push_screen(ManagementScreen(select_address=queue.address if queue else None))

    def action_send_new(self) -> None:
        queue = self.selected_queue()
        if queue and self.app.allow_send:  # type: ignore[attr-defined]
            self.app.push_screen(SendScreen(queue, f"New message to '{queue.name}'"),
                                 lambda sent: sent and self.action_refresh())


# ------------------------------------------------------------------- messages
class MessagesScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("n,pagedown", "page(1)", "Next page"),
        Binding("p,pageup", "page(-1)", "Prev page"),
        Binding("g", "first_page", "First"),
        Binding("G", "last_page", "Last"),
        Binding("r", "refresh", "Refresh"),
        Binding("c", "copy_body", "Copy body"),
        Binding("e", "export_message", "Export body"),
        Binding("C", "consumers", "Consumers"),
        Binding("o", "toggle_order", "Order"),
        Binding("N", "send_new", "New msg"),
        Binding("R", "resend", "Resend"),
        Binding("D,delete", "delete_message", "Delete msg"),
        Binding("tab,shift+tab", "switch_pane", "Switch pane", show=False, priority=True),
        Binding("enter", "focus_table", "To table", show=False),
        Binding("q", "app.quit", "Quit"),
    ]

    def action_focus_table(self) -> None:
        # Enter in the detail pane: back to the table (Enter in the table goes to the detail pane).
        self.query_one("#messages", DataTable).focus()

    def action_switch_pane(self) -> None:
        # Tab behaves like Enter: toggle between table and detail pane.
        table = self.query_one("#messages", DataTable)
        (self.query_one("#detail-scroll") if table.has_focus else table).focus()

    def __init__(self, queue: QueueInfo) -> None:
        super().__init__()
        self.queue = queue
        self.page_no = 1
        self.total = queue.message_count
        self.messages: list[MessageInfo] = []
        self.newest_first = True

    @property
    def client(self) -> JolokiaClient:
        return self.app.client  # type: ignore[attr-defined]

    @property
    def page_size(self) -> int:
        return self.app.page_size  # type: ignore[attr-defined]

    @property
    def pages(self) -> int:
        return max(1, math.ceil(self.total / self.page_size))

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="main"):
            yield DataTable(id="messages", cursor_type="row", zebra_stripes=False)
            with VerticalScroll(id="detail-scroll"):
                yield SelectableStatic("", id="detail")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.title = f"Queue: {self.queue.name}"
        table = self.query_one("#messages", DataTable)
        table.add_column("#", key="nr")
        table.add_column("Message ID", key="id")
        table.add_column("Time", key="ts")
        table.add_column("Prio", key="prio")
        table.add_column("Type", key="type")
        table.add_column("Body", key="body")
        table.focus()
        self.action_refresh()

    def set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def update_status(self) -> None:
        self.set_status(
            f"[b]{self.queue.name}[/] ({self.queue.routing_type})  ·  page "
            f"{self.page_no}/{self.pages}  ·  {self.total} messages  ·  "
            f"{self.page_size} per page  ·  "
            f"{'newest' if self.newest_first else 'oldest'} first (o)  ·  "
            "[green]read-only browse[/]"
        )

    def action_refresh(self) -> None:
        self.set_status(f"Loading page {self.page_no}…")
        self.load_page()

    @work(thread=True, exclusive=True, group="browse")
    def load_page(self) -> None:
        size = self.page_size
        try:
            total = self.client.message_count(self.queue)
            pages = max(1, math.ceil(total / size))
            page = min(self.page_no, pages)
            if not self.newest_first:
                messages = self.client.browse(self.queue, page, size)
                positions = [(page - 1) * size + i + 1 for i in range(len(messages))]
            else:
                # Artemis always browses from the head (oldest first). Fetch the browse
                # pages covering the requested slice at the tail and reverse it.
                lo = max(0, total - page * size)
                hi = total - (page - 1) * size
                messages, positions = [], []
                if hi > lo:
                    first = lo // size + 1
                    last = (hi - 1) // size + 1
                    chunk: list[MessageInfo] = []
                    for bp in range(first, last + 1):
                        chunk += self.client.browse(self.queue, bp, size)
                    base = (first - 1) * size
                    chunk = chunk[lo - base : hi - base]
                    positions = [lo + i + 1 for i in range(len(chunk))]
                    messages, positions = chunk[::-1], positions[::-1]
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]Error:[/] {exc}")
            return
        self.app.call_from_thread(self._set_page, total, page, messages, positions)

    def _set_page(
        self, total: int, page: int, messages: list[MessageInfo], positions: list[int]
    ) -> None:
        self.total, self.page_no, self.messages = total, page, messages
        table = self.query_one("#messages", DataTable)
        table.clear()
        table.border_title = f" {self.queue.name}[{total}] "
        self.query_one("#detail-scroll").border_title = " message "
        for i, m in enumerate(messages):
            table.add_row(
                Text(str(positions[i]), justify="right"),
                str(m.message_id),
                fmt_ts(m.timestamp),
                str(m.priority),
                m.type_name,
                one_line(preview_body(m.body), 60),
                key=str(i),
            )
        if messages:
            table.move_cursor(row=0)
            self.show_detail(messages[0])
        else:
            self.query_one("#detail", SelectableStatic).update(
                Text("No messages on this page.", style="dim")
            )
        self.update_status()

    @on(DataTable.RowHighlighted, "#messages")
    def _highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key is None or event.row_key.value is None:
            return
        idx = int(event.row_key.value)
        if 0 <= idx < len(self.messages):
            self.show_detail(self.messages[idx])

    @on(DataTable.RowSelected, "#messages")
    def _selected(self) -> None:
        self.query_one("#detail-scroll").focus()

    def current(self) -> MessageInfo | None:
        table = self.query_one("#messages", DataTable)
        row = table.cursor_row
        if 0 <= row < len(self.messages):
            return self.messages[row]
        return None

    def retheme(self) -> None:
        m = self.current()
        if m:
            self.show_detail(m)

    def show_detail(self, m: MessageInfo) -> None:
        headers = Table.grid(padding=(0, 2))
        headers.add_column(style=f"bold {tc('primary')}", no_wrap=True)
        headers.add_column()
        nice = dict(m.headers)
        for key in ("timestamp", "expiration"):
            ms = to_epoch_ms(nice.get(key))
            if ms and not isinstance(nice[key], str):
                nice[key] = f"{nice[key]}  ({fmt_ts(ms)})"
        for k in sorted(nice):
            headers.add_row(k, str(nice[k]))

        props = Table.grid(padding=(0, 2))
        props.add_column(style=f"bold {tc('accent')}", no_wrap=True)
        props.add_column()
        for k in sorted(m.properties):
            props.add_row(k, str(m.properties[k]))

        text, lexer = pretty_body(display_body(m.body))
        parts: list = [Text(f"Body ({lexer})", style="bold underline")]
        if m.body_truncated:
            parts.append(
                Text(
                    "⚠ Body was truncated by Artemis. Increase the address setting "
                    "management-message-attribute-size-limit in broker.xml.",
                    style="bold yellow",
                )
            )
        parts.append(
            Syntax(text, lexer, word_wrap=True, theme=syntax_theme(), background_color="default")
            if text
            else Text("(empty)", style="dim")
        )
        for title, embedded, kind in embedded_parts(display_body(m.body)):
            parts += [
                Text(""),
                Text(title, style="bold underline"),
                Syntax(embedded, kind, word_wrap=True, theme=syntax_theme(),
                       background_color="default"),
            ]
        parts += [
            Text(""),
            Text("Properties", style="bold underline"),
            props if m.properties else Text("(none)", style="dim"),
            Text(""),
            Text("Headers", style="bold underline"),
            headers,
        ]
        self.query_one("#detail", SelectableStatic).update(Group(*parts))
        self.query_one("#detail-scroll", VerticalScroll).scroll_home(animate=False)

    def action_page(self, delta: int) -> None:
        new = min(max(1, self.page_no + delta), self.pages)
        if new != self.page_no:
            self.page_no = new
            self.action_refresh()

    def action_first_page(self) -> None:
        self.page_no = 1
        self.action_refresh()

    def action_last_page(self) -> None:
        self.page_no = self.pages
        self.action_refresh()

    def action_consumers(self) -> None:
        self.app.push_screen(ConsumersScreen(self.queue))

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action in ("send_new", "resend"):
            return self.app.allow_send  # type: ignore[attr-defined]
        if action == "delete_message":
            return self.app.allow_delete  # type: ignore[attr-defined]
        return True

    def action_delete_message(self) -> None:
        m = self.current()
        if not m or not self.app.allow_delete:  # type: ignore[attr-defined]
            return
        profile = self.app.profile_name  # type: ignore[attr-defined]
        prod = "[bold red]PRODUCTION[/]  " if is_prod(profile) else ""
        preview = escape(one_line(preview_body(m.body), 120)) or "(empty)"
        question = (
            f"{prod}[bold]Delete message {m.message_id}[/] from queue '{escape(self.queue.name)}' "
            f"on profile '{escape(str(profile))}'?\n\n[dim]{fmt_ts(m.timestamp)}[/]\n{preview}\n\n"
            "[bold yellow]This cannot be undone.[/]"
        )

        def confirmed(yes: bool | None) -> None:
            if yes:
                self.set_status(f"Deleting message {m.message_id}…")
                self.do_delete(m)

        self.app.push_screen(ConfirmScreen(question), confirmed)

    @work(thread=True, exclusive=True, group="delete")
    def do_delete(self, m: MessageInfo) -> None:
        try:
            removed = self.client.remove_message(self.queue, m.message_id)
        except (JolokiaError, ValueError) as exc:
            self.app.call_from_thread(self.set_status, f"[red]Delete failed:[/] {exc}")
            return
        self.app.call_from_thread(self._deleted, m, removed)

    def _deleted(self, m: MessageInfo, removed: bool) -> None:
        if removed:
            self.notify(f"Message {m.message_id} deleted from {self.queue.name}.")
        else:
            self.notify(f"Message {m.message_id} not found (already consumed?).", severity="warning")
        self.action_refresh()

    def _after_send(self, sent: bool | None) -> None:
        if sent:
            self.action_refresh()

    def action_send_new(self) -> None:
        if self.app.allow_send:  # type: ignore[attr-defined]
            self.app.push_screen(SendScreen(self.queue, f"New message to '{self.queue.name}'"),
                                 self._after_send)

    def action_resend(self) -> None:
        m = self.current()
        if not m or not self.app.allow_send:  # type: ignore[attr-defined]
            return
        props = user_properties(m.properties)
        notes = [f"Copied from message [b]{m.message_id}[/]. Artemis-internal properties "
                 "(_AMQ…) are not copied."]
        if m.type_name != "TEXT":
            notes.append(f"[yellow]Original is a {m.type_name} message; it will be sent as "
                         "TEXT.[/]")
        durable = m.durable is True or str(m.durable).lower() == "true"
        self.app.push_screen(
            SendScreen(self.queue, f"Resend message {m.message_id}", body=display_body(m.body),
                       properties=props, durable=durable, notes=notes, choose_queue=True),
            self._after_send,
        )

    def action_toggle_order(self) -> None:
        self.newest_first = not self.newest_first
        self.page_no = 1
        self.action_refresh()

    def action_copy_body(self) -> None:
        m = self.current()
        if m:
            self.app.copy_to_clipboard(display_body(m.body))
            self.notify("Body copied to clipboard")

    def action_export_message(self) -> None:
        """Export only the body, as-is, with an extension matching its content (.json/.xml/.txt)."""
        m = self.current()
        if not m:
            return
        out_dir = exports_dir()
        out_dir.mkdir(exist_ok=True)
        safe_q = "".join(c if c.isalnum() or c in "-_." else "_" for c in self.queue.name)
        body = display_body(m.body)  # entities decoded when the whole body was escaped
        _, kind = pretty_body(body)
        suffix = {"json": ".json", "xml": ".xml"}.get(kind, ".txt")
        path = out_dir / f"{safe_q}_{m.message_id}{suffix}"
        path.write_text(body, encoding="utf-8", newline="")
        note = "  [yellow](body was truncated by Artemis)[/]" if m.body_truncated else ""
        self.notify(f"Body exported: {path}{note}")


# ------------------------------------------------------------------ consumers
# (column title, possible keys in the Artemis response, is timestamp)
CONSUMER_COLUMNS = [
    ("ID", ("id", "consumerID"), False),
    ("Client ID", ("clientID",), False),
    ("User", ("validatedUser", "user"), False),
    ("Type", ("_kind",), False),
    ("Protocol", ("protocol",), False),
    ("Remote address", ("remoteAddress",), False),
    ("Since", ("creationTime",), True),
    ("In transit", ("messagesInTransit", "deliveringCount"), False),
    ("Delivered", ("messagesDelivered",), False),
    ("Acked", ("messagesAcknowledged",), False),
    ("Last delivered", ("lastDeliveredTime",), True),
    ("Filter", ("filter", "filterString"), False),
]


def consumer_value(row: dict, keys: tuple[str, ...], is_time: bool) -> str:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            value = row[key]
            if is_time:
                ms = to_epoch_ms(value)
                if ms and ms > 0:
                    return fmt_ts(ms)
                # zero/negative = "never"; anything unparseable is shown as-is
                return "" if ms is not None or str(value).strip() == "0" else str(value)
            return str(value)
    return ""


def describe_consumer(row: dict, queue: QueueInfo, flags: dict) -> dict[str, str]:
    """Derived info: what kind of consumer/subscription this is (not in the Artemis response)."""
    routing = str(flags.get("RoutingType") or queue.routing_type or "").upper()
    durable = flags.get("Durable")
    temporary = bool(flags.get("Temporary", False))
    if str(row.get("browseOnly", "")).lower() == "true":
        kind = "browser (browse only)"
    elif routing == "MULTICAST":
        kind = "non-durable subscription" if (temporary or durable is False) else "durable subscription"
    elif routing == "ANYCAST":
        kind = "queue consumer"
    else:
        kind = ""
    info = {"_kind": kind}
    if routing:
        info["Routing type"] = routing + {"MULTICAST": " (topic)", "ANYCAST": " (point-to-point)"}.get(routing, "")
    if durable is not None:
        info["Queue durable"] = "yes" if durable else "no"
    if flags:
        info["Queue temporary"] = "yes" if temporary else "no"
        max_c = flags.get("MaxConsumers")
        if max_c is not None:
            info["Max consumers"] = "unlimited" if max_c == -1 else str(max_c)
        if flags.get("Filter"):
            info["Queue filter"] = str(flags["Filter"])
    if kind.endswith("subscription") and "." in queue.name:
        client_id, _, sub = queue.name.partition(".")
        info["Subscription name"] = f"{sub}  (clientID {client_id})"
    return info


class ConsumersScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("r", "refresh", "Refresh"),
        Binding("tab,shift+tab", "switch_pane", "Switch pane", show=False, priority=True),
        Binding("enter", "switch_pane", "Switch pane", show=False, priority=True),
        Binding("q", "app.quit", "Quit"),
    ]

    def action_switch_pane(self) -> None:
        table = self.query_one("#consumers", DataTable)
        (self.query_one("#consumer-detail-scroll") if table.has_focus else table).focus()

    def __init__(self, queue: QueueInfo) -> None:
        super().__init__()
        self.queue = queue
        self.consumers: list[dict] = []

    @property
    def client(self) -> JolokiaClient:
        return self.app.client  # type: ignore[attr-defined]

    def compose(self) -> ComposeResult:
        yield Header()
        yield DataTable(id="consumers", cursor_type="row", zebra_stripes=False)
        with VerticalScroll(id="consumer-detail-scroll"):
            yield SelectableStatic("", id="consumer-detail")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.title = f"Consumers: {self.queue.name}"
        table = self.query_one("#consumers", DataTable)
        for title, _, _ in CONSUMER_COLUMNS:
            table.add_column(title)
        table.focus()
        self.action_refresh()

    def set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def action_refresh(self) -> None:
        self.set_status("Loading consumers…")
        self.load_consumers()

    @work(thread=True, exclusive=True, group="consumers")
    def load_consumers(self) -> None:
        try:
            consumers = self.client.list_consumers(self.queue)
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]Error:[/] {exc}")
            return
        try:
            flags = self.client.queue_flags(self.queue)
        except JolokiaError:
            flags = {}
        for row in consumers:
            row.update(describe_consumer(row, self.queue, flags))
        self.app.call_from_thread(self._set_consumers, consumers)

    def _set_consumers(self, consumers: list[dict]) -> None:
        self.consumers = consumers
        table = self.query_one("#consumers", DataTable)
        table.clear()
        table.border_title = f" consumers({self.queue.name})[{len(consumers)}] "
        self.query_one("#consumer-detail-scroll").border_title = " details "
        for i, row in enumerate(consumers):
            table.add_row(
                *(consumer_value(row, keys, t) for _, keys, t in CONSUMER_COLUMNS),
                key=str(i),
            )
        if consumers:
            table.move_cursor(row=0)
            self.show_detail(consumers[0])
        else:
            self.query_one("#consumer-detail", SelectableStatic).update(
                Text("No consumers on this queue.", style="dim")
            )
        self.set_status(
            f"[b]{self.queue.name}[/]  ·  {len(consumers)} consumer(s)  ·  r = refresh"
        )

    @on(DataTable.RowHighlighted, "#consumers")
    def _highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key is None or event.row_key.value is None:
            return
        idx = int(event.row_key.value)
        if 0 <= idx < len(self.consumers):
            self.show_detail(self.consumers[idx])

    def show_detail(self, row: dict) -> None:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style=f"bold {tc('primary')}", no_wrap=True)
        grid.add_column()
        derived = [k for k in row if k[:1].isupper()]
        if row.get("_kind"):
            grid.add_row("Kind", Text(row["_kind"], style="bold"))
        for key in derived:
            grid.add_row(key, str(row[key]))
        for key in sorted(k for k in row if k not in derived and k != "_kind"):
            value = row[key]
            if key.endswith("Time"):
                ms = to_epoch_ms(value)
                if ms and ms > 0 and not isinstance(value, str):
                    value = f"{value}  ({fmt_ts(ms)})"
            grid.add_row(key, str(value))
        self.query_one("#consumer-detail", SelectableStatic).update(grid)


# ------------------------------------------------------------------- sending
# Artemis-internal properties that must not be copied when resending (e.g. the
# duplicate-detection ID would make the broker drop the new message).
INTERNAL_PROP_PREFIXES = ("_AMQ", "__AMQ", "_HQ", "JMSX")
FILE_SUFFIXES = {".json", ".xml", ".txt"}


def exports_dir() -> Path:
    return config.PROGRAM_DIR / "exports"


def user_properties(props: dict) -> dict:
    return {k: v for k, v in props.items() if not str(k).startswith(INTERNAL_PROP_PREFIXES)}


class MessageFileTree(DirectoryTree):
    def filter_paths(self, paths):  # type: ignore[override]
        return [p for p in paths
                if not p.name.startswith(".")
                and (p.is_dir() or p.suffix.lower() in FILE_SUFFIXES)]


class FilePickerScreen(ModalScreen[Path | None]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, start: Path) -> None:
        super().__init__()
        self.start = start

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="picker"):
            yield Label("Load message from file (.json, .xml, .txt)", classes="dialog-title")
            yield Input(str(self.start), id="p-path",
                        placeholder="folder or file path, Enter = go there / load")
            yield MessageFileTree(self.start, id="p-tree")
            yield Label("Enter on a file = load  ·  Tab = switch field  ·  Esc = cancel",
                        classes="hint")

    def on_mount(self) -> None:
        self.query_one("#p-tree", DirectoryTree).focus()

    @on(DirectoryTree.FileSelected, "#p-tree")
    def _file(self, event: DirectoryTree.FileSelected) -> None:
        self.dismiss(Path(event.path))

    @on(DirectoryTree.DirectorySelected, "#p-tree")
    def _dir(self, event: DirectoryTree.DirectorySelected) -> None:
        self.query_one("#p-path", Input).value = str(event.path)

    @on(Input.Submitted, "#p-path")
    def _path(self, event: Input.Submitted) -> None:
        p = Path(event.value.strip().strip('"')).expanduser()
        if p.is_file():
            self.dismiss(p)
        elif p.is_dir():
            tree = self.query_one("#p-tree", DirectoryTree)
            tree.path = p
            tree.focus()
        else:
            self.notify(f"Not found: {p}", severity="error")

    def action_cancel(self) -> None:
        self.dismiss(None)


class SendScreen(ModalScreen[bool]):
    """Compose a TEXT message and send it to the queue (after confirmation)."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("f3,ctrl+o", "open_file", "Load file", priority=True),
        Binding("f2,ctrl+s", "send", "Send", priority=True),
    ]

    def __init__(self, queue: QueueInfo, title: str = "New message", body: str = "",
                 properties: dict | None = None, durable: bool = True,
                 notes: list[str] | None = None, choose_queue: bool = False) -> None:
        super().__init__()
        self.queue = queue
        self.choose_queue = choose_queue
        self.targets: dict[str, QueueInfo] = {queue.name: queue}
        self.dialog_title = title
        self.body = body
        self.properties = properties or {}
        self.durable = durable
        self.notes = notes or []

    @property
    def client(self) -> JolokiaClient:
        return self.app.client  # type: ignore[attr-defined]

    def target_text(self) -> Text:
        profile = self.app.profile_name  # type: ignore[attr-defined]
        return Text.assemble(("Queue ", "bold"), (self.queue.name, f"bold {tc('secondary')}"),
                             ("  ·  profile ", "bold"),
                             (str(profile), f"bold {tc('error')}" if is_prod(profile)
                              else f"bold {tc('secondary')}"))

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog", id="send-form"):
            yield Label(self.dialog_title, classes="dialog-title")
            yield Label(self.target_text(), id="s-target")
            if self.choose_queue:
                yield Label("Target queue")
                yield Select([(self.queue.name, self.queue.name)], value=self.queue.name,
                             allow_blank=False, id="s-queue")
            yield Label("Properties (JSON object; values are sent as strings)")
            yield TextArea(json.dumps(self.properties, indent=2, ensure_ascii=False,
                                      default=str) if self.properties else "{}",
                           id="s-props", soft_wrap=True)
            yield Label("Body (sent as a TEXT message)")
            yield TextArea(self.body, id="s-body", soft_wrap=True)
            yield Checkbox("Durable", value=self.durable, id="s-durable")
            yield Static("", id="send-status")
            with Horizontal(classes="buttons"):
                yield Button("Load file (F3)", id="open")
                yield Button("Send (F2)", id="send", variant="warning")
                yield Button("Cancel (esc)", id="cancel")

    def on_mount(self) -> None:
        self.show_notes(self.notes)
        self.query_one("#s-body", TextArea).focus()
        if self.choose_queue:
            self.load_targets()

    # -- target queue (resend)
    @work(thread=True, exclusive=True, group="targets")
    def load_targets(self) -> None:
        try:
            queues = self.client.list_queues()
        except JolokiaError as exc:
            self.app.call_from_thread(self.notify, f"Could not load queues: {exc}",
                                      severity="warning")
            return
        self.app.call_from_thread(self._targets_loaded, queues)

    def _targets_loaded(self, queues: list[QueueInfo]) -> None:
        current = self.queue.name
        self.targets = {q.name: q for q in queues if not q.internal or q.name == current}
        self.targets.setdefault(current, self.queue)
        select = self.query_one("#s-queue", Select)
        select.set_options(
            (f"{name}  ({q.routing_type}, {q.message_count:,} msgs)", name)
            for name, q in sorted(self.targets.items(), key=lambda kv: kv[0].lower()))
        select.value = current

    @on(Select.Changed, "#s-queue")
    def _target_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value in self.targets:
            self.queue = self.targets[event.value]
            self.query_one("#s-target", Label).update(self.target_text())

    def set_status(self, text: str) -> None:
        self.query_one("#send-status", Static).update(text)

    def show_notes(self, notes: list[str]) -> None:
        body = self.query_one("#s-body", TextArea).text
        if TRUNCATED_RE.search(body):
            notes = notes + ["[bold yellow]⚠ This body is truncated by Artemis. Load the full "
                             "message from a file (F3) or paste the full body before "
                             "sending.[/]"]
        self.set_status("\n".join(notes))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        {"open": self.action_open_file, "send": self.action_send,
         "cancel": self.action_cancel}[event.button.id]()

    def action_cancel(self) -> None:
        self.dismiss(False)

    # -- loading a file
    def action_open_file(self) -> None:
        app = self.app
        start = app.last_file_dir or (exports_dir() if exports_dir().is_dir()  # type: ignore[attr-defined]
                                      else config.PROGRAM_DIR)
        app.push_screen(FilePickerScreen(start), self._file_chosen)

    def _file_chosen(self, path: Path | None) -> None:
        if not path:
            return
        self.app.last_file_dir = path.parent  # type: ignore[attr-defined]
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            self.set_status(f"[red]Cannot read {path.name}: {exc}[/]")
            return
        notes = [f"Loaded [b]{path.name}[/]"]
        try:
            data = json.loads(text)
        except ValueError:
            data = None
            if path.suffix.lower() == ".json":
                notes.append("[yellow](not valid JSON — loaded as plain text)[/]")
        if isinstance(data, dict) and "body" in data and ("properties" in data or "headers" in data):
            # Older export format (headers + properties + body in one JSON file).
            props = user_properties(data.get("properties") or {})
            self.query_one("#s-props", TextArea).text = (
                json.dumps(props, indent=2, ensure_ascii=False, default=str) if props else "{}")
            body = data["body"] if isinstance(data["body"], str) else json.dumps(data["body"])
            notes[0] += " (exported message: properties + body)"
        else:
            body = text
        self.query_one("#s-body", TextArea).text = body
        self.show_notes(notes)

    # -- sending
    def collect(self) -> tuple[dict[str, str], str] | str:
        raw = self.query_one("#s-props", TextArea).text.strip() or "{}"
        try:
            props = json.loads(raw)
        except ValueError as exc:
            return f"Properties are not valid JSON: {exc}"
        if not isinstance(props, dict):
            return "Properties must be a JSON object, e.g. {\"key\": \"value\"}."
        props = {str(k): v if isinstance(v, str) else json.dumps(v) for k, v in props.items()}
        body = self.query_one("#s-body", TextArea).text
        if TRUNCATED_RE.search(body):
            return ("The body still looks truncated (ends with ', + N more'). "
                    "Load or paste the full body first.")
        return props, body

    def action_send(self) -> None:
        result = self.collect()
        if isinstance(result, str):
            self.set_status(f"[red]{result}[/]")
            return
        props, body = result
        durable = self.query_one("#s-durable", Checkbox).value
        profile = self.app.profile_name  # type: ignore[attr-defined]
        prod = "[bold red]PRODUCTION[/] " if is_prod(profile) else ""
        question = (f"{prod}Send this message ({len(body):,} chars) to queue "
                    f"'{self.queue.name}' on profile '{profile}'?")

        def confirmed(yes: bool | None) -> None:
            if yes:
                self.set_status("Sending…")
                self.do_send(props, body, durable)

        self.app.push_screen(ConfirmScreen(question), confirmed)

    @work(thread=True, exclusive=True, group="send")
    def do_send(self, props: dict[str, str], body: str, durable: bool) -> None:
        s = self.app.profile_settings  # type: ignore[attr-defined]
        try:
            result = self.client.send_message(self.queue, props, body, durable,
                                              s.get("user") or None, s.get("password") or None)
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]✘ Send failed: {exc}[/]")
            return
        self.app.call_from_thread(self._sent, result)

    def _sent(self, result: Any) -> None:
        msg_id = f" (id {result})" if result not in (None, "", True) else ""
        self.app.notify(f"Message sent to {self.queue.name}{msg_id}.")
        self.dismiss(True)


# ---------------------------------------------------------------- management
COPY_PREFIX = "copy_"


class AddressForm(ModalScreen[dict | None]):
    """New address, or a copy of one (optionally with its queues)."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("f2,ctrl+s", "save", "Save", priority=True),
    ]

    def __init__(self, taken: set[str], copy_of: dict | None = None) -> None:
        super().__init__()
        self.taken = taken
        self.copy_of = copy_of

    def compose(self) -> ComposeResult:
        src = self.copy_of
        routing = src["routing_types"] if src else ["ANYCAST"]
        with Vertical(classes="dialog", id="addr-form"):
            title = f"Copy address '{src['name']}'" if src else "New address"
            yield Label(escape(title), classes="dialog-title")
            yield Label("Address name")
            yield Input(f"{COPY_PREFIX}{src['name']}" if src else "", id="a-name",
                        placeholder="orders.in")
            yield Checkbox("ANYCAST (point-to-point: queues share the messages)",
                           value="ANYCAST" in routing, id="a-anycast")
            yield Checkbox("MULTICAST (publish/subscribe: every queue gets a copy)",
                           value="MULTICAST" in routing, id="a-multicast")
            if src:
                n = len(src["queues"])
                yield Checkbox(f"Also copy its {n} queue(s) (settings only, no messages)",
                               value=n > 0, id="a-copy-queues", disabled=n == 0)
                yield Label("Name prefix for the copied queues (queue names are unique on the "
                            "whole broker)", classes="spaced")
                yield Input(COPY_PREFIX, id="a-prefix")
            yield Static("", id="form-status")
            with Horizontal(classes="buttons"):
                yield Button("Save (F2)", id="save", variant="primary")
                yield Button("Cancel (esc)", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#a-name", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.action_save()
        else:
            self.action_cancel()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        status = self.query_one("#form-status", Static)
        name = self.query_one("#a-name", Input).value.strip()
        routing = [r for r, wid in (("ANYCAST", "#a-anycast"), ("MULTICAST", "#a-multicast"))
                   if self.query_one(wid, Checkbox).value]
        if not name:
            status.update("[red]Name is required.[/]")
            return
        if name in self.taken:
            status.update(f"[red]Address '{escape(name)}' already exists.[/]")
            return
        if not routing:
            status.update("[red]Choose at least one routing type.[/]")
            return
        result: dict[str, Any] = {"name": name, "routing_types": routing, "queues": []}
        if self.copy_of and self.query_one("#a-copy-queues", Checkbox).value:
            prefix = self.query_one("#a-prefix", Input).value.strip()
            result["queues"] = [(q, f"{prefix}{q}") for q in self.copy_of["queues"]]
        self.dismiss(result)


class QueueForm(ModalScreen[dict | None]):
    """New queue, or a copy of one (same settings, no messages)."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("f2,ctrl+s", "save", "Save", priority=True),
    ]

    def __init__(self, taken: dict[str, str], address: str = "", copy_of: QueueInfo | None = None,
                 settings: dict | None = None) -> None:
        super().__init__()
        self.taken = taken  # existing queue name -> its address
        self.address = address
        self.copy_of = copy_of
        self.settings = settings or {}

    def compose(self) -> ComposeResult:
        src, s = self.copy_of, self.settings
        multicast = bool(src and src.routing_type.upper() == "MULTICAST")
        max_consumers = s.get("max_consumers", -1)
        with Vertical(classes="dialog", id="queue-form"):
            title = f"Copy queue '{src.name}'" if src else "New queue"
            yield Label(escape(title), classes="dialog-title")
            yield Label("Queue name (unique on the whole broker, also across addresses)")
            yield Input(f"{COPY_PREFIX}{src.name}" if src else "", id="q-name",
                        placeholder="orders.in")
            yield Label("Address (created when it does not exist)")
            yield Input(src.address if src else self.address, id="q-address")
            yield Checkbox("Multicast (off = anycast)", value=multicast, id="q-multicast")
            yield Checkbox("Durable", value=bool(s.get("durable", True)), id="q-durable")
            yield Checkbox("Purge on no consumers",
                           value=bool(s.get("purge_on_no_consumers", False)), id="q-purge")
            yield Label("Filter (JMS selector, empty = none)", classes="spaced")
            yield Input(s.get("filter") or "", id="q-filter", placeholder="type = 'order'")
            yield Label("Max consumers (-1 = unlimited)")
            yield Input(str(max_consumers), id="q-max")
            if src:
                yield Label("Messages are not copied. Anycast queues on the same address "
                            "share messages; give the copy its own address to keep them apart.",
                            classes="hint")
            yield Static("", id="form-status")
            with Horizontal(classes="buttons"):
                yield Button("Save (F2)", id="save", variant="primary")
                yield Button("Cancel (esc)", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#q-name", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.action_save()
        else:
            self.action_cancel()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        status = self.query_one("#form-status", Static)
        name = self.query_one("#q-name", Input).value.strip()
        address = self.query_one("#q-address", Input).value.strip() or name
        if not name:
            status.update("[red]Queue name is required.[/]")
            return
        if name in self.taken:
            status.update(f"[red]Queue '{escape(name)}' already exists on address "
                          f"'{escape(self.taken[name])}'. Queue names are unique per broker, "
                          "also across addresses.[/]")
            return
        try:
            max_consumers = int(self.query_one("#q-max", Input).value.strip() or "-1")
        except ValueError:
            status.update("[red]Max consumers must be a number.[/]")
            return
        self.dismiss({
            "name": name,
            "address": address,
            "routing_type": "MULTICAST" if self.query_one("#q-multicast", Checkbox).value
            else "ANYCAST",
            "durable": self.query_one("#q-durable", Checkbox).value,
            "purge_on_no_consumers": self.query_one("#q-purge", Checkbox).value,
            "filter_string": self.query_one("#q-filter", Input).value.strip(),
            "max_consumers": max_consumers,
        })


class ManagementScreen(Screen):
    """Create, copy and delete addresses and queues."""

    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("a", "new_address", "New address"),
        Binding("n", "new_queue", "New queue"),
        Binding("c", "copy", "Copy"),
        Binding("D,delete", "delete", "Delete"),
        Binding("i", "toggle_internal", "Internal"),
        Binding("b", "backup", "Backup/restore"),
        Binding("x", "broker_config", "Broker config"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "app.quit", "Quit"),
    ]

    def action_broker_config(self) -> None:
        self.app.push_screen(BrokerConfigScreen())

    def action_backup(self) -> None:
        self._refresh_on_resume = True
        self.app.push_screen(BackupScreen())

    def __init__(self, select_address: str | None = None) -> None:
        super().__init__()
        self._refresh_on_resume = False  # set when leaving for backup/restore
        self.addresses: list[dict] = []
        self.queues: dict[str, QueueInfo] = {}
        self.show_internal = False
        self.select_key = f"a:{select_address}" if select_address else None

    def compose(self) -> ComposeResult:
        yield Header()
        yield DataTable(id="mgmt", cursor_type="row")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#mgmt", DataTable)
        table.add_column("Name", key="name")
        table.add_column("Kind", key="kind")
        table.add_column("Routing", key="routing")
        table.add_column("Messages", key="messages")
        table.add_column("Consumers", key="consumers")
        table.focus()
        self.action_refresh()

    def on_screen_resume(self) -> None:
        # Back from backup/restore: a restore may have changed the broker. Forms and confirm
        # dialogs don't need this; their changes refresh through _changed().
        if self._refresh_on_resume:
            self._refresh_on_resume = False
            self.action_refresh()

    @property
    def client(self) -> JolokiaClient:
        return self.app.client  # type: ignore[attr-defined]

    def prod_tag(self) -> str:
        return "[bold red]PRODUCTION[/]  " if is_prod(self.app.profile_name) else ""  # type: ignore[attr-defined]

    def set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def action_refresh(self) -> None:
        self.set_status("Loading addresses…")
        self.load()

    @work(thread=True, exclusive=True, group="mgmt")
    def load(self) -> None:
        try:
            addresses = self.client.list_addresses()
            queues = self.client.list_queues()
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]Error:[/] {exc}")
            return
        self.app.call_from_thread(self._loaded, addresses, queues)

    def _loaded(self, addresses: list[dict], queues: list[QueueInfo]) -> None:
        self.addresses = addresses
        self.queues = {q.name: q for q in queues}
        self.render_table()

    def retheme(self) -> None:
        if self.addresses:
            self.render_table()

    def render_table(self) -> None:
        table = self.query_one("#mgmt", DataTable)
        selected = self.select_key or self.selected_key()
        self.select_key = None
        table.clear()
        shown = 0
        for a in self.addresses:
            if a["internal"] and not self.show_internal:
                continue
            shown += 1
            count = Text(f"{a['messages']:,}", justify="right")
            if a["messages"]:
                count.stylize(f"bold {tc('warning')}")
            table.add_row(Text(a["name"], style=f"bold {tc('foreground')}"),
                          Text("address", style=tc("status-fg")), ",".join(a["routing_types"]),
                          count, "", key=f"a:{a['name']}")
            for qname in a["queues"]:
                q = self.queues.get(qname)
                qcount = Text(f"{q.message_count:,}" if q else "?", justify="right")
                if q and q.message_count:
                    qcount.stylize(f"bold {tc('warning')}")
                table.add_row(Text(f"  └ {qname}"), "queue", q.routing_type if q else "",
                              qcount, Text(str(q.consumer_count) if q else "", justify="right"),
                              key=f"q:{qname}")
        if selected:
            try:
                table.move_cursor(row=table.get_row_index(selected))
            except Exception:  # noqa: BLE001
                pass
        table.border_title = f" addresses[{shown}] "
        hidden = sum(1 for a in self.addresses if a["internal"]) if not self.show_internal else 0
        extra = f"  ({hidden} internal hidden, press i)" if hidden else ""
        self.set_status(f"Broker [b]{self.client.broker}[/]  ·  {shown} addresses, "
                        f"{len(self.queues)} queues{extra}")

    def selected_key(self) -> str | None:
        table = self.query_one("#mgmt", DataTable)
        if not table.row_count:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    def selected(self) -> tuple[str, Any] | tuple[None, None]:
        key = self.selected_key()
        if not key:
            return None, None
        kind, name = key.split(":", 1)
        if kind == "a":
            return "address", next((a for a in self.addresses if a["name"] == name), None)
        return "queue", self.queues.get(name)

    def action_toggle_internal(self) -> None:
        self.show_internal = not self.show_internal
        self.render_table()

    # ---- create / copy
    def _address_names(self) -> set[str]:
        return {a["name"] for a in self.addresses}

    def _queue_addresses(self) -> dict[str, str]:
        return {name: q.address for name, q in self.queues.items()}

    def action_new_address(self) -> None:
        self.app.push_screen(AddressForm(self._address_names()), self._create_address)

    def action_new_queue(self) -> None:
        kind, item = self.selected()
        address = ""
        if kind == "address" and item:
            address = item["name"]
        elif kind == "queue" and item:
            address = item.address
        self.app.push_screen(QueueForm(self._queue_addresses(), address=address), self._create_queue)

    def action_copy(self) -> None:
        kind, item = self.selected()
        if kind == "address" and item:
            self.app.push_screen(AddressForm(self._address_names(), copy_of=item),
                                 self._create_address)
        elif kind == "queue" and item:
            self.set_status(f"Reading settings of '{escape(item.name)}'…")
            self.load_queue_settings(item)

    @work(thread=True, exclusive=True, group="mgmt-settings")
    def load_queue_settings(self, q: QueueInfo) -> None:
        try:
            settings = self.client.queue_settings(q)
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]Error:[/] {exc}")
            return
        self.app.call_from_thread(
            self.app.push_screen, QueueForm(self._queue_addresses(), copy_of=q, settings=settings),
            self._create_queue)

    def _create_address(self, result: dict | None) -> None:
        if not result:
            return
        queues = result["queues"]
        clash = [new for _, new in queues if new in self.queues]
        if clash:
            used = ", ".join(f"{escape(n)} (on {escape(self.queues[n].address)})" for n in clash)
            self.notify(f"Queue name(s) already used: {used}. Queue names are unique per "
                        "broker, also across addresses; change the prefix.", severity="error")
            return
        extra = ""
        if queues:
            extra = "\nwith queue(s): " + ", ".join(escape(new) for _, new in queues)
        question = (f"{self.prod_tag()}[bold]Create address '{escape(result['name'])}'[/] "
                    f"({', '.join(result['routing_types'])}){extra}\n"
                    f"on profile '{escape(str(self.app.profile_name))}'?")  # type: ignore[attr-defined]
        self.app.push_screen(ConfirmScreen(question),
                             lambda yes: yes and self.do_create_address(result))

    @work(thread=True, exclusive=True, group="mgmt-change")
    def do_create_address(self, result: dict) -> None:
        name = result["name"]
        try:
            self.client.create_address(name, result["routing_types"])
            for old, new in result["queues"]:
                src = self.queues[old]
                s = self.client.queue_settings(src)
                self.client.create_queue(name, new, src.routing_type.upper(),
                                         durable=s["durable"], filter_string=s["filter"],
                                         max_consumers=s["max_consumers"],
                                         purge_on_no_consumers=s["purge_on_no_consumers"],
                                         auto_create_address=False)
        except JolokiaError as exc:
            self.app.call_from_thread(self._changed, f"Create address failed: {exc}", True,
                                      f"a:{name}")
            return
        self.app.call_from_thread(self._changed, f"Address '{name}' created.", False,
                                  f"a:{name}")

    def _create_queue(self, result: dict | None) -> None:
        if not result:
            return
        new_addr = "" if result["address"] in self._address_names() else \
            "\n[yellow]The address does not exist yet and will be created.[/]"
        filt = f", filter {escape(result['filter_string'])}" if result["filter_string"] else ""
        question = (
            f"{self.prod_tag()}[bold]Create queue '{escape(result['name'])}'[/] on address "
            f"'{escape(result['address'])}'\n({result['routing_type']}, "
            f"{'durable' if result['durable'] else 'non-durable'}, max consumers "
            f"{result['max_consumers']}{filt})\n"
            f"on profile '{escape(str(self.app.profile_name))}'?{new_addr}")  # type: ignore[attr-defined]
        self.app.push_screen(ConfirmScreen(question),
                             lambda yes: yes and self.do_create_queue(result))

    @work(thread=True, exclusive=True, group="mgmt-change")
    def do_create_queue(self, r: dict) -> None:
        try:
            self.client.create_queue(r["address"], r["name"], r["routing_type"],
                                     durable=r["durable"], filter_string=r["filter_string"],
                                     max_consumers=r["max_consumers"],
                                     purge_on_no_consumers=r["purge_on_no_consumers"],
                                     auto_create_address=True)
        except JolokiaError as exc:
            self.app.call_from_thread(self._changed, f"Create queue failed: {exc}", True)
            return
        self.app.call_from_thread(self._changed, f"Queue '{r['name']}' created.", False,
                                  f"q:{r['name']}")

    # ---- delete
    def action_delete(self) -> None:
        kind, item = self.selected()
        profile = escape(str(self.app.profile_name))  # type: ignore[attr-defined]
        if kind == "address" and item:
            n = len(item["queues"])
            warn = ""
            if n:
                warn = (f"\n\n[bold yellow]This also deletes its {n} queue(s) and "
                        f"{item['messages']:,} message(s):[/]\n"
                        + ", ".join(escape(q) for q in item["queues"]))
            question = (f"{self.prod_tag()}[bold]Delete address '{escape(item['name'])}'[/] "
                        f"on profile '{profile}'?{warn}\n\n[bold yellow]This cannot be undone.[/]")
            self.app.push_screen(ConfirmScreen(question),
                                 lambda yes: yes and self.do_delete_address(item["name"], n > 0))
        elif kind == "queue" and item:
            warn = ""
            if item.message_count or item.consumer_count:
                warn = (f"\n\n[bold yellow]It holds {item.message_count:,} message(s) and has "
                        f"{item.consumer_count} consumer(s); consumers are disconnected.[/]")
            question = (f"{self.prod_tag()}[bold]Delete queue '{escape(item.name)}'[/] "
                        f"(address '{escape(item.address)}') on profile '{profile}'?{warn}"
                        "\n\n[bold yellow]This cannot be undone.[/]")
            self.app.push_screen(ConfirmScreen(question),
                                 lambda yes: yes and self.do_delete_queue(item.name))

    @work(thread=True, exclusive=True, group="mgmt-change")
    def do_delete_address(self, name: str, force: bool) -> None:
        try:
            self.client.delete_address(name, force)
        except JolokiaError as exc:
            self.app.call_from_thread(self._changed, f"Delete address failed: {exc}", True)
            return
        self.app.call_from_thread(self._changed, f"Address '{name}' deleted.", False)

    @work(thread=True, exclusive=True, group="mgmt-change")
    def do_delete_queue(self, name: str) -> None:
        try:
            self.client.destroy_queue(name, True)
        except JolokiaError as exc:
            self.app.call_from_thread(self._changed, f"Delete queue failed: {exc}", True)
            return
        self.app.call_from_thread(self._changed, f"Queue '{name}' deleted.", False)

    def _changed(self, message: str, error: bool, select: str | None = None) -> None:
        self.notify(message, severity="error" if error else "information",
                    timeout=10 if error else 5)
        if select:
            self.select_key = select
        self.action_refresh()


# -------------------------------------------------------------------- profiles
# ----------------------------------------------------------------- easter egg
# On the profile screen, press space twice while the scanner light is at the end of the author
# name (the last letters of "Rodijnen"): a heart builds up like a skeleton loader and beats.
EGG_STEP = 0.08       # seconds per animation frame
# The loop: shimmering dots in the shape of the heart, the heart dissolving into view, beating,
# and dissolving away again (seconds per phase).
EGG_PHASES = (("skeleton", 1.6), ("reveal", 1.6), ("beat", 4.0), ("fade", 1.2))
EGG_SECONDS = 15.0    # closes earlier with space or Esc
EGG_END_LETTERS = 2   # the light must be on one of the last N+1 letters of the name
EGG_DOUBLE = 0.5      # max seconds between the two spaces
# Bouncing letters under the heart: each letter jumps on its own, one after the other.
BOUNCE_NAME = "Christian van Rodijnen"
BOUNCE_HEIGHT = 4     # rows a letter jumps up
BOUNCE_PERIOD = 1.2   # seconds per jump
BOUNCE_LAG = 0.06     # seconds between neighbouring letters
BOUNCE_COLOURS = ("#FF5F87", "#FFAF5F", "#FFFF5F", "#5FFF87", "#5FD7FF", "#AF87FF")

# Typewriter with a blinking block cursor behind the name (after ascii-magic "blinking-cursor"):
# wait, type letter by letter, hold, erase letter by letter, short gap - and again.
FAME_TEXT = "A Name to Remember"
FAME_WAIT = 0.6       # seconds before typing starts
FAME_TYPE = 0.12      # seconds per typed letter
FAME_HOLD = 1.8       # seconds the full text stays
FAME_ERASE = 0.05     # seconds per erased letter
FAME_GAP = 0.3        # seconds empty before the next round
FAME_BLINK = 1.06     # cursor blink period (on half, off half) while not typing


def fame_frame(t: float) -> tuple[int, bool]:
    """(letters shown, cursor visible) at time t seconds."""
    n = len(FAME_TEXT)
    typing, erasing = n * FAME_TYPE, n * FAME_ERASE
    lt = t % (FAME_WAIT + typing + FAME_HOLD + erasing + FAME_GAP)
    blink_on = (t % FAME_BLINK) < FAME_BLINK / 2
    if lt < FAME_WAIT:
        return 0, blink_on
    lt -= FAME_WAIT
    if lt < typing:
        return min(n, int(lt / FAME_TYPE) + 1), True    # solid cursor while typing
    lt -= typing
    if lt < FAME_HOLD:
        return n, blink_on
    lt -= FAME_HOLD
    if lt < erasing:
        return max(0, n - int(lt / FAME_ERASE) - 1), True
    return 0, blink_on
HEART_BIG = """
   ♥♥♥♥♥♥       ♥♥♥♥♥♥
 ♥♥♥♥♥♥♥♥♥♥   ♥♥♥♥♥♥♥♥♥♥
♥♥♥♥♥♥♥♥♥♥♥♥♥ ♥♥♥♥♥♥♥♥♥♥♥♥♥
♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥
♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥
 ♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥
   ♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥
     ♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥♥
       ♥♥♥♥♥♥♥♥♥♥♥♥♥
         ♥♥♥♥♥♥♥♥♥
           ♥♥♥♥♥
             ♥
""".strip("\n").splitlines()
# ----------------------------------------------------------- backup / restore
BACKUP_FORMAT = "artemis-browser-backup-v1"
IGNORED_TAG = "ignored (already exists)"


def validate_backup(data: Any) -> dict:
    """Check the structure of a backup file (it may be copied or edited by hand).

    Raises ValueError with a readable reason; returns the data with normalised fields."""
    if not isinstance(data, dict) or data.get("format") != BACKUP_FORMAT:
        raise ValueError("not an Artemis Browser backup file")
    addresses = data.get("addresses")
    if not isinstance(addresses, list):
        raise ValueError("'addresses' is missing or not a list")
    for i, a in enumerate(addresses, 1):
        if not isinstance(a, dict) or not isinstance(a.get("name"), str) or not a["name"]:
            raise ValueError(f"address #{i} has no name")
        types = a.get("routing_types") or []
        if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
            raise ValueError(f"address {a['name']}: 'routing_types' must be a list of text")
        a["routing_types"] = [t.upper() for t in types]
        queues = a.get("queues") or []
        if not isinstance(queues, list):
            raise ValueError(f"address {a['name']}: 'queues' must be a list")
        for j, q in enumerate(queues, 1):
            if not isinstance(q, dict) or not isinstance(q.get("name"), str) or not q["name"]:
                raise ValueError(f"address {a['name']}: queue #{j} has no name")
            try:
                int(q.get("max_consumers", -1))
            except (TypeError, ValueError):
                raise ValueError(f"queue {q['name']}: 'max_consumers' must be a number") from None
            if q.get("filter") is not None and not isinstance(q["filter"], str):
                raise ValueError(f"queue {q['name']}: 'filter' must be text")
        a["queues"] = queues
    return data


def backups_dir() -> Path:
    return config.PROGRAM_DIR / "backups"


def prod_tag() -> str:
    from textual._context import active_app

    try:
        profile = active_app.get().profile_name  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return ""
    return "[bold red]PRODUCTION[/]  " if is_prod(profile) else ""


class BrokerConfigScreen(Screen):
    """Read-only view of the active broker configuration (what broker.xml resulted in).

    Artemis does not expose the file itself over Jolokia, so this lists the broker MBean
    attributes (journal, acceptors, limits, ...) and the default address settings."""

    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("r", "refresh", "Refresh"),
        Binding("/,ctrl+f,f4", "focus_search", "Search", priority=True),
        Binding("n,f3", "find_next", "Next match"),
        Binding("N,shift+f3", "find_prev", "Previous match"),
        Binding("q", "app.quit", "Quit"),
    ]
    HELP = "Search: type in the box, matches are selected as you type; Enter jumps to the next match."

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="/ or Ctrl+F search: text in the configuration · Enter = next match · "
                    "n / N = next / previous", id="bc-search")
        yield TextArea("", id="broker-config", read_only=True, soft_wrap=False)
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "Broker configuration"
        self.query_one("#broker-config", TextArea).focus()
        self.action_refresh()

    @property
    def client(self) -> JolokiaClient:
        return self.app.client  # type: ignore[attr-defined]

    def action_refresh(self) -> None:
        self.query_one("#status", Static).update("Loading broker configuration…")
        self.load()

    @work(thread=True, exclusive=True, group="brokercfg")
    def load(self) -> None:
        try:
            cfg = self.client.broker_config()
        except JolokiaError as exc:
            self.app.call_from_thread(self.query_one("#status", Static).update,
                                      f"[red]Error:[/] {exc}")
            return
        self.app.call_from_thread(self._loaded, cfg)

    def action_focus_search(self) -> None:
        box = self.query_one("#bc-search", Input)
        box.focus()
        box.select_all()

    def action_back(self) -> None:
        if self.query_one("#bc-search", Input).has_focus:
            self.query_one("#broker-config", TextArea).focus()
        else:
            self.app.pop_screen()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "bc-search":
            self._find(1)
            self.query_one("#broker-config", TextArea).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "bc-search":
            self._find(1, from_start=True)

    def action_find_next(self) -> None:
        self._find(1)

    def action_find_prev(self) -> None:
        self._find(-1)

    def _find(self, step: int, from_start: bool = False) -> None:
        """Select the next/previous case-insensitive match (wraps around)."""
        needle = self.query_one("#bc-search", Input).value.lower()
        area = self.query_one("#broker-config", TextArea)
        status = self.query_one("#status", Static)
        if not needle:
            return
        text = area.text.lower()
        starts, pos = [], 0
        for ln in text.split("\n"):
            starts.append(pos)
            pos += len(ln) + 1
        sel = area.selection
        row, col = sel.start if (from_start or step < 0) else sel.end
        cur = starts[min(row, len(starts) - 1)] + col
        if step > 0:
            idx = text.find(needle, cur)
        else:
            idx = text.rfind(needle, 0, cur)
        wrapped = idx < 0
        if wrapped:
            idx = text.find(needle) if step > 0 else text.rfind(needle)
        if idx < 0:
            status.update(f"[red]Not found:[/] {needle}")
            return

        def loc(offset: int) -> tuple[int, int]:
            r = max(i for i, st in enumerate(starts) if st <= offset)
            return r, offset - starts[r]

        area.selection = TASelection(loc(idx), loc(idx + len(needle)))
        area.scroll_cursor_visible()
        status.update(f"'{needle}': {text.count(needle)} matches" + (" (wrapped)" if wrapped else ""))

    @staticmethod
    def _fmt(value: Any) -> str:
        if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if isinstance(value, (dict, list)):
            return json.dumps(value, indent=2, ensure_ascii=False, default=str)
        return str(value)

    def _loaded(self, cfg: dict[str, Any]) -> None:
        lines = []
        for key in sorted(cfg, key=str.lower):
            text = self._fmt(cfg[key])
            if "\n" in text:
                lines.append(f"{key}:\n    " + text.replace("\n", "\n    "))
            else:
                lines.append(f"{key}: {text}")
        self.query_one("#broker-config", TextArea).text = "\n".join(lines)
        self.query_one("#status", Static).update(
            f"{len(cfg)} settings from the broker MBean (read-only; broker.xml itself is not "
            "exposed by Artemis)")


class BackupScreen(Screen):
    """Backup (export) and restore (import) of address and queue *definitions* - no messages.

    Export only reads from the broker and works for every profile. Restore creates the missing
    addresses/queues, skips the ones that already exist, and needs 'allow management'."""

    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("1", "show_tab('tab-export')", "Backup tab"),
        Binding("2", "show_tab('tab-import')", "Restore tab"),
        Binding("a", "select_all", "All"),
        Binding("n", "select_none", "None"),
        Binding("i", "toggle_internal", "Internal"),
        Binding("e", "export", "Export"),
        Binding("R", "restore", "Restore"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self, tab: str = "export") -> None:
        super().__init__()
        self.initial_tab = f"tab-{tab}"
        self.addresses: list[dict] = []           # from the broker
        self.qdefs: dict[str, dict] = {}          # broker queues by name
        self.backup: dict | None = None           # loaded backup file
        self.backup_path: Path | None = None
        self.show_internal = False
        self._export_sel: set[str] | None = None  # remembered selection when re-listing
        self._loaded_once = False

    @property
    def client(self) -> JolokiaClient:
        return self.app.client  # type: ignore[attr-defined]

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(id="backup-tabs", initial=self.initial_tab):
            with TabPane("1 Backup (export)", id="tab-export"):
                with Horizontal(classes="backup-main"):
                    yield SelectionList[str](id="export-list", classes="backup-list")
                    with VerticalScroll(classes="backup-side"):
                        yield Static("", id="export-info")
            with TabPane("2 Restore (import)", id="tab-import"):
                yield Select[str]([], prompt="Choose a backup file…", id="import-file")
                with Horizontal(classes="backup-main"):
                    yield SelectionList[str](id="import-list", classes="backup-list")
                    with VerticalScroll(classes="backup-side"):
                        yield Static("", id="import-info")
        yield Static("", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "Backup / restore: addresses and queues"
        self.query_one("#export-list").border_title = " export: select what to back up "
        self.query_one("#import-list").border_title = " import: select what to restore "
        # Tab only visits what you work with, top to bottom: (backup file →) list. The tab
        # headers are switched with 1/2 and the info panels are read-only.
        for widget in (*self.query(".backup-side"), *self.query(Tabs)):
            widget.can_focus = False
        self.refresh_files()
        self.action_refresh()

    def set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def active_tab(self) -> str:
        return self.query_one("#backup-tabs", TabbedContent).active

    def active_list(self) -> SelectionList:
        tab = "export" if self.active_tab() == "tab-export" else "import"
        return self.query_one(f"#{tab}-list", SelectionList)

    def action_show_tab(self, tab: str) -> None:
        self.query_one("#backup-tabs", TabbedContent).active = tab

    @on(TabbedContent.TabActivated)
    def _tab_changed(self) -> None:
        self.refresh_bindings()
        if self.active_tab() == "tab-import" and not self.backup:
            self.query_one("#import-file", Select).focus()  # choose a file first
        else:
            self.active_list().focus()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "export":
            return self.active_tab() == "tab-export"
        if action == "restore":
            if self.active_tab() != "tab-import":
                return False
            return True if self.app.allow_manage else None  # type: ignore[attr-defined]
        return True

    # ---- loading the broker state (needed for export, and for "exists" on import)
    def action_refresh(self) -> None:
        self.set_status("Loading addresses and queues…")
        self.load_broker()

    @work(thread=True, exclusive=True, group="backup-load")
    def load_broker(self) -> None:
        try:
            addresses = self.client.list_addresses()
            qdefs = self.client.queue_definitions()
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]Error:[/] {exc}")
            return
        self.app.call_from_thread(self._broker_loaded, addresses, qdefs)

    def _broker_loaded(self, addresses: list[dict], qdefs: dict[str, dict]) -> None:
        self.addresses, self.qdefs = addresses, qdefs
        self.populate_export()
        self.populate_import()
        self.set_status(f"Broker [b]{self.client.broker}[/]  ·  {len(addresses)} addresses, "
                        f"{len(qdefs)} queues  ·  space = (de)select  ·  "
                        f"backups folder: {backups_dir()}")
        if not self._loaded_once:
            self._loaded_once = True
            self.active_list().focus()

    def retheme(self) -> None:
        if self._loaded_once:
            self.populate_export()
            self.populate_import()

    # ---- list helpers
    def _queue_label(self, q: dict, note: str = "") -> Text:
        text = Text(f"  └ {q['name']}  ")
        details = [q.get("routing_type", "")]
        if q.get("filter"):
            details.append(f"filter {q['filter']}")
        if not q.get("durable", True):
            details.append("non-durable")
        if q.get("max_consumers", -1) not in (-1, None):
            details.append(f"max {q['max_consumers']} consumers")
        text.append(", ".join(d for d in details if d), style="dim")
        if note:
            text.append(f"  {note}", style=f"italic {tc('warning')}")
        return text

    def _address_label(self, name: str, routing_types: list[str], note: str = "") -> Text:
        text = Text(name, style=f"bold {tc('secondary')}")
        text.append(f"  {','.join(routing_types)}", style="dim")
        if note:
            text.append(f"  {note}", style=f"italic {tc('warning')}")
        return text

    @staticmethod
    def _fill(sl: SelectionList, items: list[Selection]) -> None:
        highlighted = sl.highlighted
        sl.clear_options()
        sl.add_options(items)
        if items:
            sl.highlighted = min(highlighted or 0, len(items) - 1)

    def _cascade(self, sl: SelectionList, value: str, children: dict[str, list[str]],
                 parent: dict[str, str]) -> None:
        """Toggling an address (de)selects its queues; selecting a queue selects its address."""
        on = value in sl.selected
        if value.startswith("a:"):
            for child in children.get(value, []):
                try:
                    sl.select(child) if on else sl.deselect(child)
                except Exception:  # noqa: BLE001 - option hidden or disabled
                    pass
        elif on and value in parent:
            try:
                sl.select(parent[value])
            except Exception:  # noqa: BLE001
                pass

    def action_select_all(self) -> None:
        self.active_list().select_all()
        if self.active_tab() == "tab-import":
            self._drop_existing()

    def action_select_none(self) -> None:
        self.active_list().deselect_all()

    def action_toggle_internal(self) -> None:
        self.show_internal = not self.show_internal
        self.populate_export()
        self.populate_import()

    # ---- export
    def populate_export(self) -> None:
        sl = self.query_one("#export-list", SelectionList)
        if self._loaded_once or sl.option_count:
            self._export_sel = set(sl.selected)
        items: list[Selection] = []
        self._export_children: dict[str, list[str]] = {}
        self._export_parent: dict[str, str] = {}
        for a in self.addresses:
            if a["internal"] and not self.show_internal:
                continue
            aval = f"a:{a['name']}"
            default = not a["internal"] and not a["temporary"]
            state = default if self._export_sel is None else aval in self._export_sel
            note = "temporary" if a["temporary"] else ("internal" if a["internal"] else "")
            items.append(Selection(Content.from_rich_text(
                self._address_label(a["name"], a["routing_types"], note)), aval, state))
            for qn in a["queues"]:
                q = self.qdefs.get(qn)
                if not q:
                    continue
                qval = f"q:{qn}"
                qdefault = default and not q["temporary"]
                qstate = qdefault if self._export_sel is None else qval in self._export_sel
                items.append(Selection(Content.from_rich_text(self._queue_label(
                    q, "temporary" if q["temporary"] else "")), qval, qstate))
                self._export_children.setdefault(aval, []).append(qval)
                self._export_parent[qval] = aval
        self._fill(sl, items)
        self.update_export_info()

    @on(SelectionList.SelectionToggled, "#export-list")
    def _export_toggled(self, event: SelectionList.SelectionToggled) -> None:
        self._cascade(event.selection_list, event.selection.value,
                      self._export_children, self._export_parent)

    @on(SelectionList.SelectedChanged, "#export-list")
    def _export_changed(self) -> None:
        self.update_export_info()

    def export_selection(self) -> list[dict]:
        sel = set(self.query_one("#export-list", SelectionList).selected)
        out = []
        for a in self.addresses:
            queues = [
                {k: self.qdefs[qn][k] for k in ("name", "routing_type", "filter", "durable",
                                                "max_consumers", "purge_on_no_consumers")}
                for qn in a["queues"] if f"q:{qn}" in sel and qn in self.qdefs
            ]
            if f"a:{a['name']}" in sel or queues:
                out.append({"name": a["name"], "routing_types": a["routing_types"],
                            "internal": a["internal"], "queues": queues})
        return out

    def update_export_info(self) -> None:
        chosen = self.export_selection()
        nq = sum(len(a["queues"]) for a in chosen)
        info = Text()
        info.append("Backup of definitions only\n", style="bold underline")
        info.append("Addresses, routing types and queues with their filter, durable, max "
                    "consumers and purge-on-no-consumers. Messages are not included.\n\n")
        info.append(f"Selected: {len(chosen)} addresses, {nq} queues\n\n", style="bold")
        info.append("space toggle · a all · n none · i internal · e export\n\n", style="dim")
        info.append(f"Written to {backups_dir() / '<profile>_<date-time>.json'}", style="dim")
        self.query_one("#export-info", Static).update(info)

    def action_export(self) -> None:
        chosen = self.export_selection()
        if not chosen:
            self.notify("Nothing selected.", severity="warning")
            return
        profile = str(self.app.profile_name or "broker")  # type: ignore[attr-defined]
        data = {
            "format": BACKUP_FORMAT,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "addresses": chosen,
        }
        out_dir = backups_dir()
        try:
            out_dir.mkdir(exist_ok=True)
            safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in profile)
            path = out_dir / f"{safe}_{datetime.now():%Y%m%d-%H%M%S}.json"
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            self.notify(f"Export failed: {exc}", severity="error")
            return
        nq = sum(len(a["queues"]) for a in chosen)
        self.notify(f"Backup written: {path}  ({len(chosen)} addresses, {nq} queues)")
        self.refresh_files()

    # ---- import
    def refresh_files(self) -> None:
        files = sorted(backups_dir().glob("*.json"), key=lambda p: p.stat().st_mtime,
                       reverse=True) if backups_dir().is_dir() else []
        select = self.query_one("#import-file", Select)
        current = select.value
        select.set_options([(f.name, str(f)) for f in files])
        if isinstance(current, str) and any(str(f) == current for f in files):
            select.value = current

    @on(Select.Changed, "#import-file")
    def _file_chosen(self, event: Select.Changed) -> None:
        # refresh_files() (after an export) resets the options and puts the value back, which
        # posts Changed events that are stale by the time they arrive: ignore those, and don't
        # re-read the file that is already loaded.
        if event.value != event.select.value:
            return
        if isinstance(event.value, str) and self.backup_path == Path(event.value):
            return
        if not isinstance(event.value, str):
            self.backup, self.backup_path = None, None
        else:
            path = Path(event.value)
            try:
                data = validate_backup(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                self.backup, self.backup_path = None, None
                self.notify(f"Cannot read {path.name}: {exc}", severity="error")
            else:
                self.backup, self.backup_path = data, path
        self.populate_import()
        if self.active_tab() == "tab-import":
            self.query_one("#import-list", SelectionList).focus()

    def _existing(self) -> tuple[set[str], set[str]]:
        return {a["name"] for a in self.addresses}, set(self.qdefs)

    def _queue_status(self, address: str, queue: str) -> str:
        """Why a queue from the backup can't be restored here ("" = it can).

        Queue names are unique per broker in Artemis, whatever the address: a queue whose name
        already exists - on this address or on another one - can't be created and is ignored.
        A missing queue on an existing address is restored (a missing address is created first)."""
        q = self.qdefs.get(queue)
        if q is None:
            return ""
        if q.get("address") == address:
            return IGNORED_TAG
        return f"ignored (name already used on address {q.get('address', '?')})"

    def populate_import(self) -> None:
        sl = self.query_one("#import-list", SelectionList)
        items: list[Selection] = []
        self._import_children: dict[str, list[str]] = {}
        self._import_parent: dict[str, str] = {}
        self._import_existing: set[str] = set()   # shown and tagged, but never selectable
        addr_names, _ = self._existing()
        for a in (self.backup or {}).get("addresses", []):
            if a.get("internal") and not self.show_internal:
                continue
            aval = f"a:{a['name']}"
            exists = a["name"] in addr_names
            if exists:
                self._import_existing.add(aval)
            items.append(Selection(Content.from_rich_text(self._address_label(
                a["name"], a.get("routing_types", []), IGNORED_TAG if exists else "")),
                aval, not exists))
            for q in a.get("queues", []):
                qval = f"q:{q['name']}"
                status = self._queue_status(a["name"], q["name"])
                if status:
                    self._import_existing.add(qval)
                items.append(Selection(Content.from_rich_text(self._queue_label(
                    q, status)), qval, not status))
                self._import_children.setdefault(aval, []).append(qval)
                self._import_parent[qval] = aval
        self._fill(sl, items)
        self.update_import_info()

    @on(SelectionList.SelectionToggled, "#import-list")
    def _import_toggled(self, event: SelectionList.SelectionToggled) -> None:
        value = event.selection.value
        sl = event.selection_list
        if value in self._import_existing:
            sl.deselect(value)
            missing = [c for c in self._import_children.get(value, [])
                       if c not in self._import_existing]
            if not missing:  # an existing queue, or an address whose queues all exist
                self.notify(f"{value[2:]} already exists on this broker and is ignored.",
                            severity="warning")
                return
            # Existing address: toggle its missing queues; the address itself stays ignored.
            selected = set(sl.selected)
            turn_on = not any(c in selected for c in missing)
            for c in missing:
                sl.select(c) if turn_on else sl.deselect(c)
            return
        self._cascade(sl, value, self._import_children, self._import_parent)
        self._drop_existing()

    def _drop_existing(self) -> None:
        """Existing items stay visible (tagged) but are never selected."""
        sl = self.query_one("#import-list", SelectionList)
        for value in self._import_existing & set(sl.selected):
            sl.deselect(value)

    @on(SelectionList.SelectedChanged, "#import-list")
    def _import_changed(self) -> None:
        self.update_import_info()

    def restore_plan(self) -> tuple[list[dict], list[tuple[str, dict]]]:
        """(addresses to create, [(address, queue) to create]) - existing ones left out."""
        sel = set(self.query_one("#import-list", SelectionList).selected)
        addr_names, _ = self._existing()
        addresses, queues = [], []
        for a in (self.backup or {}).get("addresses", []):
            wanted = [q for q in a.get("queues", [])
                      if f"q:{q['name']}" in sel and not self._queue_status(a["name"], q["name"])]
            if a["name"] not in addr_names and (f"a:{a['name']}" in sel or wanted):
                addresses.append(a)
            queues += [(a["name"], q) for q in wanted]
        return addresses, queues

    def update_import_info(self) -> None:
        info = Text()
        if not self.backup:
            info.append("Choose a backup file above.\n\n", style="bold")
            info.append(f"Files are read from {backups_dir()}", style="dim")
            self.query_one("#import-info", Static).update(info)
            return
        b = self.backup
        info.append(f"{self.backup_path.name if self.backup_path else ''}\n", style="bold underline")
        info.append(f"Created: {b.get('created', '?')}\n\n")
        addresses, queues = self.restore_plan()
        info.append(f"Will create: {len(addresses)} addresses, {len(queues)} queues\n",
                    style="bold")
        info.append(f"Items that already exist on this broker are tagged '{IGNORED_TAG}' "
                    "and are never changed. Queue names are unique per broker: a queue whose "
                    "name is used on another address is ignored too.\n\n", style="dim")
        if not self.app.allow_manage:  # type: ignore[attr-defined]
            info.append("Restore needs 'allow management' in this profile.\n\n",
                        style=f"bold {tc('warning')}")
        info.append("space toggle · a all · n none · i internal · R restore", style="dim")
        self.query_one("#import-info", Static).update(info)

    def action_restore(self) -> None:
        if not self.app.allow_manage:  # type: ignore[attr-defined]
            return
        addresses, queues = self.restore_plan()
        if not addresses and not queues:
            self.notify("Nothing to restore (nothing selected, or everything exists).",
                        severity="warning")
            return
        names = [f"address {a['name']}" for a in addresses] + [f"queue {q['name']}"
                                                                for _, q in queues]
        shown = "\n".join(escape(n) for n in names[:12])
        more = f"\n… and {len(names) - 12} more" if len(names) > 12 else ""
        question = (
            f"{prod_tag()}[bold]Restore {len(addresses)} addresses and {len(queues)} queues[/] "
            f"on profile '{escape(str(self.app.profile_name))}'?\n\n"  # type: ignore[attr-defined]
            f"[dim]{shown}{more}[/]\n\nExisting addresses and queues are not touched."
        )
        self.app.push_screen(ConfirmScreen(question),
                             lambda yes: yes and self.do_restore(addresses, queues))

    @work(thread=True, exclusive=True, group="backup-restore")
    def do_restore(self, addresses: list[dict], queues: list[tuple[str, dict]]) -> None:
        n_addr, n_queue, failed = 0, 0, []
        total = len(addresses) + len(queues)
        step = 0
        for a in addresses:
            step += 1
            # The address must allow every routing type its restored queues need.
            needed = {str(q.get("routing_type") or "ANYCAST").upper()
                      for addr, q in queues if addr == a["name"]}
            types = sorted(set(a.get("routing_types") or []) | needed) or ["ANYCAST"]
            self.app.call_from_thread(self.set_status,
                                      f"Restoring {step}/{total}: address {a['name']}…")
            try:
                self.client.create_address(a["name"], types)
                n_addr += 1
            except JolokiaError as exc:
                failed.append(f"address {a['name']}: {exc}")
        for address, q in queues:
            step += 1
            self.app.call_from_thread(self.set_status,
                                      f"Restoring {step}/{total}: queue {q['name']}…")
            try:
                self.client.create_queue(
                    address, q["name"], str(q.get("routing_type") or "ANYCAST").upper(),
                    durable=bool(q.get("durable", True)), filter_string=q.get("filter") or "",
                    max_consumers=int(q.get("max_consumers", -1)),
                    purge_on_no_consumers=bool(q.get("purge_on_no_consumers", False)),
                    auto_create_address=True)
                n_queue += 1
            except (JolokiaError, TypeError, ValueError) as exc:
                failed.append(f"queue {q['name']}: {exc}")
        # Check on the broker that every queue really exists now, so a queue that silently
        # did not appear is reported instead of being counted as restored.
        if queues:
            self.app.call_from_thread(self.set_status, "Checking restored queues…")
            try:
                now = self.client.queue_definitions()
            except JolokiaError as exc:
                failed.append(f"check after restore failed: {exc}")
            else:
                for address, q in queues:
                    found = now.get(q["name"])
                    if found is None or found.get("address") != address:
                        if not any(f.startswith(f"queue {q['name']}:") for f in failed):
                            n_queue -= 1
                            failed.append(f"queue {q['name']}: not on address {address} "
                                          "after restore")
        self.app.call_from_thread(self._restored, n_addr, n_queue, failed)

    def _restored(self, n_addr: int, n_queue: int, failed: list[str]) -> None:
        created = f"{n_addr} addresses and {n_queue} queues created"
        if failed:
            self.notify(f"Restore: {created}, {len(failed)} failed:\n"
                        + "\n".join(escape(f) for f in failed[:5]), severity="error", timeout=20)
        else:
            self.notify(f"Restore done: {created}.")
        self.action_refresh()


class EasterEggScreen(ModalScreen[None]):
    """A heart that builds up like a skeleton loader: a shimmer of dots sweeps over its shape,
    then the heart dissolves into view, beats for a while and dissolves away again."""

    BINDINGS = [Binding("space,escape", "close", "Close", show=False, priority=True)]

    def action_close(self) -> None:
        self.dismiss()

    def __init__(self) -> None:
        import random

        super().__init__()
        self.frame = 0
        self.rng = random.Random()
        self.cells = [(r, c) for r, line in enumerate(HEART_BIG)
                      for c, ch in enumerate(line) if ch != " "]
        self.message = "Christian van Rodijnen "  # followed by the typewriter FAME_TEXT
        # Every heart cell and every message letter gets its own moment to appear.
        self.reveal = {cell: self.rng.random() for cell in self.cells}
        self.reveal_msg = [self.rng.random() for _ in self.message]

    def compose(self) -> ComposeResult:
        yield Static("", id="egg")

    def on_mount(self) -> None:
        self.draw()
        self.set_interval(EGG_STEP, self.draw)
        self.set_timer(EGG_SECONDS, self._close)

    def _close(self) -> None:
        self.dismiss()  # not returned: a timer must not await dismiss()

    def phase(self) -> tuple[str, float]:
        """Where we are in the loop: skeleton -> reveal -> beat -> fade, with progress 0..1."""
        t = (self.frame * EGG_STEP) % sum(d for _, d in EGG_PHASES)
        for name, duration in EGG_PHASES:
            if t < duration:
                return name, t / duration
            t -= duration
        return EGG_PHASES[-1][0], 1.0

    def shimmer(self, r: int, c: int) -> tuple[str, str] | None:
        """The skeleton shimmer: diagonal bands of dots sweeping from left to right."""
        span = len(HEART_BIG[0]) + 2 * len(HEART_BIG)
        for offset in (0, span // 2):
            band = (self.frame * 1.5 + offset) % (span + 10) - 5
            dist = abs(c + 2 * r - band)
            if dist < 1.5:
                return "●", "#E6ECFF"
            if dist < 3:
                return "•", "#A9B8FF"
            if dist < 4.5:
                return "·", "#6A78C8"
        return None

    def bounce(self, cells: dict[tuple[int, int], tuple[str, str]], w: int, floor: int) -> None:
        """Bouncing letters: every letter hops like a ball (fast off the floor, slow at the top),
        a little later than its left neighbour, with a shadow on the floor while it is in the air."""
        import math

        spaced = " ".join(BOUNCE_NAME)
        left = max(0, (w - len(spaced)) // 2)
        t = self.frame * EGG_STEP
        for i, ch in enumerate(spaced):
            if ch == " ":
                continue
            k = i // 2
            p = ((t - k * BOUNCE_LAG) / BOUNCE_PERIOD) % 1.0
            lift = round(BOUNCE_HEIGHT * math.sin(math.pi * p))
            colour = BOUNCE_COLOURS[(k + self.frame // 3) % len(BOUNCE_COLOURS)]
            cells[(floor - lift, left + i)] = (ch, f"bold {colour}")
            # The floor under the letter: bright when it lands, fading the higher it jumps.
            shade = ("#7A7A8A", "#5A5A6A", "#4A4A5A", "#3A3A4A", "#2A2A3A")[min(lift, 4)]
            cells[(floor + 1, left + i)] = ("▔", shade)

    def draw(self) -> None:
        w, h = self.app.size.width, self.app.size.height
        name, progress = self.phase()
        self.frame += 1
        hh, hw = len(HEART_BIG), len(HEART_BIG[0])
        top = max(0, (h - hh - 3 - BOUNCE_HEIGHT - 4) // 2)
        left = max(0, (w - hw) // 2)
        beat = (self.frame // 4) % 2 == 0
        cells: dict[tuple[int, int], tuple[str, str]] = {}
        for r, c in self.cells:
            shown = (name == "beat" or (name == "reveal" and self.reveal[(r, c)] < progress)
                     or (name == "fade" and self.reveal[(r, c)] >= progress))
            if shown:
                colour = "#FF1744" if beat or name != "beat" else "#FF6F8F"
                cells[(top + r, left + c)] = ("♥", f"bold {colour}")
            else:
                cells[(top + r, left + c)] = self.shimmer(r, c) or ("·", "#4A4A6A")
        # Centre on the full line (name + typed text + cursor) so nothing shifts while typing.
        full = len(self.message) + len(FAME_TEXT) + 1
        mrow, mleft = top + hh + 2, max(0, (w - full) // 2)
        for i, ch in enumerate(self.message):
            if name == "beat" or (name == "reveal" and self.reveal_msg[i] < progress) \
                    or (name == "fade" and self.reveal_msg[i] >= progress):
                cells[(mrow, mleft + i)] = (ch, f"bold {K9S_YELLOW}")
            elif ch != " ":
                cells[(mrow, mleft + i)] = self.shimmer(1, i) or ("·", "#4A4A6A")
        shown, cursor = fame_frame(self.frame * EGG_STEP)
        fleft = mleft + len(self.message)
        for i, ch in enumerate(FAME_TEXT[:shown]):
            cells[(mrow, fleft + i)] = (ch, f"bold {K9S_FUCHSIA}")
        if cursor:
            cells[(mrow, fleft + shown)] = ("█", K9S_AQUA)
        self.bounce(cells, w, mrow + BOUNCE_HEIGHT + 3)
        text = Text(no_wrap=True)
        for r in range(h):
            if r:
                text.append("\n")
            for c in range(w):
                ch, style = cells.get((r, c), (" ", ""))
                text.append(ch, style=style)
        self.query_one("#egg", Static).update(text)


KEY_NAMES = {"escape": "Esc", "pagedown": "PgDn", "pageup": "PgUp", "delete": "Del",
             "enter": "Enter", "tab": "Tab", "shift+tab": "Shift+Tab", "space": "Space",
             "left": "←", "right": "→", "up": "↑", "down": "↓", "question_mark": "?",
             "slash": "/"}  # shown space-separated when a action has several keys


def _key_label(key: str) -> str:
    parts = []
    for part in key.split("+"):
        part = KEY_NAMES.get(part, part)
        if part in ("ctrl", "shift", "alt"):
            part = part.capitalize()
        elif len(part) > 1 and part[0] == "f" and part[1:].isdigit():
            part = part.upper()
        parts.append(part)
    return "+".join(parts)


class HelpScreen(ModalScreen[None]):
    """Overview of the hotkeys of the screen that was open when help was requested."""

    BINDINGS = [Binding("escape,f1,question_mark,q", "close", "Close", priority=True)]

    def __init__(self, screen: Screen) -> None:
        super().__init__()
        self.target = screen

    def _rows(self) -> list[tuple[str, str]]:
        rows: list[tuple[str, str]] = []
        seen: set[str] = set()
        bindings = list(getattr(self.target, "BINDINGS", [])) + list(self.app.BINDINGS)
        for b in bindings:
            if not isinstance(b, Binding) or not b.description or b.description in seen:
                continue
            seen.add(b.description)
            keys = "  ".join(_key_label(k.strip()) for k in b.key.split(","))
            rows.append((keys, b.description))
        return rows

    def compose(self) -> ComposeResult:
        name = (self.target.title or type(self.target).__name__) if hasattr(self.target, "title") \
            else type(self.target).__name__
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        for keys, desc in self._rows():
            table.add_row(keys, desc)
        extra = getattr(self.target, "HELP", "")
        with Vertical(classes="dialog", id="help"):
            yield Label(f"Help: {escape(str(name))}", classes="dialog-title")
            with VerticalScroll():
                yield Static(table)
                if extra:
                    yield Static("\n" + escape(extra))
            yield Label("\nEsc / F1 / ? = close", classes="spaced")

    def action_close(self) -> None:
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [
        Binding("y", "answer(True)", "Yes"),
        Binding("n,escape", "answer(False)", "No"),
        Binding("left,up,shift+tab", "move_focus(-1)", "Previous", show=False),
        Binding("right,down,tab", "move_focus(1)", "Next", show=False),
        Binding("enter", "press_focused", "Select", show=False, priority=True),
    ]

    def __init__(self, question: str) -> None:
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self.question)
            with Horizontal(classes="buttons"):
                yield Button("Yes (y)", id="yes", variant="error")
                yield Button("No (n)", id="no")

    def on_mount(self) -> None:
        # Default to "No" so a stray Enter never confirms.
        self.query_one("#no", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_answer(self, value: bool) -> None:
        self.dismiss(value)

    def action_move_focus(self, step: int) -> None:
        # Arrow keys / Tab toggle between the two buttons.
        other = "#no" if self.focused is not None and self.focused.id == "yes" else "#yes"
        self.query_one(other, Button).focus()

    def action_press_focused(self) -> None:
        # Enter confirms whichever button has focus (default: No).
        focused = self.focused
        self.dismiss(isinstance(focused, Button) and focused.id == "yes")


class ProfileForm(ModalScreen[tuple[str | None, str, dict] | None]):
    """Add or edit a profile. Result: (old name, new name, settings)."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("f2,ctrl+s", "save", "Save", priority=True),
        Binding("f5,ctrl+t", "test", "Test connection", priority=True),
    ]

    def __init__(self, name: str | None, settings: dict | None, taken: set[str],
                 copy_from: str | None = None, suggested_name: str = "") -> None:
        super().__init__()
        self.orig_name = name
        self.orig = dict(settings or {})
        self.taken = taken - ({name} if name else set())
        self.copy_from = copy_from
        self.suggested_name = suggested_name

    def compose(self) -> ComposeResult:
        s = self.orig
        if self.orig_name is not None:
            title = "Edit profile"
        elif self.copy_from:
            title = f"Copy of '{self.copy_from}'"
        else:
            title = "New profile"
        with Vertical(classes="dialog", id="form"):
            yield Label(title, classes="dialog-title")
            yield Label("Name (e.g. production, test)")
            yield Input(self.orig_name or self.suggested_name, id="f-name",
                        placeholder="production")
            yield Label("Web console URL")
            yield Input(s.get("url", "http://localhost:8161"), id="f-url")
            yield Label("Username")
            yield Input(s.get("user", ""), id="f-user")
            yield Label("Password")
            yield Input(
                "",
                id="f-password",
                password=True,
                placeholder="empty = keep current password" if s.get("password") else "",
            )
            yield Label("Broker name (empty = auto-detect)")
            yield Input(s.get("broker", "") or "", id="f-broker")
            yield Checkbox("Verify TLS certificate (https)",
                           value=not s.get("insecure", False), id="f-tls")
            yield Checkbox("Allow sending messages (N / R)",
                           value=bool(s.get("allow_send", False)), id="f-send")
            yield Checkbox("Allow deleting messages (D)",
                           value=bool(s.get("allow_delete", False)), id="f-delete")
            yield Checkbox("Allow management: create/delete addresses and queues (m)",
                           value=bool(s.get("allow_manage", False)), id="f-manage")
            yield Static("", id="form-status")
            with Horizontal(classes="buttons"):
                yield Button("Test (F5)", id="test")
                yield Button("Save (F2)", id="save", variant="primary")
                yield Button("Cancel (esc)", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#f-name" if self.orig_name is None else "#f-url", Input).focus()

    def value(self, wid: str) -> str:
        return self.query_one(f"#{wid}", Input).value.strip()

    def collect(self) -> dict:
        return {
            "url": self.value("f-url"),
            "user": self.value("f-user"),
            "password": self.query_one("#f-password", Input).value or self.orig.get("password", ""),
            "broker": self.value("f-broker"),
            "insecure": not self.query_one("#f-tls", Checkbox).value,
            "allow_send": self.query_one("#f-send", Checkbox).value,
            "allow_delete": self.query_one("#f-delete", Checkbox).value,
            "allow_manage": self.query_one("#f-manage", Checkbox).value,
        }

    def set_status(self, text: str) -> None:
        self.query_one("#form-status", Static).update(text)

    def validate(self) -> str | None:
        name = self.value("f-name")
        if not name:
            return "Please give the profile a name."
        if name in self.taken:
            return f"A profile named '{name}' already exists."
        if not self.value("f-url").lower().startswith(("http://", "https://")):
            return "The URL must start with http:// or https://"
        return None

    def on_button_pressed(self, event: Button.Pressed) -> None:
        {"test": self.action_test, "save": self.action_save,
         "cancel": self.action_cancel}[event.button.id]()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        error = self.validate()
        if error:
            self.set_status(f"[red]{error}[/]")
            return
        self.dismiss((self.orig_name, self.value("f-name"), self.collect()))

    def action_test(self) -> None:
        if not self.value("f-url"):
            self.set_status("[red]Please enter a URL first.[/]")
            return
        self.set_status("Testing connection…")
        self.run_test(self.collect())

    @work(thread=True, exclusive=True, group="test")
    def run_test(self, settings: dict) -> None:
        try:
            broker = make_client(settings).broker
            msg = f"[green]✔ Connected, broker '{broker}'.[/]"
        except JolokiaError as exc:
            msg = f"[red]✘ {exc}[/]"
        self.app.call_from_thread(self.set_status, msg)


class ProfileScreen(Screen):
    BINDINGS = [
        Binding("a", "add", "Add"),
        Binding("e", "edit", "Edit"),
        Binding("c", "copy", "Copy"),
        Binding("d", "delete", "Delete"),
        Binding("space", "egg_space", show=False),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self, auto_connect: str | None = None, open_form_if_empty: bool = True) -> None:
        super().__init__()
        self.auto_connect = auto_connect
        self.open_form_if_empty = open_form_if_empty
        self.profiles: dict[str, dict] = {}
        self.last: str | None = None
        self.load_error: str | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="banner"):
            yield Static("", id="banner-info")
            yield Static(banner_logo(), id="banner-logo")
        yield DataTable(id="profiles", cursor_type="row", zebra_stripes=False)
        yield Static("", id="status")
        yield Footer()

    def action_egg_space(self) -> None:
        """Easter egg: two spaces in a row while the scanner light is at the end of the name."""
        import time

        n = len(__author__)
        head, _ = kitt_head(n, self._shine_frame)
        now = time.monotonic()
        if head < n - 1 - EGG_END_LETTERS:
            self._egg_space = 0.0                      # light not at the end: start over
        elif self._egg_space and now - self._egg_space <= EGG_DOUBLE:
            self._egg_space = 0.0
            self.app._egg_show()  # type: ignore[attr-defined]
        else:
            self._egg_space = now                      # first space, wait for the second

    def _logo_tick(self) -> None:
        """Logo animation: twinkling stars/hearts, plus a light sweep every few seconds."""
        self._sparkles = [s for s in self._sparkles if not s.done]
        while len(self._sparkles) < SPARKLES:
            self._sparkles.append(Sparkle(self._rng))
        for s in self._sparkles:
            s.age += 1
        sweep = (LOGO_WIDTH + len(LOGO_LINES) + 2 * len(SHINE_TRAIL)) // SHINE_SPEED + 1
        pos = self._shine_frame % (sweep + SHINE_PAUSE)
        self._shine_frame += 1
        shine = pos * SHINE_SPEED - len(SHINE_TRAIL) if pos < sweep else None
        self.query_one("#banner-logo", Static).update(
            banner_logo(shine, self._sparkles, scan=self._shine_frame))

    def on_mount(self) -> None:
        import random

        self._rng = random.Random()
        self._sparkles: list[Sparkle] = []
        self._shine_frame = 0
        self._egg_space = 0.0
        self.set_interval(ANIM_STEP, self._logo_tick)
        table = self.query_one("#profiles", DataTable)
        for title in ("Profile", "URL", "User", "Broker", "TLS verify", "Send", "Delete", "Manage"):
            table.add_column(title)
        try:
            self.profiles, self.last = config.load_profiles()
        except config.ConfigError as exc:
            self.load_error = str(exc)
        self.render_table(select=self.last)
        if self.auto_connect:
            if self.auto_connect in self.profiles:
                self.connect(self.auto_connect)
            else:
                self.set_status(f"[red]Profile '{self.auto_connect}' does not exist.[/]")
        elif not self.profiles and not self.load_error and self.open_form_if_empty:
            self.action_add()
        table.focus()

    def set_status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    def current_name(self) -> str | None:
        table = self.query_one("#profiles", DataTable)
        if not table.row_count:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    def render_table(self, select: str | None = None) -> None:
        table = self.query_one("#profiles", DataTable)
        table.clear()
        for name in sorted(self.profiles, key=str.lower):
            s = self.profiles[name]
            label = Text(name, style=f"bold {tc('error')}" if is_prod(name) else "")
            table.add_row(label, s.get("url", ""), s.get("user", ""), s.get("broker") or "auto",
                          "no" if s.get("insecure") else "yes",
                          Text("allowed", style=f"bold {tc('warning')}") if s.get("allow_send")
                          else "off",
                          Text("allowed", style=f"bold {tc('error')}") if s.get("allow_delete")
                          else "off",
                          Text("allowed", style=f"bold {tc('error')}") if s.get("allow_manage")
                          else "off",
                          key=name)
        table.border_title = f" profiles[{len(self.profiles)}] "
        self.query_one("#banner-info", Static).update(banner_info(len(self.profiles)))
        if select and select in self.profiles:
            table.move_cursor(row=table.get_row_index(select))
        if self.load_error:
            self.set_status(f"[red]{self.load_error}[/]  On save the old config will be "
                            "kept as config.dat.bak.")
        elif self.profiles:
            self.set_status(f"Enter = connect  ·  config: {config.default_path()}")
        else:
            self.set_status("No profiles yet. Press a to add one.")

    def retheme(self) -> None:
        self.render_table(select=self.current_name())

    def persist(self) -> None:
        if self.load_error:
            config.backup_unreadable()
            self.load_error = None
        config.save_profiles(self.profiles, self.last)

    # -- connecting
    @on(DataTable.RowSelected, "#profiles")
    def _selected(self, event: DataTable.RowSelected) -> None:
        self.connect(event.row_key.value)

    def connect(self, name: str) -> None:
        self.set_status(f"Connecting to [b]{name}[/]…")
        self.connect_worker(name, dict(self.profiles[name]))

    @work(thread=True, exclusive=True, group="connect")
    def connect_worker(self, name: str, settings: dict) -> None:
        try:
            client = make_client(settings)
            client.broker  # test the connection
        except JolokiaError as exc:
            self.app.call_from_thread(self.set_status, f"[red]{name}: {exc}[/]")
            return
        self.app.call_from_thread(self._connected, name, client, settings)

    def _connected(self, name: str, client: JolokiaClient, settings: dict) -> None:
        if self.last != name:
            self.last = name
            try:
                self.persist()
            except Exception as exc:  # noqa: BLE001 - not fatal
                self.notify(f"Could not save last used profile: {exc}", severity="warning")
        self.render_table(select=name)
        self.app.activate(name, client, settings)  # type: ignore[attr-defined]

    # -- managing
    def action_add(self) -> None:
        self.app.push_screen(ProfileForm(None, None, set(self.profiles)), self._form_done)

    def action_edit(self) -> None:
        name = self.current_name()
        if name:
            self.app.push_screen(
                ProfileForm(name, self.profiles[name], set(self.profiles)), self._form_done
            )

    def action_copy(self) -> None:
        name = self.current_name()
        if not name:
            return
        new = f"{name}-copy"
        n = 2
        while new in self.profiles:
            new, n = f"{name}-copy{n}", n + 1
        self.app.push_screen(
            ProfileForm(None, self.profiles[name], set(self.profiles),
                        copy_from=name, suggested_name=new),
            self._form_done,
        )

    def _form_done(self, result: tuple[str | None, str, dict] | None) -> None:
        if not result:
            return
        old, new, settings = result
        if old and old != new:
            self.profiles.pop(old, None)
            if self.last == old:
                self.last = new
        self.profiles[new] = settings
        self.persist()
        self.render_table(select=new)
        self.notify(f"Profile '{new}' saved (encrypted).")

    def action_delete(self) -> None:
        name = self.current_name()
        if not name:
            return

        def done(yes: bool | None) -> None:
            if yes:
                self.profiles.pop(name, None)
                if self.last == name:
                    self.last = None
                self.persist()
                self.render_table()
                self.notify(f"Profile '{name}' deleted.")

        self.app.push_screen(ConfirmScreen(f"Delete profile '{name}'?"), done)


# ------------------------------------------------------------------------ app
def windows_clipboard(text: str) -> None:
    """Put text on the Windows clipboard (CF_UNICODETEXT) via the Win32 API."""
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    data = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\0").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        raise OSError("clipboard is busy")
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(13, handle):  # CF_UNICODETEXT; Windows owns it now
            kernel32.GlobalFree(handle)
            raise OSError("SetClipboardData failed")
    finally:
        user32.CloseClipboard()


class ArtemisBrowserApp(App):
    TITLE = "Artemis Queue Browser"
    # ctrl+c copies (mouse selection or table row) instead of Textual's "how to quit" hint.
    BINDINGS = [
        Binding("ctrl+c", "copy", "Copy", show=False, priority=True),
        Binding("f1", "help", "Help", priority=True),
        Binding("question_mark", "help", "Help", show=False),
    ]
    # k9s-style colours: black, aqua rows, dodgerblue borders, orange title.
    CSS = f"""
    Screen {{ background: $background; }}
    Header {{ background: $background; color: $foreground; text-style: bold; }}
    Footer {{ background: $background; }}
    FooterKey {{ background: $background; }}
    FooterKey .footer-key--key {{ background: $background; color: $primary; text-style: bold; }}
    FooterKey .footer-key--description {{ background: $background; color: $foreground; }}

    #filter {{ margin: 0 1; background: $background; color: $secondary;
               border: round $primary; }}
    #filter:focus {{ border: round $accent; }}

    DataTable {{ background: $background; color: $secondary;
                 border: round $primary; border-title-color: $secondary;
                 border-title-style: bold; scrollbar-color: $primary; }}
    DataTable:focus {{ border: round $secondary; }}
    DataTable > .datatable--header {{ background: $background; color: $foreground;
                                      text-style: bold; }}
    DataTable > .datatable--cursor {{ background: $secondary; color: $background;
                                      text-style: bold; }}
    DataTable > .datatable--hover {{ background: $panel; }}
    DataTable > .datatable--header-hover {{ background: $background; }}

    #queues {{ height: 1fr; }}
    #main {{ height: 1fr; }}
    #messages {{ width: 55%; }}
    #detail-scroll {{ width: 45%; border: round $primary; padding: 0 1;
                      border-title-color: $secondary; border-title-style: bold;
                      scrollbar-color: $primary; }}
    #detail-scroll:focus {{ border: round $secondary; }}
    #status {{ height: 1; padding: 0 1; background: $background; color: $status-fg; }}
    #consumers {{ height: 1fr; }}
    #consumer-detail-scroll {{ height: 1fr; border: round $primary; padding: 0 1;
                               border-title-color: $secondary; border-title-style: bold;
                               scrollbar-color: $primary; }}
    #consumer-detail-scroll:focus {{ border: round $secondary; }}
    #profiles {{ height: 1fr; }}
    #banner {{ height: 10; padding: 0 1; }}
    #banner-info {{ width: 1fr; padding-top: 1; }}
    #banner-logo {{ width: auto; }}

    App.-prod Header {{ background: #5F0000; color: $foreground; }}

    ModalScreen {{ align: center middle; background: rgba(0, 0, 0, 0.6); }}
    EasterEggScreen {{ align: left top; background: {K9S_BLACK}; }}
    #egg {{ width: 100%; height: 100%; background: {K9S_BLACK}; }}
    .dialog {{ width: 76; height: auto; max-height: 95%; background: $background;
               border: round $secondary; padding: 1 2; }}
    .dialog-title {{ color: $warning; text-style: bold; margin-bottom: 1; }}
    .dialog Label {{ color: $foreground; }}
    .dialog Input {{ background: $background; color: $secondary; border: round $primary;
                     margin-bottom: 0; }}
    .dialog Input:focus {{ border: round $accent; }}
    .dialog Checkbox {{ background: $background; color: $foreground; border: none;
                        margin: 1 0 0 0; }}
    #form-status {{ height: auto; min-height: 1; margin: 1 0 0 0; }}
    #form, #addr-form, #queue-form {{ overflow-y: auto; }}
    #form Checkbox, #queue-form Checkbox {{ margin: 0; }}
    #f-tls, #q-multicast {{ margin-top: 1; }}
    .dialog .spaced {{ margin-top: 1; }}
    #mgmt {{ height: 1fr; }}
    #backup-tabs {{ height: 1fr; }}
    #backup-tabs TabPane {{ padding: 0; }}
    .backup-main {{ height: 1fr; }}
    .backup-list {{ width: 60%; height: 1fr; background: $background; color: $secondary;
                    border: round $primary; border-title-color: $secondary;
                    border-title-style: bold; scrollbar-color: $primary; }}
    .backup-list:focus {{ border: round $secondary; }}
    .backup-side {{ width: 40%; border: round $primary; padding: 0 1; }}
    #import-file {{ margin: 0 0; }}
    #send-form {{ width: 110; height: 95%; overflow-y: auto; }}
    .dialog TextArea {{ background: $background; color: $secondary; border: round $primary; }}
    .dialog TextArea:focus {{ border: round $accent; }}
    #s-props {{ height: 7; min-height: 4; }}
    #s-body {{ height: 1fr; min-height: 5; }}
    #send-status {{ height: auto; min-height: 1; margin: 1 0 0 0; }}
    #picker {{ width: 100; height: 85%; }}
    #picker DirectoryTree {{ height: 1fr; background: $background; border: round $primary; }}
    #picker DirectoryTree:focus {{ border: round $secondary; }}
    .hint {{ color: $status-fg; width: 100%; }}
    .buttons {{ height: auto; align-horizontal: right; }}
    .buttons Button {{ margin-left: 1; }}
    /* Symmetric rounded border: the default "tall" border is invisible at the bottom on black. */
    Button {{ height: 3; min-width: 12; background: $background; color: $foreground;
              border: round $primary; text-style: bold; }}
    Button:hover {{ background: $panel; border: round $secondary; }}
    Button:focus {{ background: $panel; border: round $accent; color: $secondary;
                    text-style: bold; }}
    Button.-primary {{ border: round $secondary; color: $secondary; }}
    Button.-error {{ border: round $error; color: $error; }}
    Button.-primary:focus, Button.-error:focus {{ border: round $accent; }}
    Button.-active {{ background: $primary; border: round $primary; }}

    /* Midnight Commander theme: double-line panels, black-on-cyan cursor, menu and key bar. */
    App.-mc Header {{ background: {MC_CYAN}; color: {MC_BLACK}; }}
    App.-mc.-prod Header {{ background: #AA0000; color: #FFFFFF; }}
    App.-mc Footer, App.-mc FooterKey {{ background: {MC_BLACK}; }}
    App.-mc FooterKey .footer-key--key {{ background: {MC_BLACK}; color: #FFFFFF; }}
    App.-mc FooterKey .footer-key--description {{ background: {MC_CYAN}; color: {MC_BLACK};
                                                  text-style: none; }}
    App.-mc DataTable, App.-mc #detail-scroll, App.-mc #consumer-detail-scroll,
    App.-mc .backup-list, App.-mc .backup-side, App.-mc #picker DirectoryTree,
    App.-mc #filter, App.-mc .dialog Input, App.-mc .dialog TextArea {{
        border: double $foreground; border-title-color: $foreground; }}
    App.-mc DataTable:focus, App.-mc #detail-scroll:focus,
    App.-mc #consumer-detail-scroll:focus, App.-mc .backup-list:focus,
    App.-mc #picker DirectoryTree:focus, App.-mc #filter:focus,
    App.-mc .dialog Input:focus, App.-mc .dialog TextArea:focus {{
        border: double #FFFFFF; border-title-color: {MC_BLACK};
        border-title-background: {MC_CYAN}; }}
    App.-mc DataTable {{ color: $foreground; }}
    App.-mc DataTable > .datatable--header {{ color: $warning; }}
    App.-mc DataTable > .datatable--cursor {{ background: {MC_CYAN}; color: {MC_BLACK}; }}
    App.-mc .dialog {{ border: double #FFFFFF; }}
    App.-mc .dialog-title {{ color: {MC_YELLOW}; }}
    App.-mc Button {{ height: 1; min-width: 10; border: none; background: #AAAAAA;
                      color: {MC_BLACK}; }}
    App.-mc Button:hover, App.-mc Button:focus, App.-mc Button.-active {{
        border: none; background: {MC_CYAN}; color: {MC_BLACK}; }}
    App.-mc Button.-error {{ border: none; background: #AA0000; color: #FFFFFF; }}
    App.-mc Button.-error:focus {{ border: none; background: #FF5555; color: {MC_BLACK}; }}
    App.-mc .buttons {{ margin-top: 1; }}
    """

    def __init__(self, page_size: int = 50, profile: str | None = None,
                 adhoc: dict | None = None) -> None:
        super().__init__()
        self.client: JolokiaClient | None = None
        self.profile_name: str | None = None
        self.profile_settings: dict = {}
        self.allow_send = False
        self.allow_delete = False
        self.allow_manage = False
        self.last_file_dir: Path | None = None
        self.page_size = page_size
        self.start_profile = profile
        self.adhoc = adhoc

    def activate(self, name: str, client: JolokiaClient, settings: dict | None = None) -> None:
        """Connected: show the queue list of this profile."""
        self.client = client
        self.profile_name = name
        self.profile_settings = dict(settings or {})
        self.allow_send = bool(self.profile_settings.get("allow_send"))
        self.allow_delete = bool(self.profile_settings.get("allow_delete"))
        self.allow_manage = bool(self.profile_settings.get("allow_manage"))
        self.title = f"Artemis Queue Browser — {name}"
        self.sub_title = client.endpoint
        self.set_class(is_prod(name), "-prod")
        self.push_screen(QueueScreen())

    def action_help(self) -> None:
        if isinstance(self.screen, HelpScreen):
            return
        self.push_screen(HelpScreen(self.screen))

    # ---- copying: ctrl+c copies the text selected with the mouse, or else the highlighted table row
    def action_copy(self) -> None:
        focused = self.focused
        if isinstance(focused, (Input, TextArea)):
            focused.action_copy()  # their own selection, as before
            return
        selected = self.screen.get_selected_text()
        if selected:
            self.copy_to_clipboard(selected)
            self.screen.clear_selection()
            self.notify(f"Copied {len(selected)} characters")
            return
        if isinstance(focused, DataTable) and focused.row_count:
            row = focused.get_row_at(focused.cursor_row)
            text = "\t".join(c.plain if isinstance(c, Text) else str(c) for c in row).strip()
            self.copy_to_clipboard(text)
            self.notify(f"Copied row: {text[:60]}{'…' if len(text) > 60 else ''}")
            return
        self.notify("Select text with the mouse first (or highlight a table row)",
                    severity="warning")

    def copy_to_clipboard(self, text: str) -> None:
        # Textual copies through the terminal (OSC 52); on Windows also put it straight on the
        # clipboard, so it works in the classic console window too.
        super().copy_to_clipboard(text)
        if sys.platform == "win32":
            try:
                windows_clipboard(text)
            except OSError:
                pass

    # ---- easter egg (see EasterEggScreen)
    def _egg_show(self) -> None:
        self.push_screen(EasterEggScreen())

    def action_profiles(self) -> None:
        while len(self.screen_stack) > 1 and not isinstance(self.screen, ProfileScreen):
            self.pop_screen()
        if not isinstance(self.screen, ProfileScreen):
            self.push_screen(ProfileScreen())
        self.title = "Artemis Queue Browser"
        self.sub_title = "profiles"
        self.set_class(False, "-prod")

    # ---- themes: pick one with ctrl+p -> "Theme"; the choice is remembered in ui.json
    def get_css_variables(self) -> dict[str, str]:
        variables = super().get_css_variables()
        # Our own variable for status lines; built-in themes don't define it.
        variables.setdefault("status-fg", variables.get("foreground", K9S_WHITE))
        return variables

    def _theme_changed(self, theme: Theme) -> None:
        self.set_class(theme.name == MC_THEME, "-mc")
        ui = config.load_ui()
        if ui.get("theme") != theme.name:
            ui["theme"] = theme.name
            config.save_ui(ui)
        # Rich text (highlights, counts, detail headers) is coloured when drawn: redraw it.
        for screen in self.screen_stack:
            retheme = getattr(screen, "retheme", None)
            if retheme and screen.is_mounted:
                retheme()

    def on_mount(self) -> None:
        self.register_theme(
            Theme(
                name="k9s",
                primary=K9S_BLUE,
                secondary=K9S_AQUA,
                accent=K9S_FUCHSIA,
                warning=K9S_ORANGE,
                error="#FF4500",
                success="#ADFF2F",
                foreground=K9S_WHITE,
                background=K9S_BLACK,
                surface=K9S_BLACK,
                panel=K9S_DARK,
                dark=True,
                variables={"status-fg": K9S_PAPAYA},
            )
        )
        self.register_theme(
            Theme(
                name=MC_THEME,
                primary="#55FFFF",
                secondary=MC_YELLOW,
                accent="#55FF55",
                warning=MC_YELLOW,
                error="#FF5555",
                success="#55FF55",
                foreground="#C0C0C0",
                background=MC_BLUE,
                surface=MC_BLUE,
                panel="#000080",
                dark=True,
                variables={
                    "status-fg": "#FFFFFF",
                    "block-cursor-background": MC_CYAN,
                    "block-cursor-foreground": MC_BLACK,
                    "block-cursor-text-style": "none",
                    "input-selection-background": f"{MC_CYAN} 60%",
                    "scrollbar": MC_CYAN,
                    "scrollbar-background": "#000080",
                },
            )
        )
        saved = config.load_ui().get("theme")
        self.theme = saved if saved in self.available_themes else "k9s"
        self.set_class(self.theme == MC_THEME, "-mc")
        self.theme_changed_signal.subscribe(self, self._theme_changed)
        self.sub_title = "profiles"
        self.push_screen(ProfileScreen(auto_connect=self.start_profile,
                                       open_form_if_empty=not self.adhoc))
        if self.adhoc:
            self.activate("ad hoc", make_client(self.adhoc), self.adhoc)
