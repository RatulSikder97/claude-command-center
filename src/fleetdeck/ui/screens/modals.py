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
    terminal: bool = False  # plain `claude`/`codex` in your terminals use this one
    token: bool = False  # signs in with a Keychain token, not the CLI's own login
    agents: int = 0
    projects: tuple[str, ...] = ()


class AccountSwitcher(ModalScreen["tuple[str, str] | None"]):
    """Pick the active account, add one, sign in again, or remove one.

    Dismisses with (action, name): ("activate", n) | ("add", "") |
    ("login", n) | ("remove", n), or None.
    """

    BINDINGS = [Binding("escape,ctrl+a", "dismiss(None)", "Close"),
                Binding("a,plus", "add", "Add account"),
                Binding("l", "login", "Sign in"),
                Binding("o", "logout", "Sign out"),
                Binding("i", "terminals", "Terminals"),
                Binding("delete,backspace", "remove", "Remove")]

    def __init__(self, rows: list[AccountRow], active: str) -> None:
        super().__init__()
        self.rows = rows
        self.active = active

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small", id="account-dialog"):
            yield Label("Accounts", classes="dialog-title")
            yield Static(Text("The active account is the default for new agents. Agents from "
                              "every account stay visible; filter them in the sidebar.",
                              style="dim"))
            yield ListView(id="account-list")
            yield Static(Text("⏎ use this account (FleetDeck + your terminals) · a add · "
                              "l sign in again · o sign out · i set up terminals · "
                              "del remove · esc", style="dim"), classes="hint")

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
            if r.terminal:
                t.append("  ⌨ your terminals", style=f"bold {styler.colors[AgentStatus.COMPLETED]}")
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
        add = Text()
        add.append("  + ", style=f"bold {styler.colors[AgentStatus.PLANNING]}")
        add.append("Add account…", style="bold")
        add.append("  Claude Code or Codex (ChatGPT): installs the CLI if needed, then "
                   "signs in", style="dim")
        lv.append(ListItem(Static(add), id="add-account-row"))
        names = [r.name for r in self.rows]
        lv.index = names.index(self.active) if self.active in names else 0
        lv.focus()

    def _current(self) -> AccountRow | None:
        idx = self.query_one("#account-list", ListView).index
        return self.rows[idx] if idx is not None and 0 <= idx < len(self.rows) else None

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        row = self._current()
        if row is None:
            self.dismiss(("add", ""))
        elif row.logged_in is False:
            self.dismiss(("login", row.name))  # not signed in: activating it would fail
        else:
            self.dismiss(("activate", row.name))

    def action_add(self) -> None:
        self.dismiss(("add", ""))

    def action_terminals(self) -> None:
        self.dismiss(("terminals", ""))

    def action_login(self) -> None:
        row = self._current()
        if row is not None:
            self.dismiss(("login", row.name))

    def action_logout(self) -> None:
        row = self._current()
        if row is not None:
            self.dismiss(("logout", row.name))

    def action_remove(self) -> None:
        row = self._current()
        if row is not None:
            self.dismiss(("remove", row.name))


