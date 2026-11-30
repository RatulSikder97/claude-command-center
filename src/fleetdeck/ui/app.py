"""FleetDeck — main Textual application."""

from __future__ import annotations

import functools
import os
import subprocess
import time
from pathlib import Path

from textual import on, work
from textual.actions import SkipAction
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.widgets import Button, ContentSwitcher, DataTable, Footer, Input, TextArea

from .. import gitinfo
from ..adapters.base import Backend, BackendError, CommandResult
from ..config import DEFAULT_KEYBINDINGS, Settings, save_settings
from ..db import Store
from ..gitinfo import GitCache
from ..models import Agent, AgentStatus, Project, Task, TaskStatus
from ..proc import kill_all, run
from ..redact import redact
from ..terminal import TerminalManager
from ..termrender import render as render_terminal
from ..services.dispatcher import Dispatcher
from ..services.fleet import Fleet
from ..services.monitor import Monitor, Snapshot, poll_due
from ..services.notifier import Notifier, notices_for
from .commands import CenterCommands
from .screens.modals import (
    AgentForm, AgentRequest, ConfirmModal, FollowUpForm, HelpScreen, ProjectForm,
    ProjectRequest,
    TemplatesModal, TextViewer,
)
from .style import Styler
from .views import ProjectsView, SessionsView, SettingsView, TasksView
from .widgets.agent_table import AgentTable
from .widgets.bottom import ActivityFeed
from .widgets.details import TABS, AgentDetails, TestRun
from .widgets.header import CenterHeader
from .widgets.sidebar import ALL, ProjectSidebar, Scope
from .widgets.splitter import Splitter
from .widgets.terminal import TerminalView

VIEWS = ("dashboard", "projects", "sessions", "tasks", "settings")


def _while_alive(handler):
    """Skip a UI handler once shutdown has begun.

    Textual can still deliver queued events (row highlighted, tab activated,
    focus…) while it is removing widgets; a handler that queries the DOM then
    raises NoMatches and the app exits with a traceback.
    """
    @functools.wraps(handler)
    def wrapper(self, *args, **kwargs):
        if not self._ui_alive():
            return None
        return handler(self, *args, **kwargs)
    return wrapper

_DESCRIPTIONS = {
    "new_agent": ("New agent", True), "add_project": ("Add project", True),
    "attach": ("Attach", False), "preview": ("Preview", False), "logs": ("Logs", True),
    "diff": ("Diff", True), "stop": ("Stop", True), "restart": ("Restart", False),
    "search": ("Filter", True), "pin": ("Pin", False), "new_task": ("Queue task", True),
    "run_tests": ("Tests", False), "toggle_dispatch": ("Dispatch", False),
    "follow_up": ("Follow up", True), "terminal": ("Terminal", False),
    "details_wider": ("Wider", False), "details_narrower": ("Narrower", False),
    "sidebar_wider": ("Sidebar wider", False), "sidebar_narrower": ("Sidebar narrower", False),
    "zoom_details": ("Zoom", False), "switch_account": ("Account", False),
    "refresh": ("Refresh", False), "view_dashboard": ("Dashboard", False),
    "view_projects": ("Projects", False), "view_sessions": ("Sessions", False),
    "view_tasks": ("Tasks", False), "view_settings": ("Settings", False),
    "help": ("Help", True), "quit": ("Quit", True),
}


PANELS = ("sidebar", "center", "details")


def _bindings() -> list[Binding]:
    out = [
        # ←/→ move between the dashboard panels; they fall through (SkipAction)
        # to text inputs, the terminal and the details tab bar.
        Binding("left", "panel(-1)", show=False, priority=True),
        Binding("right", "panel(1)", show=False, priority=True),
    ]
    for action, keys in DEFAULT_KEYBINDINGS.items():
        desc, show = _DESCRIPTIONS[action]
        out.append(Binding(keys, action, desc, show=show, id=action,
                           key_display={"question_mark": "?", "enter": "⏎"}.get(keys)))
    return out


