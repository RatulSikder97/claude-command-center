"""Adapter for OpenAI Codex CLI (ChatGPT sign-in), verified on codex-cli 0.155.

Codex has no machine-readable session list (`codex agents` is interactive), so
FleetDeck manages the runs it starts itself:

  launch     codex exec --json --skip-git-repo-check -s <sandbox> [-m M] <prompt>
  follow-up  codex exec --json --skip-git-repo-check -s <sandbox> resume <thread> <prompt>
  attach     codex resume <thread>            (interactive, TUI suspended)
  stop       SIGTERM to the run's process group

Each run is a detached process (own session, stdin = /dev/null; with an open
stdin `codex exec` waits to read it) whose JSONL events go to a log file, so
runs survive the dashboard exiting. Status comes only from the observed events:
thread.started{thread_id}, turn.started, item.started/completed{item},
turn.completed{usage}, turn.failed / error.

Never passed: --dangerously-bypass-approvals-and-sandbox, --approve-for-me,
-s danger-full-access. Non-interactive Codex cannot ask for approval, so the
sandbox (read-only / workspace-write) is what bounds it.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..db import Store
from ..proc import CommandNotFound, run
from .base import CommandResult, LaunchSpec

FORBIDDEN = ("--dangerously-bypass-approvals-and-sandbox", "--approve-for-me",
             "danger-full-access", "--dangerously-bypass-hook-trust")
_THREAD = re.compile(r"^[0-9a-fA-F-]{8,64}$")


def sandbox_for(permission_mode: str | None) -> str:
    """Plan mode → read-only; everything else → workspace-write (never full access)."""
    return "read-only" if permission_mode == "plan" else "workspace-write"


def _safe_prompt(prompt: str) -> str:
    prompt = prompt.strip()
    return "Task: " + prompt if prompt.startswith("-") else prompt


def build_exec_argv(binary: str, prompt: str, *, sandbox: str, model: str | None = None,
                    resume_thread: str | None = None) -> list[str]:
    if sandbox not in ("read-only", "workspace-write"):
        raise ValueError(f"sandbox {sandbox!r} is not allowed")
    argv = [binary, "exec", "--json", "--skip-git-repo-check", "-s", sandbox]
    if model:
        argv += ["-m", model]
    if resume_thread:
        if not _THREAD.match(resume_thread):
            raise ValueError(f"not a Codex session id: {resume_thread!r}")
        argv += ["resume", resume_thread]
    argv.append(_safe_prompt(prompt))
    if any(f in argv[:-1] for f in FORBIDDEN):
        raise ValueError("approval/sandbox bypass flags are never passed by FleetDeck")
    return argv


# ------------------------------------------------------------------ events
@dataclass
class RunState:
    """What a run's event log says so far (parsed incrementally)."""

    offset: int = 0
    thread_id: str | None = None
    turns_started: int = 0
    turns_completed: int = 0
    failed: bool = False
    last_error: str | None = None
    usage: dict[str, int] | None = None
    last_event_at: float | None = None
    running_command: str | None = None


def parse_events(path: Path, st: RunState) -> RunState:
    try:
        with open(path, "rb") as f:
            f.seek(st.offset)
            chunk = f.read()
    except FileNotFoundError:
        return st
    end = chunk.rfind(b"\n")
    if end < 0:
        return st  # only a partially written line so far: read it next time
    complete = chunk[:end]
    st.offset += end + 1
    for line in complete.splitlines():
        try:
            ev = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        st.last_event_at = time.time()
        t = ev.get("type")
        if t == "thread.started":
            st.thread_id = ev.get("thread_id") or st.thread_id
        elif t == "turn.started":
            st.turns_started += 1
            st.failed = False
        elif t == "turn.completed":
            st.turns_completed += 1
            if isinstance(ev.get("usage"), dict):
                st.usage = {k: v for k, v in ev["usage"].items() if isinstance(v, int)}
        elif t in ("turn.failed", "error"):
            st.failed = True
            err = ev.get("error") or ev.get("message")
            st.last_error = (err.get("message") if isinstance(err, dict) else err) or t
        elif t in ("item.started", "item.completed"):
            item = ev.get("item") or {}
            if item.get("type") == "command_execution":
                st.running_command = item.get("command") if t == "item.started" else None
    return st


