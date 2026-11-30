"""Modal dialogs. Each returns its result via ``dismiss``."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Awaitable, Callable

from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button, Checkbox, Input, Label, ListItem, ListView, RichLog, Select, Static, TextArea,
)

from ...config import DEFAULT_KEYBINDINGS
from ...models import PROJECT_GROUPS, SAFE_PERMISSION_MODES, Project, Template
from ..style import PRIORITY_LABELS


# ---------------------------------------------------------------- confirm
class ConfirmModal(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "dismiss(False)", "Cancel"),
                Binding("y", "dismiss(True)", "Yes", show=False)]

    def __init__(self, title: str, body: str, confirm: str = "Confirm",
                 danger: bool = True) -> None:
        super().__init__()
        self._title, self._body, self._confirm, self._danger = title, body, confirm, danger

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small"):
            yield Label(self._title, classes="dialog-title")
            yield Static(self._body, classes="dialog-body")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="no")
                yield Button(f"{self._confirm} (y)", id="yes",
                             variant="error" if self._danger else "primary")

    def on_mount(self) -> None:
        self.query_one("#no", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")


# ------------------------------------------------------------- agent form
@dataclass(slots=True)
class AgentRequest:
    project_id: int
    title: str
    prompt: str
    priority: int
    model: str | None
    permission_mode: str
    use_worktree: bool
    queue_only: bool
    depends_on: int | None = None
    account: str | None = None


class AgentForm(ModalScreen[AgentRequest | None]):
    """New agent (launch now) or new task (queue) — same fields."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel"),
                Binding("ctrl+s", "submit", "Submit")]

    def __init__(self, projects: list[Project], *, project_id: int | None,
                 templates: list[Template], queue_only: bool, default_model: str | None,
                 default_mode: str, open_tasks: list[tuple[str, int]] | None = None,
                 accounts: list[tuple[str, str, str]] | None = None,
                 account: str | None = None) -> None:
        super().__init__()
        self.open_tasks = open_tasks or []
        self.accounts = accounts or []  # (name, icon, provider)
        self.account = account
        self.projects = projects
        self.project_id = project_id
        self.templates = templates
        self.queue_only = queue_only
        self.default_model = default_model
        self.default_mode = default_mode

    def compose(self) -> ComposeResult:
        title = "Queue task" if self.queue_only else "New agent"
        with Vertical(classes="dialog"):
            yield Label(title, classes="dialog-title")
            yield Label("Project", classes="field-label")
            with Horizontal(classes="row"):
                with Vertical():
                    yield Select([(f"{p.name}  ({p.group})", p.id) for p in self.projects],
                                 value=self.project_id if self.project_id is not None
                                 else (self.projects[0].id if self.projects else Select.NULL),
                                 allow_blank=False, id="project")
                if len(self.accounts) > 1:
                    with Vertical(classes="narrow"):
                        yield Select([(f"{icon} {name}", name) for name, icon, _ in self.accounts],
                                     value=self.account or self.accounts[0][0],
                                     allow_blank=False, id="account")
            with Horizontal(classes="row"):
                with Vertical():
                    yield Label("Title", classes="field-label")
                    yield Input(placeholder="Short title (optional)", id="title")
                with Vertical(classes="narrow"):
                    yield Label("Template", classes="field-label")
                    yield Select([(t.name, t.id) for t in self.templates],
                                 prompt="none", id="template")
            yield Label("Prompt", classes="field-label")
            yield TextArea(id="prompt", soft_wrap=True, show_line_numbers=False)
            with Horizontal(classes="row"):
                with Vertical():
                    yield Label("Model (optional)", classes="field-label")
                    yield Input(value=self.default_model or "",
                                placeholder=self._model_hint(self.account), id="model")
                with Vertical():
                    yield Label("Permission mode", classes="field-label")
                    yield Select([(m, m) for m in SAFE_PERMISSION_MODES],
                                 value=self.default_mode, allow_blank=False, id="mode")
                    yield Static("", id="mode-hint", classes="hint")
                with Vertical():
                    yield Label("Priority", classes="field-label")
                    yield Select([(v, k) for k, v in PRIORITY_LABELS.items()],
                                 value=1 if not self.queue_only else 3,
                                 allow_blank=False, id="priority")
            yield Label("Run after (optional): starts only when that task completes; "
                        "cancelled if it fails", classes="field-label")
            yield Select(self.open_tasks, prompt="no prerequisite", id="after",
                         disabled=not self.open_tasks)
            with Horizontal(classes="row"):
                yield Checkbox("Isolate in git worktree", id="worktree")
                yield Checkbox("Queue instead of launching now", value=self.queue_only,
                               id="queue")
            yield Static("", id="form-error", classes="error-text")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Queue" if self.queue_only else "Launch  ⌃S", id="submit",
                             variant="primary")

    def on_mount(self) -> None:
        self.query_one("#prompt", TextArea).focus()

    def _provider(self, account: str | None) -> str:
        return next((p for n, _, p in self.accounts if n == account), "claude")

    def _model_hint(self, account: str | None) -> str:
        return ("e.g. gpt-5 (Codex)" if self._provider(account) == "codex"
                else "e.g. opus, sonnet")

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "account" and event.value is not Select.NULL:
            codex = self._provider(str(event.value)) == "codex"
            self.query_one("#model", Input).placeholder = self._model_hint(str(event.value))
            worktree = self.query_one("#worktree", Checkbox)
            worktree.disabled = codex  # Codex has no worktree flag
            if codex:
                worktree.value = False
            self.query_one("#mode-hint", Static).update(
                "Codex: plan = read-only sandbox, otherwise workspace-write" if codex else "")
            return
        if event.select.id == "template" and event.value is not Select.NULL:
            tpl = next((t for t in self.templates if t.id == event.value), None)
            if tpl:
                self.query_one("#prompt", TextArea).text = tpl.body
                title = self.query_one("#title", Input)
                if not title.value:
                    title.value = tpl.name

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "queue":
            self.query_one("#submit", Button).label = "Queue" if event.value else "Launch  ⌃S"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "submit":
            self.action_submit()
        else:
            self.dismiss(None)

    def action_submit(self) -> None:
        prompt = self.query_one("#prompt", TextArea).text.strip()
        project = self.query_one("#project", Select).value
        err = self.query_one("#form-error", Static)
        if project is Select.NULL:
            err.update("Add a project first (p).")
            return
        if not prompt:
            err.update("Prompt is required.")
            return
        if "{" in prompt and "}" in prompt and any(
                f"{{{w}}}" in prompt for w in ("area", "file", "feature")):
            err.update("Fill in the template placeholders ({…}) first.")
            return
        self.dismiss(AgentRequest(
            project_id=int(project),  # type: ignore[arg-type]  # Select value is the project id
            title=self.query_one("#title", Input).value.strip() or prompt.splitlines()[0][:60],
            prompt=prompt,
            priority=int(self.query_one("#priority", Select).value),  # type: ignore[arg-type]
            model=self.query_one("#model", Input).value.strip() or None,
            permission_mode=str(self.query_one("#mode", Select).value),
            use_worktree=self.query_one("#worktree", Checkbox).value,
            queue_only=self.query_one("#queue", Checkbox).value,
            depends_on=(None if self.query_one("#after", Select).value is Select.NULL
                        else int(self.query_one("#after", Select).value)),  # type: ignore[arg-type]  # task id
            account=(str(self.query_one("#account", Select).value)
                     if self.query("#account") else None),
        ))


