"""Adapter + monitor + dispatcher against a stub `claude` executable."""

import time

import pytest

from fleetdeck.adapters.base import LaunchSpec
from fleetdeck.adapters.claude_cli import (
    FORBIDDEN_FLAGS, ClaudeCLIBackend, build_launch_argv, parse_launch_id, parse_sessions,
)
from fleetdeck.adapters.base import BackendError
from fleetdeck.config import Settings
from fleetdeck.gitinfo import GitCache
from fleetdeck.models import AgentStatus, TaskStatus
from fleetdeck.services.dispatcher import Dispatcher
from fleetdeck.services.monitor import Monitor, match_project
from fleetdeck.services.notifier import notices_for

REAL_SHAPE = [  # captured from Claude Code 2.1.332
    {"pid": 96587, "cwd": "/w/advent", "kind": "interactive", "startedAt": 1796013961619,
     "sessionId": "fa24fbaa-3eb9-4b06-b19c-de5c9e5a068e", "name": "advent-a7",
     "status": "busy"},
    {"id": "676a41e3", "cwd": "/w/center", "kind": "background", "startedAt": 1796015142567,
     "sessionId": "676a41e3-64aa-4f51-a661-f9f92adffc4d", "name": "fleet-probe",
     "state": "done"},
]


def make_monitor(backend, store, settings=None):
    settings = settings or Settings()
    return Monitor(
        backend,
        projects=store.list_projects,
        launches=store.launches,
        environments=lambda: [settings.env_for("default")],
        git=GitCache(ttl=60),
    )


# ---------------------------------------------------------------- parsing
def test_parse_sessions_real_shape():
    import json
    assert parse_sessions(json.dumps(REAL_SHAPE))[1]["id"] == "676a41e3"
    assert parse_sessions("") == []
    assert parse_sessions("banner\n[]") == []
    with pytest.raises(BackendError):
        parse_sessions("{not json")


def test_parse_launch_id_real_output():
    out = ("Starting background service…\nbackgrounded · 676a41e3 · fleet-probe\n"
           "  claude agents             list sessions\n")
    assert parse_launch_id(out) == "676a41e3"
    assert parse_launch_id("Workspace not trusted.") is None


def test_build_argv_never_bypasses_permissions():
    spec = LaunchSpec(cwd="/x", prompt="-rf everything", name="n", model="opus",
                      permission_mode="plan", worktree="wt", append_system_prompt="be careful")
    argv = build_launch_argv("claude", spec)
    assert argv[:4] == ["claude", "--bg", "--name", "n"]
    assert ["--permission-mode", "plan"] == argv[argv.index("--permission-mode"):][:2]
    assert argv[-1] == "Task: -rf everything"
    assert not set(FORBIDDEN_FLAGS) & set(argv)
    for bad in ("bypassPermissions", "dontAsk"):
        with pytest.raises(ValueError):
            build_launch_argv("claude", LaunchSpec(cwd="/x", prompt="p", name="n",
                                                   permission_mode=bad))
    default = build_launch_argv("claude", LaunchSpec(cwd="/x", prompt="p", name="n",
                                                     permission_mode="default"))
    assert "--permission-mode" not in default


def test_match_project_longest_prefix(store, tmp_path):
    outer = tmp_path / "mono"
    inner = outer / "packages" / "web"
    inner.mkdir(parents=True)
    p_outer = store.add_project("mono", str(outer))
    p_inner = store.add_project("web", str(inner))
    projects = store.list_projects()
    assert match_project(str(inner / "src"), projects).id == p_inner.id
    assert match_project(str(outer / ".claude" / "worktrees" / "t1"), projects).id == p_outer.id
    assert match_project(str(tmp_path / "monorepo-other"), projects) is None  # no prefix bleed


# ------------------------------------------------------------ cli backend
async def test_cli_backend_roundtrip(fake_claude, tmp_path):
    be = ClaudeCLIBackend(fake_claude.path)
    assert await be.version() == "2.1.332"
    assert await be.list_sessions({}) == []
    res = await be.launch(LaunchSpec(cwd=str(tmp_path), prompt="hello", name="fleet-x",
                                     env={"CCC_TEST_MARKER": "office"}))
    assert res.ok and res.agent_id
    call = fake_claude.calls()[-1]
    assert call["cwd"] == str(tmp_path) and call["env_marker"] == "office"
    sessions = await be.list_sessions({})
    assert sessions[0]["name"] == "fleet-x"
    logs = await be.logs(res.agent_id, {})
    assert logs.ok and "work line" in logs.output
    assert (await be.stop(res.agent_id, {})).ok
    assert fake_claude.sessions()[0]["state"] == "stopped"
    assert (await be.respawn(res.agent_id, {})).ok
    missing = await be.stop("deadbeef", {})
    assert not missing.ok and "No session matching" in missing.message
    assert be.attach_argv(res.agent_id) == [fake_claude.path, "attach", res.agent_id]
    assert be.attach_argv("$(rm -rf /)") is None
    assert not (await be.stop("; rm -rf /", {})).ok


