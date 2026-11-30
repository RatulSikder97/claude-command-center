"""Per-project task queues dispatched onto Claude Code background sessions."""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import time
from dataclasses import dataclass

from ..adapters.base import Backend, CommandResult, LaunchSpec
from ..config import Settings
from ..db import Store
from ..gitinfo import has_commits, repo_root
from ..models import Agent, AgentStatus, Project, Task, TaskStatus
from .fleet import Fleet, Member
from .monitor import Snapshot, match_project

# How long a freshly launched session may be missing from `claude agents`
# before its task is considered lost.
LAUNCH_GRACE_SECONDS = 45.0
# `claude stop` returns before the session's process has exited; resuming
# while it is still alive forks a copy (observed on 2.1.332), so wait for exit.
STOP_WAIT_SECONDS = 15.0
STOP_POLL_SECONDS = 0.5
# Measured on 2.1.332: the pid leaves `claude agents` ~0.1 s after stop, but a
# resume within that window still forks; 3 s later it wakes in place. There is
# no observable "released" signal, so settle for a margin above that.
STOP_SETTLE_SECONDS = 4.0
# A session that started this long before the task was claimed belongs to an
# earlier run (old name reuse, or the previous turn of a resumed session).
CLOCK_SLACK_SECONDS = 5.0

_AGENT_TO_TASK: dict[AgentStatus, TaskStatus] = {
    AgentStatus.RUNNING: TaskStatus.RUNNING,
    AgentStatus.PLANNING: TaskStatus.RUNNING,
    AgentStatus.WAITING: TaskStatus.BLOCKED,
    AgentStatus.PERMISSION: TaskStatus.BLOCKED,
    AgentStatus.COMPLETED: TaskStatus.COMPLETED,
    AgentStatus.IDLE: TaskStatus.COMPLETED,
    AgentStatus.FAILED: TaskStatus.FAILED,
    AgentStatus.STOPPED: TaskStatus.CANCELLED,
}


def slug(text: str, limit: int = 24) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:limit].rstrip("-")) or "task"


@dataclass(slots=True)
class DispatchEvent:
    level: str
    message: str
    project_id: int | None = None


