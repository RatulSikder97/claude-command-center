"""Top bar: brand, status chips, backend and clock."""

from __future__ import annotations

import time

from rich.text import Text
from textual.reactive import reactive
from textual.widgets import Static

from ...models import AgentStatus


class CenterHeader(Static):
    active = reactive(0)
    attention = reactive(0)
    total_agents = reactive(0)
    projects = reactive(0)
    backend = reactive("")
    paused = reactive(False)
    queued = reactive(0)
    healthy = reactive(True)
    demo = reactive(False)
    account = reactive("")  # active account name ("" = single account: no chip)
    account_provider = reactive("claude")
    account_project = reactive("")  # set when the chip shows a project's own account

    def on_mount(self) -> None:
        self.set_interval(1.0, self.refresh)

    def on_click(self) -> None:
        if self.account:
            self.app.action_switch_account()  # type: ignore[attr-defined]  # CommandCenterApp

    def _chip(self, t: Text, value: str, label: str, color: str, bg: str) -> None:
        t.append(" ", style=f"on {bg}")
        t.append(value, style=f"bold {color} on {bg}")
        t.append(f" {label} ", style=f"on {bg}")
        t.append(" ")

    def render(self) -> Text:
        c = self.app.styler.colors  # type: ignore[attr-defined]  # CommandCenterApp
        green, yellow = c[AgentStatus.RUNNING], c[AgentStatus.WAITING]
        orange, purple, red = (c[AgentStatus.PERMISSION], c[AgentStatus.PLANNING],
                               c[AgentStatus.FAILED])
        dark = getattr(self.app.current_theme, "dark", True)
        chip_bg = "#313244" if dark else "#dce0e8"
        fg = "#cdd6f4" if dark else "#4c4f69"

        t = Text(no_wrap=True, overflow="ellipsis")
        t.append(" ◆ ", style=f"bold {purple}")
        t.append("FleetDeck ", style=f"bold {fg}")
        if self.demo:
            t.append(" DEMO ", style=f"bold #1e1e2e on {yellow}")
            t.append(" ")
        if self.account:  # click (or Ctrl+A) to switch
            icon, color = (("◆", orange) if self.account_provider == "claude"
                           else ("◎", green))
            t.append(f" {icon} ", style=f"bold {color} on {chip_bg}")
            t.append(f"{self.account}", style=f"bold on {chip_bg}")
            if self.account_project:
                t.append(f" · {self.account_project}", style=f"on {chip_bg}")
            t.append(" ▾ ", style=f"bold on {chip_bg}")
            t.append(" ")
        t.append(" ")
        self._chip(t, f"● {self.active}", "active", green, chip_bg)
        if self.attention:
            self._chip(t, f"▲ {self.attention}", "need you", orange, chip_bg)
        self._chip(t, str(self.total_agents), "sessions", fg, chip_bg)
        self._chip(t, str(self.projects), "projects", fg, chip_bg)
        if self.queued:
            self._chip(t, str(self.queued), "queued", fg, chip_bg)
        self._chip(t, "⏸ paused" if self.paused else "▶ dispatch",
                   "" if self.paused else "on", yellow if self.paused else green, chip_bg)

        right = Text()
        if not self.healthy:
            right.append(" CLI unreachable ", style=f"bold #1e1e2e on {red}")
            right.append("  ")
        if self.backend:
            right.append(self.backend, style="dim")
            right.append("  ")
        right.append(time.strftime("%a %d %b "), style="dim")
        right.append(time.strftime("%H:%M:%S"), style=f"bold {fg}")
        right.append(" ")
        width = self.size.width or 120
        pad = width - t.cell_len - right.cell_len
        if pad > 0:
            t.append(" " * pad)
            t.append_text(right)
        return t
