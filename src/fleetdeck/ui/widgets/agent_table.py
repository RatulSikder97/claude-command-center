"""Agent dashboard table, updated in place so the cursor never jumps."""

from __future__ import annotations

import time

from rich.text import Text
from textual.binding import Binding
from textual.events import Click, Resize
from textual.message import Message
from textual.widgets import DataTable

from ...models import Agent, AgentStatus
from ..style import ago, duration, shorten_path

COMPACT = [  # priority order: columns are dropped from the end when space runs out
    ("st", "", 1),
    ("agent", "Agent", 20),
    ("status", "Status", 21),
    ("project", "Project", 16),
    ("account", "Account", 11),
    ("task", "Task", 16),
    ("branch", "Branch", 12),
    ("elapsed", "Elapsed", 7),
    ("activity", "Activity", 10),
    ("approvals", "Appr", 4),
    ("model", "Model", 8),
]

FULL = COMPACT[:4] + [("id", "ID", 9), ("kind", "Kind", 11)] + COMPACT[4:] + [
    ("cwd", "Directory", 36),
]

ALWAYS = {"st", "agent", "status"}
CELL_PADDING = 2  # DataTable pads each cell by one column on both sides
GROW = {"agent": 16, "task": 24, "project": 6}  # where spare width goes, and how much


def fit_columns(columns: list[tuple[str, str, int]], available: int
                ) -> list[tuple[str, str, int]]:
    """Pick the columns that fit ``available`` cells, in priority order, then
    hand leftover width to the columns that benefit most from it."""
    if available <= 0:
        return list(columns)
    chosen: list[tuple[str, str, int]] = []
    used = 0
    for key, label, width in columns:
        need = width + CELL_PADDING
        if key in ALWAYS or used + need <= available:
            chosen.append((key, label, width))
            used += need
        else:
            break  # keep strict priority: never show a later column without earlier ones
    spare = available - used
    grown = []
    for key, label, width in chosen:
        extra = min(GROW.get(key, 0), max(0, spare))
        spare -= extra
        grown.append((key, label, width + extra))
    return grown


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
        self._base_cols = FULL if full else COMPACT
        self._show_account = False
        self._all_cols = self._columns_for(False)
        self._cols = list(self._all_cols)
        self._agents: dict[str, Agent] = {}
        self._rows: list[Agent] = []
        self._order: list[str] = []

    def on_mount(self) -> None:
        self._apply_columns(self._cols)

    def _columns_for(self, show_account: bool) -> list[tuple[str, str, int]]:
        return [c for c in self._base_cols if show_account or c[0] != "account"]

    def set_show_account(self, show: bool) -> None:
        """The Account column only earns its space with more than one account."""
        if show == self._show_account:
            return
        self._show_account = show
        self._all_cols = self._columns_for(show)
        width = self.size.width
        cols = fit_columns(self._all_cols, width - 1) if width else list(self._all_cols)
        selected = self.selected.key if self.selected else None
        self._apply_columns(cols)
        if self._rows:
            self.update_agents(self._rows, keep=selected)

    def _apply_columns(self, cols: list[tuple[str, str, int]]) -> None:
        self._cols = cols
        self.clear(columns=True)
        for key, label, width in cols:
            self.add_column(label, key=key, width=width)
        self._order = []  # force a full row rebuild

    def on_resize(self, event: Resize) -> None:
        # leave a cell for the vertical scrollbar
        cols = fit_columns(self._all_cols, event.size.width - 1)
        if cols != self._cols:
            selected = self.selected.key if self.selected else None
            self._apply_columns(cols)
            if self._rows:
                self.update_agents(self._rows, keep=selected)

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
            "account": Text.assemble(
                ("◆ " if a.provider == "claude" else "◎ ",
                 styler.colors[AgentStatus.PERMISSION] if a.provider == "claude"
                 else styler.colors[AgentStatus.RUNNING]),
                (a.account or "—", "" if a.account else dim)),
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

    def update_agents(self, agents: list[Agent], keep: str | None = None) -> None:
        now = time.time()
        selected = keep or (self.selected.key if self.selected else None)
        self._rows = list(agents)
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