def render_log(path: Path, prompt: str | None) -> str:
    """Human-readable transcript of one run's JSONL events."""
    out: list[str] = []
    if prompt:
        out.append(f"❯ {prompt}")
    try:
        lines = path.read_bytes().splitlines()
    except FileNotFoundError:
        return "\n".join(out + ["(no output yet)"])
    for raw in lines:
        try:
            ev = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        t = ev.get("type")
        if t == "thread.started":
            out.append(f"· session {ev.get('thread_id', '')}")
        elif t == "item.completed":
            item = ev.get("item") or {}
            kind = item.get("type")
            if kind == "agent_message":
                out.append(f"⏺ {item.get('text', '')}")
            elif kind == "command_execution":
                code = item.get("exit_code")
                out.append(f"$ {item.get('command', '')}" + (f"   (exit {code})" if code else ""))
                body = (item.get("aggregated_output") or "").rstrip()
                if body:
                    tail = body.splitlines()[-12:]
                    out.extend("  " + ln for ln in tail)
            elif kind == "error":
                out.append(f"⚠ {item.get('message', '')}")
            elif kind == "reasoning":
                continue
            else:
                summary = item.get("path") or item.get("text") or ""
                out.append(f"· {kind} {summary}".rstrip())
        elif t == "turn.completed":
            u = ev.get("usage") or {}
            out.append(f"✓ turn done · {u.get('input_tokens', 0):,} in / "
                       f"{u.get('output_tokens', 0):,} out tokens")
        elif t in ("turn.failed", "error"):
            err = ev.get("error") or ev.get("message") or t
            out.append(f"✗ {err.get('message') if isinstance(err, dict) else err}")
    return "\n".join(out)


# ------------------------------------------------------------------ backend
@dataclass
class _Live:
    proc: subprocess.Popen
    started: float = field(default_factory=time.time)


