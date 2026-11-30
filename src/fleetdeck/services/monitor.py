"""Polls the backend, normalises sessions and attributes them to projects."""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..adapters.base import Backend, BackendError
from ..gitinfo import GitCache
from ..models import Agent, AgentStatus, Project
from ..status import STATUS_PRIORITY, derive_status


@dataclass(slots=True)
class Transition:
    agent: Agent
    old: AgentStatus | None
    new: AgentStatus


@dataclass(slots=True)
class Snapshot:
    agents: list[Agent] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    transitions: list[Transition] = field(default_factory=list)
    taken_at: float = 0.0
    # True only when every environment's `claude agents` call succeeded. Task
    # sync and dispatch act only on complete snapshots, so one flaky
    # environment can't make another environment's sessions look lost.
    ok: bool = False
    partial: bool = False

    def by_key(self) -> dict[str, Agent]:
        return {a.key: a for a in self.agents}

    def find(self, agent_id: str | None = None, name: str | None = None) -> Agent | None:
        for a in self.agents:
            if agent_id and a.id == agent_id:
                return a
        for a in self.agents:
            if name and a.name == name:
                return a
        return None

    def active_background(self) -> list[Agent]:
        return [a for a in self.agents if a.kind == "background" and a.status.is_active]


def poll_due(now: float, last: float, *, base: float, idle_interval: float,
             idle: bool) -> bool:
    """Adaptive polling: every ``base`` seconds normally, every
    ``idle_interval`` while idle (terminal unfocused, or nothing active/queued)."""
    return now - last >= (max(base, idle_interval) if idle else base) - 0.05


def agent_key(rec: dict[str, Any]) -> str:
    # ids are only unique per account (each account has its own supervisor)
    suffix = f"@{rec['account']}" if rec.get("account") else ""
    if rec.get("id"):
        return f"bg:{rec['id']}{suffix}"
    if rec.get("sessionId"):
        return f"s:{rec['sessionId']}{suffix}"
    return f"pid:{rec.get('pid')}:{rec.get('startedAt')}{suffix}"


def match_project(cwd: str, projects: list[Project]) -> Project | None:
    """Longest registered path that contains ``cwd`` (worktrees created inside a
    repo, e.g. <repo>/.claude/worktrees/x, resolve to that repo's project)."""
    try:
        real = os.path.realpath(cwd)
    except (OSError, ValueError):
        real = cwd
    best: Project | None = None
    for p in projects:
        base = p.path.rstrip(os.sep)
        if real == base or real.startswith(base + os.sep) or cwd == base or \
                cwd.startswith(base + os.sep):
            if best is None or len(base) > len(best.path):
                best = p
    return best


def record_to_agent(rec: dict[str, Any], permission_mode: str | None = None) -> Agent:
    kind = str(rec.get("kind") or "unknown")
    started_ms = rec.get("startedAt")
    try:
        started = float(started_ms) / 1000.0 if started_ms is not None else time.time()
    except (TypeError, ValueError):
        started = time.time()
    pid = rec.get("pid")
    return Agent(
        key=agent_key(rec),
        kind=kind,
        cwd=str(rec.get("cwd") or ""),
        started_at=started,
        status=derive_status(
            kind=kind,
            state=rec.get("state"),
            status=rec.get("status"),
            waiting_for=rec.get("waitingFor"),
            permission_mode=permission_mode,
        ),
        id=rec.get("id"),
        name=rec.get("name"),
        session_id=rec.get("sessionId"),
        pid=pid if isinstance(pid, int) else None,
        raw_state=rec.get("state"),
        raw_status=rec.get("status"),
        waiting_for=rec.get("waitingFor"),
        permission_mode=permission_mode,
        account=rec.get("account"),
        provider=str(rec.get("provider") or "claude"),
        usage=rec.get("usage") if isinstance(rec.get("usage"), dict) else None,
    )


