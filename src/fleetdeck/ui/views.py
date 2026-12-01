"""Secondary views switched with Ctrl+2…5 (dashboard lives in app.py)."""

from __future__ import annotations

import math
import time

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Label, Select, Static, Switch

from ..config import THEMES, WORKTREE_MODES, Settings
from ..models import SAFE_PERMISSION_MODES, Agent, Project, Task, TaskStatus
from ..redact import redact
from .style import PRIORITY_LABELS, ago, duration, shorten_path
from .widgets.agent_table import AgentTable


class ProjectsView(Vertical):
    BINDINGS = [
        Binding("e", "app.edit_project", "Edit"),
        Binding("u", "app.project_account", "Account"),
        Binding("delete,backspace", "app.remove_project", "Remove"),
    ]

    def compose(self) -> ComposeResult:
        yield Static(" Projects", classes="view-title")
        yield DataTable(id="projects-table", cursor_type="row")

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        for key, label, w in [("pin", "", 2), ("name", "Name", 22), ("account", "Account", 12),
                              ("group", "Group", 9),
                              ("env", "Env", 10), ("agents", "Active", 7),
                              ("queued", "Queued", 7), ("wt", "Worktree", 9),
                              ("test", "Test cmd", 16), ("path", "Path", 50)]:
            t.add_column(label, key=key, width=w)

    @property
    def selected_project_id(self) -> int | None:
        t = self.query_one(DataTable)
        if not t.row_count:
            return None
        key = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        return int(key) if key else None

    def update_data(self, projects: list[Project], agents: list[Agent],
                    tasks: list[Task]) -> None:
        t = self.query_one(DataTable)
        sel = self.selected_project_id
        t.clear()
        for p in projects:
            active = sum(1 for a in agents if a.project_id == p.id and a.status.is_active)
            queued = sum(1 for x in tasks if x.project_id == p.id
                         and x.status is TaskStatus.QUEUED)
            t.add_row("★" if p.pinned else "", Text(p.name, style="bold"),
                      Text(p.account or "↳ active", style="" if p.account else "dim"), p.group,
                      p.environment, str(active or "·"), str(queued or "·"),
                      "always" if p.always_worktree else "auto",
                      p.test_command or "—", shorten_path(p.path, 50), key=str(p.id))
        if sel is not None:
            ids = [p.id for p in projects]
            if sel in ids:
                t.move_cursor(row=ids.index(sel), animate=False)


class SessionsView(Vertical):
    BINDINGS = [Binding("delete,backspace", "app.remove_session", "Remove session")]

    def compose(self) -> ComposeResult:
        yield Static(" Agent sessions — every session `claude agents --json --all` reports",
                     classes="view-title")
        yield AgentTable(full=True, id="sessions-table")


class TasksView(Vertical):
    BINDINGS = [
        Binding("y", "app.retry_task", "Retry"),
        Binding("c", "app.cancel_task", "Cancel"),
        Binding("delete,backspace", "app.delete_task", "Delete"),
        Binding("plus,equals_sign", "app.task_priority(-1)", "Priority ↑"),
        Binding("minus", "app.task_priority(1)", "Priority ↓"),
        Binding("m", "app.templates", "Templates"),
    ]

    def compose(self) -> ComposeResult:
        yield Static(" Task queues", id="tasks-title", classes="view-title")
        yield DataTable(id="tasks-table", cursor_type="row")

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        for key, label, w in [("id", "#", 5), ("prio", "Priority", 10),
                              ("project", "Project", 18), ("title", "Title", 34),
                              ("status", "Status", 12), ("agent", "Agent", 30),
                              ("tries", "Tries", 5), ("age", "Created", 12),
                              ("dur", "Duration", 9), ("error", "Error", 40)]:
            t.add_column(label, key=key, width=w)

    @staticmethod
    def _title(task: Task) -> Text:
        t = Text()
        if task.is_follow_up:
            t.append("↻ ", style="bold")
        t.append(redact(task.title))
        if task.depends_on:
            t.append(f"  after #{task.depends_on}", style="dim")
        return t

    @property
    def selected_task_id(self) -> int | None:
        t = self.query_one(DataTable)
        if not t.row_count:
            return None
        key = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        return int(key) if key else None

    def update_data(self, tasks: list[Task], projects: dict[int, Project], *,
                    paused: bool, max_agents: int) -> None:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        title = self.query_one("#tasks-title", Static)
        counts = {s: sum(1 for x in tasks if x.status is s) for s in TaskStatus}
        title.update(Text.assemble(
            " Task queues   ",
            (f"dispatch {'PAUSED' if paused else 'on'}", "bold"),
            f"  ·  max {max_agents} concurrent  ·  "
            f"{counts[TaskStatus.QUEUED]} queued  {counts[TaskStatus.RUNNING]} running  "
            f"{counts[TaskStatus.BLOCKED]} blocked  {counts[TaskStatus.FAILED]} failed   ",
            ("z pause/resume · a new task", "dim"),
        ))
        t = self.query_one(DataTable)
        sel = self.selected_task_id
        t.clear()
        now = time.time()
        for x in tasks:
            p = projects.get(x.project_id)
            dur = None
            if x.started_at:
                dur = (x.finished_at or now) - x.started_at
            t.add_row(str(x.id), PRIORITY_LABELS.get(x.priority, str(x.priority)),
                      p.name if p else "?", self._title(x), styler.task_status(x.status),
                      x.agent_name or "—", str(x.attempts), ago(x.created_at, now),
                      duration(dur) if dur is not None else "—",
                      Text(redact(x.error or ""), style="red"), key=str(x.id))
        ids = [x.id for x in tasks]
        if sel in ids:
            t.move_cursor(row=ids.index(sel), animate=False)


