"""Adapter over the public Claude Code CLI.

Only commands verified against Claude Code 2.1.x help output and docs are used:

  claude --version
  claude agents --json --all
  claude --bg [--name N] [--model M] [--permission-mode P] [--worktree W]
              [--append-system-prompt S] <prompt>
  claude logs <id> | stop <id> | respawn <id> | rm <id> | attach <id>

Never passed, by design: --dangerously-skip-permissions,
--allow-dangerously-skip-permissions, --permission-mode bypassPermissions/dontAsk.
Claude Code's private storage (~/.claude/jobs, sockets, credentials) is never
read.
"""

from __future__ import annotations

import json
import re
import shutil
from typing import Any

from ..models import SAFE_PERMISSION_MODES
from ..proc import CommandNotFound, run
from .base import BackendError, CommandResult, LaunchSpec

# "backgrounded · 676a41e3 · ccc-probe"
_BG_ID = re.compile(r"backgrounded\s*[·:\-]\s*([0-9a-f]{6,})", re.IGNORECASE)
_ID_SAFE = re.compile(r"^[A-Za-z0-9._\- ]{1,128}$")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
# "note: session d391e7d6 is already running in the background, so this started a copy as d58a75ed"
_COPY_NOTE = re.compile(r"started a copy as ([0-9a-f]{6,})", re.IGNORECASE)

FORBIDDEN_FLAGS = (
    "--dangerously-skip-permissions",
    "--allow-dangerously-skip-permissions",
)


def build_launch_argv(binary: str, spec: LaunchSpec) -> list[str]:
    argv = [binary, "--bg", "--name", spec.name]
    if spec.model:
        argv += ["--model", spec.model]
    if spec.permission_mode and spec.permission_mode != "default":
        if spec.permission_mode not in SAFE_PERMISSION_MODES:
            raise ValueError(f"permission mode {spec.permission_mode!r} is not allowed")
        argv += ["--permission-mode", spec.permission_mode]
    if spec.worktree:
        argv += ["--worktree", spec.worktree]
    if spec.append_system_prompt:
        argv += ["--append-system-prompt", spec.append_system_prompt]
    argv.append(safe_prompt(spec.prompt))
    if any(f in argv[:-1] for f in FORBIDDEN_FLAGS):
        raise ValueError("permission-bypass flags are never passed by claude-center")
    return argv


def safe_prompt(prompt: str) -> str:
    prompt = prompt.strip()
    # A leading dash would be parsed as an option by the CLI.
    return "Task: " + prompt if prompt.startswith("-") else prompt


def build_follow_up_argv(binary: str, session_id: str, prompt: str) -> list[str]:
    """`claude --bg --resume <uuid> <prompt>`: verified on 2.1.332 to wake a
    stopped session in place ("woke session … with its saved options")."""
    if not _UUID.match(session_id):
        raise ValueError(f"not a session UUID: {session_id!r}")
    return [binary, "--bg", "--resume", session_id, safe_prompt(prompt)]


def parse_copy_id(output: str) -> str | None:
    m = _COPY_NOTE.search(output)
    return m.group(1) if m else None


def parse_sessions(stdout: str) -> list[dict[str, Any]]:
    text = stdout.strip()
    if not text:
        return []
    start = text.find("[")
    if start > 0:  # tolerate a banner line before the JSON array
        text = text[start:]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BackendError(f"`claude agents --json` returned invalid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise BackendError("`claude agents --json` did not return a list")
    return [d for d in data if isinstance(d, dict)]


def parse_launch_id(output: str) -> str | None:
    m = _BG_ID.search(output)
    return m.group(1) if m else None


class ClaudeCLIBackend:
    name = "claude-cli"
    is_demo = False

    def __init__(self, binary: str = "claude", timeout: float = 15.0) -> None:
        self.binary = binary
        self.timeout = timeout
        self._version: str | None = None

    def available(self) -> bool:
        return shutil.which(self.binary) is not None

    async def _run(
        self, *args: str, env: dict[str, str] | None = None, cwd: str | None = None,
        timeout: float | None = None,
    ) -> tuple[int, str, str]:
        try:
            return await run([self.binary, *args], env=env, cwd=cwd,
                             timeout=timeout or self.timeout)
        except CommandNotFound as exc:
            raise BackendError(
                f"Claude Code CLI not found ({self.binary!r}). Install it or set "
                "claude_binary in config.yaml."
            ) from exc

    async def version(self) -> str | None:
        if self._version is None:
            code, out, _ = await self._run("--version", timeout=10)
            self._version = out.strip().split()[0] if code == 0 and out.strip() else None
        return self._version

    async def list_sessions(self, env: dict[str, str]) -> list[dict[str, Any]]:
        code, out, err = await self._run("agents", "--json", "--all", env=env)
        if code != 0:
            raise BackendError((err or out).strip() or f"claude agents exited {code}")
        return parse_sessions(out)

    async def launch(self, spec: LaunchSpec) -> CommandResult:
        try:
            argv = build_launch_argv(self.binary, spec)
        except ValueError as exc:
            return CommandResult(False, str(exc))
        try:
            code, out, err = await run(argv, cwd=spec.cwd, env=spec.env, timeout=60,
                                       track=False)
        except CommandNotFound:
            return CommandResult(False, f"Claude Code CLI not found ({self.binary!r})")
        text = "\n".join(t for t in (out.strip(), err.strip()) if t)
        return CommandResult(code == 0, text, parse_launch_id(text) if code == 0 else None)

    async def follow_up(self, session_id: str, prompt: str, *, cwd: str,
                        env: dict[str, str]) -> CommandResult:
        try:
            argv = build_follow_up_argv(self.binary, session_id, prompt)
        except ValueError as exc:
            return CommandResult(False, str(exc))
        try:
            code, out, err = await run(argv, cwd=cwd, env=env, timeout=60, track=False)
        except CommandNotFound:
            return CommandResult(False, f"Claude Code CLI not found ({self.binary!r})")
        text = "\n".join(t for t in (out.strip(), err.strip()) if t)
        return CommandResult(code == 0, text, parse_launch_id(text) if code == 0 else None)

    async def _simple(self, verb: str, agent_id: str, env: dict[str, str]) -> CommandResult:
        if not _ID_SAFE.match(agent_id):
            return CommandResult(False, f"refusing unsafe session id {agent_id!r}")
        try:
            code, out, err = await self._run(verb, agent_id, env=env)
        except BackendError as exc:
            return CommandResult(False, str(exc))
        text = "\n".join(t for t in (out.rstrip(), err.rstrip()) if t)
        return CommandResult(code == 0, text)

    async def logs(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        return await self._simple("logs", agent_id, env)

    async def stop(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        return await self._simple("stop", agent_id, env)

    async def respawn(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        return await self._simple("respawn", agent_id, env)

    async def remove(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        return await self._simple("rm", agent_id, env)

    def attach_argv(self, agent_id: str) -> list[str] | None:
        if not _ID_SAFE.match(agent_id):
            return None
        return [self.binary, "attach", agent_id]