async def test_cli_backend_untrusted_workspace(fake_claude, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_UNTRUSTED", "1")
    res = await ClaudeCLIBackend(fake_claude.path).launch(
        LaunchSpec(cwd=str(tmp_path), prompt="x", name="n"))
    assert not res.ok and "Workspace not trusted" in res.message


async def test_cli_backend_missing_binary():
    be = ClaudeCLIBackend("/nonexistent/claude")
    with pytest.raises(BackendError):
        await be.list_sessions({})
    assert not (await be.launch(LaunchSpec(cwd="/", prompt="x", name="n"))).ok


# ---------------------------------------------------------------- monitor
async def test_monitor_enriches_and_tracks_transitions(fake_claude, store, tmp_path):
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir()
    proj = store.add_project("proj", str(proj_dir), "office")
    store.record_launch("fleet-proj-t1", project_id=proj.id, model="opus",
                        permission_mode="plan", agent_id="aaaa1111")
    fake_claude.seed([
        {"id": "aaaa1111", "cwd": str(proj_dir), "kind": "background",
         "startedAt": int(time.time() * 1000) - 5000, "name": "fleet-proj-t1",
         "state": "working", "pid": 1, "status": "busy"},
        {"pid": 2, "cwd": "/elsewhere", "kind": "interactive",
         "startedAt": int(time.time() * 1000), "status": "idle"},
    ])
    mon = make_monitor(ClaudeCLIBackend(fake_claude.path), store)
    snap = await mon.poll()
    assert snap.ok and len(snap.agents) == 2
    a = snap.find("aaaa1111")
    assert a.status is AgentStatus.PLANNING and a.model == "opus"
    assert a.project_name == "proj"
    assert a.elapsed() >= 4
    inter = next(x for x in snap.agents if x.kind == "interactive")
    assert inter.project_id is None and not inter.controllable
    assert all(t.old is None for t in snap.transitions)
    assert notices_for(snap.transitions) == []  # startup isn't news

    sessions = fake_claude.sessions()
    sessions[0].update(state="blocked", status="waiting", waitingFor="permission prompt")
    fake_claude.seed(sessions)
    snap2 = await mon.poll()
    a2 = snap2.find("aaaa1111")
    assert a2.status is AgentStatus.PERMISSION and a2.pending_approvals == 1
    assert snap2.agents[0].key == a2.key  # attention-needed sorts first
    notes = notices_for(snap2.transitions)
    assert len(notes) == 1 and "permission" in notes[0].message


async def test_monitor_survives_broken_cli(fake_claude, store, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_BROKEN", "1")
    snap = await make_monitor(ClaudeCLIBackend(fake_claude.path), store).poll()
    assert not snap.ok and snap.errors and snap.agents == []


# ------------------------------------------------------------- dispatcher
async def test_dispatcher_respects_concurrency_priority_and_pause(fake_claude, store, tmp_path):
    settings = Settings(max_concurrent_agents=2)
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    low = store.add_task(p.id, "low", "low prio", priority=4)
    hi = store.add_task(p.id, "hi", "high prio", priority=1)
    mid = store.add_task(p.id, "mid", "mid prio", priority=2)

    settings.dispatch_paused = True
    await disp.tick(await mon.poll())
    assert fake_claude.sessions() == []

    settings.dispatch_paused = False
    events = await disp.tick(await mon.poll())
    assert len(fake_claude.sessions()) == 2, events
    assert store.get_task(hi.id).status is TaskStatus.RUNNING
    assert store.get_task(mid.id).status is TaskStatus.RUNNING
    assert store.get_task(low.id).status is TaskStatus.QUEUED
    assert store.get_task(hi.id).agent_id

    # at capacity: nothing new
    await disp.tick(await mon.poll())
    assert len(fake_claude.sessions()) == 2

    # one finishes -> its task completes, and the queued one dispatches
    sessions = fake_claude.sessions()
    for s in sessions:
        if f"-t{hi.id}-" in s["name"]:
            s.update(state="done", status="idle")
    fake_claude.seed(sessions)
    await disp.tick(await mon.poll())
    assert store.get_task(hi.id).status is TaskStatus.COMPLETED
    assert store.get_task(low.id).status is TaskStatus.RUNNING
    launches = [c["argv"] for c in fake_claude.calls() if c["argv"][:1] == ["--bg"]]
    assert all(not set(FORBIDDEN_FLAGS) & set(a) for a in launches)
    assert all(c["cwd"] == str(d) for c in fake_claude.calls() if c["argv"][:1] == ["--bg"])


async def test_dispatcher_failure_and_retry(fake_claude, store, tmp_path, monkeypatch):
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    t = store.add_task(p.id, "t", "work")
    monkeypatch.setenv("FAKE_CLAUDE_UNTRUSTED", "1")
    events = await disp.tick(await mon.poll())
    task = store.get_task(t.id)
    assert task.status is TaskStatus.FAILED and "not trusted" in task.error
    assert any(e.level == "error" for e in events)

    first_name = task.agent_name
    monkeypatch.delenv("FAKE_CLAUDE_UNTRUSTED")
    disp.retry(t.id)
    await disp.tick(await mon.poll())
    task = store.get_task(t.id)
    assert task.status is TaskStatus.RUNNING and task.attempts == 2
    assert task.agent_name != first_name  # fresh unique name per attempt


async def test_dispatcher_missing_project_path(fake_claude, store, tmp_path):
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    d = tmp_path / "gone"
    d.mkdir()
    p = store.add_project("gone", str(d))
    t = store.add_task(p.id, "t", "work")
    d.rmdir()
    await Dispatcher(store, be, settings).tick(await make_monitor(be, store).poll())
    assert store.get_task(t.id).status is TaskStatus.FAILED
    assert fake_claude.sessions() == []


async def test_dispatcher_worktree_isolation_auto(fake_claude, store, git_repo):
    settings = Settings(worktree_isolation="auto")
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    p = store.add_project("repo", str(git_repo))
    store.add_task(p.id, "first", "one")
    await disp.tick(await mon.poll())
    store.add_task(p.id, "second", "two")
    await disp.tick(await mon.poll())
    launches = [c["argv"] for c in fake_claude.calls() if c["argv"][:1] == ["--bg"]]
    assert "--worktree" not in launches[0]  # repo was free
    assert "--worktree" in launches[1]  # second agent in same repo is isolated


async def test_dispatcher_lost_session(fake_claude, store, tmp_path):
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    t = store.add_task(p.id, "t", "work")
    await disp.tick(await mon.poll())
    fake_claude.seed([])
    store.update_task(t.id, started_at=time.time() - 3600)
    disp._launch_end[t.id] = time.time() - 3600  # an hour has passed since launch
    await disp.tick(await mon.poll())
    assert store.get_task(t.id).status is TaskStatus.FAILED


async def test_demo_backend_contract(tmp_path, store):
    from fleetdeck.adapters.demo import DemoBackend, ensure_demo_workspace
    ws = ensure_demo_workspace(tmp_path / "demo")
    for name, group, path in ws:
        store.add_project(name, path, group)
    be = DemoBackend(ws, speed=50, seed=1)
    mon = make_monitor(be, store)
    snap = await mon.poll()
    assert snap.ok and len(snap.agents) >= 6
    assert all(a.project_id for a in snap.agents)
    statuses = {a.status for a in snap.agents}
    assert AgentStatus.PERMISSION in statuses or AgentStatus.WAITING in statuses
    bg = next(a for a in snap.agents if a.controllable)
    assert "DEMO" in (await be.logs(bg.id, {})).output
    assert (await be.stop(bg.id, {})).ok
    assert be.attach_argv(bg.id) is None


# ----------------------------------------------- review regressions
async def test_concurrent_launch_and_tick_launch_once(fake_claude, store, tmp_path):
    """A manual launch racing a poll tick must start exactly one session."""
    import asyncio
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    t = store.add_task(p.id, "t", "work")
    snap = await make_monitor(be, store, settings).poll()
    await asyncio.gather(disp.launch(t, p, snap), disp.tick(snap), disp.launch(t, p, snap))
    assert len(fake_claude.sessions()) == 1
    assert store.get_task(t.id).attempts == 1


def test_claim_task_is_exclusive(store, tmp_path):
    p = store.add_project("p", str(tmp_path))
    t = store.add_task(p.id, "t", "x")
    assert store.claim_task(t.id) is True
    assert store.claim_task(t.id) is False
    assert store.get_task(t.id).status is TaskStatus.DISPATCHING


async def test_partial_env_failure_does_not_fail_tasks(fake_claude, store, tmp_path):
    """One environment erroring must not mark another environment's tasks lost."""
    from fleetdeck.adapters.base import BackendError
    settings = Settings()
    real = ClaudeCLIBackend(fake_claude.path)

    class FlakyOffice:
        name, is_demo = "flaky", False
        async def list_sessions(self, env):
            if env.get("WHICH") == "office":
                raise BackendError("timed out")
            return await real.list_sessions(env)

    settings = Settings.from_dict({"environments": {"office": {"env": {"WHICH": "office"}}}})
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d), "personal")
    t = store.add_task(p.id, "t", "work")
    disp = Dispatcher(store, real, settings)
    good = make_monitor(real, store, settings)
    await disp.tick(await good.poll())
    store.update_task(t.id, started_at=time.time() - 3600)
    fake_claude.seed([])  # personal env now lists nothing; office env is erroring
    mon = Monitor(FlakyOffice(), projects=store.list_projects, launches=store.launches,
                  environments=lambda: [settings.env_for("default"), settings.env_for("office")],
                  git=GitCache())
    snap = await mon.poll()
    assert not snap.ok and snap.partial
    await disp.tick(snap)
    assert store.get_task(t.id).status is TaskStatus.RUNNING  # not "lost"