class SettingsView(VerticalScroll):
    def __init__(self, settings: Settings, config_path: str, **kw) -> None:
        super().__init__(**kw)
        self.settings = settings
        self.config_path = config_path

    def compose(self) -> ComposeResult:
        s = self.settings
        yield Static(" Settings", classes="view-title")
        yield Static(Text(f" Saved to {self.config_path}. Keybindings and environments are "
                          "edited in that file.", style="dim"))
        with Vertical(classes="settings-form"):
            for label, widget in [
                ("Theme", Select(self._theme_options(s.theme), value=s.theme,
                                 allow_blank=False, id="set-theme")),
                ("Refresh interval (seconds)", Input(str(s.refresh_interval), id="set-refresh",
                                                     type="number")),
                ("Max concurrent agents", Input(str(s.max_concurrent_agents), id="set-max",
                                                type="integer")),
                ("Default permission mode", Select([(m, m) for m in SAFE_PERMISSION_MODES],
                                                   value=s.default_permission_mode,
                                                   allow_blank=False, id="set-mode")),
                ("Default model (blank = Claude default)",
                 Input(s.default_model or "", id="set-model")),
                ("Worktree isolation", Select([(m, m) for m in WORKTREE_MODES],
                                              value=s.worktree_isolation, allow_blank=False,
                                              id="set-worktree")),
            ]:
                with Horizontal(classes="setting-row"):
                    yield Label(label, classes="setting-label")
                    yield widget
            for label, wid, value in [
                ("Show interactive sessions", "set-inter", s.show_interactive_sessions),
                ("Pause task dispatch", "set-paused", s.dispatch_paused),
                ("Toast notifications", "set-toast", s.notifications.toast),
                ("Terminal bell", "set-bell", s.notifications.bell),
                ("Desktop notifications", "set-desktop", s.notifications.desktop),
            ]:
                with Horizontal(classes="setting-row"):
                    yield Label(label, classes="setting-label")
                    yield Switch(value=value, id=wid)
            with Horizontal(classes="dialog-buttons"):
                yield Button("Save settings", id="settings-save", variant="primary")

    def collect(self) -> Settings:
        s = self.settings
        q = self.query_one

        def num(wid: str, cast, current):
            try:
                return cast(q(wid, Input).value)
            except ValueError:
                return current

        s.theme = str(q("#set-theme", Select).value)
        interval = num("#set-refresh", float, s.refresh_interval)
        if not math.isfinite(interval):
            interval = s.refresh_interval
        s.refresh_interval = min(300.0, max(0.5, interval))
        s.max_concurrent_agents = max(1, min(64, num("#set-max", int, s.max_concurrent_agents)))
        s.default_permission_mode = str(q("#set-mode", Select).value)
        s.default_model = q("#set-model", Input).value.strip() or None
        s.worktree_isolation = str(q("#set-worktree", Select).value)
        s.show_interactive_sessions = q("#set-inter", Switch).value
        s.dispatch_paused = q("#set-paused", Switch).value
        s.notifications.toast = q("#set-toast", Switch).value
        s.notifications.bell = q("#set-bell", Switch).value
        s.notifications.desktop = q("#set-desktop", Switch).value
        return s

    def sync_from_settings(self) -> None:
        """Reflect changes made elsewhere (e.g. z toggling dispatch)."""
        if self.is_mounted:
            self.query_one("#set-paused", Switch).value = self.settings.dispatch_paused
            theme = self.app.theme
            select = self.query_one("#set-theme", Select)
            select.set_options(self._theme_options(theme))
            select.value = theme

    @staticmethod
    def _theme_options(current: str) -> list[tuple[str, str]]:
        names = list(THEMES) if current in THEMES else [current, *THEMES]
        return [(t, t) for t in names]