# -------------------------------------------------------- account manager
class AccountManager(ModalScreen[str | None]):
    """Everything about one account. Dismisses with an action: activate |
    login | logout | filter | remove | all, or None."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Close"),
                Binding("l", "dismiss('login')", "Sign in", show=False),
                Binding("o", "dismiss('logout')", "Sign out", show=False),
                Binding("delete,backspace", "dismiss('remove')", "Remove", show=False)]

    def __init__(self, row: AccountRow, active: bool) -> None:
        super().__init__()
        self.row = row
        self.active = active

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small", id="account-manager"):
            yield Label(f"{self.row.icon} {self.row.name}", classes="dialog-title")
            yield Static(id="account-info")
            yield ListView(id="account-actions")
            yield Static(Text("⏎ run · l sign in · o sign out · del remove · esc close",
                              style="dim"), classes="hint")

    def on_mount(self) -> None:
        from ...models import AgentStatus
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        c = styler.colors
        r = self.row
        info = Text()

        def row(key: str, value: Text | str) -> None:
            info.append(f"{key:<11}", style="dim")
            info.append_text(value if isinstance(value, Text) else Text(value))
            info.append("\n")

        row("Provider", "Claude Code" if r.provider == "claude" else "Codex (ChatGPT)")
        if r.logged_in:
            status = Text("signed in", style=c[AgentStatus.RUNNING])
            if r.label:
                status.append(f" · {r.label}", style="")
        elif r.logged_in is False:
            status = Text("not signed in", style=c[AgentStatus.FAILED])
        else:
            status = Text("checking…", style="dim")
        row("Status", status)
        if r.detail:
            row("", Text(r.detail, style="dim"))
        row("Login", "Keychain token (CLAUDE_CODE_OAUTH_TOKEN)" if r.token
            else "the CLI's own sign-in")
        row("Folder", r.home or "default location")
        row("Role", Text("● active (default for new agents)", style=c[AgentStatus.RUNNING])
            if self.active else Text("not active", style="dim"))
        row("Terminals", Text("⌨ plain `claude`/`codex` use it", style=c[AgentStatus.COMPLETED])
            if r.terminal else Text("not the terminal default", style="dim"))
        row("Agents", str(r.agents))
        row("Projects", ", ".join(r.projects) if r.projects else Text("none pinned to it",
                                                                     style="dim"))
        self.query_one("#account-info", Static).update(info)

        lv = self.query_one("#account-actions", ListView)
        self._actions: list[str] = []

        def add(action: str, title: str, hint: str, color: str | None = None) -> None:
            t = Text()
            t.append(title, style=f"bold {color}" if color else "bold")
            t.append(f"  {hint}", style="dim")
            lv.append(ListItem(Static(t)))
            self._actions.append(action)

        if not self.active and r.logged_in is not False:
            add("activate", "Use as active account", "default for new agents + your terminals")
        add("login", "Sign in again" if r.logged_in else "Sign in",
            "runs the CLI's own sign-in for this folder")
        if r.logged_in is not False:
            add("logout", "Sign out", "revoke this login on this machine",
                c[AgentStatus.PERMISSION])
        add("filter", "Show only its agents", "filter the agent list")
        add("remove", "Remove from FleetDeck", "stop showing and using it",
            c[AgentStatus.FAILED])
        add("all", "All accounts…", "switch, add, or manage the others")
        lv.index = 0
        lv.focus()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is not None and 0 <= idx < len(self._actions):
            self.dismiss(self._actions[idx])


# ------------------------------------------------------- project account
FOLLOW_ACTIVE = "__follow_active__"
GLOBAL_SWITCH = "__global__"


class ProjectAccountPicker(ModalScreen[str | None]):
    """Which account a project uses: its agents launch on it, and plain
    `claude` / `codex` use it inside the project's folder."""

    BINDINGS = [Binding("escape,u", "dismiss(None)", "Close"),
                Binding("g", "dismiss('__global__')", "Global default")]

    def __init__(self, project_name: str, current: str | None,
                 accounts: list[tuple[str, str, str]], active: str) -> None:
        super().__init__()
        self.project_name = project_name
        self.current = current
        self.accounts = accounts  # (name, icon, provider)
        self.active = active

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog small", id="project-account-dialog"):
            yield Label(f"Account for {self.project_name}", classes="dialog-title")
            yield Static(Text("New agents for this project launch on it, and plain `claude` / "
                              "`codex` use it inside this folder (with terminal switching set "
                              "up).", style="dim"))
            yield ListView(id="project-account-list")
            yield Static(Text("⏎ use for this project only · g change the global default "
                              "instead · esc close", style="dim"), classes="hint")

    def on_mount(self) -> None:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        from ...models import AgentStatus
        lv = self.query_one("#project-account-list", ListView)
        self._values = [FOLLOW_ACTIVE] + [name for name, _, _ in self.accounts]
        follow = Text()
        follow.append("● " if not self.current else "  ",
                      style=f"bold {styler.colors[AgentStatus.RUNNING]}")
        follow.append("↳ Follow the active account", style="bold")
        follow.append(f"  (now: {self.active})", style="dim")
        lv.append(ListItem(Static(follow)))
        for name, icon, provider in self.accounts:
            t = Text()
            t.append("● " if self.current == name else "  ",
                     style=f"bold {styler.colors[AgentStatus.RUNNING]}")
            t.append(f"{icon} ", style=(styler.colors[AgentStatus.PERMISSION]
                                        if provider == "claude"
                                        else styler.colors[AgentStatus.RUNNING]))
            t.append(name, style="bold")
            t.append(f"  {'Claude Code' if provider == 'claude' else 'Codex (ChatGPT)'}",
                     style="dim")
            lv.append(ListItem(Static(t)))
        lv.index = self._values.index(self.current) if self.current in self._values else 0
        lv.focus()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is not None and 0 <= idx < len(self._values):
            self.dismiss(self._values[idx])


# ------------------------------------------------------------ add account
@dataclass(slots=True)
class AddAccountRequest:
    provider: str
    name: str
    home: str | None  # None = the CLI's default location
    login_method: str
    install_argv: list[str] | None  # official install command, if the CLI is missing


