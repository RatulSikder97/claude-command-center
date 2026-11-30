"""Backend contract between the UI/services and whatever runs the agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(slots=True)
class LaunchSpec:
    cwd: str
    prompt: str
    name: str
    model: str | None = None
    permission_mode: str | None = None
    worktree: str | None = None
    append_system_prompt: str | None = None
    env: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class CommandResult:
    ok: bool
    output: str = ""
    agent_id: str | None = None  # set by launch when the id could be read

    @property
    def message(self) -> str:
        text = self.output.strip()
        return text.splitlines()[0] if text else ("ok" if self.ok else "failed")


@runtime_checkable
class Backend(Protocol):
    """Every method is async and must never raise for expected CLI failures;
    it returns a CommandResult with ok=False instead."""

    name: str
    is_demo: bool

    async def version(self) -> str | None: ...

    async def list_sessions(self, env: dict[str, str]) -> list[dict[str, Any]]:
        """Raw records exactly as `claude agents --json --all` returns them."""
        ...

    async def launch(self, spec: LaunchSpec) -> CommandResult: ...

    async def follow_up(self, session_id: str, prompt: str, *, cwd: str,
                        env: dict[str, str]) -> CommandResult:
        """Continue an existing session with a new prompt in the background.
        The session's process must not be running (stop it first), otherwise
        Claude Code starts a copy under a new id instead of resuming in place."""
        ...

    async def logs(self, agent_id: str, env: dict[str, str]) -> CommandResult: ...

    async def stop(self, agent_id: str, env: dict[str, str]) -> CommandResult: ...

    async def respawn(self, agent_id: str, env: dict[str, str]) -> CommandResult: ...

    async def remove(self, agent_id: str, env: dict[str, str]) -> CommandResult: ...

    def attach_argv(self, agent_id: str) -> list[str] | None:
        """Command to run in the foreground (TUI suspended) to attach, or None
        if attaching is not possible for this backend."""
        ...


class BackendError(RuntimeError):
    """The backend itself is unusable (binary missing, unparsable output)."""
