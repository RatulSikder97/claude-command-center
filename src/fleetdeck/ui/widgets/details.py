"""Right panel: selected agent's task, logs, files, tests and a terminal."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.widgets import RichLog, Static, TabbedContent, TabPane

from ...gitinfo import GitSnapshot
from ...models import Agent, AgentStatus, Task
from ...redact import redact
from ...termrender import render as render_terminal
from ..style import ago, clock, duration, hint_line, section, shorten_path
from .terminal import TerminalView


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


TABS = [
    ("tab-overview", "◉ Overview"),
    ("tab-logs", "≡ Logs"),
    ("tab-files", "± Files"),
    ("tab-tests", "✓ Tests"),
    ("tab-terminal", "❯ Terminal"),
]


class AgentDetails(Vertical):
    BINDINGS = [
        # from the tab bar, step into the active tab's content
        Binding("down,enter", "enter_pane", "Open", show=False),
    ]

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.agent: Agent | None = None
        self._log_text: str | None = None
        self._tail = 400
        self._log_for: str | None = None

    def compose(self) -> ComposeResult:
        yield Static("", id="details-title")
        with TabbedContent(id="details-tabs", initial="tab-overview"):
            with TabPane(TABS[0][1], id="tab-overview"):
                with VerticalScroll(id="overview-scroll"):
                    yield Static(id="overview")
            with TabPane(TABS[1][1], id="tab-logs"):
                yield RichLog(id="log-view", wrap=True, markup=False, highlight=False,
                              max_lines=5000)
            with TabPane(TABS[2][1], id="tab-files"):
                with VerticalScroll(id="files-scroll"):
                    yield Static(id="files")
            with TabPane(TABS[3][1], id="tab-tests"):
                with VerticalScroll(id="tests-scroll"):
                    yield Static(id="tests")
            with TabPane(TABS[4][1], id="tab-terminal"):
                yield Static(id="term-bar")
                yield TerminalView(id="terminal")

    @property
    def active_tab(self) -> str:
        return self.query_one("#details-tabs", TabbedContent).active

    def show_tab(self, tab: str) -> None:
        self.query_one("#details-tabs", TabbedContent).active = tab

    @property
    def terminal(self) -> TerminalView:
        return self.query_one("#terminal", TerminalView)

    def action_enter_pane(self) -> None:
        target = {
            "tab-overview": "#overview-scroll", "tab-logs": "#log-view",
            "tab-files": "#files-scroll", "tab-tests": "#tests-scroll",
            "tab-terminal": "#terminal",
        }.get(self.active_tab)
        if target:
            self.query_one(target).focus()

    # ------------------------------------------------------------ render
    def show(self, agent: Agent | None, task: Task | None, git: GitSnapshot | None,
             test: TestRun | None, project_path: str | None = None) -> None:
        self.agent = agent
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        title = self.query_one("#details-title", Static)
        if agent is None:
            title.update(Text.assemble((" No agent selected", "bold"), "\n",
                                       (" pick one in the list, or start a new one", "dim")))
            self.query_one("#overview", Static).update(Group(
                Text(""),
                Text("  Nothing selected", style="bold"),
                Text("  Agents from every registered project show up in the list.\n",
                     style="dim"),
                hint_line(styler, [("n", "new agent"), ("a", "queue task")]),
                hint_line(styler, [("p", "add project"), ("?", "all keys")]),
            ))
            self.query_one("#files", Static).update("")
            self.query_one("#tests", Static).update("")
            self._set_logs(None, "")
            return
        headline = Text(" ")
        headline.append_text(styler.badge(agent.status))
        headline.append("  ")
        headline.append(agent.task_title or agent.display_name, style="bold")
        meta = Text(" ", style="dim")
        bits = [agent.display_name if agent.task_title else None, agent.project_name,
                f"⎇ {agent.branch}" if agent.branch else None]
        meta.append(" · ".join(b for b in bits if b) or agent.cwd, style="dim")
        title.update(Text.assemble(headline, "\n", meta))
        self.query_one("#overview", Static).update(self._overview(agent, task))
        self.query_one("#files", Static).update(self._files(git))
        self.query_one("#tests", Static).update(self._tests(test, project_path))
        if self._log_for != agent.key:
            self._set_logs(agent.key, "")

    def _overview(self, a: Agent, task: Task | None) -> Group:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        now = time.time()
        parts: list = []

        # call to action first: what does this agent need from me?
        if a.status is AgentStatus.PERMISSION:
            parts += [Text(f"▲ Permission request: {a.waiting_for or 'approval needed'}",
                           style=f"bold {styler.colors[AgentStatus.PERMISSION]}"),
                      Text("  Answer it inside Claude Code; the dashboard never approves "
                           "for you.", style="dim"),
                      hint_line(styler, [("⏎", "attach & answer")]), Text("")]
        elif a.status is AgentStatus.WAITING:
            parts += [Text(f"◐ Waiting: {a.waiting_for or 'input needed'}",
                           style=f"bold {styler.colors[AgentStatus.WAITING]}"),
                      hint_line(styler, [("⏎", "attach & reply")]), Text("")]
        elif a.status is AgentStatus.FAILED:
            parts += [Text("✗ Session ended with an error",
                           style=f"bold {styler.colors[AgentStatus.FAILED]}"),
                      hint_line(styler, [("l", "logs"), ("r", "restart")]), Text("")]
        elif a.status in (AgentStatus.COMPLETED, AgentStatus.IDLE) and a.controllable:
            parts += [Text("✓ Finished. Ready for the next instruction",
                           style=f"bold {styler.colors[AgentStatus.COMPLETED]}"),
                      hint_line(styler, [("m", "follow up"), ("d", "diff")]), Text("")]

        if task is not None:
            parts.append(section(styler, f"Task #{task.id}"))
            parts.append(Text(task.title, style="bold"))
            parts.append(Text(redact(task.prompt), style=""))
            if task.error:
                parts.append(Text(f"Error: {redact(task.error)}",
                                  style=styler.colors[AgentStatus.FAILED]))
            parts.append(Text(""))
        elif not a.controllable:
            parts += [Text("Interactive session in another terminal. Switch there to "
                           "talk to it.", style="dim"), Text("")]

        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="dim", no_wrap=True)
        grid.add_column(overflow="ellipsis", no_wrap=True)
        grid.add_row("Status", styler.badge(a.status))
        if a.account:
            grid.add_row("Account", Text.assemble(
                ("◆ " if a.provider == "claude" else "◎ ",
                 styler.colors[AgentStatus.PERMISSION] if a.provider == "claude"
                 else styler.colors[AgentStatus.RUNNING]),
                a.account, (f"  {'Claude Code' if a.provider == 'claude' else 'Codex'}",
                            "dim")))
        if a.usage:  # only Codex reports this; never estimated
            grid.add_row("Tokens", f"{a.usage.get('input_tokens', 0):,} in · "
                                   f"{a.usage.get('output_tokens', 0):,} out")
        grid.add_row("Started", f"{clock(a.started_at)} · {duration(a.elapsed(now))} ago")
        grid.add_row("Activity", ago(a.last_activity, now))
        grid.add_row("Model", a.model or Text("not reported", style="dim"))
        if a.permission_mode:
            grid.add_row("Mode", a.permission_mode)
        grid.add_row("Kind", a.kind + ("" if a.controllable else " (view only)"))
        if a.id:
            grid.add_row("ID", a.id)
        if a.session_id:
            grid.add_row("Session", Text(a.session_id, style="dim"))
        parts += [section(styler, "Session"), grid, Text("")]

        where = Table.grid(padding=(0, 2))
        where.add_column(style="dim", no_wrap=True)
        where.add_column(overflow="ellipsis", no_wrap=True)
        where.add_row("Project", a.project_name or Text("unregistered", style="dim"))
        proj_account = getattr(self.app, "_project", lambda _id: None)(a.project_id)
        if proj_account is not None:
            where.add_row("Project acct", Text(proj_account.account or "↳ follows active",
                                               style="" if proj_account.account else "dim"))
        where.add_row("Branch", a.branch or "—")
        where.add_row("Path", shorten_path(a.cwd, 40))
        parts += [section(styler, "Workspace"), where]
        return Group(*parts)

    def _files(self, git: GitSnapshot | None) -> Group | Text:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        if git is None:
            return Text("\n  Loading git status…", style="dim")
        if not git.is_repo:
            return Group(Text(""), Text("  Not a git repository", style="bold"),
                         Text("  Changed files show up here for git projects.", style="dim"))
        if git.error:
            return Text(f"git error: {redact(git.error)}", style="red")
        head = Text()
        head.append(f"⎇ {git.branch or '?'}", style="bold")
        if git.ahead:
            head.append(f"  ↑{git.ahead}")
        if git.behind:
            head.append(f"  ↓{git.behind}")
        head.append(f"   {len(git.changes)} changed  ", style="dim")
        head.append(f"+{git.total_added}", style=styler.colors[AgentStatus.RUNNING])
        head.append(" ")
        head.append(f"−{git.total_deleted}", style=styler.colors[AgentStatus.FAILED])
        if not git.changes:
            return Group(head, Text(""), Text("✓ Working tree clean", style="dim"))
        table = Table.grid(padding=(0, 1))
        table.add_column(width=2, style="bold")
        table.add_column(ratio=1, overflow="fold")
        table.add_column(justify="right", style=styler.colors[AgentStatus.RUNNING])
        table.add_column(justify="right", style=styler.colors[AgentStatus.FAILED])
        for ch in git.changes[:200]:
            table.add_row(ch.status.strip() or "M", ch.path,
                          f"+{ch.added}" if ch.added else "",
                          f"−{ch.deleted}" if ch.deleted else "")
        return Group(head, Text(""), table, Text(""),
                     hint_line(styler, [("d", "full diff")], suffix=f"updated {ago(git.taken_at)}"))

    def _tests(self, test: TestRun | None, project_path: str | None) -> Group | Text:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        if test is None:
            return Group(
                Text(""),
                Text("  No test run yet", style="bold"),
                Text("  Run the project's test command in this agent's directory.\n",
                     style="dim"),
                hint_line(styler, [("x", "run tests")]),
                hint_line(styler, [("2", "Projects"), ("e", "set test command")]),
            )
        color = styler.colors[AgentStatus.RUNNING if test.passed else AgentStatus.FAILED]
        head = Text()
        head.append("✓ passed" if test.passed else f"✗ failed (exit {test.exit_code})",
                    style=f"bold {color}")
        head.append(f"   {duration(test.finished - test.started)} · {ago(test.finished)}",
                    style="dim")
        cmd = Text(f"$ {test.command}", style="dim")
        tail = "\n".join(test.output.splitlines()[-200:])
        return Group(head, cmd, Text(""), Text.from_ansi(redact(tail)), Text(""),
                     hint_line(styler, [("x", "run again")]))

    # ---------------------------------------------------------- terminal
    def set_terminal_bar(self, cwd: str | None, shell: str | None, alive: bool,
                         account=None) -> None:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        bar = Text(" ")
        if cwd is None:
            bar.append("no directory selected", style="dim")
        else:
            dot = styler.colors[AgentStatus.RUNNING if alive else AgentStatus.STOPPED]
            bar.append("● ", style=dot)
            bar.append(shorten_path(cwd, 30), style="bold")
            if shell:
                bar.append(f"  {os.path.basename(shell)}", style="dim")
            if account is not None:  # the login `claude` uses in this shell
                bar.append(f"  {account.icon} {account.name}", style=f"bold {(
                    styler.colors[AgentStatus.PERMISSION] if account.provider == 'claude'
                    else styler.colors[AgentStatus.RUNNING])}")
            focused = self.terminal.has_focus
            bar.append("   ctrl+] leave" if focused else "   ⏎ type here", style="dim")
        self.query_one("#term-bar", Static).update(bar)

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