class AddAccountForm(ModalScreen[AddAccountRequest | None]):
    """New account: pick provider + name; installs the CLI if missing, then the
    app runs the CLI's own sign-in in your terminal."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel"),
                Binding("ctrl+s", "submit", "Continue")]

    def __init__(self, *, taken: set[str], default_in_use: set[str],
                 installed: dict[str, str | None],
                 plans: dict[str, list]) -> None:
        super().__init__()
        self.taken = taken
        self.default_in_use = default_in_use  # providers whose default login is already added
        self.installed = installed  # provider -> path or None
        self.plans = plans  # provider -> [InstallPlan]
        self._home_edited = False
        self._suggested: set[str] = set()  # names we filled in (safe to replace)

    def compose(self) -> ComposeResult:
        from ...installer import CLAUDE_LOGIN_METHODS
        with Vertical(classes="dialog", id="add-account-dialog"):
            yield Label("Add account", classes="dialog-title")
            with Horizontal(classes="row"):
                with Vertical():
                    yield Label("Provider", classes="field-label")
                    yield Select([("◆ Claude Code", "claude"), ("◎ Codex (ChatGPT)", "codex")],
                                 value="claude", allow_blank=False, id="provider")
                with Vertical():
                    yield Label("Name", classes="field-label")
                    yield Input(id="name")
            yield Label("Sign-in method", classes="field-label")
            yield Select([(v[0], k) for k, v in CLAUDE_LOGIN_METHODS.items()],
                         value="claudeai", allow_blank=False, id="method")
            yield Label("Config folder (each account keeps its own login here)",
                        classes="field-label")
            yield Input(id="home")
            yield Checkbox("Use the CLI's default sign-in folder", id="use-default")
            yield Static("", id="install-note")
            yield Select([], prompt="install with…", id="install-method")
            yield Static("", id="form-error", classes="error-text")
            with Horizontal(classes="dialog-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Continue  ⌃S", id="submit", variant="primary")

    def on_mount(self) -> None:
        self._refresh_provider("claude")
        self.query_one("#name", Input).focus()

    SUGGESTIONS = ("work", "personal", "team", "client")

    def _suggest(self, provider: str) -> str:
        """A short name that gives a tidy folder: work -> ~/.claude-work."""
        base = "claude" if provider == "claude" else "chatgpt"
        pool = [f"{base}-{n}" if provider == "codex" else n for n in self.SUGGESTIONS]
        pool += [f"{base}-{i}" for i in range(2, 50)]
        return next((n for n in pool if n not in self.taken), base)

    def _refresh_provider(self, provider: str) -> None:
        from ...installer import CLAUDE_LOGIN_METHODS, CODEX_LOGIN_METHODS, default_home
        methods = CLAUDE_LOGIN_METHODS if provider == "claude" else CODEX_LOGIN_METHODS
        method = self.query_one("#method", Select)
        method.set_options([(v[0], k) for k, v in methods.items()])
        method.value = next(iter(methods))
        name = self.query_one("#name", Input)
        if not name.value or name.value in self._suggested:
            name.value = self._suggest(provider)
            self._suggested.add(name.value)
        if not self._home_edited:
            self.query_one("#home", Input).value = default_home(provider, name.value)
        default = self.query_one("#use-default", Checkbox)
        default.disabled = provider in self.default_in_use
        if default.disabled:
            default.value = False
        label = "Claude Code" if provider == "claude" else "Codex"
        note = self.query_one("#install-note", Static)
        inst = self.query_one("#install-method", Select)
        path = self.installed.get(provider)
        if path:
            note.update(Text(f"✓ {label} is installed ({path})", style="dim"))
            inst.display = False
        else:
            plans = self.plans.get(provider) or []
            if plans:
                note.update(Text(f"{label} isn't installed. FleetDeck will install it with "
                                 "the official command below (shown again before it runs):",
                                 style="bold"))
                inst.set_options([(p.display, i) for i, p in enumerate(plans)])
                inst.value = 0
                inst.display = True
            else:
                note.update(Text(f"{label} isn't installed and no installer was found "
                                 "(needs curl, Homebrew or npm). Install it, then try again.",
                                 style="bold red"))
                inst.display = False

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "provider" and event.value is not Select.NULL:
            self._refresh_provider(str(event.value))

    def on_input_changed(self, event: Input.Changed) -> None:
        from ...installer import default_home
        if event.input.id == "home" and event.input.has_focus:
            self._home_edited = True
        if event.input.id == "name" and not self._home_edited:
            provider = str(self.query_one("#provider", Select).value)
            self.query_one("#home", Input).value = default_home(provider, event.value.strip())

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "use-default":
            self.query_one("#home", Input).disabled = event.value

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "submit":
            self.action_submit()
        else:
            self.dismiss(None)

    def action_submit(self) -> None:
        from ...installer import validate_name
        err = self.query_one("#form-error", Static)
        provider = str(self.query_one("#provider", Select).value)
        name = self.query_one("#name", Input).value.strip()
        problem = validate_name(name, self.taken)
        if problem:
            err.update(problem)
            return
        use_default = self.query_one("#use-default", Checkbox).value
        home = None if use_default else os.path.expanduser(
            self.query_one("#home", Input).value.strip())
        if not use_default and not home:
            err.update("Choose a config folder, or use the CLI's default.")
            return
        install_argv = None
        if not self.installed.get(provider):
            plans = self.plans.get(provider) or []
            if not plans:
                err.update("This CLI isn't installed and can't be installed from here.")
                return
            idx = self.query_one("#install-method", Select).value
            install_argv = plans[int(idx) if idx is not Select.NULL else 0].argv
        self.dismiss(AddAccountRequest(provider, name, home,
                                       str(self.query_one("#method", Select).value),
                                       install_argv))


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
    "project_account": "Choose the selected project's account (agents + terminals there)",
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
