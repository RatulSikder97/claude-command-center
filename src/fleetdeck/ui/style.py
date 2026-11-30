"""Palette per theme flavour + small formatting helpers."""

from __future__ import annotations

import time

from rich.text import Text

from ..models import AgentStatus, TaskStatus
from ..status import STATUS_ICONS

# Catppuccin accents per flavour (green, yellow, peach, mauve, blue, red, overlay1, overlay0)
_FLAVOURS = {
    "mocha": ("#a6e3a1", "#f9e2af", "#fab387", "#cba6f7", "#89b4fa", "#f38ba8", "#7f849c", "#6c7086"),
    "macchiato": ("#a6da95", "#eed49f", "#f5a97f", "#c6a0f6", "#8aadf4", "#ed8796", "#8087a2", "#6e738d"),
    "frappe": ("#a6d189", "#e5c890", "#ef9f76", "#ca9ee6", "#8caaee", "#e78284", "#838ba7", "#737994"),
    "latte": ("#40a02b", "#df8e1d", "#fe640b", "#8839ef", "#1e66f5", "#d20f39", "#8c8fa1", "#9ca0b0"),
}


def palette(theme: str) -> dict[AgentStatus, str]:
    flavour = "mocha"
    for name in _FLAVOURS:
        if theme.endswith(name):
            flavour = name
    g, y, o, p, b, r, gray1, gray0 = _FLAVOURS[flavour]
    return {
        AgentStatus.RUNNING: g,
        AgentStatus.WAITING: y,
        AgentStatus.PERMISSION: o,
        AgentStatus.PLANNING: p,
        AgentStatus.COMPLETED: b,
        AgentStatus.FAILED: r,
        AgentStatus.IDLE: gray1,
        AgentStatus.STOPPED: gray0,
        AgentStatus.UNKNOWN: gray0,
    }


class Styler:
    """Holds the active palette so widgets render status consistently."""

    def __init__(self, theme: str) -> None:
        self.set_theme(theme)

    def set_theme(self, theme: str) -> None:
        self.colors = palette(theme)

    def badge(self, status: AgentStatus, *, label: bool = True) -> Text:
        color = self.colors[status]
        t = Text(STATUS_ICONS[status], style=f"bold {color}")
        if label:
            t.append(f" {status.label}", style=color)
        return t

    def dot(self, status: AgentStatus) -> Text:
        return Text(STATUS_ICONS[status], style=f"bold {self.colors[status]}")

    def task_status(self, status: TaskStatus) -> Text:
        c = self.colors
        color = {
            TaskStatus.QUEUED: c[AgentStatus.IDLE],
            TaskStatus.DISPATCHING: c[AgentStatus.PLANNING],
            TaskStatus.RUNNING: c[AgentStatus.RUNNING],
            TaskStatus.BLOCKED: c[AgentStatus.PERMISSION],
            TaskStatus.COMPLETED: c[AgentStatus.COMPLETED],
            TaskStatus.FAILED: c[AgentStatus.FAILED],
            TaskStatus.CANCELLED: c[AgentStatus.STOPPED],
        }[status]
        return Text(status.value, style=color)

    def level(self, level: str) -> str:
        c = self.colors
        return {
            "success": c[AgentStatus.COMPLETED],
            "warning": c[AgentStatus.PERMISSION],
            "error": c[AgentStatus.FAILED],
        }.get(level, c[AgentStatus.IDLE])


PRIORITY_LABELS = {1: "P1 urgent", 2: "P2 high", 3: "P3 normal", 4: "P4 low"}


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h {m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d {h}h"


def ago(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return "—"
    delta = (now or time.time()) - ts
    if delta < 5:
        return "just now"
    return f"{duration(delta)} ago"


def clock(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts))


def shorten_path(path: str, width: int = 40) -> str:
    import os
    home = os.path.expanduser("~")
    if path.startswith(home):
        path = "~" + path[len(home):]
    if len(path) <= width:
        return path
    return "…" + path[-(width - 1):]


# ------------------------------------------------------------------ visuals
def keycap(styler: Styler, key: str) -> Text:
    """A key rendered as a small filled badge, e.g. ` x `."""
    accent = styler.colors[AgentStatus.PLANNING]
    return Text(f" {key} ", style=f"bold #1e1e2e on {accent}")


def hint_line(styler: Styler, pairs: list[tuple[str, str]], *, suffix: str | None = None,
              indent: int = 2) -> Text:
    """`  [x] run tests   [e] set command` style hint row."""
    t = Text(" " * indent)
    for i, (key, label) in enumerate(pairs):
        if i:
            t.append("   ")
        t.append_text(keycap(styler, key))
        t.append(f" {label}", style="")
    if suffix:
        t.append(f"   {suffix}", style="dim")
    return t


def section(styler: Styler, title: str, width: int = 44) -> Text:
    """Section header: `── Session ─────────`."""
    t = Text()
    t.append("── ", style="dim")
    t.append(title.upper(), style=f"bold {styler.colors[AgentStatus.PLANNING]}")
    t.append(" " + "─" * max(2, width - len(title) - 4), style="dim")
    return t