async def test_old_session_with_same_name_not_bound(fake_claude, store, tmp_path):
    """A finished session from an earlier task must not complete a new task."""
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    t = store.add_task(p.id, "t", "work")
    store.claim_task(t.id)
    store.update_task(t.id, status=TaskStatus.RUNNING, agent_name="fleet-p-t1-abcd")
    fake_claude.seed([{"id": "old00001", "cwd": str(d), "kind": "background",
                       "startedAt": int((time.time() - 7200) * 1000), "name": "fleet-p-t1-abcd",
                       "state": "done"}])
    await Dispatcher(store, be, settings).tick(await make_monitor(be, store, settings).poll())
    assert store.get_task(t.id).status is TaskStatus.RUNNING


def test_activity_is_redacted_at_rest(store):
    store.log("error", "failed: token=sk-ant-abcdefghijklmnopqrst")
    assert "sk-ant-abcdefghijklmnopqrst" not in store.recent_activity(1)[0].message


async def test_demo_seeded_tasks_are_linked(tmp_path, store):
    from fleetdeck.adapters.demo import (
        CODEX_SESSIONS, INITIAL_SESSIONS, WORK_SESSIONS, demo_fleet, ensure_demo_workspace,
        seed_demo_tasks)
    ws = ensure_demo_workspace(tmp_path / "demo")
    for name, group, path in ws:
        store.add_project(name, path, group)
    seed_demo_tasks(store, ws)
    total = len(INITIAL_SESSIONS) + len(WORK_SESSIONS) + len(CODEX_SESSIONS)
    assert len(store.list_tasks()) == total
    fleet = demo_fleet(ws, seed=1)
    mon = Monitor(fleet.active.backend, projects=store.list_projects, launches=store.launches,
                  environments=lambda: [{}], git=GitCache(), members=lambda: list(fleet))
    snap = await mon.poll()
    linked = [a for a in snap.agents if a.task_id]
    assert len(linked) == total and all(a.model for a in linked)
    by_account = {a.account for a in snap.agents}
    assert by_account == {"claude", "work", "chatgpt"}
    codex = [a for a in snap.agents if a.account == "chatgpt"]
    assert codex and all(a.provider == "codex" and a.usage for a in codex)
    assert len({a.key for a in snap.agents}) == len(snap.agents)  # keys unique across accounts


