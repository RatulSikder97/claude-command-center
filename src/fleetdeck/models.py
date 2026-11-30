"""Domain models shared by the adapters, services and UI."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum


class AgentStatus(str, Enum):
    """Dashboard status. Only derived from fields Claude Code actually reports."""

    RUNNING = "running"
    WAITING = "waiting"
    PERMISSION = "permission"
    PLANNING = "planning"
    COMPLETED = "completed"
    FAILED = "failed"
    IDLE = "idle"
    STOPPED = "stopped"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        return {
            AgentStatus.RUNNING: "Running",
            AgentStatus.WAITING: "Waiting for input",
            AgentStatus.PERMISSION: "Permission required",
            AgentStatus.PLANNING: "Planning",
            AgentStatus.COMPLETED: "Completed",
            AgentStatus.FAILED: "Failed",
            AgentStatus.IDLE: "Idle",
            AgentStatus.STOPPED: "Stopped",
            AgentStatus.UNKNOWN: "Unknown",
        }[self]

    @property
    def is_active(self) -> bool:
        """Occupies a concurrency slot (process doing or about to do work)."""
        return self in (
            AgentStatus.RUNNING,
            AgentStatus.PLANNING,
            AgentStatus.WAITING,
            AgentStatus.PERMISSION,
        )

    @property
    def needs_attention(self) -> bool:
        return self in (AgentStatus.WAITING, AgentStatus.PERMISSION, AgentStatus.FAILED)


class TaskStatus(str, Enum):
    QUEUED = "queued"
    DISPATCHING = "dispatching"
    RUNNING = "running"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in (TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED)


PROJECT_GROUPS = ("office", "personal")

# Permission modes the command center will pass to `claude`. bypassPermissions
# and dontAsk are deliberately absent: the dashboard must never weaken
# Claude Code's native approval flow.
SAFE_PERMISSION_MODES = ("default", "plan", "acceptEdits", "auto")


@dataclass(slots=True)
class Agent:
    """A Claude Code session as reported by `claude agents --json --all`."""

    key: str  # stable identity: short id for background, sessionId/pid for interactive
    kind: str  # "interactive" | "background"
    cwd: str
    started_at: float  # unix seconds
    status: AgentStatus
    id: str | None = None  # short id (background sessions only)
    name: str | None = None
    session_id: str | None = None
    pid: int | None = None
    raw_state: str | None = None
    raw_status: str | None = None
    waiting_for: str | None = None
    # enrichment (never fabricated: None means "not known")
    project_id: int | None = None
    project_name: str | None = None
    branch: str | None = None
    model: str | None = None
    task_title: str | None = None
    task_id: int | None = None
    permission_mode: str | None = None
    last_activity: float | None = None
    account: str | None = None  # account name the session belongs to
    provider: str = "claude"  # claude | codex
    usage: dict | None = None  # token usage, only when the CLI reports it (Codex)

    @property
    def display_name(self) -> str:
        return self.name or self.id or (self.session_id or "")[:8] or f"pid {self.pid}"

    @property
    def controllable(self) -> bool:
        """Only background sessions can be attached/logged/stopped by id."""
        return self.kind == "background" and bool(self.id)

    @property
    def pending_approvals(self) -> int:
        return 1 if self.status is AgentStatus.PERMISSION else 0

    def elapsed(self, now: float | None = None) -> float:
        return max(0.0, (now or time.time()) - self.started_at)


@dataclass(slots=True)
class Project:
    id: int
    name: str
    path: str
    group: str = "personal"
    pinned: bool = False
    environment: str = "default"
    instructions: str = ""
    always_worktree: bool = False
    test_command: str = ""
    env: dict[str, str] = field(default_factory=dict)
    created_at: float = 0.0
    account: str | None = None  # default account for agents launched here


@dataclass(slots=True)
class Task:
    id: int
    project_id: int
    title: str
    prompt: str
    priority: int = 2  # 1 = urgent … 4 = low
    status: TaskStatus = TaskStatus.QUEUED
    agent_id: str | None = None
    agent_name: str | None = None
    model: str | None = None
    permission_mode: str | None = None
    use_worktree: bool = False
    attempts: int = 0
    error: str | None = None
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    depends_on: int | None = None  # run only after this task completes
    resume_session: str | None = None  # follow-up: continue this session (full UUID)
    resume_agent: str | None = None  # follow-up: short id of that session
    account: str | None = None  # which account runs it (None = project/active default)

    @property
    def is_follow_up(self) -> bool:
        return bool(self.resume_session)


@dataclass(slots=True)
class Template:
    id: int
    name: str
    body: str
    created_at: float = 0.0


@dataclass(slots=True)
class Activity:
    id: int
    ts: float
    level: str  # info | success | warning | error
    message: str
    project_id: int | None = None