class CodexBackend:
    """One instance per Codex account (CODEX_HOME)."""

    name = "codex"
    is_demo = False
    provider = "codex"

    def __init__(self, store: Store, account: str, runs_dir: Path,
                 binary: str = "codex") -> None:
        self.store = store
        self.account = account
        self.runs_dir = runs_dir
        self.binary = binary
        self._live: dict[str, _Live] = {}  # runs started by this process (we reap them)
        self._states: dict[str, RunState] = {}
        self._version: str | None = None

    # ---------------------------------------------------------- helpers
    def _alive(self, run_id: str, pid: int | None) -> bool:
        live = self._live.get(run_id)
        if live is not None:
            return live.proc.poll() is None  # also reaps
        if not pid:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def _state(self, row) -> RunState:
        st = self._states.setdefault(row["id"], RunState(thread_id=row["thread_id"]))
        parse_events(Path(row["log_path"]), st)
        if st.thread_id and st.thread_id != row["thread_id"]:
            self.store.update_codex_run(row["id"], thread_id=st.thread_id)
        return st

    def _spawn(self, argv: list[str], cwd: str, env: dict[str, str],
               run_id: str) -> subprocess.Popen:
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        log = self.runs_dir / f"{run_id}.jsonl"
        err = self.runs_dir / f"{run_id}.err"
        with open(log, "ab") as out, open(err, "ab") as errf:
            proc = subprocess.Popen(
                argv, cwd=cwd, env={**os.environ, **env},
                stdin=subprocess.DEVNULL,  # an open stdin makes `codex exec` wait for it
                stdout=out, stderr=errf,
                start_new_session=True,  # survives the dashboard; own process group
            )
        for p in (log, err):
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
        self._live[run_id] = _Live(proc)
        return proc

    # ---------------------------------------------------------- backend
    async def version(self) -> str | None:
        if self._version is None:
            try:
                code, out, _ = await run([self.binary, "--version"], timeout=10)
            except CommandNotFound:
                return None
            self._version = out.strip().split()[-1] if code == 0 and out.strip() else None
        return self._version

    async def list_sessions(self, env: dict[str, str]) -> list[dict[str, Any]]:
        records = []
        for row in self.store.codex_runs(self.account):
            st = self._state(row)
            alive = self._alive(row["id"], row["pid"])
            if row["stopped"]:
                state = "stopped"
            elif alive:
                state = "working"
            elif st.turns_completed and st.turns_completed >= st.turns_started and not st.failed:
                state = "done"
            else:
                state = "failed"
            rec: dict[str, Any] = {
                "id": row["id"], "kind": "background", "cwd": row["cwd"],
                "startedAt": int(row["started_at"] * 1000),
                "sessionId": st.thread_id, "name": row["name"] or row["id"],
                "state": state, "provider": "codex", "usage": st.usage,
            }
            if alive:
                rec["pid"] = row["pid"]
                rec["status"] = "busy"
            records.append(rec)
        return records

    async def launch(self, spec: LaunchSpec) -> CommandResult:
        prompt = spec.prompt
        if spec.append_system_prompt:  # Codex has no flag for this: prepend, visibly
            prompt = f"Project instructions:\n{spec.append_system_prompt}\n\nTask:\n{prompt}"
        sandbox = sandbox_for(spec.permission_mode)
        try:
            argv = build_exec_argv(self.binary, prompt, sandbox=sandbox, model=spec.model)
        except ValueError as exc:
            return CommandResult(False, str(exc))
        run_id = secrets.token_hex(4)
        try:
            proc = self._spawn(argv, spec.cwd, spec.env, run_id)
        except FileNotFoundError:
            return CommandResult(False, f"Codex CLI not found ({self.binary!r})")
        except OSError as exc:
            return CommandResult(False, f"could not start codex: {exc}")
        self.store.add_codex_run(run_id, account=self.account, name=spec.name, cwd=spec.cwd,
                                 log_path=str(self.runs_dir / f"{run_id}.jsonl"),
                                 pid=proc.pid, prompt=spec.prompt, model=spec.model,
                                 sandbox=sandbox)
        return CommandResult(True, f"started codex run {run_id} (sandbox {sandbox})", run_id)

    async def follow_up(self, session_id: str, prompt: str, *, cwd: str,
                        env: dict[str, str]) -> CommandResult:
        runs = self.store.codex_runs(self.account, include_hidden=True, thread_id=session_id)
        if not runs:
            return CommandResult(False, f"no FleetDeck run for Codex session {session_id}")
        last = runs[-1]
        if self._alive(last["id"], last["pid"]):
            return CommandResult(False, "that Codex run is still working")
        try:
            argv = build_exec_argv(self.binary, prompt, sandbox=last["sandbox"],
                                   model=last["model"], resume_thread=session_id)
        except ValueError as exc:
            return CommandResult(False, str(exc))
        run_id = secrets.token_hex(4)
        try:
            proc = self._spawn(argv, cwd or last["cwd"], env, run_id)
        except OSError as exc:
            return CommandResult(False, f"could not start codex: {exc}")
        self.store.add_codex_run(run_id, account=self.account, name=last["name"],
                                 cwd=cwd or last["cwd"],
                                 log_path=str(self.runs_dir / f"{run_id}.jsonl"),
                                 pid=proc.pid, prompt=prompt, model=last["model"],
                                 sandbox=last["sandbox"], thread_id=session_id)
        for r in runs:  # one row per conversation: the newest run represents it
            self.store.update_codex_run(r["id"], hidden=1)
        return CommandResult(True, f"resumed Codex session in run {run_id}", run_id)

    async def logs(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        row = self.store.get_codex_run(agent_id)
        if row is None:
            return CommandResult(False, f"No Codex run {agent_id!r}")
        thread = row["thread_id"] or self._state(row).thread_id
        rows = (self.store.codex_runs(self.account, include_hidden=True, thread_id=thread)
                if thread else [row])
        parts = [render_log(Path(r["log_path"]), r["prompt"]) for r in rows]
        return CommandResult(True, "\n\n".join(parts))

    async def stop(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        row = self.store.get_codex_run(agent_id)
        if row is None:
            return CommandResult(False, f"No Codex run {agent_id!r}")
        if self._alive(agent_id, row["pid"]) and row["pid"]:
            try:
                os.killpg(row["pid"], signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        self.store.update_codex_run(agent_id, stopped=1)
        return CommandResult(True, f"stopped codex run {agent_id}")

    async def respawn(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        return CommandResult(False, "Codex runs can't be respawned; send a follow-up (m) "
                                    "to continue the conversation")

    async def remove(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        row = self.store.get_codex_run(agent_id)
        if row is None:
            return CommandResult(False, f"No Codex run {agent_id!r}")
        if self._alive(agent_id, row["pid"]):
            return CommandResult(False, "stop the run first (s)")
        self.store.update_codex_run(agent_id, hidden=1)  # Codex's own session files stay
        return CommandResult(True, f"removed codex run {agent_id} from the list")

    def attach_argv(self, agent_id: str) -> list[str] | None:
        row = self.store.get_codex_run(agent_id)
        thread = row["thread_id"] if row is not None else None
        if not thread or not _THREAD.match(thread):
            return None
        return [self.binary, "resume", thread]