# ------------------------------------------------- v0.2: follow-ups and chains
def _session(d, sid_short, *, state, alive, started_offset=0, name="fleet-p-t1-ab12"):
    import uuid as _uuid
    rec = {"id": sid_short, "cwd": str(d), "kind": "background",
           "startedAt": int((time.time() + started_offset) * 1000),
           "sessionId": str(_uuid.uuid4()), "name": name, "state": state}
    if alive:
        rec.update(pid=4242, status="idle" if state == "done" else "busy")
    return rec


def test_follow_up_argv_is_validated():
    from fleetdeck.adapters.claude_cli import build_follow_up_argv, parse_copy_id
    sid = "d391e7d6-ada3-40ab-b3d2-11fd28e2d9b9"
    argv = build_follow_up_argv("claude", sid, "-now add tests")
    assert argv == ["claude", "--bg", "--resume", sid, "Task: -now add tests"]
    assert not set(FORBIDDEN_FLAGS) & set(argv)
    with pytest.raises(ValueError):
        build_follow_up_argv("claude", "abc; rm -rf /", "x")
    note = ("note: session d391e7d6 is already running in the background, so this started "
            "a copy as d58a75ed. `claude attach d391e7d6` opens the original.")
    assert parse_copy_id(note) == "d58a75ed"


