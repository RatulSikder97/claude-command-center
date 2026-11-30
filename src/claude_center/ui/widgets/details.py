"""Right panel: selected agent's task, logs, files, diff summary, tests, errors."""

from __future__ import annotations

import time
from dataclasses import dataclass

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.widgets import RichLog, Static, TabbedContent, TabPane

from ...gitinfo import GitSnapshot
from ...models import Agent, AgentStatus, Task
from ...redact import redact
from ...termrender import render as render_terminal
from ..style import ago, clock, duration, shorten_path


@dataclass(slots=True)
class TestRun:
    command: str
    cwd: str
    exit_code: int
    output: str
    started: float
    finished: float

    @property
    def passed(self) -> bool:
        return self.exit_code == 0


class AgentDetails(Vertical):
    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.agent: Agent | None = None
        self._log_text: str | None = None
        self._tail = 400
        self._log_for: str | None = None

    def compose(self) -> ComposeResult:
        yield Static("No agent selected", id="details-title")
        with TabbedContent(id="details-tabs", initial="tab-overview"):
            with TabPane("Overview", id="tab-overview"):
                with VerticalScroll():
                    yield Static(id="overview")
            with TabPane("Logs", id="tab-logs"):
                yield RichLog(id="log-view", wrap=True, markup=False, highlight=False,
                              max_lines=5000)
            with TabPane("Files", id="tab-files"):
                with VerticalScroll():
                    yield Static(id="files")
            with TabPane("Tests", id="tab-tests"):
                with VerticalScroll():
                    yield Static(id="tests")

    @property
    def active_tab(self) -> str:
        return self.query_one("#details-tabs", TabbedContent).active

    def show_tab(self, tab: str) -> None:
        self.query_one("#details-tabs", TabbedContent).active = tab

    # ------------------------------------------------------------ render
    def show(self, agent: Agent | None, task: Task | None, git: GitSnapshot | None,
             test: TestRun | None, project_path: str | None = None) -> None:
        self.agent = agent
        title = self.query_one("#details-title", Static)
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        if agent is None:
            title.update(Text(" No agent selected", style="dim"))
            self.query_one("#overview", Static).update(Text(
                "Select an agent in the dashboard.\n\n"
                "n  new agent    a  queue task    p  add project    ?  help", style="dim"))
            self.query_one("#files", Static).update("")
            self.query_one("#tests", Static).update("")
            self._set_logs(None, "")
            return
        t = Text(" ")
        t.append_text(styler.badge(agent.status))
        t.append(f"  {agent.display_name}", style="bold")
        title.update(t)
        self.query_one("#overview", Static).update(self._overview(agent, task))
        self.query_one("#files", Static).update(self._files(git))
        self.query_one("#tests", Static).update(self._tests(test, project_path))
        if self._log_for != agent.key:
            self._set_logs(agent.key, "")

    def _overview(self, a: Agent, task: Task | None) -> Group:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        now = time.time()
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="dim", no_wrap=True)
        grid.add_column()
        grid.add_row("Status", styler.badge(a.status))
        grid.add_row("Project", a.project_name or Text("unregistered directory", style="dim"))
        grid.add_row("Directory", shorten_path(a.cwd, 34))
        grid.add_row("Branch", a.branch or "—")
        grid.add_row("Kind", a.kind + ("" if a.controllable else "  (view only)"))
        if a.id:
            grid.add_row("ID", a.id)
        if a.session_id:
            grid.add_row("Session", a.session_id)
        grid.add_row("Model", a.model or Text("not reported by CLI", style="dim"))
        if a.permission_mode:
            grid.add_row("Permission mode", a.permission_mode)
        grid.add_row("Started", f"{clock(a.started_at)}  ({duration(a.elapsed(now))})")
        grid.add_row("Last activity", ago(a.last_activity, now))
        parts: list = [grid]

        if a.status is AgentStatus.PERMISSION:
            parts.append(Text(""))
            parts.append(Text(
                f"▲ Permission request: {a.waiting_for or 'approval needed'}\n"
                "  Press Enter to attach and answer it in Claude Code.\n"
                "  The dashboard never approves on your behalf.",
                style=f"bold {styler.colors[AgentStatus.PERMISSION]}"))
        elif a.status is AgentStatus.WAITING:
            parts.append(Text(""))
            parts.append(Text(f"◐ Waiting: {a.waiting_for or 'input needed'} — attach to reply.",
                              style=f"bold {styler.colors[AgentStatus.WAITING]}"))
        elif a.status is AgentStatus.FAILED:
            parts.append(Text(""))
            parts.append(Text("✗ Session ended with an error. Check Logs (l) or restart (r).",
                              style=f"bold {styler.colors[AgentStatus.FAILED]}"))

        if task is not None:
            parts.append(Text(""))
            parts.append(Text(f"Task #{task.id}: {task.title}", style="bold"))
            parts.append(Text(redact(task.prompt)))
            if task.error:
                parts.append(Text(f"Error: {redact(task.error)}",
                                  style=styler.colors[AgentStatus.FAILED]))
        elif not a.controllable:
            parts.append(Text(""))
            parts.append(Text("Interactive session started in another terminal. Switch to "
                              "that terminal to interact with it.", style="dim"))
        return Group(*parts)

    def _files(self, git: GitSnapshot | None) -> Group | Text:
        if git is None:
            return Text("Loading git status…", style="dim")
        if not git.is_repo:
            return Text("Not a git repository.", style="dim")
        if git.error:
            return Text(f"git error: {redact(git.error)}", style="red")
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        head = Text()
        head.append(f" {git.branch or '?'}", style="bold")
        if git.ahead:
            head.append(f"  ↑{git.ahead}")
        if git.behind:
            head.append(f"  ↓{git.behind}")
        head.append(f"   {len(git.changes)} files  ")
        head.append(f"+{git.total_added}", style=styler.colors[AgentStatus.RUNNING])
        head.append(" ")
        head.append(f"−{git.total_deleted}", style=styler.colors[AgentStatus.FAILED])
        if not git.changes:
            return Group(head, Text("\nWorking tree clean.", style="dim"))
        table = Table.grid(padding=(0, 1))
        table.add_column(width=2, style="bold")
        table.add_column(ratio=1, overflow="fold")
        table.add_column(justify="right", style=styler.colors[AgentStatus.RUNNING])
        table.add_column(justify="right", style=styler.colors[AgentStatus.FAILED])
        for ch in git.changes[:200]:
            table.add_row(ch.status.strip() or "M", ch.path,
                          f"+{ch.added}" if ch.added else "",
                          f"−{ch.deleted}" if ch.deleted else "")
        footer = Text(f"\nsnapshot {ago(git.taken_at)} · d for full diff", style="dim")
        return Group(head, Text(""), table, footer)

    def _tests(self, test: TestRun | None, project_path: str | None) -> Group | Text:
        if test is None:
            return Text("No test run yet. Press x to run this project's test_command\n"
                        "(set it in the Projects view with e).", style="dim")
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        color = styler.colors[AgentStatus.RUNNING if test.passed else AgentStatus.FAILED]
        head = Text()
        head.append("✓ passed" if test.passed else f"✗ failed (exit {test.exit_code})",
                    style=f"bold {color}")
        head.append(f"   {test.command}   {duration(test.finished - test.started)}"
                    f"   {ago(test.finished)}", style="dim")
        tail = "\n".join(test.output.splitlines()[-200:])
        return Group(head, Text(""), Text.from_ansi(redact(tail)))

    # -------------------------------------------------------------- logs
    def _set_logs(self, key: str | None, text: str) -> None:
        log = self.query_one("#log-view", RichLog)
        self._log_for = key
        self._log_text = text
        log.clear()
        if text:
            # raw `claude logs` output is a terminal-screen dump: replay it
            # (render_terminal also redacts every line)
            log.write(render_terminal(text, tail=self._tail))

    def set_logs(self, key: str, text: str, tail: int = 400) -> None:
        """Replace log contents if the raw output changed."""
        self._tail = tail
        if key == self._log_for and text == self._log_text:
            return
        self._set_logs(key, text)
