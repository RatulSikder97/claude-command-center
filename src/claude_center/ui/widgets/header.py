"""Top bar: name, clock, agent/project counts, backend + dispatch state."""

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

    def on_mount(self) -> None:
        self.set_interval(1.0, self.refresh)

    def render(self) -> Text:
        c = self.app.styler.colors  # type: ignore[attr-defined]  # CommandCenterApp
        green, yellow = c[AgentStatus.RUNNING], c[AgentStatus.WAITING]
        orange, purple, red = c[AgentStatus.PERMISSION], c[AgentStatus.PLANNING], c[AgentStatus.FAILED]
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append(" ◆ ", style=f"bold {purple}")
        t.append("Claude Command Center", style="bold")
        if self.demo:
            t.append("  DEMO ", style=f"bold #1e1e2e on {yellow}")
        t.append("   ")
        t.append(f"● {self.active}", style=f"bold {green}")
        t.append(" active", style="dim")
        if self.attention:
            t.append(f"   ▲ {self.attention}", style=f"bold {orange}")
            t.append(" need you", style="dim")
        t.append(f"   {self.total_agents}", style="bold")
        t.append(" sessions", style="dim")
        t.append(f"   {self.projects}", style="bold")
        t.append(" projects", style="dim")
        t.append(f"   {self.queued}", style="bold")
        t.append(" queued", style="dim")
        t.append("   dispatch ", style="dim")
        t.append("paused" if self.paused else "on",
                 style=f"bold {yellow}" if self.paused else f"bold {green}")
        right = Text()
        if not self.healthy:
            right.append("CLI unreachable  ", style=f"bold {red}")
        if self.backend:
            right.append(self.backend + "  ", style="dim")
        right.append(time.strftime("%a %d %b  %H:%M:%S"), style="bold")
        right.append(" ")
        width = self.size.width or 120
        pad = width - t.cell_len - right.cell_len
        if pad > 0:
            t.append(" " * pad)
            t.append_text(right)
        return t