class CommandCenterApp(App):
    CSS_PATH = "app.tcss"
    TITLE = "FleetDeck"
    COMMANDS = App.COMMANDS | {CenterCommands}
    BINDINGS = _bindings()

    def __init__(self, settings: Settings, store: Store, backend: "Backend | Fleet", *,
                 config_path: Path, demo: bool = False) -> None:
        self.settings = settings
        self.store = store
        multi = isinstance(backend, Fleet)
        self.fleet = backend if multi else Fleet.single(backend)
        self.backend = self.fleet.active.backend  # active account (compatibility)
        self.config_path = config_path
        self.demo = demo
        self.styler = Styler(settings.theme)
        self.git = GitCache(ttl=settings.git_refresh_interval)
        self.monitor = Monitor(
            self.backend,
            projects=lambda: self.projects,
            launches=store.launches,
            environments=self._monitor_envs,
            git=self.git,
            include_interactive=lambda: self.settings.show_interactive_sessions,
            members=(lambda: list(self.fleet)) if multi else None,
        )
        self.dispatcher = Dispatcher(store, self.fleet, settings)
        self.notifier = Notifier(settings.notifications)
        self.snapshot = Snapshot()
        self.projects: list[Project] = store.list_projects()
        self.tasks: list[Task] = []
        self.scope: Scope = ALL
        self.filter_text = ""
        self.test_runs: dict[str, TestRun] = {}
        self._polling = False
        self._last_git = 0.0
        self._last_logs = 0.0
        self._last_error: str | None = None
        self._poll_timer = None
        # NB: never name this `_closing`: Textual's MessagePump uses that flag and
        # post_message() drops every message while it's True (that broke quit).
        self._shutting_down = False
        self._focused = True  # terminal focus (AppFocus/AppBlur, if the terminal reports it)
        self._last_poll = 0.0
        self.terminals = TerminalManager()
        self.account_status: dict[str, object] = {}  # name -> accounts.AccountStatus
        super().__init__()

    # ------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        yield CenterHeader(id="header")
        with ContentSwitcher(id="views", initial="dashboard"):
            with Horizontal(id="dashboard"):
                yield ProjectSidebar(id="sidebar")
                yield Splitter(id="split-left")
                with Vertical(id="center"):
                    yield Input(placeholder="Filter agents by name, project, branch, task… "
                                "(f)", id="agent-filter")
                    yield AgentTable(id="agents")
                yield Splitter(id="split-right")
                yield AgentDetails(id="details")
            yield ProjectsView(id="projects")
            yield SessionsView(id="sessions")
            yield TasksView(id="tasks")
            yield SettingsView(self.settings, str(self.config_path), id="settings")
        yield ActivityFeed(id="activity")
        yield Footer()

    def on_mount(self) -> None:
        self.set_keymap(dict(self.settings.keybindings))
        self._set_panel_titles()
        self.query_one("#agents", AgentTable).set_show_account(len(self.fleet) > 1)
        self._update_account_chip()
        self._zoomed = False
        if self.settings.sidebar_width:
            self._set_panel_width("sidebar", self.settings.sidebar_width, save=False)
        if self.settings.details_width:
            self._set_panel_width("details", self.settings.details_width, save=False)
        try:
            self.theme = self.settings.theme
        except Exception:  # noqa: BLE001 — unknown theme name in config
            self.theme = "catppuccin-mocha"
        self.styler.set_theme(self.theme)
        self.theme_changed_signal.subscribe(self, self._on_theme_changed)
        header = self.query_one(CenterHeader)
        header.demo = self.demo
        for item in self.store.recent_activity(30):
            self.query_one(ActivityFeed).add(item)
        for err in self.settings.load_errors:
            self.log_activity("warning", f"config: {err}")
        self._get_version()
        self.query_one("#agents", AgentTable).focus()
        self._render_all()
        self._start_polling()
        if not self.projects and not self.demo:
            self.log_activity("info", "No projects yet — press p to register a directory.")

    def on_resize(self, event) -> None:
        width = event.size.width
        # details panel needs ~40 cols; keep at least ~60 for the agent table
        self.screen.set_class(width < 130, "-narrow")
        self.screen.set_class(width < 90, "-very-narrow")

    def _start_polling(self) -> None:
        if self._poll_timer is not None:
            self._poll_timer.stop()
        self._poll_timer = self.set_interval(self.settings.refresh_interval, self._poll_tick)
        self.poll_now()

    def _is_idle(self) -> bool:
        if not self._focused:
            return True
        if any(a.status.is_active for a in self.snapshot.agents):
            return False
        waiting = (TaskStatus.DISPATCHING, TaskStatus.RUNNING, TaskStatus.BLOCKED)
        if any(t.status in waiting for t in self.tasks):
            return False
        has_queued = any(t.status is TaskStatus.QUEUED for t in self.tasks)
        return not (has_queued and not self.settings.dispatch_paused)

    @_while_alive
    def _poll_tick(self) -> None:
        if poll_due(time.time(), self._last_poll, base=self.settings.refresh_interval,
                    idle_interval=self.settings.idle_refresh_interval, idle=self._is_idle()):
            self.poll_now()

    @_while_alive
    def on_app_focus(self) -> None:
        self._focused = True
        self.poll_now()  # catch up immediately when the user comes back

    def on_app_blur(self) -> None:
        self._focused = False

    @work(group="meta", exclusive=True)
    async def _get_version(self) -> None:
        # resolve account environments (Keychain tokens) before the first poll
        try:
            await self.fleet.resolve_envs()
        except Exception as exc:  # noqa: BLE001 — never block startup on a token lookup
            self.log_activity("warning", f"accounts: {exc}")
        labels = {"claude": "Claude Code", "codex": "Codex"}
        parts, seen = [], set()
        for m in self.fleet:
            if m.provider in seen:
                continue
            seen.add(m.provider)
            try:
                v = await m.backend.version()
            except BackendError as exc:
                self.log_activity("error", str(exc))
                v = None
            parts.append(f"{labels.get(m.provider, m.provider)} {v or '?'}")
        if self._ui_alive():
            self.query_one(CenterHeader).backend = (
                "simulated agents" if self.backend.is_demo else " · ".join(parts))
        self.poll_now()
        await self._probe_accounts()

    async def _probe_accounts(self) -> None:
        from ..accounts import AccountStatus, probe
        for m in self.fleet:
            if getattr(m.backend, "is_demo", False):
                self.account_status[m.name] = AccountStatus(
                    m.account, True, label="demo account", detail="simulated")
                continue
            try:
                self.account_status[m.name] = await probe(
                    m.account, env=m.env, claude_binary=self.settings.claude_binary,
                    codex_binary=self.settings.codex_binary)
            except Exception as exc:  # noqa: BLE001 — status is informational only
                self.account_status[m.name] = AccountStatus(m.account, None, error=str(exc))

    # ---------------------------------------------------------- accounts
    def _accounts_meta(self) -> list[tuple[str, str, str]]:
        return [(m.name, m.account.icon, m.provider) for m in self.fleet]

    def _update_account_chip(self) -> None:
        if not self._ui_alive():
            return
        header = self.query_one(CenterHeader)
        active = self.fleet.active
        header.account = active.name if len(self.fleet) > 1 else ""
        header.account_provider = active.provider

    def action_switch_account(self) -> None:
        from .screens.modals import AccountRow, AccountSwitcher
        rows = []
        for m in self.fleet:
            st = self.account_status.get(m.name)
            rows.append(AccountRow(
                m.name, m.provider, m.account.icon, m.account.home,
                getattr(st, "logged_in", None), getattr(st, "label", "") or "",
                getattr(st, "detail", "") or getattr(st, "error", "") or ""))

        def done(name: str | None) -> None:
            if not name or name == self.fleet.active_name:
                return
            self.fleet.active_name = name
            self.backend = self.fleet.active.backend
            self.settings.active_account = name
            if not self.demo:
                try:
                    save_settings(self.settings, self.config_path)
                except OSError:
                    pass
            self._update_account_chip()
            m = self.fleet.active
            self.log_activity("info", f"Active account: {m.account.icon} {name} "
                              f"({'Claude Code' if m.provider == 'claude' else 'Codex'})")
            self.notify(f"New agents will use {m.account.icon} {name}", timeout=3)

        self.push_screen(AccountSwitcher(rows, self.fleet.active_name), done)

    @_while_alive
    def _on_theme_changed(self, theme) -> None:
        self.styler.set_theme(theme.name)
        self.settings.theme = theme.name
        self._render_all()

    def _monitor_envs(self) -> list[dict[str, str]]:
        names = {"default"} | {p.environment for p in self.projects}
        return [self.settings.env_for(n) for n in sorted(names)]

    # ----------------------------------------------------------- polling
    def poll_now(self) -> None:
        if not self._polling:
            self._polling = True  # set before the worker starts: no double polls
            self._last_poll = time.time()
            self._poll_cycle()

    @work(group="poll", exclusive=False)
    async def _poll_cycle(self) -> None:
        try:
            snap = await self.monitor.poll()
            if not self._ui_alive():
                return
            try:
                events = await self.dispatcher.tick(snap)
            except Exception as exc:  # noqa: BLE001 — dispatcher bugs must not stop polling
                events = []
                self.log_activity("error", f"dispatcher: {exc!r}")
            for ev in events:
                self.log_activity(ev.level, ev.message, ev.project_id)
            if not self._ui_alive():
                return
            self._handle_snapshot(snap)
            now = time.time()
            if now - self._last_git >= self.settings.git_refresh_interval:
                self._last_git = now
                self._refresh_git()
            if now - self._last_logs >= self.settings.log_refresh_interval:
                self._last_logs = now
                self._refresh_selected_logs()
        finally:
            self._polling = False

    def _handle_snapshot(self, snap: Snapshot) -> None:
        self.tasks = self.store.list_tasks()
        by_id = {t.id: t for t in self.tasks}
        by_agent = {t.agent_id: t for t in self.tasks if t.agent_id}
        by_name = {t.agent_name: t for t in self.tasks if t.agent_name}
        for a in snap.agents:
            task = by_id.get(a.task_id) if a.task_id else None
            task = task or by_agent.get(a.id) or by_name.get(a.name)
            if task is not None:
                a.task_title, a.task_id = task.title, task.id
        header = self.query_one(CenterHeader)
        header.healthy = snap.ok
        if snap.errors:
            msg = snap.errors[0]
            if msg != self._last_error:
                self.log_activity("error", f"claude agents: {msg}")
            self._last_error = msg
        else:
            self._last_error = None
        self.snapshot = snap
        notices = notices_for(snap.transitions)
        prefs = self.settings.notifications
        for n in notices:
            self.log_activity(n.level, f"{n.title} {n.message}", n.project_id)
            if prefs.toast:
                self.notify(n.message, title=n.title,
                            severity="error" if n.level == "error" else
                            "warning" if n.level == "warning" else "information")
        if notices and prefs.bell:
            self.bell()
        self.notifier.external(notices)
        self._render_all()

    @work(group="git", exclusive=True)
    async def _refresh_git(self) -> None:
        await self.monitor.refresh_git(self.snapshot.agents)
        self._render_all()

    @work(group="logs", exclusive=True)
    async def _refresh_selected_logs(self, force: bool = False) -> None:
        if not self._ui_alive():
            return
        details = self.query_one(AgentDetails)
        if self.current_view != "dashboard" or (details.active_tab != "tab-logs" and not force):
            return
        agent = self.selected_agent
        if agent is None:
            return
        if not agent.controllable:
            details.set_logs(agent.key, "Logs are available for background sessions only "
                             "(`claude logs <id>`). This session runs in another terminal.")
            return
        try:
            res = await self.fleet.for_agent(agent).backend.logs(agent.id or "",
                                                                 self._env_for(agent))
        except Exception as exc:  # noqa: BLE001 — show the error instead of crashing
            res = CommandResult(False, f"could not read logs: {exc}")
        if not self._ui_alive():
            return
        details.set_logs(agent.key, res.output, tail=self.settings.log_lines)

    # ---------------------------------------------------------- rendering
    @property
    def current_view(self) -> str:
        return self.query_one("#views", ContentSwitcher).current or "dashboard"

    def _visible_agents(self) -> list[Agent]:
        projects = {p.id: p for p in self.projects}
        q = self.filter_text.lower()
        out = []
        for a in self.snapshot.agents:
            if not self.scope.matches(a, projects):
                continue
            if q and not any(q in (v or "").lower() for v in (
                    a.display_name, a.project_name, a.branch, a.task_title, a.status.label,
                    a.cwd, a.id, a.waiting_for)):
                continue
            out.append(a)
        return out

    def _ui_alive(self) -> bool:
        """False once shutdown starts: late worker results must not touch widgets."""
        if self._shutting_down or not self.is_running or not self.screen_stack:
            return False
        try:
            self.screen_stack[0].query_one(CenterHeader)
        except NoMatches:
            return False
        return True

    def _render_all(self) -> None:
        if not self._ui_alive():
            return
        self.projects = self.store.list_projects()
        agents = self.snapshot.agents
        header = self.query_one(CenterHeader)
        header.active = sum(1 for a in agents if a.status.is_active)
        header.attention = sum(1 for a in agents
                               if a.status in (AgentStatus.PERMISSION, AgentStatus.WAITING))
        header.total_agents = len(agents)
        header.projects = len(self.projects)
        header.queued = sum(1 for t in self.tasks if t.status is TaskStatus.QUEUED)
        header.paused = self.settings.dispatch_paused
        view = self.current_view
        if view == "dashboard":
            visible = self._visible_agents()
            self.query_one(ProjectSidebar).update_data(self.projects, agents,
                                                       self._accounts_meta())
            self.query_one("#agents", AgentTable).update_agents(visible)
            center = self.query_one("#center")
            center.border_title = (f"Agents {len(visible)}" if len(visible) == len(agents)
                                   else f"Agents {len(visible)}/{len(agents)}")
            self._update_details()
        elif view == "projects":
            self.query_one(ProjectsView).update_data(self.projects, agents, self.tasks)
        elif view == "sessions":
            self.query_one("#sessions-table", AgentTable).update_agents(agents)
        elif view == "tasks":
            self.query_one(TasksView).update_data(
                self.tasks, {p.id: p for p in self.projects},
                paused=self.settings.dispatch_paused,
                max_agents=self.settings.max_concurrent_agents)

    def _set_panel_titles(self) -> None:
        self.query_one("#sidebar").border_title = "Projects"
        self.query_one("#center").border_title = "Agents"
        self.query_one("#center").border_subtitle = "⏎ attach · m follow up · f filter"
        self.query_one("#details").border_title = "Details"
        self.query_one("#activity").border_title = "Activity"

    def _terminal_target(self) -> tuple[str | None, Project | None]:
        agent = self.selected_agent
        if agent is not None and os.path.isdir(agent.cwd):
            return agent.cwd, self._project(agent.project_id)
        project = self.selected_project
        if project is not None and os.path.isdir(project.path):
            return project.path, project
        return None, None

    @_while_alive
    def _sync_terminal(self, start: bool = False) -> None:
        """Point the Terminal tab at the selected agent's directory. Shells start
        lazily: only while the tab is visible (or when ``start`` is set)."""
        details = self.query_one(AgentDetails)
        if details.active_tab != "tab-terminal" and not start:
            return
        cwd, project = self._terminal_target()
        view = details.terminal
        if cwd is None:
            from rich.text import Text
            view.attach(None, Text("\n  Select an agent or a project to open a shell in its "
                                   "directory.", style="dim"))
            details.set_terminal_bar(None, None, False)
            return
        env = {}
        if project is not None:
            env = {**self.settings.env_for(project.environment), **project.env}
        size = view.size
        try:
            session = self.terminals.open(cwd, env=env, cols=size.width or 80,
                                          rows=size.height or 24)
        except OSError as exc:
            self.notify(f"Couldn't start a shell: {exc}", severity="error")
            return
        if view.session is not session:
            view.attach(session)
        details.set_terminal_bar(cwd, session.shell, session.alive)

    @on(TerminalView.Leave)
    def _terminal_leave(self) -> None:
        if getattr(self, "_zoomed", False):
            # the agent list is hidden while zoomed: land on the tab bar, where
            # "\" restores the layout
            self.query_one("#details ContentTabs").focus()
        else:
            self.query_one("#agents", AgentTable).focus()
        self._sync_terminal()

    @on(TerminalView.Restart)
    def _terminal_restart(self) -> None:
        cwd, _ = self._terminal_target()
        if cwd and (s := self.terminals.get(cwd)) is not None and not s.alive:
            self.terminals.sessions.pop(cwd, None)
        self._sync_terminal(start=True)

    def action_terminal(self) -> None:
        if self.current_view != "dashboard":
            self._switch("dashboard")
        details = self.query_one(AgentDetails)
        details.show_tab("tab-terminal")
        self._sync_terminal(start=True)
        self.call_after_refresh(details.terminal.focus)

    # ------------------------------------------------------------ sizing
    MIN_WIDTH = {"sidebar": 18, "details": 32}
    MIN_CENTER = 50  # must match #center's min-width in app.tcss
    SPLITTERS = 2

    def _set_panel_width(self, panel: str, width: int, *, save: bool = True) -> int:
        """Resize the sidebar or details panel, keeping the agent list usable."""
        other = "details" if panel == "sidebar" else "sidebar"
        other_w = self.query_one(f"#{other}").outer_size.width if \
            self.query_one(f"#{other}").display else 0
        screen_w = self.size.width or 160
        upper = max(self.MIN_WIDTH[panel],
                    screen_w - other_w - self.MIN_CENTER - self.SPLITTERS)
        width = max(self.MIN_WIDTH[panel], min(int(width), upper))
        widget = self.query_one(f"#{panel}")
        widget.styles.width = width
        # inline limits must be explicit: clearing them would re-apply the
        # stylesheet's max-width (64) and silently cap the panel
        widget.styles.max_width = width
        widget.styles.min_width = self.MIN_WIDTH[panel]
        setattr(self.settings, f"{panel}_width", width)
        if save and not self.demo:
            try:
                save_settings(self.settings, self.config_path)
            except OSError:
                pass
        return width

    @on(Splitter.Dragged)
    def _splitter_dragged(self, event: Splitter.Dragged) -> None:
        if event.splitter.id == "split-left":
            sidebar = self.query_one("#sidebar")
            self._set_panel_width("sidebar", event.screen_x - sidebar.region.x, save=event.done)
        else:
            details = self.query_one("#details")
            self._set_panel_width("details", details.region.right - event.screen_x - 1,
                                  save=event.done)

    def _nudge(self, panel: str, delta: int) -> None:
        if self.current_view != "dashboard" or self._zoomed:
            return
        widget = self.query_one(f"#{panel}")
        if not widget.display:
            return
        self._set_panel_width(panel, widget.outer_size.width + delta)

    def action_details_wider(self) -> None:
        self._nudge("details", 4)

    def action_details_narrower(self) -> None:
        self._nudge("details", -4)

    def action_sidebar_wider(self) -> None:
        self._nudge("sidebar", 2)

    def action_sidebar_narrower(self) -> None:
        self._nudge("sidebar", -2)

    def action_zoom_details(self) -> None:
        """Toggle Details at full width (great for the terminal and logs)."""
        if self.current_view != "dashboard":
            self._switch("dashboard")
        details = self.query_one("#details")
        hide = ("#sidebar", "#center", "#split-left", "#split-right")
        self._zoomed = not self._zoomed
        if self._zoomed:
            for sel in hide:
                self.query_one(sel).styles.display = "none"
            details.styles.display = "block"  # even on narrow screens
            details.styles.width = "1fr"
            details.styles.max_width = "100%"
            details.border_subtitle = "\\ restore (ctrl+] first, from the terminal)"
            target = (details.query_one("#terminal") if details.active_tab == "tab-terminal"
                      else details.query_one("ContentTabs"))
            self.call_after_refresh(target.focus)  # the focused list is now hidden
        else:
            for sel in (*hide, "#details"):
                self.query_one(sel).styles.clear_rule("display")  # back to CSS rules
            details.border_subtitle = ""
            self.call_after_refresh(self.query_one("#agents").focus)
            if self.settings.details_width:
                self._set_panel_width("details", self.settings.details_width, save=False)
            else:
                for rule in ("width", "max_width", "min_width"):
                    details.styles.clear_rule(rule)
        self.call_after_refresh(details.refresh, layout=True)

    # ------------------------------------------------------------ panels
    def _panel_of(self, widget) -> str | None:
        node = widget
        while node is not None:
            if getattr(node, "id", None) in PANELS:
                return node.id
            node = node.parent
        return None

    def _focus_panel(self, panel: str) -> None:
        if panel == "sidebar":
            self.query_one(ProjectSidebar).tree.focus()
        elif panel == "center":
            self.query_one("#agents", AgentTable).focus()
        else:
            self.query_one("#details ContentTabs").focus()

    def action_panel(self, direction: int) -> None:
        """←/→ between Projects · Agents · Details (dashboard only)."""
        if self.screen is not self.screen_stack[0] or self.current_view != "dashboard":
            raise SkipAction()
        focused = self.focused
        if isinstance(focused, (Input, TextArea, TerminalView)):
            raise SkipAction()  # editing / shell: arrows belong to the widget
        panel = self._panel_of(focused) if focused is not None else None
        if panel is None:
            self._focus_panel("center")
            return
        if panel == "details":
            on_tabs = type(focused).__name__ == "ContentTabs"
            first = self.query_one(AgentDetails).active_tab == TABS[0][0]
            if direction > 0 or (on_tabs and not first):
                raise SkipAction()  # let the tab bar switch tabs
        order = [p for p in PANELS if self.query_one(f"#{p}").display]
        if panel not in order:
            raise SkipAction()
        index = order.index(panel) + direction
        if not 0 <= index < len(order):
            raise SkipAction()
        self._focus_panel(order[index])

    @_while_alive
    def _update_details(self) -> None:
        agent = self.selected_agent
        details = self.query_one(AgentDetails)
        if agent is None:
            details.show(None, None, None, None)
        else:
            task = next((t for t in self.tasks if t.id == agent.task_id), None)
            project = self._project(agent.project_id)
            details.show(agent, task, self.git.peek(agent.cwd), self.test_runs.get(agent.cwd),
                         project.path if project else None)
        self._sync_terminal()  # follows the selection while the Terminal tab is open

    # -------------------------------------------------------- selections
    @property
    def selected_agent(self) -> Agent | None:
        view = self.current_view
        if view == "sessions":
            return self.query_one("#sessions-table", AgentTable).selected
        if view == "dashboard":
            return self.query_one("#agents", AgentTable).selected
        return None

    def _project(self, project_id: int | None) -> Project | None:
        if project_id is None:
            return None
        return next((p for p in self.projects if p.id == project_id), None)

    @property
    def selected_project(self) -> Project | None:
        view = self.current_view
        if view == "projects":
            return self._project(self.query_one(ProjectsView).selected_project_id)
        if view == "dashboard":
            sidebar = self.query_one(ProjectSidebar)
            if self.focused is sidebar.tree or self.focused is sidebar.search_input:
                pid = sidebar.selected_project_id
                if pid is not None:
                    return self._project(pid)
        agent = self.selected_agent
        if agent is not None and agent.project_id is not None:
            return self._project(agent.project_id)
        if self.scope.kind == "project":
            return self._project(self.scope.project_id)
        return None

    def _env_for(self, agent: Agent) -> dict[str, str]:
        """Environment for commands about this agent: its project's settings
        plus its own account's (config dir, token), which win."""
        project = self._project(agent.project_id)
        base = self.settings.env_for(project.environment if project else "default")
        if project is not None:
            base.update(project.env)
        return {**base, **self.fleet.for_agent(agent).env}

    def _require_agent(self, *, controllable: bool = True) -> Agent | None:
        agent = self.selected_agent
        if agent is None:
            self.notify("Select an agent first.", severity="warning")
            return None
        if controllable and not agent.controllable:
            self.notify("This is an interactive session running in another terminal; "
                        "only background sessions can be controlled from here.",
                        severity="warning")
            return None
        return agent

    def log_activity(self, level: str, message: str, project_id: int | None = None) -> None:
        item = self.store.log(level, message, project_id)
        if self._ui_alive():
            self.screen_stack[0].query_one(ActivityFeed).add(item)

    def focus_project(self, project_id: int) -> None:
        self.action_view_dashboard()
        sidebar = self.query_one(ProjectSidebar)
        self.scope = Scope("project", project_id)
        sidebar.select_scope(self.scope)
        self._render_all()

    def focus_agent(self, key: str) -> None:
        self.scope = ALL
        self.filter_text = ""
        self.query_one("#agent-filter", Input).value = ""
        self.action_view_dashboard()
        table = self.query_one("#agents", AgentTable)
        self._render_all()
        keys = [a.key for a in self._visible_agents()]
        if key in keys:
            table.move_cursor(row=keys.index(key))
        table.focus()

    # ------------------------------------------------------------ events
    @on(ProjectSidebar.ScopeChanged)
    @_while_alive
    def _scope_changed(self, event: ProjectSidebar.ScopeChanged) -> None:
        self.scope = event.scope
        self._render_all()

    @on(Input.Changed, "#agent-filter")
    @_while_alive
    def _filter_changed(self, event: Input.Changed) -> None:
        self.filter_text = event.value.strip()
        self._render_all()

    @on(Input.Submitted, "#agent-filter")
    @_while_alive
    def _filter_submitted(self) -> None:
        self.query_one("#agents", AgentTable).focus()

    @on(DataTable.RowHighlighted, "#agents")
    @_while_alive
    def _agent_highlighted(self) -> None:
        self._update_details()
        self._refresh_selected_logs()

    @on(AgentTable.AttachRequested)
    @_while_alive
    def _agent_attach_requested(self, event: AgentTable.AttachRequested) -> None:
        # Enter on the table (only while Enter is the attach key) or double-click.
        # A single click never attaches: it only moves the cursor.
        if event.via_keyboard and "enter" not in \
                self.settings.keybindings.get("attach", "enter").split(","):
            return
        self.action_attach()

    @_while_alive
    def on_tabbed_content_tab_activated(self, event) -> None:
        pane = getattr(event.pane, "id", None)
        if pane == "tab-logs":
            self._refresh_selected_logs(force=True)
        elif pane == "tab-terminal":
            self._sync_terminal(start=True)

    @on(Button.Pressed, "#settings-save")
    def _save_settings(self) -> None:
        old_interval = self.settings.refresh_interval
        s = self.query_one(SettingsView).collect()
        self.theme = s.theme
        self.notifier.prefs = s.notifications
        if self.demo:
            if s.refresh_interval != old_interval:
                self._start_polling()
            self.notify("Demo mode: settings applied for this session only.")
            self._render_all()
            return
        try:
            path = save_settings(s, self.config_path)
        except OSError as exc:
            self.notify(f"Could not save settings: {exc}", severity="error")
            return
        if s.refresh_interval != old_interval:
            self._start_polling()
        self.notify(f"Settings saved to {path}")
        self._render_all()

    # =========================================================== actions
    # views
    def _switch(self, view: str) -> None:
        self.query_one("#views", ContentSwitcher).current = view
        self._render_all()
        target = {
            "dashboard": "#agents", "projects": "#projects-table",
            "sessions": "#sessions-table", "tasks": "#tasks-table", "settings": "#set-theme",
        }[view]
        self.query_one(target).focus()

    def action_view_dashboard(self) -> None:
        self._switch("dashboard")

    def action_view_projects(self) -> None:
        self._switch("projects")

    def action_view_sessions(self) -> None:
        self._switch("sessions")

    def action_view_tasks(self) -> None:
        self._switch("tasks")

    def action_view_settings(self) -> None:
        self.query_one(SettingsView).sync_from_settings()
        self._switch("settings")

    def action_help(self) -> None:
        self.push_screen(HelpScreen(self.settings.keybindings))

    def action_refresh(self) -> None:
        self.git.invalidate()
        self._last_git = 0.0
        self._last_logs = 0.0
        self.poll_now()
        self.notify("Refreshing…", timeout=1.5)

    def action_search(self) -> None:
        if self.current_view != "dashboard":
            self._switch("dashboard")
        self.query_one("#agent-filter", Input).focus()

    async def action_quit(self) -> None:
        self._shutting_down = True
        self.terminals.close_all()
        kill_all()
        self.exit()

    # projects
    def action_add_project(self) -> None:
        def done(req: ProjectRequest | None) -> None:
            if req is None:
                return
            try:
                p = self.store.add_project(
                    req.name, req.path, req.group, environment=req.environment,
                    always_worktree=req.always_worktree, test_command=req.test_command,
                    instructions=req.instructions, account=req.account)
            except Exception as exc:  # noqa: BLE001 — e.g. UNIQUE constraint
                self.notify(f"Could not add project: {exc}", severity="error")
                return
            self.log_activity("success", f"Added project {p.name} ({p.path})", p.id)
            self._render_all()
            self.poll_now()

        self.push_screen(ProjectForm(list(self.settings.environments),
                                     accounts=self._accounts_meta(),
                                     existing_paths={p.path for p in self.projects}), done)

    def action_edit_project(self) -> None:
        project = self.selected_project
        if project is None:
            self.notify("Select a project first.", severity="warning")
            return

        def done(req: ProjectRequest | None) -> None:
            if req is None:
                return
            self.store.update_project(
                project.id, name=req.name, group=req.group, environment=req.environment,
                always_worktree=req.always_worktree, test_command=req.test_command,
                instructions=req.instructions, account=req.account)
            self.log_activity("info", f"Updated project {req.name}", project.id)
            self._render_all()

        self.push_screen(ProjectForm(list(self.settings.environments), project,
                                     accounts=self._accounts_meta()), done)

    def action_remove_project(self) -> None:
        project = self.selected_project
        if project is None:
            self.notify("Select a project first.", severity="warning")
            return
        n_tasks = sum(1 for t in self.tasks if t.project_id == project.id)

        def done(ok: bool | None) -> None:
            if ok:
                self.store.remove_project(project.id)
                self.log_activity("warning", f"Removed project {project.name}")
                if self.scope.project_id == project.id:
                    self.scope = ALL
                self._render_all()

        self.push_screen(ConfirmModal(
            f"Remove {project.name}?",
            f"Unregisters {project.path} from the command center and deletes its "
            f"{n_tasks} queued/historical task(s).\nNo files are touched and running "
            "agents keep running.", "Remove"), done)

    def action_pin(self) -> None:
        project = self.selected_project
        if project is None:
            self.notify("Select a project first.", severity="warning")
            return
        self.store.update_project(project.id, pinned=not project.pinned)
        self.notify(f"{'Unpinned' if project.pinned else 'Pinned'} {project.name}")
        self._render_all()

    # agents
    def _open_agent_form(self, queue_only: bool) -> None:
        if not self.projects:
            self.notify("Register a project first.", severity="warning")
            self.action_add_project()
            return
        project = self.selected_project

        def done(req: AgentRequest | None) -> None:
            if req is not None:
                self._submit_agent(req)

        names = {p.id: p.name for p in self.projects}
        open_tasks = [
            (f"#{t.id} {t.title[:40]} · {names.get(t.project_id, '?')} ({t.status.value})", t.id)
            for t in self.store.list_tasks()
            if not t.status.is_terminal or t.status is TaskStatus.COMPLETED
        ][:200]
        self.push_screen(AgentForm(
            self.projects, project_id=project.id if project else None,
            templates=self.store.list_templates(), queue_only=queue_only,
            default_model=self.settings.default_model,
            default_mode=self.settings.default_permission_mode,
            open_tasks=open_tasks, accounts=self._accounts_meta(),
            account=(project.account if project and project.account in self.fleet.members
                     else self.fleet.active_name)), done)

    def action_new_agent(self) -> None:
        self._open_agent_form(queue_only=False)

    def action_new_task(self) -> None:
        self._open_agent_form(queue_only=True)

    @work(group="launch", exclusive=False)
    async def _submit_agent(self, req: AgentRequest) -> None:
        project = self._project(req.project_id)
        if project is None:
            return
        task = self.store.add_task(
            project.id, req.title, req.prompt, priority=req.priority, model=req.model,
            permission_mode=req.permission_mode, use_worktree=req.use_worktree,
            depends_on=req.depends_on, account=req.account)
        prereq = self.store.get_task(req.depends_on) if req.depends_on else None
        if prereq is not None and prereq.status is not TaskStatus.COMPLETED:
            self.log_activity("info", f"Queued task #{task.id} {task.title!r} to run after "
                              f"#{prereq.id}", project.id)
            self.notify(f"Queued: starts when task #{prereq.id} completes.")
            self.poll_now()
            return
        await self._start_or_queue(task, project, queue_only=req.queue_only)

    async def _start_or_queue(self, task: Task, project: Project, *, queue_only: bool) -> None:
        """Launch now if capacity allows (explicit user action), else queue."""
        if queue_only:
            self.log_activity("info", f"Queued task #{task.id} {task.title!r}", project.id)
            if self.settings.dispatch_paused:
                self.notify("Queued. Dispatch is paused (z to resume).")
            self.poll_now()
            return
        if not self.snapshot.ok:
            self.log_activity("warning", f"Session list unavailable; queued task #{task.id} "
                              "until capacity can be checked", project.id)
            self.notify("Can't verify capacity right now — queued instead.",
                        severity="warning")
            return
        if self.dispatcher.free_slots(self.snapshot) <= 0:
            self.log_activity(
                "warning",
                f"At capacity ({self.settings.max_concurrent_agents} active); queued task "
                f"#{task.id} instead of launching", project.id)
            self.notify("At max concurrent agents — queued instead.", severity="warning")
            return
        if task.is_follow_up and not self.dispatcher.follow_up_ready(task, self.snapshot):
            self.notify("That agent is busy; the follow-up starts when it finishes.")
            self.poll_now()
            return
        self.notify("Sending follow-up…" if task.is_follow_up
                    else f"Launching agent in {project.name}…", timeout=2)
        ev = await self.dispatcher.launch(task, project, self.snapshot)
        self.log_activity(ev.level, ev.message, ev.project_id)
        if ev.level == "error":
            self.notify(redact(ev.message), severity="error", timeout=8)
        self.poll_now()

    def action_follow_up(self) -> None:
        agent = self._require_agent()
        if agent is None:
            return
        if agent.status.is_active:
            self.notify(f"{agent.display_name} is {agent.status.label.lower()}. Attach (Enter) "
                        "to talk to a running session.", severity="warning")
            return
        if not agent.session_id:
            self.notify("Claude Code didn't report a session id for this agent.",
                        severity="warning")
            return
        project = self._project(agent.project_id)
        if project is None:
            self.notify("Register this agent's project (p) to send follow-ups.",
                        severity="warning")
            return
        last = next((t for t in self.tasks if t.id == agent.task_id), None)

        def done(prompt: str | None) -> None:
            if prompt:
                self._submit_follow_up(agent, project, prompt)

        self.push_screen(FollowUpForm(agent.display_name, project.name,
                                      last.title if last else None,
                                      will_stop=agent.pid is not None), done)

    @work(group="launch", exclusive=False)
    async def _submit_follow_up(self, agent: Agent, project: Project, prompt: str) -> None:
        first = prompt.splitlines()[0]
        task = self.store.add_task(
            project.id, f"Follow-up: {first[:50]}", prompt, priority=1,
            resume_session=agent.session_id, resume_agent=agent.id, account=agent.account)
        await self._start_or_queue(task, project, queue_only=False)

    def action_attach(self) -> None:
        agent = self._require_agent()
        if agent is None:
            return
        argv = self.fleet.for_agent(agent).backend.attach_argv(agent.id or "")
        if argv is None:
            self.notify("Attach isn't available for simulated demo agents.",
                        severity="warning")
            return
        env = {**os.environ, **self._env_for(agent)}
        with self.suspend():
            print(f"\n  Attaching to {agent.display_name} — press ← on an empty prompt or "
                  "Ctrl+Z to return.\n", flush=True)
            try:
                subprocess.run(argv, env=env, check=False)
            except OSError as exc:
                print(f"attach failed: {exc}")
        self.log_activity("info", f"Detached from {agent.display_name}", agent.project_id)
        self.poll_now()

    def action_preview(self) -> None:
        if self.current_view != "dashboard":
            self.action_logs()
            return
        if self.selected_agent is None:
            self.notify("Select an agent first.", severity="warning")
            return
        self.query_one(AgentDetails).show_tab("tab-logs")
        self._refresh_selected_logs(force=True)

    def action_logs(self) -> None:
        agent = self._require_agent()
        if agent is None:
            return
        env = self._env_for(agent)

        async def load() -> str:
            res = await self.fleet.for_agent(agent).backend.logs(agent.id or "", env)
            return render_terminal(res.output, tail=5000)

        self.push_screen(TextViewer(f"Logs · {agent.display_name}", load,
                                    live=self.settings.log_refresh_interval))

    def action_diff(self) -> None:
        agent = self.selected_agent
        cwd = agent.cwd if agent else (self.selected_project.path
                                       if self.selected_project else None)
        if not cwd or not os.path.isdir(cwd):
            self.notify("Select an agent or project with a local directory.",
                        severity="warning")
            return

        async def load() -> str:
            return redact(await gitinfo.diff(cwd))

        self.push_screen(TextViewer(f"Diff · {cwd}", load, syntax="diff"))

    def _confirm_agent_command(self, verb: str, title: str, body: str, danger: bool) -> None:
        agent = self._require_agent()
        if agent is None:
            return

        def done(ok: bool | None) -> None:
            if ok:
                self._run_agent_command(verb, agent)

        self.push_screen(ConfirmModal(title.format(name=agent.display_name), body,
                                      verb.capitalize(), danger=danger), done)

    def action_stop(self) -> None:
        self._confirm_agent_command(
            "stop", "Stop {name}?",
            "Runs `claude stop`. The conversation is kept and can be resumed or "
            "restarted later.", True)

    def action_restart(self) -> None:
        self._confirm_agent_command(
            "respawn", "Restart {name}?",
            "Runs `claude respawn`: restarts the session and resumes its saved "
            "conversation.", False)

    def action_remove_session(self) -> None:
        self._confirm_agent_command(
            "remove", "Remove {name} from the list?",
            "Runs `claude rm`. Claude Code refuses if its worktree has uncommitted changes "
            "or unpushed commits; the transcript stays available via `claude --resume`.",
            True)

    @work(group="agent-cmd", exclusive=False)
    async def _run_agent_command(self, verb: str, agent: Agent) -> None:
        backend = self.fleet.for_agent(agent).backend
        fn = {"stop": backend.stop, "respawn": backend.respawn,
              "remove": backend.remove}[verb]
        try:
            res = await fn(agent.id or "", self._env_for(agent))
        except Exception as exc:  # noqa: BLE001 — a failed command must not crash the UI
            res = CommandResult(False, str(exc))
        level = "success" if res.ok else "error"
        self.log_activity(level, f"{verb} {agent.display_name}: {redact(res.message)}",
                          agent.project_id)
        if not res.ok:
            self.notify(redact(res.output.strip()) or f"{verb} failed", severity="error",
                        timeout=10)
        self.poll_now()

    def action_run_tests(self) -> None:
        agent = self.selected_agent
        project = self._project(agent.project_id) if agent else self.selected_project
        if project is None:
            self.notify("Select an agent in a registered project.", severity="warning")
            return
        if not project.test_command:
            self.notify(f"No test command for {project.name}. Set one with e in Projects.",
                        severity="warning")
            return
        cwd = agent.cwd if agent and os.path.isdir(agent.cwd) else project.path
        self._run_tests(project, cwd)

    @work(group="tests", exclusive=False)
    async def _run_tests(self, project: Project, cwd: str) -> None:
        self.log_activity("info", f"Running tests for {project.name}: {project.test_command}",
                          project.id)
        if self.current_view == "dashboard":
            self.query_one(AgentDetails).show_tab("tab-tests")
        started = time.time()
        env = {**self.settings.env_for(project.environment), **project.env}
        if not os.path.isdir(cwd):
            code, out, err = 127, "", f"directory does not exist: {cwd}"
        else:
            try:
                code, out, err = await run(["/bin/sh", "-c", project.test_command], cwd=cwd,
                                           env=env, timeout=1800)
            except Exception as exc:  # noqa: BLE001 — record as a failed run
                code, out, err = 1, "", f"could not run tests: {exc}"
        result = TestRun(project.test_command, cwd, code, out + err, started, time.time())
        self.test_runs[cwd] = result
        self.log_activity("success" if result.passed else "error",
                          f"Tests {'passed' if result.passed else f'failed (exit {code})'} "
                          f"for {project.name}", project.id)
        self._render_all()

    # tasks
    def _selected_task(self) -> Task | None:
        if self.current_view != "tasks":
            return None
        tid = self.query_one(TasksView).selected_task_id
        return self.store.get_task(tid) if tid is not None else None

    def action_toggle_dispatch(self) -> None:
        self.dispatcher.set_paused(not self.settings.dispatch_paused)
        state = "paused" if self.settings.dispatch_paused else "resumed"
        self.log_activity("warning" if self.settings.dispatch_paused else "info",
                          f"Task dispatch {state}")
        if not self.demo:  # demo state must not leak into the real config
            try:
                save_settings(self.settings, self.config_path)
            except OSError:
                pass
        self.query_one(SettingsView).sync_from_settings()
        self._render_all()

    def action_retry_task(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        if not task.status.is_terminal:
            self.notify("Only finished, failed or cancelled tasks can be retried.",
                        severity="warning")
            return
        self.dispatcher.retry(task.id)
        self.log_activity("info", f"Re-queued task #{task.id}", task.project_id)
        self._render_all()
        self.poll_now()

    def action_cancel_task(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        if task.status is TaskStatus.QUEUED:
            self.dispatcher.cancel_queued(task.id)
            self.log_activity("info", f"Cancelled queued task #{task.id}", task.project_id)
            self._render_all()
            return
        agent = self.snapshot.find(task.agent_id, task.agent_name)
        if agent is None or not agent.controllable:
            self.notify("Task has no running session to stop.", severity="warning")
            return

        def done(ok: bool | None) -> None:
            if ok:
                self._run_agent_command("stop", agent)

        self.push_screen(ConfirmModal(f"Stop task #{task.id}?",
                                      f"Stops session {agent.display_name} (`claude stop`).",
                                      "Stop"), done)

    def action_delete_task(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        if task.status in (TaskStatus.RUNNING, TaskStatus.BLOCKED, TaskStatus.DISPATCHING):
            self.notify("Stop the task (c) before deleting it.", severity="warning")
            return

        def done(ok: bool | None) -> None:
            if ok:
                self.store.delete_task(task.id)
                self._render_all()

        self.push_screen(ConfirmModal(f"Delete task #{task.id}?", task.title, "Delete"), done)

    def action_task_priority(self, delta: int) -> None:
        task = self._selected_task()
        if task is None:
            return
        self.store.update_task(task.id, priority=max(1, min(4, task.priority + delta)))
        self._render_all()

    def action_templates(self) -> None:
        self.push_screen(TemplatesModal(self.store))

    # ---------------------------------------------------------- shutdown
    async def on_unmount(self) -> None:
        self._shutting_down = True
        self.terminals.close_all()
        kill_all()