class FollowUpForm(ModalScreen[str | None]):
    """Send a new instruction to a finished session (`claude --bg --resume`)."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel"),
                Binding("ctrl+s", "submit", "Send")]

    def __init__(self, agent_name: str, project_name: str, last_task: str | None,
                 will_stop: bool) -> None:
        super().__init__()
        self.agent_name, self.project_name = agent_name, project_name
        self.last_task, self.will_stop = last_task, will_stop

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(f"Follow up · {self.agent_name}", classes="dialog-title")
            info = f"Project: {self.project_name}"
            if self.last_task:
                info += f"\nLast task: {self.last_task}"
            info += "\nThe session continues its conversation in the background."
            if self.will_stop:
                info += ("\nIts finished process is stopped first so it resumes in place "
                         "instead of forking a copy; the conversation is kept.")
            yield Static(Text(info, style="dim"))
            yield Label("Prompt", classes="field-label")
            yield TextArea(id="prompt", soft_wrap=True, show_line_numbers=False)
            yield Static("", id="form-error", classes="error-text")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Send  ⌃S", id="submit", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#prompt", TextArea).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "submit":
            self.action_submit()
        else:
            self.dismiss(None)

    def action_submit(self) -> None:
        prompt = self.query_one("#prompt", TextArea).text.strip()
        if not prompt:
            self.query_one("#form-error", Static).update("Prompt is required.")
            return
        self.dismiss(prompt)


# ----------------------------------------------------------- project form
@dataclass(slots=True)
class ProjectRequest:
    name: str
    path: str
    group: str
    environment: str
    always_worktree: bool
    test_command: str
    instructions: str
    account: str | None = None


class ProjectForm(ModalScreen[ProjectRequest | None]):
    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel"),
                Binding("ctrl+s", "submit", "Save")]

    def __init__(self, environments: list[str], project: Project | None = None, *,
                 accounts: list[tuple[str, str, str]] | None = None,
                 existing_paths: set[str] | None = None) -> None:
        super().__init__()
        self.project = project
        self.environments = environments
        self.existing = existing_paths or set()
        self.accounts = accounts or []

    def compose(self) -> ComposeResult:
        p = self.project
        with Vertical(classes="dialog"):
            yield Label("Edit project" if p else "Add project", classes="dialog-title")
            yield Label("Directory", classes="field-label")
            yield Input(value=p.path if p else os.getcwd(), id="path", disabled=p is not None)
            with Horizontal(classes="row"):
                with Vertical():
                    yield Label("Name", classes="field-label")
                    yield Input(value=p.name if p else "", placeholder="defaults to folder name",
                                id="name")
                with Vertical(classes="narrow"):
                    yield Label("Group", classes="field-label")
                    yield Select([(g.capitalize(), g) for g in PROJECT_GROUPS],
                                 value=p.group if p else "personal", allow_blank=False,
                                 id="group")
                with Vertical(classes="narrow"):
                    yield Label("Environment", classes="field-label")
                    yield Select([(e, e) for e in self.environments],
                                 value=(p.environment if p and p.environment in self.environments
                                        else self.environments[0]),
                                 allow_blank=False, id="environment")
            if len(self.accounts) > 1:
                yield Label("Default account for agents launched here", classes="field-label")
                yield Select([(f"{icon} {name}", name) for name, icon, _ in self.accounts],
                             value=(p.account if p and p.account in
                                    {a[0] for a in self.accounts} else Select.NULL),
                             prompt="active account", id="account")
            yield Label("Test command (run with x, in the agent's directory)",
                        classes="field-label")
            yield Input(value=p.test_command if p else "", placeholder="e.g. npm test",
                        id="test")
            yield Label("Project instructions (appended to the system prompt of agents "
                        "launched here)", classes="field-label")
            yield TextArea(p.instructions if p else "", id="instructions", soft_wrap=True)
            yield Checkbox("Always isolate agents in a git worktree",
                           value=p.always_worktree if p else False, id="worktree")
            yield Static("", id="form-error", classes="error-text")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save  ⌃S", id="submit", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#name" if self.project else "#path", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "submit":
            self.action_submit()
        else:
            self.dismiss(None)

    def action_submit(self) -> None:
        err = self.query_one("#form-error", Static)
        raw = self.query_one("#path", Input).value.strip()
        path = os.path.realpath(os.path.expanduser(raw)) if raw else ""
        if self.project is None:
            if not path or not os.path.isdir(path):
                err.update(f"Not a directory: {raw or '(empty)'}")
                return
            if path in self.existing:
                err.update("That directory is already registered.")
                return
            if path in ("/", os.path.expanduser("~")):
                err.update("Register a project directory, not / or your home directory.")
                return
        name = self.query_one("#name", Input).value.strip() or os.path.basename(path)
        self.dismiss(ProjectRequest(
            name=name,
            path=path if self.project is None else self.project.path,
            group=str(self.query_one("#group", Select).value),
            environment=str(self.query_one("#environment", Select).value),
            always_worktree=self.query_one("#worktree", Checkbox).value,
            test_command=self.query_one("#test", Input).value.strip(),
            instructions=self.query_one("#instructions", TextArea).text.strip(),
            account=(None if not self.query("#account") or
                     self.query_one("#account", Select).value is Select.NULL
                     else str(self.query_one("#account", Select).value)),
        ))


# -------------------------------------------------------- account switcher
@dataclass(slots=True)
class AccountRow:
    name: str
    provider: str
    icon: str
    home: str | None
    logged_in: bool | None
    label: str
    detail: str


class AccountSwitcher(ModalScreen[str | None]):
    """Pick the active account: the default for new agents."""

    BINDINGS = [Binding("escape,ctrl+a", "dismiss(None)", "Close")]

    def __init__(self, rows: list[AccountRow], active: str) -> None:
        super().__init__()
        self.rows = rows
        self.active = active

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small", id="account-dialog"):
            yield Label("Switch account", classes="dialog-title")
            yield Static(Text("The active account is the default for new agents. Agents from "
                              "every account stay visible; filter them in the sidebar.",
                              style="dim"))
            yield ListView(id="account-list")
            yield Static(Text("⏎ make active · esc close · add accounts with "
                              "`fleetdeck accounts --discover --save`", style="dim"),
                         classes="hint")

    def on_mount(self) -> None:
        lv = self.query_one("#account-list", ListView)
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        from ...models import AgentStatus
        for r in self.rows:
            t = Text()
            t.append("● " if r.name == self.active else "  ",
                     style=f"bold {styler.colors[AgentStatus.RUNNING]}")
            t.append(f"{r.icon} ", style=(styler.colors[AgentStatus.PERMISSION]
                                          if r.provider == "claude"
                                          else styler.colors[AgentStatus.RUNNING]))
            t.append(r.name, style="bold")
            t.append(f"  {'Claude Code' if r.provider == 'claude' else 'Codex (ChatGPT)'}",
                     style="dim")
            t.append("\n    ")
            if r.logged_in:
                t.append("signed in", style=styler.colors[AgentStatus.RUNNING])
                if r.label:
                    t.append(f" · {r.label}")
            elif r.logged_in is False:
                t.append("not signed in", style=styler.colors[AgentStatus.FAILED])
            else:
                t.append("checking…", style="dim")
            if r.detail:
                t.append(f" · {r.detail}", style="dim")
            t.append(f"\n    {r.home or 'default location'}", style="dim")
            lv.append(ListItem(Static(t)))
        names = [r.name for r in self.rows]
        lv.index = names.index(self.active) if self.active in names else 0
        lv.focus()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is not None and 0 <= idx < len(self.rows):
            self.dismiss(self.rows[idx].name)


# ------------------------------------------------------------ text viewer
class TextViewer(ModalScreen[None]):
    """Full-screen viewer for logs / diffs, optionally live-refreshing."""

    BINDINGS = [Binding("escape,q", "dismiss(None)", "Close"),
                Binding("r", "reload", "Reload")]

    def __init__(self, title: str, loader: Callable[[], Awaitable[str | Text]], *,
                 syntax: str | None = None, live: float | None = None) -> None:
        super().__init__()
        self._title, self._loader, self._syntax, self._live = title, loader, syntax, live
        self._last: str | None = None

    def compose(self) -> ComposeResult:
        with Vertical(classes="viewer"):
            yield Label(self._title, classes="dialog-title")
            yield RichLog(id="viewer-log", wrap=self._syntax is None, markup=False,
                          highlight=False, max_lines=20000)
            yield Static("esc close · r reload" + (" · live" if self._live else ""),
                         classes="hint")

    async def on_mount(self) -> None:
        await self.action_reload()
        if self._live:
            self.set_interval(self._live, self.action_reload)

    async def action_reload(self) -> None:
        try:
            text = await self._loader()
        except Exception as exc:  # noqa: BLE001 — surface any loader failure in the viewer
            text = f"error: {exc}"
        key = text.plain if isinstance(text, Text) else text
        if key == self._last:
            return
        self._last = key
        log = self.query_one("#viewer-log", RichLog)
        log.clear()
        if isinstance(text, Text):
            log.write(text if key.strip() else Text("(empty)", style="dim"))
        elif not text.strip():
            log.write(Text("(empty)", style="dim"))
        elif self._syntax:
            log.write(Syntax(text, self._syntax, theme="ansi_dark", word_wrap=False,
                             background_color="default"))
        else:
            log.write(Text.from_ansi(text))


# ------------------------------------------------------------------- help
HELP_TEXT = {
    "new_agent": "Launch a new background agent",
    "add_project": "Register a project directory",
    "attach": "Attach to the selected agent (TUI suspends)",
    "preview": "Preview the selected agent's live log",
    "logs": "Full-screen live logs",
    "diff": "Git diff of the agent's directory",
    "stop": "Stop agent (with confirmation)",
    "restart": "Restart agent via `claude respawn`",
    "search": "Search / filter",
    "pin": "Pin / unpin selected project",
    "new_task": "Queue a task for a project",
    "run_tests": "Run the project's test command",
    "toggle_dispatch": "Pause / resume task dispatch",
    "follow_up": "Follow up: send a new prompt to a finished agent",
    "terminal": "Open a shell in the agent's directory (ctrl+] leaves it)",
    "details_wider": "Widen the Details panel (or drag its left edge)",
    "details_narrower": "Narrow the Details panel",
    "sidebar_wider": "Widen the Projects panel (or drag its right edge)",
    "sidebar_narrower": "Narrow the Projects panel",
    "zoom_details": "Zoom Details to full width (again to restore)",
    "switch_account": "Switch the active account (default for new agents)",
    "refresh": "Refresh now",
    "view_dashboard": "Dashboard",
    "view_projects": "Projects",
    "view_sessions": "Agent sessions",
    "view_tasks": "Task queues",
    "view_settings": "Settings",
    "help": "This help",
    "quit": "Quit (agents keep running)",
}

VIEW_KEYS = [
    ("Projects view", "e edit/rename · delete remove · t pin"),
    ("Sessions view", "delete remove finished session (claude rm)"),
    ("Tasks view", "a new · y retry · c cancel · delete remove · +/- priority · m templates"),
    ("Everywhere", "tab switch panel · ctrl+p command palette · esc close dialog"),
]


class HelpScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape,q,question_mark", "dismiss(None)", "Close")]

    def __init__(self, keybindings: dict[str, str]) -> None:
        super().__init__()
        self.keybindings = keybindings

    def compose(self) -> ComposeResult:
        table = Table.grid(padding=(0, 3))
        table.add_column(style="bold #cba6f7", no_wrap=True)
        table.add_column()
        for action in DEFAULT_KEYBINDINGS:
            keys = self.keybindings.get(action, DEFAULT_KEYBINDINGS[action])
            pretty = " / ".join(k.replace("question_mark", "?").replace("slash", "/")
                                for k in keys.split(","))
            table.add_row(pretty, HELP_TEXT.get(action, action))
        extra = Table.grid(padding=(0, 3))
        extra.add_column(style="bold", no_wrap=True)
        extra.add_column(style="dim")
        for a, b in VIEW_KEYS:
            extra.add_row(a, b)
        legend = Text()
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        from ...models import AgentStatus
        for st in (AgentStatus.RUNNING, AgentStatus.WAITING, AgentStatus.PERMISSION,
                   AgentStatus.PLANNING, AgentStatus.COMPLETED, AgentStatus.FAILED,
                   AgentStatus.IDLE):
            legend.append_text(styler.badge(st))
            legend.append("   ")
        with Vertical(classes="dialog wide"):
            yield Label("Keyboard shortcuts", classes="dialog-title")
            with VerticalScroll():
                yield Static(table)
                yield Static("")
                yield Static(extra)
                yield Static("")
                yield Static(legend)
                yield Static(Text("\nRebind keys under `keybindings:` in config.yaml.",
                                  style="dim"))


# -------------------------------------------------------------- templates
class TemplatesModal(ModalScreen[None]):
    BINDINGS = [Binding("escape", "dismiss(None)", "Close"),
                Binding("ctrl+s", "save", "Save"),
                Binding("delete", "delete", "Delete")]

    def __init__(self, store) -> None:
        super().__init__()
        self.store = store

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Label("Prompt templates", classes="dialog-title")
            with Horizontal():
                yield ListView(id="tpl-list", classes="tpl-list")
                with Vertical():
                    yield Input(placeholder="Template name", id="tpl-name")
                    yield TextArea(id="tpl-body", soft_wrap=True)
                    yield Static("Use {area}-style placeholders for parts to fill in.",
                                 classes="hint")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Delete", id="delete", variant="error")
                yield Button("Close", id="close")
                yield Button("Save  ⌃S", id="save", variant="primary")

    def on_mount(self) -> None:
        self._reload()

    def _reload(self) -> None:
        lv = self.query_one("#tpl-list", ListView)
        lv.clear()
        self._items = self.store.list_templates()
        for t in self._items:
            lv.append(ListItem(Label(t.name)))

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        idx = event.list_view.index
        if idx is not None and 0 <= idx < len(self._items):
            t = self._items[idx]
            self.query_one("#tpl-name", Input).value = t.name
            self.query_one("#tpl-body", TextArea).text = t.body

    def action_save(self) -> None:
        name = self.query_one("#tpl-name", Input).value.strip()
        body = self.query_one("#tpl-body", TextArea).text.strip()
        if name and body:
            self.store.save_template(name, body)
            self.notify(f"Saved template {name!r}")
            self._reload()

    def action_delete(self) -> None:
        idx = self.query_one("#tpl-list", ListView).index
        if idx is not None and 0 <= idx < len(self._items):
            self.store.delete_template(self._items[idx].id)
            self._reload()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        {"save": self.action_save, "delete": self.action_delete}.get(
            event.button.id or "", lambda: self.dismiss(None))()