async def test_follow_up_stops_live_session_then_resumes_in_place(fake_claude, store, tmp_path):
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    rec = _session(d, "aaaa0001", state="done", alive=True, started_offset=-600)
    fake_claude.seed([rec])
    snap = await mon.poll()
    agent = snap.find("aaaa0001")
    t = store.add_task(p.id, "Follow-up", "now add tests", priority=1,
                       resume_session=agent.session_id, resume_agent=agent.id)
    ev = await disp.launch(t, p, snap)
    assert ev.level == "success", ev
    verbs = [c["argv"][:2] for c in fake_claude.calls()]
    assert ["stop", "aaaa0001"] in verbs and ["--bg", "--resume"] in verbs
    assert verbs.index(["stop", "aaaa0001"]) < verbs.index(["--bg", "--resume"])
    sessions = fake_claude.sessions()
    assert len(sessions) == 1 and sessions[0]["state"] == "working"  # in place, no copy
    task = store.get_task(t.id)
    assert task.status is TaskStatus.RUNNING and task.agent_id == "aaaa0001"
    resume_call = next(c for c in fake_claude.calls() if c["argv"][:2] == ["--bg", "--resume"])
    assert resume_call["cwd"] == str(d)

    # the session finishes its new turn -> the follow-up task completes
    sessions[0].update(state="done", status="idle")
    fake_claude.seed(sessions)
    await disp.tick(await mon.poll())
    assert store.get_task(t.id).status is TaskStatus.COMPLETED


async def test_stale_done_row_does_not_complete_follow_up(store, tmp_path):
    """Before the woken session is listed, its previous 'done' turn (older
    startedAt) must not be mistaken for the follow-up finishing."""
    from fleetdeck.models import Agent, AgentStatus
    from fleetdeck.services.monitor import Snapshot
    p = store.add_project("p", str(tmp_path))
    t = store.add_task(p.id, "f", "x", resume_session="s", resume_agent="aaaa0001")
    store.claim_task(t.id)
    store.update_task(t.id, status=TaskStatus.RUNNING, agent_id="aaaa0001")
    old = Agent(key="bg:aaaa0001", kind="background", cwd=str(tmp_path),
                started_at=time.time() - 600, status=AgentStatus.COMPLETED, id="aaaa0001")
    snap = Snapshot(agents=[old], ok=True)
    disp = Dispatcher(store, None, Settings())
    disp.sync(snap)
    assert store.get_task(t.id).status is TaskStatus.RUNNING


async def test_follow_up_waits_while_session_busy(fake_claude, store, tmp_path):
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    fake_claude.seed([_session(d, "bbbb0002", state="working", alive=True, started_offset=-60)])
    snap = await mon.poll()
    a = snap.find("bbbb0002")
    t = store.add_task(p.id, "f", "then do docs", resume_session=a.session_id, resume_agent=a.id)
    await disp.tick(snap)
    assert store.get_task(t.id).status is TaskStatus.QUEUED  # busy: never fork it
    assert not any(c["argv"][:2] == ["--bg", "--resume"] for c in fake_claude.calls())
    sessions = fake_claude.sessions()
    sessions[0].update(state="done", status="idle")
    fake_claude.seed(sessions)
    await disp.tick(await mon.poll())
    assert store.get_task(t.id).status is TaskStatus.RUNNING
    assert len(fake_claude.sessions()) == 1