class Monitor:
    def __init__(
        self,
        backend: Backend,
        *,
        projects: Callable[[], list[Project]],
        launches: Callable[[], dict[str, Any]],
        environments: Callable[[], list[dict[str, str]]],
        git: GitCache,
        include_interactive: Callable[[], bool] = lambda: True,
        members: Callable[[], list[Any]] | None = None,
    ) -> None:
        self.backend = backend
        # accounts to poll (services.fleet.Member); None = single backend over
        # `environments` (the pre-accounts behaviour)
        self._members = members
        self._projects = projects
        self._launches = launches
        self._environments = environments
        self._include_interactive = include_interactive
        self.git = git
        self._lock = asyncio.Lock()
        self._seen: dict[str, tuple[AgentStatus, float, str]] = {}
        self.last = Snapshot()

    async def poll(self) -> Snapshot:
        """Single-flight: concurrent callers share one in-progress poll."""
        if self._lock.locked():
            async with self._lock:
                return self.last
        async with self._lock:
            self.last = await self._poll()
            return self.last

    async def _poll(self) -> Snapshot:
        jobs: list[tuple[str | None, str | None, Any, dict[str, str]]] = []
        if self._members is not None:
            for m in self._members():
                jobs.append((m.name, m.provider, m.backend, m.env))
        else:
            envs = self._environments() or [{}]
            # dedupe identical environments (most setups have just one)
            uniq: dict[str, dict[str, str]] = {}
            for e in envs:
                uniq.setdefault(json.dumps(e, sort_keys=True), e)
            jobs = [(None, None, self.backend, e) for e in uniq.values()]
        results = await asyncio.gather(
            *(backend.list_sessions(env) for _, _, backend, env in jobs),
            return_exceptions=True,
        )
        records: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        succeeded = 0
        for (account, provider, _, _), res in zip(jobs, results):
            if isinstance(res, BaseException):
                if isinstance(res, asyncio.CancelledError):
                    raise res
                msg = str(res) if isinstance(res, BackendError) else repr(res)
                errors.append(f"{account}: {msg}" if account else msg)
                continue
            succeeded += 1
            for rec in res:
                if account is not None:
                    rec = {**rec, "account": account,
                           "provider": rec.get("provider") or provider}
                records.setdefault(agent_key(rec), rec)

        ok = succeeded == len(results)
        projects = self._projects()
        launches = self._launches()
        now = time.time()
        agents: list[Agent] = []
        transitions: list[Transition] = []
        include_inter = self._include_interactive()
        for key, rec in records.items():
            if rec.get("kind") == "interactive" and not include_inter:
                continue
            launch = launches.get(rec.get("name") or "")
            if launch is not None and rec.get("id") and launch["agent_id"] not in (None, rec["id"]):
                launch = None  # same name reused by an unrelated session
            agent = record_to_agent(rec, launch["permission_mode"] if launch else None)
            if launch is not None:
                agent.model = launch["model"]
                agent.task_id = launch["task_id"]
            proj = match_project(agent.cwd, projects)
            if proj is None and launch is not None and launch["project_id"]:
                proj = next((p for p in projects if p.id == launch["project_id"]), None)
            if proj is not None:
                agent.project_id, agent.project_name = proj.id, proj.name
            snap = self.git.peek(agent.cwd)
            if snap and snap.is_repo:
                agent.branch = snap.branch

            fingerprint = f"{rec.get('state')}|{rec.get('status')}|{rec.get('waitingFor')}"
            prev = self._seen.get(key)
            if prev is None:
                agent.last_activity = agent.started_at
                transitions.append(Transition(agent, None, agent.status))
            elif prev[2] != fingerprint:
                agent.last_activity = now
                if prev[0] != agent.status:
                    transitions.append(Transition(agent, prev[0], agent.status))
            else:
                agent.last_activity = prev[1]
            self._seen[key] = (agent.status, agent.last_activity or now, fingerprint)
            agents.append(agent)

        if ok:  # forget vanished sessions only when every environment answered
            for key in list(self._seen):
                if key not in records:
                    del self._seen[key]

        agents.sort(key=lambda a: (STATUS_PRIORITY[a.status], -(a.last_activity or 0)))
        return Snapshot(agents=agents, errors=errors, transitions=transitions,
                        taken_at=now, ok=ok, partial=0 < succeeded < len(results))

    async def refresh_git(self, agents: list[Agent]) -> None:
        """Warm the git cache for every distinct cwd (bounded concurrency)."""
        cwds = {a.cwd for a in agents if a.cwd and os.path.isdir(a.cwd)}
        sem = asyncio.Semaphore(4)

        async def one(cwd: str) -> None:
            async with sem:
                try:
                    await self.git.get(cwd)
                except Exception:  # noqa: BLE001 — git failures must not break polling
                    pass

        await asyncio.gather(*(one(c) for c in cwds))
        for a in agents:
            snap = self.git.peek(a.cwd)
            if snap and snap.is_repo:
                a.branch = snap.branch
