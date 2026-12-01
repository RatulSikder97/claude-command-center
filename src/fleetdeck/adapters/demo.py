"""Simulated backend for `fleetdeck --demo`.

Produces records in the same documented shape as `claude agents --json --all`
so the whole pipeline (status mapping, project matching, dispatcher, UI) runs
unchanged. Nothing here talks to Claude Code.
"""

from __future__ import annotations

import asyncio
import os
import random
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .base import CommandResult, LaunchSpec

DEMO_PROJECTS: list[tuple[str, str]] = [
    ("acme-billing-api", "office"),
    ("acme-web-console", "office"),
    ("data-pipeline", "office"),
    ("personal-blog", "personal"),
    ("rust-raytracer", "personal"),
]

_LOG_SCRIPT = [
    "⏺ Reading CLAUDE.md and project structure",
    "⏺ Read(src/{mod}/service.ts)",
    "⏺ Grep(\"{sym}\") — 7 matches in 4 files",
    "⏺ Planning: 1) add validation  2) update callers  3) extend tests",
    "⏺ Edit(src/{mod}/service.ts) +24 −6",
    "⏺ Edit(src/{mod}/controller.ts) +9 −2",
    "⏺ Bash(npm run build) — exit 0",
    "⏺ Bash(npm test -- {mod}) — 42 passed",
    "⏺ Write(src/{mod}/__tests__/{mod}.spec.ts)",
    "⏺ Bash(npm test) — 118 passed, 0 failed",
    "⏺ Summary: implemented change, build and tests green",
]

_SCENARIOS = ("ok", "ok", "ok", "permission", "input", "fail")

# (project index, scenario, session name, age seconds, task title, task prompt)
INITIAL_SESSIONS = [
    (0, "ok", "refactor-invoice-service", 1240, "Refactor invoice service",
     "Split InvoiceService into pricing and persistence; keep the public API stable."),
    (0, "permission", "add-stripe-webhooks", 410, "Stripe webhooks",
     "Add verified Stripe webhook handling for invoice.paid and invoice.failed."),
    (1, "ok", "dark-mode-settings", 95, "Dark mode settings",
     "Add a dark-mode toggle to the settings page, persisted per user."),
    (2, "fail", "backfill-partitions", 1800, "Backfill partitions",
     "Backfill monthly event partitions for 2024 and verify row counts."),
    (3, "input", "draft-release-notes", 300, "Draft release notes",
     "Draft release notes for v2.3 from merged PRs since the last tag."),
    (4, "ok", "bvh-acceleration", 2600, "BVH acceleration",
     "Implement a BVH for triangle meshes and benchmark against the naive path."),
]


# Sessions for the demo's other accounts (same tuple shape as INITIAL_SESSIONS)
WORK_SESSIONS = [
    (1, "permission", "migrate-auth-to-oidc", 820, "OIDC migration",
     "Migrate the console's auth from sessions to OIDC; keep existing logins valid."),
]
CODEX_SESSIONS = [
    (1, "ok", "add-e2e-tests", 640, "Add e2e tests",
     "Add Playwright e2e tests for the checkout flow."),
    (4, "ok", "profile-render-loop", 1500, "Profile render loop",
     "Profile the render loop and remove the top allocation hotspot."),
]


def demo_fleet(workspace: list[tuple[str, str, str]], *, speed: float = 1.0,
               seed: int | None = None):
    """Three demo accounts: your Claude login, a second Claude login, ChatGPT."""
    from ..config import Account
    from ..services.fleet import Fleet, Member
    return Fleet([
        Member(Account("claude", "claude"), DemoBackend(workspace, speed=speed, seed=seed)),
        Member(Account("work", "claude", os.path.expanduser("~/.claude-work")),
               DemoBackend(workspace, speed=speed, seed=(seed or 0) + 1,
                           initial=WORK_SESSIONS, interactive=False)),
        Member(Account("chatgpt", "codex"),
               DemoBackend(workspace, speed=speed, seed=(seed or 0) + 2, provider="codex",
                           initial=CODEX_SESSIONS, interactive=False)),
    ], active="claude")


def seed_demo_tasks(store, workspace: list[tuple[str, str, str]]) -> None:
    """Give the pre-running demo sessions real task rows + launch records, so
    the Task column and task queue go through the same code path as live use."""
    import time as _time
    from ..models import TaskStatus

    import os
    projects = {p.path: p for p in store.list_projects()}  # stored as realpath
    now = _time.time()
    every = ([(s, "claude") for s in INITIAL_SESSIONS] + [(s, "work") for s in WORK_SESSIONS]
             + [(s, "chatgpt") for s in CODEX_SESSIONS])
    for (pidx, scenario, name, age, title, prompt), account in every:
        project = projects.get(os.path.realpath(workspace[pidx][2]))
        if project is None:
            continue
        task = store.add_task(project.id, title, prompt, priority=2, account=account)
        store.update_task(task.id, status=TaskStatus.RUNNING, agent_name=name,
                          started_at=now - age - 1, attempts=1)
        store.record_launch(name, project_id=project.id, task_id=task.id,
                            model=("gpt-5" if account == "chatgpt" else
                                   "opus" if pidx % 2 == 0 else "sonnet"),
                            permission_mode="plan" if scenario == "input" else "default",
                            prompt=prompt)