async def test_task_chain_runs_in_order_and_cancels_on_failure(fake_claude, store, tmp_path):
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    a = store.add_task(p.id, "A refactor", "refactor", priority=3)
    b = store.add_task(p.id, "B tests", "tests", priority=1, depends_on=a.id)
    c = store.add_task(p.id, "C docs", "docs", priority=1, depends_on=b.id)
    await disp.tick(await mon.poll())
    assert store.get_task(a.id).status is TaskStatus.RUNNING
    assert store.get_task(b.id).status is TaskStatus.QUEUED  # higher priority, but blocked
    assert len(fake_claude.sessions()) == 1

    sessions = fake_claude.sessions()
    sessions[0].update(state="done", status="idle")
    fake_claude.seed(sessions)
    await disp.tick(await mon.poll())  # A completes; B becomes eligible
    await disp.tick(await mon.poll())
    assert store.get_task(a.id).status is TaskStatus.COMPLETED
    assert store.get_task(b.id).status is TaskStatus.RUNNING
    assert store.get_task(c.id).status is TaskStatus.QUEUED

    sessions = fake_claude.sessions()
    for s in sessions:
        if f"-t{b.id}-" in s["name"]:
            s.update(state="failed")
            s.pop("pid", None)
            s.pop("status", None)
    fake_claude.seed(sessions)
    events = await disp.tick(await mon.poll())
    await disp.tick(await mon.poll())
    assert store.get_task(b.id).status is TaskStatus.FAILED
    c_task = store.get_task(c.id)
    assert c_task.status is TaskStatus.CANCELLED and f"#{b.id}" in c_task.error
    assert len(fake_claude.sessions()) == 2  # C never launched


def test_deleting_prerequisite_unblocks_dependent(store, tmp_path):
    p = store.add_project("p", str(tmp_path))
    a = store.add_task(p.id, "a", "a")
    b = store.add_task(p.id, "b", "b", depends_on=a.id)
    assert store.next_queued().id == a.id
    store.delete_task(a.id)
    assert store.get_task(b.id).depends_on is None
    assert store.next_queued().id == b.id


async def test_demo_backend_follow_up(tmp_path, store):
    from fleetdeck.adapters.demo import DemoBackend, ensure_demo_workspace
    ws = ensure_demo_workspace(tmp_path / "demo")
    be = DemoBackend(ws, seed=1)
    rec = next(r for r in await be.list_sessions({}) if r.get("state") == "done"
               or r.get("state") == "failed")
    res = await be.follow_up(rec["sessionId"], "one more thing", cwd=rec["cwd"], env={})
    assert res.ok and res.agent_id == rec["id"]
    again = next(r for r in await be.list_sessions({}) if r.get("id") == rec["id"])
    assert again["state"] == "working" and again["startedAt"] > rec["startedAt"]


async def test_follow_up_waits_for_stopped_process_to_exit(fake_claude, store, tmp_path,
                                                          monkeypatch):
    """Regression (found against the real CLI): `claude stop` returns before the
    process exits, and resuming too early forks a copy."""
    import fleetdeck.services.dispatcher as dmod
    monkeypatch.setattr(dmod, "STOP_POLL_SECONDS", 0.01)
    monkeypatch.setattr(dmod, "STOP_SETTLE_SECONDS", 0.01)
    monkeypatch.setenv("FAKE_CLAUDE_SLOW_STOP", "3")
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    mon = make_monitor(be, store, settings)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    fake_claude.seed([_session(d, "cccc0003", state="done", alive=True, started_offset=-600)])
    snap = await mon.poll()
    a = snap.find("cccc0003")
    t = store.add_task(p.id, "f", "more", resume_session=a.session_id, resume_agent=a.id)
    ev = await disp.launch(t, p, snap)
    assert ev.level == "success", ev.message
    assert len(fake_claude.sessions()) == 1  # resumed in place, no copy
    assert store.get_task(t.id).agent_id == "cccc0003"


async def test_follow_up_fails_cleanly_if_process_never_exits(fake_claude, store, tmp_path,
                                                             monkeypatch):
    import fleetdeck.services.dispatcher as dmod
    monkeypatch.setattr(dmod, "STOP_POLL_SECONDS", 0.01)
    monkeypatch.setattr(dmod, "STOP_WAIT_SECONDS", 0.05)
    monkeypatch.setenv("FAKE_CLAUDE_SLOW_STOP", "1000")
    settings = Settings()
    be = ClaudeCLIBackend(fake_claude.path)
    disp = Dispatcher(store, be, settings)
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    fake_claude.seed([_session(d, "dddd0004", state="done", alive=True, started_offset=-600)])
    snap = await make_monitor(be, store, settings).poll()
    a = snap.find("dddd0004")
    t = store.add_task(p.id, "f", "more", resume_session=a.session_id, resume_agent=a.id)
    ev = await disp.launch(t, p, snap)
    assert ev.level == "error" and "did not exit" in ev.message
    assert store.get_task(t.id).status is TaskStatus.FAILED
    assert not any(c["argv"][:2] == ["--bg", "--resume"] for c in fake_claude.calls())
