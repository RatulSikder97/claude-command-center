"""Render `claude logs` output into readable, redacted Rich text.

`claude logs <id>` prints a snapshot of the session's terminal screen: a frame
drawn with cursor positioning (CSI H/B/C/G), save/restore (ESC 7/8), erase and
carriage returns, not plain lines. Replaying it through a VT emulator (pyte)
recovers exactly what the terminal would show.
"""

from __future__ import annotations

import re

from rich.text import Text

from .redact import redact

try:
    import pyte
except ImportError:  # pragma: no cover — declared dependency; degrade to stripping
    pyte = None

_ESCAPES = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[()][A-Z0-9]|[78=>])")

_NAMED = {
    "black": "black", "red": "red", "green": "green", "brown": "yellow",
    "yellow": "yellow", "blue": "blue", "magenta": "magenta", "cyan": "cyan",
    "white": "white", "brightblack": "bright_black", "brightred": "bright_red",
    "brightgreen": "bright_green", "brightbrown": "bright_yellow",
    "brightyellow": "bright_yellow", "brightblue": "bright_blue",
    "brightmagenta": "bright_magenta", "brightcyan": "bright_cyan",
    "brightwhite": "bright_white",
}
_HEX = re.compile(r"^[0-9a-fA-F]{6}$")


def _color(value: str) -> str | None:
    if not value or value == "default":
        return None
    if _HEX.match(value):
        return f"#{value.lower()}"
    return _NAMED.get(value)


def char_style(ch) -> str:
    """Rich style string for a pyte character cell."""
    return _style(ch)


def _style(ch) -> str:
    parts = []
    blank = not ch.data.strip()
    if ch.bold:
        parts.append("bold")
    if ch.italics:
        parts.append("italic")
    # TUIs often erase lines while underline is still set; real terminals don't
    # draw underline on erased (blank) cells, so neither do we.
    if ch.underscore and not blank:
        parts.append("underline")
    if ch.reverse:
        parts.append("reverse")
    fg = _color(ch.fg)
    if fg:
        parts.append(fg)
    bg = _color(ch.bg)
    if bg:
        parts.append(f"on {bg}")
    return " ".join(parts)


def strip_escapes(raw: str) -> str:
    text = _ESCAPES.sub("", raw).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in text if c in "\n\t" or c >= " ")


def _collapse(lines: list[Text]) -> list[Text]:
    out: list[Text] = []
    blank = False
    for line in lines:
        is_blank = not line.plain.strip()
        if is_blank and (blank or not out):
            continue
        out.append(line)
        blank = is_blank
    while out and not out[-1].plain.strip():
        out.pop()
    return out


def render_lines(raw: str, *, cols: int = 240, max_rows: int = 2000) -> list[Text]:
    """Replay ``raw`` on a virtual terminal and return redacted styled lines."""
    if not raw:
        return []
    if pyte is None:
        return _collapse([Text(redact(l)) for l in strip_escapes(raw).splitlines()])
    try:
        rows = min(max_rows, max(60, raw.count("\n") + raw.count("\r") + 5))
        screen = pyte.Screen(cols, rows)
        screen.set_mode(pyte.modes.LNM)  # LF implies CR: plain-text logs render too
        pyte.Stream(screen).feed(raw)
    except Exception:  # noqa: BLE001 — malformed stream: fall back to stripping
        return _collapse([Text(redact(l)) for l in strip_escapes(raw).splitlines()])

    lines: list[Text] = []
    for y in range(screen.lines):
        row = screen.buffer[y]
        plain = "".join(row[x].data for x in range(screen.columns)).rstrip()
        safe = redact(plain)
        if safe != plain:  # never keep styling spans that could re-expose a secret
            lines.append(Text(safe))
            continue
        text = Text()
        run, run_style = "", None
        for x in range(len(plain)):
            ch = row[x]
            st = _style(ch)
            if st != run_style and run:
                text.append(run, style=run_style or "")
                run = ""
            run_style = st
            run += ch.data
        if run:
            text.append(run, style=run_style or "")
        lines.append(text)
    return _collapse(lines)


def render(raw: str, *, tail: int | None = None) -> Text:
    lines = render_lines(raw)
    if tail is not None:
        lines = lines[-tail:]
    return Text("\n").join(lines)