@dataclass
class _Sim:
    id: str
    name: str
    cwd: str
    started: float
    scenario: str
    kind: str = "background"
    state: str = "working"
    status: str | None = "busy"
    waiting_for: str | None = None
    step: int = 0
    log: list[str] = field(default_factory=list)
    next_at: float = 0.0
    mod: str = "billing"
    session_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    pid: int = field(default_factory=lambda: random.randint(20_000, 90_000))


def ensure_demo_workspace(root: Path) -> list[tuple[str, str, str]]:
    """Create small real git repos with uncommitted changes (idempotent).

    Returns (name, group, path) per demo project.
    """
    out = []
    root.mkdir(parents=True, exist_ok=True)
    for name, group in DEMO_PROJECTS:
        repo = root / name
        if not (repo / ".git").exists():
            (repo / "src").mkdir(parents=True, exist_ok=True)
            (repo / "README.md").write_text(f"# {name}\n\nDemo project for fleetdeck.\n")
            (repo / "src" / "app.py").write_text("def main():\n    return 'hello'\n")
            git = ["git", "-C", str(repo), "-c", "user.name=demo",
                   "-c", "user.email=demo@example.invalid"]
            try:
                subprocess.run([*git[:3], "init", "-q", "-b", "main"], check=True,
                               capture_output=True)
                subprocess.run([*git, "add", "."], check=True, capture_output=True)
                subprocess.run([*git, "commit", "-qm", "initial"], check=True,
                               capture_output=True)
            except (OSError, subprocess.CalledProcessError):
                pass
            (repo / "src" / "app.py").write_text(
                "def main():\n    return greet('world')\n\n\n"
                "def greet(who: str) -> str:\n    return f'hello {who}'\n"
            )
            (repo / "src" / "new_feature.py").write_text("FEATURE_FLAG = True\n")
        out.append((name, group, str(repo)))
    return out


