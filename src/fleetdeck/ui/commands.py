"""Command palette (Ctrl+P): every action, plus jump-to project / agent."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from textual.command import DiscoveryHit, Hit, Hits, Provider

if TYPE_CHECKING:
    from .app import CommandCenterApp

ACTIONS = [
    ("New agent", "Launch a background agent in a project", "new_agent"),
    ("Queue task", "Add a task to a project's queue", "new_task"),
    ("Add project", "Register a project directory", "add_project"),
    ("Attach to agent", "Open the selected session in this terminal", "attach"),
    ("Follow up", "Send a new prompt to the selected finished agent", "follow_up"),
    ("Add account", "Claude Code or Codex (ChatGPT): install if needed, then sign in",
     "add_account"),
    ("Switch account", "Choose the active account, sign in again, or remove one",
     "switch_account"),
    ("Project account", "Choose which account the selected project uses", "project_account"),
    ("Terminal", "Open a shell in the selected agent's directory", "terminal"),
    ("View logs", "Full-screen live logs for the selected agent", "logs"),
    ("View git diff", "Diff of the selected agent's directory", "diff"),
    ("Stop agent", "Stop the selected agent (confirmation)", "stop"),
    ("Restart agent", "claude respawn the selected agent", "restart"),
    ("Remove session", "claude rm the selected finished session", "remove_session"),
    ("Run tests", "Run the project's test command", "run_tests"),
    ("Pause / resume dispatch", "Toggle automatic task dispatch", "toggle_dispatch"),
    ("Pin / unpin project", "Toggle pin on the selected project", "pin"),
    ("Edit project", "Rename / configure the selected project", "edit_project"),
    ("Remove project", "Unregister the selected project", "remove_project"),
    ("Prompt templates", "Create and edit reusable prompts", "templates"),
    ("Refresh", "Poll Claude Code now", "refresh"),
    ("Go to dashboard", "", "view_dashboard"),
    ("Go to projects", "", "view_projects"),
    ("Go to agent sessions", "", "view_sessions"),
    ("Go to task queues", "", "view_tasks"),
    ("Go to settings", "", "view_settings"),
    ("Help", "Keyboard shortcuts", "help"),
    ("Quit", "Exit the dashboard (agents keep running)", "quit"),
]


class CenterCommands(Provider):
    def _commands(self):
        app: CommandCenterApp = self.app  # type: ignore[assignment]  # always our app
        for title, help_text, action in ACTIONS:
            yield title, help_text, partial(app.run_action, action)
        for p in app.projects:
            yield (f"Project: {p.name}", p.path, partial(app.focus_project, p.id))
        for a in app.snapshot.agents:
            yield (f"Agent: {a.display_name}", f"{a.status.label} · {a.project_name or a.cwd}",
                   partial(app.focus_agent, a.key))

    async def discover(self) -> Hits:
        for title, help_text, cb in self._commands():
            if not title.startswith(("Project:", "Agent:")):
                yield DiscoveryHit(title, cb, help=help_text)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        for title, help_text, cb in self._commands():
            score = matcher.match(title)
            if score > 0:
                yield Hit(score, matcher.highlight(title), cb, help=help_text)