class Dispatcher:
    def __init__(self, store: Store, backend: "Backend | Fleet", settings: Settings) -> None:
        self.store = store
        # one backend per account; a bare backend becomes a one-account fleet
        self.fleet = backend if isinstance(backend, Fleet) else Fleet.single(backend)
        self.settings = settings
        self._launching: set[int] = set()
        self._launch_end: dict[int, float] = {}  # task id -> when its launch call returned
        # tick() and launch() are entered from different workers (poll loop,
        # manual "new agent"); serialise them so capacity math sees one world.
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------- controls
    @property
    def paused(self) -> bool:
        return self.settings.dispatch_paused

    def set_paused(self, paused: bool) -> None:
        self.settings.dispatch_paused = paused

    def retry(self, task_id: int) -> None:
        task = self.store.get_task(task_id)
        if task and task.status.is_terminal:
            self.store.update_task(
                task_id, status=TaskStatus.QUEUED, agent_id=None, agent_name=None,
                error=None, started_at=None, finished_at=None,
            )

    def cancel_queued(self, task_id: int) -> bool:
        task = self.store.get_task(task_id)
        if task and task.status is TaskStatus.QUEUED:
            self.store.update_task(task_id, status=TaskStatus.CANCELLED,
                                   finished_at=time.time())
            return True
        return False

    @property
    def backend(self) -> Backend:
        """The active account's backend (single-account compatibility)."""
        return self.fleet.active.backend

    def member_for(self, task: Task, project: Project | None) -> Member:
        return self.fleet.get(task.account or (project.account if project else None))

    def env_for(self, project: Project, member: Member) -> dict[str, str]:
        # account env last: its CLAUDE_CONFIG_DIR / CODEX_HOME / token must win
        return {**self.settings.env_for(project.environment), **project.env, **member.env}

    # -------------------------------------------------------------- tick
    async def tick(self, snap: Snapshot) -> list[DispatchEvent]:
        async with self._lock:
            events = self.sync(snap)
            if snap.ok and not self.paused:
                events += await self._dispatch(snap)
            return events

    @staticmethod
    def _match(task: Task, snap: Snapshot) -> Agent | None:
        """Find a task's session: by id, else by its (unique) launch name, but
        never a run that started before this attempt was claimed. A resumed
        session gets a fresh startedAt, so its previous "done" turn is ignored."""
        if task.agent_id:
            agent = snap.find(task.agent_id)
        elif task.agent_name:
            agent = snap.find(None, task.agent_name)
        else:
            return None
        if agent is not None and task.started_at and \
                agent.started_at < task.started_at - CLOCK_SLACK_SECONDS:
            return None
        return agent

    def _grace_over(self, task: Task, now: float) -> bool:
        """True once a launched task has had LAUNCH_GRACE_SECONDS (measured from
        the end of its launch call) to show up in `claude agents`."""
        start = max(task.started_at or 0, self._launch_end.get(task.id, 0))
        return start + LAUNCH_GRACE_SECONDS < now

    def sync(self, snap: Snapshot) -> list[DispatchEvent]:
        """Reflect session state onto tasks. Only runs on successful polls."""
        events: list[DispatchEvent] = []
        if not snap.ok:
            return events
        for t in self.store.cancel_orphaned_dependents():
            events.append(DispatchEvent(
                "warning", f"Task #{t.id} cancelled: prerequisite #{t.depends_on} "
                "did not complete", t.project_id))
        live = self.store.list_tasks(
            statuses=[TaskStatus.DISPATCHING, TaskStatus.RUNNING, TaskStatus.BLOCKED]
        )
        now = time.time()
        for task in live:
            if task.id in self._launching:
                continue
            agent = self._match(task, snap)
            if agent is None:
                if self._grace_over(task, now):
                    self.store.update_task(
                        task.id, status=TaskStatus.FAILED, finished_at=now,
                        error="session no longer listed by `claude agents`",
                    )
                    events.append(DispatchEvent(
                        "error", f"Task #{task.id} lost its session", task.project_id))
                continue
            if agent.id and not task.agent_id:
                self.store.update_task(task.id, agent_id=agent.id)
                if task.agent_name:
                    self.store.bind_launch(task.agent_name, agent.id)
            new = _AGENT_TO_TASK.get(agent.status)
            if new is None or new is task.status:
                continue
            fields: dict = {"status": new}
            if new.is_terminal:
                fields["finished_at"] = now
                if new is TaskStatus.FAILED:
                    fields["error"] = "session ended with an error (see logs)"
            self.store.update_task(task.id, **fields)
            level = {"completed": "success", "failed": "error", "blocked": "warning"}.get(
                new.value, "info")
            events.append(DispatchEvent(level, f"Task #{task.id} {task.title!r} → {new.value}",
                                        task.project_id))
        return events

    def free_slots(self, snap: Snapshot) -> int:
        """Capacity left, counting sessions we launched that the last snapshot
        doesn't list yet (launched this tick, or still registering)."""
        active = snap.active_background()
        now = time.time()
        unseen = 0
        for t in self.store.list_tasks(statuses=[TaskStatus.DISPATCHING, TaskStatus.RUNNING,
                                                 TaskStatus.BLOCKED]):
            if t.id in self._launching:
                continue
            if self._match(t, snap) is None and not self._grace_over(t, now):
                unseen += 1
        in_flight = len(self._launching)
        return self.settings.max_concurrent_agents - len(active) - in_flight - unseen

    async def _dispatch(self, snap: Snapshot) -> list[DispatchEvent]:
        events: list[DispatchEvent] = []
        skipped: set[int] = set()
        waiting: set[int] = set()  # follow-ups whose session is still busy
        while self.free_slots(snap) > 0:
            task = self.store.next_queued(exclude_projects=skipped, exclude_tasks=waiting)
            if task is None:
                break
            if task.is_follow_up and not self.follow_up_ready(task, snap):
                waiting.add(task.id)
                continue
            project = self.store.get_project(task.project_id)
            if project is None:
                self.store.update_task(task.id, status=TaskStatus.FAILED,
                                       error="project was removed", finished_at=time.time())
                continue
            ev = await self._launch(task, project, snap)
            events.append(ev)
            if ev.level == "error":
                skipped.add(project.id)  # don't hammer a broken project this tick
        return events

    # ------------------------------------------------------------ launch
    async def _want_worktree(self, task: Task, project: Project, snap: Snapshot) -> bool:
        mode = self.settings.worktree_isolation
        if mode == "never":
            return False
        if await repo_root(project.path) is None or not await has_commits(project.path):
            return False  # not a git repo / no commits yet: git can't add a worktree
        if mode == "always" or task.use_worktree or project.always_worktree:
            return True
        # auto: isolate when another live session already works in this repo
        for a in snap.agents:
            if a.status.is_active and match_project(a.cwd, [project]) is not None:
                return True
        return False

    async def launch(self, task: Task, project: Project, snap: Snapshot) -> DispatchEvent:
        """Launch one task now (manual "new agent"). Safe against a concurrent
        tick: the task is claimed atomically, so it can only start once."""
        async with self._lock:
            return await self._launch(task, project, snap)

    async def _launch(self, task: Task, project: Project, snap: Snapshot) -> DispatchEvent:
        if not os.path.isdir(project.path):
            self.store.update_task(task.id, status=TaskStatus.FAILED, finished_at=time.time(),
                                   error=f"project path missing: {project.path}")
            return DispatchEvent("error", f"{project.name}: path {project.path} not found",
                                 project.id)
        # Claim before the first await: whoever flips queued→dispatching owns it.
        if not self.store.claim_task(task.id):
            return DispatchEvent("info", f"Task #{task.id} is already being dispatched",
                                 project.id)
        if task.is_follow_up:
            return await self._launch_follow_up(task, project, snap)
        self._launching.add(task.id)
        # Random suffix: SQLite may reuse task ids, and `claude agents --all`
        # keeps finished sessions listed under their old names.
        name = f"fleet-{slug(project.name, 18)}-t{task.id}-{secrets.token_hex(2)}"
        try:
            member = self.member_for(task, project)
            # git worktree isolation is a Claude Code flag; Codex has none
            worktree = (f"fleet-t{task.id}-{slug(task.title, 16)}"
                        if member.provider == "claude"
                        and await self._want_worktree(task, project, snap) else None)
            model = task.model or self.settings.default_model
            mode = task.permission_mode or self.settings.default_permission_mode
            env = self.env_for(project, member)
            self.store.record_launch(
                name, project_id=project.id, task_id=task.id, model=model,
                permission_mode=mode, worktree=worktree, prompt=task.prompt,
            )
            self.store.update_task(task.id, agent_name=name, account=member.name)
            result: CommandResult = await member.backend.launch(LaunchSpec(
                cwd=project.path,
                prompt=task.prompt,
                name=name,
                model=model,
                permission_mode=mode,
                worktree=worktree,
                append_system_prompt=project.instructions or None,
                env=env,
            ))
        except Exception as exc:  # noqa: BLE001 — never leave a claimed task stuck
            self.store.update_task(task.id, status=TaskStatus.FAILED, finished_at=time.time(),
                                   error=f"launch error: {exc}")
            return DispatchEvent("error", f"Launch failed for #{task.id}: {exc}", project.id)
        finally:
            self._launching.discard(task.id)
        # Grace for "session not listed yet" is measured from the end of launch;
        # started_at keeps the claim time, which _match() relies on.
        launched_at = time.time()
        self._launch_end[task.id] = launched_at
        if not result.ok:
            if "timed out" in result.output:
                # The CLI may still have backgrounded the session: let sync()
                # find it by name, or fail it after the grace period.
                self.store.update_task(task.id, error="launch timed out; waiting for session")
                return DispatchEvent("warning", f"Launch of #{task.id} timed out; "
                                     "watching for the session", project.id)
            self.store.update_task(task.id, status=TaskStatus.FAILED, finished_at=launched_at,
                                   error=result.message)
            return DispatchEvent("error", f"Launch failed for #{task.id}: {result.message}",
                                 project.id)
        fields: dict = {"status": TaskStatus.RUNNING}
        if result.agent_id:
            fields["agent_id"] = result.agent_id
            self.store.bind_launch(name, result.agent_id)
        self.store.update_task(task.id, **fields)
        where = f" in worktree {worktree}" if worktree else ""
        return DispatchEvent(
            "success", f"Launched {name}{where} (id {result.agent_id or '?'})", project.id)

    # --------------------------------------------------------- follow-ups
    @staticmethod
    def follow_up_ready(task: Task, snap: Snapshot) -> bool:
        """A follow-up may start once its session isn't working or blocked
        (resuming a busy session would fork a copy instead of continuing it)."""
        agent = snap.find(task.resume_agent) if task.resume_agent else None
        return agent is None or not agent.status.is_active

    async def _wait_for_exit(self, agent_id: str, env: dict[str, str],
                             backend: Backend | None = None) -> bool:
        """Poll `claude agents` until the session no longer reports a pid."""
        backend = backend or self.backend
        deadline = time.monotonic() + STOP_WAIT_SECONDS
        while True:
            records = await backend.list_sessions(env)
            rec = next((r for r in records if r.get("id") == agent_id), None)
            if rec is None or rec.get("pid") is None:
                await asyncio.sleep(STOP_SETTLE_SECONDS)
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(STOP_POLL_SECONDS)

    async def _launch_follow_up(self, task: Task, project: Project,
                                snap: Snapshot) -> DispatchEvent:
        """Continue an existing session with ``task.prompt``.

        Verified on Claude Code 2.1.332: `claude --bg --resume <uuid> <prompt>`
        wakes a session in place only when its process isn't running; a
        finished-but-alive session would be copied instead. So a live session
        is stopped first (its conversation is kept), then resumed.
        """
        self._launching.add(task.id)
        agent = snap.find(task.resume_agent) if task.resume_agent else None
        member = (self.fleet.for_agent(agent) if agent is not None and agent.account
                  else self.member_for(task, project))
        env = self.env_for(project, member)
        cwd = agent.cwd if agent is not None and os.path.isdir(agent.cwd) else project.path
        try:
            # Claude: a finished-but-alive session must exit before --resume, or
            # it forks a copy. Codex runs are separate processes per turn.
            if member.provider == "claude" and agent is not None and agent.pid is not None:
                stopped = await member.backend.stop(agent.id or "", env)
                if not stopped.ok:
                    raise RuntimeError(f"could not stop session first: {stopped.message}")
                if not await self._wait_for_exit(agent.id or "", env, member.backend):
                    raise RuntimeError("session process did not exit after stop; not "
                                       "resuming (it would fork a copy)")
            result = await member.backend.follow_up(task.resume_session or "", task.prompt,
                                                    cwd=cwd, env=env)
        except Exception as exc:  # noqa: BLE001 — never leave a claimed task stuck
            self.store.update_task(task.id, status=TaskStatus.FAILED, finished_at=time.time(),
                                   error=f"follow-up failed: {exc}")
            return DispatchEvent("error", f"Follow-up #{task.id} failed: {exc}", project.id)
        finally:
            self._launching.discard(task.id)
        self._launch_end[task.id] = time.time()
        if not result.ok:
            self.store.update_task(task.id, status=TaskStatus.FAILED, finished_at=time.time(),
                                   error=result.message)
            return DispatchEvent("error", f"Follow-up #{task.id} failed: {result.message}",
                                 project.id)
        new_id = result.agent_id or task.resume_agent
        self.store.update_task(task.id, status=TaskStatus.RUNNING, agent_id=new_id,
                               agent_name=agent.name if agent is not None else None)
        # Claude resumes in place (same id) unless it forked a copy. Codex runs
        # every turn as a new run in the same thread, so a new id is expected.
        if member.provider == "claude" and new_id != task.resume_agent:
            return DispatchEvent("warning", f"Follow-up #{task.id}: Claude Code started a copy "
                                 f"({new_id}) instead of resuming {task.resume_agent}",
                                 project.id)
        name = agent.display_name if agent is not None else task.resume_agent
        return DispatchEvent("success", f"Sent follow-up #{task.id} to {name}", project.id)