class DemoBackend:
    name = "demo"
    is_demo = True

    def __init__(self, workspace: list[tuple[str, str, str]], *, speed: float = 1.0,
                 seed: int | None = None, provider: str = "claude",
                 initial: list | None = None, interactive: bool = True) -> None:
        self._rng = random.Random(seed)
        self._speed = speed
        self.provider = provider
        self._sims: dict[str, _Sim] = {}
        now = time.time()
        mods = ["billing", "auth", "ingest", "posts", "render"]
        sessions = INITIAL_SESSIONS if initial is None else initial
        for i, (pidx, scenario, name, age, _title, _prompt) in enumerate(sessions):
            _, _, path = workspace[pidx]
            sim = self._new_sim(name, path, scenario, now - age, mods[pidx])
            # fast-forward pre-existing sessions
            for _ in range(self._rng.randint(2, 6)):
                self._advance(sim, now)
            self._sims[sim.id] = sim
        if interactive:  # one interactive session, like a terminal the user has open
            _, _, path = workspace[1]
            inter = _Sim(id="", name=f"{Path(path).name}-a1", cwd=path, started=now - 3600,
                         scenario="ok", kind="interactive", state="", status="idle")
            self._sims["interactive-1"] = inter
        self._last_tick = now

    # ------------------------------------------------------------ helpers
    def _new_sim(self, name: str, cwd: str, scenario: str, started: float, mod: str) -> _Sim:
        sid = uuid.uuid4().hex[:8]
        return _Sim(id=sid, name=name, cwd=cwd, started=started, scenario=scenario,
                    mod=mod, next_at=time.time() + self._delay())

    def _delay(self) -> float:
        return self._rng.uniform(1.5, 4.0) / self._speed

    def _advance(self, sim: _Sim, now: float) -> None:
        if sim.kind != "background" or sim.state in ("done", "failed", "stopped"):
            return
        if sim.state == "blocked":
            return  # waits for the user (attach is simulated by respawn)
        line = _LOG_SCRIPT[min(sim.step, len(_LOG_SCRIPT) - 1)]
        sim.log.append(line.format(mod=sim.mod, sym=f"{sim.mod.capitalize()}Service"))
        sim.step += 1
        if sim.scenario == "permission" and sim.step == 4:
            sim.state, sim.status, sim.waiting_for = "blocked", "waiting", "permission prompt"
            sim.log.append("⏺ Bash(rm -rf build && npm run migrate) — awaiting permission")
        elif sim.scenario == "input" and sim.step == 3:
            sim.state, sim.status, sim.waiting_for = "blocked", "waiting", "input needed"
            sim.log.append("⏺ Question: should the changelog include internal refactors?")
        elif sim.scenario == "fail" and sim.step == 5:
            sim.state, sim.status = "failed", None
            sim.log.append("✗ Error: migration 0042 failed: relation \"events_2024\" exists")
            sim.log.append("  DATABASE_URL=postgres://app:hunter2secret@db:5432/app")
        elif sim.step >= len(_LOG_SCRIPT):
            sim.state, sim.status = "done", "idle"
        sim.next_at = now + self._delay()

    def _tick(self) -> None:
        now = time.time()
        for sim in self._sims.values():
            if sim.next_at and now >= sim.next_at:
                self._advance(sim, now)

    def _record(self, s: _Sim) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "cwd": s.cwd,
            "kind": s.kind,
            "startedAt": int(s.started * 1000),
            "sessionId": s.session_id,
            "name": s.name,
        }
        if s.kind == "background":
            rec["id"] = s.id
            rec["state"] = s.state
        if self.provider == "codex":  # Codex reports real token usage per turn
            rec["provider"] = "codex"
            rec["usage"] = {"input_tokens": 18_000 + 9_500 * s.step,
                            "output_tokens": 240 * s.step}
        alive = s.kind == "interactive" or s.state in ("working", "blocked", "done")
        if alive and s.status:
            rec["pid"] = s.pid
            rec["status"] = s.status
            if s.status == "waiting" and s.waiting_for:
                rec["waitingFor"] = s.waiting_for
        return rec

    # ------------------------------------------------------------ backend
    async def version(self) -> str | None:
        return "demo"

    async def list_sessions(self, env: dict[str, str]) -> list[dict[str, Any]]:
        await asyncio.sleep(0.02)
        self._tick()
        return [self._record(s) for s in self._sims.values()]

    async def launch(self, spec: LaunchSpec) -> CommandResult:
        await asyncio.sleep(0.1)
        scenario = self._rng.choice(_SCENARIOS)
        sim = self._new_sim(spec.name, spec.cwd, scenario, time.time(),
                            Path(spec.cwd).name.split("-")[0])
        sim.log.append(f"⏺ Task: {spec.prompt[:120]}")
        if spec.permission_mode == "plan":
            sim.log.append("⏺ Plan mode: exploring before proposing changes")
        self._sims[sim.id] = sim
        return CommandResult(True, f"backgrounded · {sim.id} · {spec.name}", sim.id)

    async def follow_up(self, session_id: str, prompt: str, *, cwd: str,
                        env: dict[str, str]) -> CommandResult:
        await asyncio.sleep(0.1)
        sim = next((s for s in self._sims.values() if s.session_id == session_id), None)
        if sim is None:
            return CommandResult(False, f"No conversation found with session ID: {session_id}")
        if sim.state in ("working", "blocked"):
            return CommandResult(False, "session is busy")
        sim.state, sim.status, sim.waiting_for = "working", "busy", None
        sim.scenario, sim.step = "ok", max(0, len(_LOG_SCRIPT) - 4)
        sim.started = time.time()  # like the real CLI, a woken session restarts its clock
        sim.next_at = time.time() + self._delay()
        sim.log.append(f"❯ {prompt[:120]}")
        return CommandResult(True, f"note: woke session {sim.id}\nbackgrounded · {sim.id} · "
                                   f"{sim.name}", sim.id)

    def _find(self, agent_id: str) -> _Sim | None:
        for s in self._sims.values():
            if s.id == agent_id or s.name == agent_id:
                return s
        return None

    async def logs(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        s = self._find(agent_id)
        if not s:
            return CommandResult(False, f"No session matching '{agent_id}'.")
        header = f"Session {s.id} · {s.name}  [DEMO — simulated output]"
        return CommandResult(True, "\n".join([header, *s.log]))

    async def stop(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        s = self._find(agent_id)
        if not s:
            return CommandResult(False, f"No session matching '{agent_id}'.")
        s.state, s.status, s.waiting_for = "stopped", None, None
        s.log.append("■ Stopped by user")
        return CommandResult(True, f"stopped {s.id}")

    async def respawn(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        s = self._find(agent_id)
        if not s:
            return CommandResult(False, f"No session matching '{agent_id}'.")
        s.state, s.status, s.waiting_for = "working", "busy", None
        s.scenario = "ok"
        s.step = max(0, s.step - 2)
        s.next_at = time.time() + self._delay()
        s.log.append("↻ Respawned")
        return CommandResult(True, f"respawned {s.id}")

    async def remove(self, agent_id: str, env: dict[str, str]) -> CommandResult:
        s = self._find(agent_id)
        if not s:
            return CommandResult(False, f"No session matching '{agent_id}'.")
        self._sims = {k: v for k, v in self._sims.items() if v is not s}
        return CommandResult(True, f"removed {s.id}")

    def attach_argv(self, agent_id: str) -> list[str] | None:
        return None
