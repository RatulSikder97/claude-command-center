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
from .monitor import Snapshot, match_project

# How long a freshly launched session may be missing from `claude agents`
# before its task is considered lost.
LAUNCH_GRACE_SECONDS = 45.0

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
    def __init__(self, store: Store, backend: Backend, settings: Settings) -> None:
        self.store = store
        self.backend = backend
        self.settings = settings
        self._launching: set[int] = set()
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

    # -------------------------------------------------------------- tick
    async def tick(self, snap: Snapshot) -> list[DispatchEvent]:
        async with self._lock:
            events = self.sync(snap)
            if snap.ok and not self.paused:
                events += await self._dispatch(snap)
            return events

    @staticmethod
    def _match(task: Task, snap: Snapshot) -> Agent | None:
        """Find a task's session: by id, else by its (unique) launch name —
        but never a session that started before this attempt did."""
        if task.agent_id:
            return snap.find(task.agent_id)
        if not task.agent_name:
            return None
        agent = snap.find(None, task.agent_name)
        if agent is not None and task.started_at and agent.started_at < task.started_at - 120:
            return None
        return agent

    def sync(self, snap: Snapshot) -> list[DispatchEvent]:
        """Reflect session state onto tasks. Only runs on successful polls."""
        events: list[DispatchEvent] = []
        if not snap.ok:
            return events
        live = self.store.list_tasks(
            statuses=[TaskStatus.DISPATCHING, TaskStatus.RUNNING, TaskStatus.BLOCKED]
        )
        now = time.time()
        for task in live:
            if task.id in self._launching:
                continue
            agent = self._match(task, snap)
            if agent is None:
                if (task.started_at or 0) + LAUNCH_GRACE_SECONDS < now:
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
            if self._match(t, snap) is None and \
                    (t.started_at or 0) + LAUNCH_GRACE_SECONDS >= now:
                unseen += 1
        in_flight = len(self._launching)
        return self.settings.max_concurrent_agents - len(active) - in_flight - unseen

    async def _dispatch(self, snap: Snapshot) -> list[DispatchEvent]:
        events: list[DispatchEvent] = []
        skipped: set[int] = set()
        while self.free_slots(snap) > 0:
            task = self.store.next_queued(exclude_projects=skipped)
            if task is None:
                break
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
        self._launching.add(task.id)
        # Random suffix: SQLite may reuse task ids, and `claude agents --all`
        # keeps finished sessions listed under their old names.
        name = f"ccc-{slug(project.name, 18)}-t{task.id}-{secrets.token_hex(2)}"
        try:
            worktree = (f"ccc-t{task.id}-{slug(task.title, 16)}"
                        if await self._want_worktree(task, project, snap) else None)
            model = task.model or self.settings.default_model
            mode = task.permission_mode or self.settings.default_permission_mode
            env = self.settings.env_for(project.environment)
            env.update(project.env)
            self.store.record_launch(
                name, project_id=project.id, task_id=task.id, model=model,
                permission_mode=mode, worktree=worktree, prompt=task.prompt,
            )
            self.store.update_task(task.id, agent_name=name)
            result: CommandResult = await self.backend.launch(LaunchSpec(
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
        # Grace for "session not listed yet" is measured from the end of launch.
        launched_at = time.time()
        if not result.ok:
            if "timed out" in result.output:
                # The CLI may still have backgrounded the session: let sync()
                # find it by name, or fail it after the grace period.
                self.store.update_task(task.id, started_at=launched_at,
                                       error="launch timed out; waiting for session")
                return DispatchEvent("warning", f"Launch of #{task.id} timed out; "
                                     "watching for the session", project.id)
            self.store.update_task(task.id, status=TaskStatus.FAILED, finished_at=launched_at,
                                   error=result.message)
            return DispatchEvent("error", f"Launch failed for #{task.id}: {result.message}",
                                 project.id)
        fields: dict = {"status": TaskStatus.RUNNING, "started_at": launched_at}
        if result.agent_id:
            fields["agent_id"] = result.agent_id
            self.store.bind_launch(name, result.agent_id)
        self.store.update_task(task.id, **fields)
        where = f" in worktree {worktree}" if worktree else ""
        return DispatchEvent(
            "success", f"Launched {name}{where} (id {result.agent_id or '?'})", project.id)
