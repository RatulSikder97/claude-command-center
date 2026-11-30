"""Map Claude Code's reported session fields onto dashboard statuses.

Source of truth (Claude Code docs, `claude agents --json`):
  state      (background): working | blocked | done | failed | stopped
  status     (process alive): busy | waiting | idle
  waitingFor (status == waiting): permission prompt | input needed |
             sandbox request | worker request | dialog open
"""

from __future__ import annotations

from .models import AgentStatus

PERMISSION_WAITS = {"permission prompt", "sandbox request", "worker request"}
INPUT_WAITS = {"input needed", "dialog open"}

# Catppuccin Mocha accents; the UI swaps these per theme flavour.
STATUS_COLORS: dict[AgentStatus, str] = {
    AgentStatus.RUNNING: "#a6e3a1",  # green
    AgentStatus.WAITING: "#f9e2af",  # yellow
    AgentStatus.PERMISSION: "#fab387",  # peach / orange
    AgentStatus.PLANNING: "#cba6f7",  # mauve / purple
    AgentStatus.COMPLETED: "#89b4fa",  # blue
    AgentStatus.FAILED: "#f38ba8",  # red
    AgentStatus.IDLE: "#7f849c",  # overlay1 / gray
    AgentStatus.STOPPED: "#6c7086",  # overlay0 / gray
    AgentStatus.UNKNOWN: "#585b70",
}

STATUS_ICONS: dict[AgentStatus, str] = {
    AgentStatus.RUNNING: "●",
    AgentStatus.WAITING: "◐",
    AgentStatus.PERMISSION: "▲",
    AgentStatus.PLANNING: "◆",
    AgentStatus.COMPLETED: "✓",
    AgentStatus.FAILED: "✗",
    AgentStatus.IDLE: "○",
    AgentStatus.STOPPED: "■",
    AgentStatus.UNKNOWN: "?",
}

# Sort order on the dashboard: things needing a human first.
STATUS_PRIORITY: dict[AgentStatus, int] = {
    AgentStatus.PERMISSION: 0,
    AgentStatus.WAITING: 1,
    AgentStatus.FAILED: 2,
    AgentStatus.RUNNING: 3,
    AgentStatus.PLANNING: 4,
    AgentStatus.IDLE: 5,
    AgentStatus.COMPLETED: 6,
    AgentStatus.STOPPED: 7,
    AgentStatus.UNKNOWN: 8,
}


def derive_status(
    *,
    kind: str | None,
    state: str | None,
    status: str | None,
    waiting_for: str | None,
    permission_mode: str | None = None,
) -> AgentStatus:
    """Return the most specific status the reported fields justify.

    ``permission_mode`` is only known for sessions this app launched; a session
    started with ``--permission-mode plan`` that is actively working is shown as
    Planning. Nothing else is inferred.
    """
    state = (state or "").strip().lower() or None
    status = (status or "").strip().lower() or None
    waiting = (waiting_for or "").strip().lower() or None

    if state == "failed":
        return AgentStatus.FAILED
    if state == "stopped":
        return AgentStatus.STOPPED

    if status == "waiting" or state == "blocked":
        if waiting in PERMISSION_WAITS:
            return AgentStatus.PERMISSION
        return AgentStatus.WAITING

    if state == "done":
        return AgentStatus.COMPLETED

    if state == "working" or status == "busy":
        if permission_mode == "plan":
            return AgentStatus.PLANNING
        return AgentStatus.RUNNING

    if status == "idle":
        return AgentStatus.IDLE

    if kind == "background" and state is None and status is None:
        return AgentStatus.STOPPED
    return AgentStatus.UNKNOWN
