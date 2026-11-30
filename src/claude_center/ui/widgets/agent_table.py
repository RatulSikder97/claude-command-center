"""Agent dashboard table, updated in place so the cursor never jumps."""

from __future__ import annotations

import time

from rich.text import Text
from textual.binding import Binding
from textual.events import Click
from textual.message import Message
from textual.widgets import DataTable

from ...models import Agent
from ..style import ago, duration, shorten_path

COMPACT = [  # most important first: narrow panels clip from the right
    ("st", "", 1),
    ("agent", "Agent", 22),
    ("status", "Status", 22),
    ("project", "Project", 16),
    ("task", "Task", 18),
    ("branch", "Branch", 12),
    ("elapsed", "Elapsed", 7),
    ("activity", "Activity", 10),
    ("approvals", "Appr", 4),
    ("model", "Model", 8),
]

FULL = COMPACT + [
    ("kind", "Kind", 11),
    ("id", "ID", 9),
    ("cwd", "Directory", 36),
]


class AgentTable(DataTable):
    """``full=True`` adds kind/id/cwd columns for the Sessions view."""

    # Replace DataTable's enter→select so that a mouse click (which DataTable
    # also turns into RowSelected) can never suspend the TUI into `attach`.
    BINDINGS = [Binding("enter", "request_attach", "Attach", show=False)]

    class AttachRequested(Message):
        def __init__(self, table: "AgentTable", via_keyboard: bool) -> None:
            self.table = table
            self.via_keyboard = via_keyboard
            super().__init__()

    def action_request_attach(self) -> None:
        if self.row_count:
            self.post_message(self.AttachRequested(self, via_keyboard=True))

    def on_click(self, event: Click) -> None:
        if event.chain == 2 and self.row_count:
            self.post_message(self.AttachRequested(self, via_keyboard=False))

    def __init__(self, *, full: bool = False, **kw) -> None:
        super().__init__(cursor_type="row", zebra_stripes=False, **kw)
        self._cols = FULL if full else COMPACT
        self._agents: dict[str, Agent] = {}
        self._order: list[str] = []

    def on_mount(self) -> None:
        for key, label, width in self._cols:
            self.add_column(label, key=key, width=width)

    @property
    def selected(self) -> Agent | None:
        if not self.row_count:
            return None
        try:
            key = self.coordinate_to_cell_key(self.cursor_coordinate).row_key.value
        except Exception:  # noqa: BLE001 — empty/transient table states
            return None
        return self._agents.get(key or "")

    def _cells(self, a: Agent, now: float) -> list[Text | str]:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        dim = "dim"
        cells: dict[str, Text | str] = {
            "st": styler.dot(a.status),
            "agent": Text(a.display_name, style="bold" if a.status.needs_attention else ""),
            "project": Text(a.project_name or "—", style="" if a.project_name else dim),
            "task": Text(a.task_title or "—", style="" if a.task_title else dim),
            "model": Text(a.model or "—", style="" if a.model else dim),
            "branch": Text(a.branch or "—", style="" if a.branch else dim),
            "status": styler.badge(a.status),
            "elapsed": duration(a.elapsed(now)),
            "activity": ago(a.last_activity, now),
            "approvals": Text(str(a.pending_approvals) if a.pending_approvals else "·",
                              style=f"bold {styler.colors[a.status]}" if a.pending_approvals
                              else dim),
            "kind": Text(a.kind, style=dim),
            "id": a.id or "—",
            "cwd": Text(shorten_path(a.cwd, 36), style=dim),
        }
        if a.waiting_for and a.status.needs_attention:
            cells["status"].append(f" · {a.waiting_for}", style=dim)
        return [cells[k] for k, _, _ in self._cols]

    def update_agents(self, agents: list[Agent]) -> None:
        now = time.time()
        selected = self.selected.key if self.selected else None
        new_order = [a.key for a in agents]
        self._agents = {a.key: a for a in agents}
        if new_order != self._order:
            # structure changed: rebuild, then restore the cursor by key
            self.clear()
            for a in agents:
                self.add_row(*self._cells(a, now), key=a.key)
            self._order = new_order
            if selected in self._agents:
                self.move_cursor(row=new_order.index(selected), animate=False)
        else:
            for a in agents:
                for (col, _, _), value in zip(self._cols, self._cells(a, now)):
                    self.update_cell(a.key, col, value)
