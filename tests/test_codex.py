"""Codex backend against a stub `codex` that emits the verified event shapes."""

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from fleetdeck.adapters.base import LaunchSpec
from fleetdeck.adapters.codex_cli import (
    FORBIDDEN, CodexBackend, RunState, build_exec_argv, parse_events, sandbox_for)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")
HERE = Path(__file__).parent


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    exe = tmp_path / "codex"
    exe.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_codex.py'} \"$@\"\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    calls = tmp_path / "codex_calls.jsonl"
    monkeypatch.setenv("FAKE_CODEX_CALLS", str(calls))

    class F:
        path = str(exe)

        @staticmethod
        def calls():
            return [json.loads(l) for l in calls.read_text().splitlines()] if calls.exists() else []

    return F()


@pytest.fixture
def backend(store, tmp_path, fake_codex):
    return CodexBackend(store, "chatgpt", tmp_path / "runs", binary=fake_codex.path)


async def wait_state(be, run_id, want, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        recs = {r["id"]: r for r in await be.list_sessions({})}
        if run_id in recs and recs[run_id]["state"] == want:
            return recs[run_id]
        await asyncio.sleep(0.05)
    raise AssertionError(f"{run_id} never reached {want}: {recs.get(run_id)}")


def test_argv_safety():
    argv = build_exec_argv("codex", "-rm all", sandbox="workspace-write", model="gpt-5")
    assert argv == ["codex", "exec", "--json", "--skip-git-repo-check", "-s", "workspace-write",
                    "-m", "gpt-5", "Task: -rm all"]
    assert not set(FORBIDDEN) & set(argv)
    with pytest.raises(ValueError):
        build_exec_argv("codex", "x", sandbox="danger-full-access")
    with pytest.raises(ValueError):
        build_exec_argv("codex", "x", sandbox="read-only", resume_thread="$(rm -rf /)")
    resumed = build_exec_argv("codex", "more", sandbox="read-only",
                              resume_thread="01a22d81-7af2-7f13-88aa-a09b51f513a1")
    assert resumed[-3:] == ["resume", "01a22d81-7af2-7f13-88aa-a09b51f513a1", "more"]
    assert sandbox_for("plan") == "read-only" and sandbox_for("acceptEdits") == "workspace-write"
    assert sandbox_for(None) == "workspace-write"


def test_parse_events_incremental(tmp_path):
    log = tmp_path / "r.jsonl"
    log.write_text('{"type":"thread.started","thread_id":"t-1"}\n{"type":"turn.started"}\n{"type":"tu')
    st = parse_events(log, RunState())
    assert st.thread_id == "t-1" and st.turns_started == 1 and st.turns_completed == 0
    with open(log, "a") as f:
        f.write('rn.completed","usage":{"input_tokens":5,"output_tokens":2}}\n')
    parse_events(log, st)
    assert st.turns_completed == 1 and st.usage == {"input_tokens": 5, "output_tokens": 2}


async def test_launch_complete_logs_and_usage(backend, fake_codex, tmp_path):
    res = await backend.launch(LaunchSpec(cwd=str(tmp_path), prompt="list files", name="fleet-p-t1",
                                          permission_mode="plan", env={"CODEX_HOME": "/x"}))
    assert res.ok and res.agent_id
    rec = await wait_state(backend, res.agent_id, "done")
    assert rec["provider"] == "codex" and rec["sessionId"] and rec["usage"]["output_tokens"] == 34
    call = fake_codex.calls()[-1]
    assert call["cwd"] == str(tmp_path) and call["codex_home"] == "/x"
    assert ["-s", "read-only"] == call["argv"][3:5]  # plan mode -> read-only sandbox
    logs = (await backend.logs(res.agent_id, {})).output
    assert "❯ list files" in logs and "$ /bin/zsh -lc ls" in logs and "⏺ done: list files" in logs
    assert "1,200 in / 34 out tokens" in logs
    log_file = tmp_path / "runs" / f"{res.agent_id}.jsonl"
    assert (log_file.stat().st_mode & 0o777) == 0o600
    assert backend.attach_argv(res.agent_id) == [backend.binary, "resume", rec["sessionId"]]


async def test_follow_up_resumes_same_thread_as_one_row(backend, fake_codex, tmp_path):
    first = await backend.launch(LaunchSpec(cwd=str(tmp_path), prompt="one", name="fleet-a"))
    rec = await wait_state(backend, first.agent_id, "done")
    thread = rec["sessionId"]
    res = await backend.follow_up(thread, "two", cwd=str(tmp_path), env={})
    assert res.ok and res.agent_id != first.agent_id
    rec2 = await wait_state(backend, res.agent_id, "done")
    assert rec2["sessionId"] == thread and rec2["name"] == "fleet-a"
    listed = await backend.list_sessions({})
    assert [r["id"] for r in listed] == [res.agent_id]  # one row per conversation
    assert fake_codex.calls()[-1]["argv"][-3:] == ["resume", thread, "two"]
    logs = (await backend.logs(res.agent_id, {})).output
    assert logs.index("❯ one") < logs.index("❯ two")


async def test_slow_run_is_working_then_stop(backend, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "slow")
    res = await backend.launch(LaunchSpec(cwd=str(tmp_path), prompt="long", name="fleet-s"))
    rec = await wait_state(backend, res.agent_id, "working")
    assert rec["status"] == "busy" and rec["pid"]
    refused = await backend.follow_up(rec["sessionId"] or "x" * 8, "more", cwd=str(tmp_path),
                                      env={})
    assert not refused.ok
    assert (await backend.stop(res.agent_id, {})).ok
    await wait_state(backend, res.agent_id, "stopped")
    await asyncio.sleep(0.3)
    with pytest.raises(ProcessLookupError):
        os.kill(rec["pid"], 0)


async def test_failed_run(backend, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODE", "fail")
    res = await backend.launch(LaunchSpec(cwd=str(tmp_path), prompt="x", name="fleet-f"))
    await wait_state(backend, res.agent_id, "failed")
    assert "✗ stream disconnected" in (await backend.logs(res.agent_id, {})).output


async def test_remove_and_respawn(backend, tmp_path):
    res = await backend.launch(LaunchSpec(cwd=str(tmp_path), prompt="x", name="fleet-r"))
    await wait_state(backend, res.agent_id, "done")
    assert not (await backend.respawn(res.agent_id, {})).ok
    assert (await backend.remove(res.agent_id, {})).ok
    assert await backend.list_sessions({}) == []


async def test_runs_are_per_account(store, tmp_path, fake_codex):
    a = CodexBackend(store, "gpt-a", tmp_path / "runs", binary=fake_codex.path)
    b = CodexBackend(store, "gpt-b", tmp_path / "runs", binary=fake_codex.path)
    res = await a.launch(LaunchSpec(cwd=str(tmp_path), prompt="x", name="fleet-1"))
    await wait_state(a, res.agent_id, "done")
    assert await b.list_sessions({}) == []
    assert await a.version() == "0.155.1"


async def test_missing_binary(store, tmp_path):
    be = CodexBackend(store, "g", tmp_path / "runs", binary="/nonexistent/codex")
    res = await be.launch(LaunchSpec(cwd=str(tmp_path), prompt="x", name="n"))
    assert not res.ok and "not found" in res.message


# ---------------------------------------------------- routing across accounts
async def test_tasks_route_to_their_account(tmp_path, store, fake_codex, monkeypatch):
    """A task for 'work' runs Claude with that config dir (+ token); a task for
    'chatgpt' runs Codex with its CODEX_HOME; follow-ups stay on their account."""
    import conftest  # noqa: F401  (fixtures module)
    from fleetdeck.adapters.claude_cli import ClaudeCLIBackend
    from fleetdeck.config import Account, Settings
    from fleetdeck.gitinfo import GitCache
    from fleetdeck.models import TaskStatus
    from fleetdeck.services.dispatcher import Dispatcher
    from fleetdeck.services.fleet import Fleet, Member
    from fleetdeck.services.monitor import Monitor

    # stub claude (reuse the integration stub)
    state = tmp_path / "claude_state.json"
    state.write_text('{"sessions": []}')
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(state))
    claude_exe = tmp_path / "claude"
    claude_exe.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_claude.py'} \"$@\"\n")
    claude_exe.chmod(claude_exe.stat().st_mode | stat.S_IEXEC)
    claude = ClaudeCLIBackend(str(claude_exe))

    fleet = Fleet([
        Member(Account("claude", "claude"), claude, {}),
        Member(Account("work", "claude", "/cfg/work"), claude,
               {"CLAUDE_CONFIG_DIR": "/cfg/work", "CLAUDE_CODE_OAUTH_TOKEN": "t"}),
        Member(Account("chatgpt", "codex", "/codex-home"),
               CodexBackend(store, "chatgpt", tmp_path / "runs", binary=fake_codex.path),
               {"CODEX_HOME": "/codex-home"}),
    ])
    d = tmp_path / "p"
    d.mkdir()
    p = store.add_project("p", str(d))
    t_work = store.add_task(p.id, "w", "claude work task", account="work")
    t_gpt = store.add_task(p.id, "g", "codex task", account="chatgpt")
    t_default = store.add_task(p.id, "d", "default task")
    disp = Dispatcher(store, fleet, Settings(worktree_isolation="never"))
    mon = Monitor(claude, projects=store.list_projects, launches=store.launches,
                  environments=lambda: [{}], git=GitCache(), members=lambda: list(fleet))
    await disp.tick(await mon.poll())

    claude_calls = [json.loads(l) for l in (tmp_path / "claude_state.json.calls")
                    .read_text().splitlines()]
    bg = [c for c in claude_calls if c["argv"][:1] == ["--bg"]]
    assert {(c["argv"][-1], c["config_dir"], c["has_token"]) for c in bg} == {
        ("claude work task", "/cfg/work", True), ("default task", None, False)}
    for _ in range(100):  # the Codex run is a detached process: wait until it starts
        codex_exec = [c for c in fake_codex.calls() if c["argv"][:1] == ["exec"]]
        if codex_exec:
            break
        await asyncio.sleep(0.05)
    assert len(codex_exec) == 1 and codex_exec[0]["codex_home"] == "/codex-home"
    assert store.get_task(t_gpt.id).account == "chatgpt"
    assert store.get_task(t_default.id).account == "claude"  # active account recorded

    # the Codex run shows up under its account, then completes
    for _ in range(100):
        snap = await mon.poll()
        await disp.tick(snap)
        if store.get_task(t_gpt.id).status is TaskStatus.COMPLETED:
            break
        await asyncio.sleep(0.05)
    gpt_agent = next(a for a in snap.agents if a.account == "chatgpt")
    assert gpt_agent.provider == "codex" and gpt_agent.usage["output_tokens"] == 34
    assert store.get_task(t_gpt.id).status is TaskStatus.COMPLETED

    # follow-up on the Codex agent: no Claude stop, resumes the same thread
    f = store.add_task(p.id, "f", "and then docs", resume_session=gpt_agent.session_id,
                       resume_agent=gpt_agent.id)
    ev = await disp.launch(f, p, snap)
    assert ev.level == "success", ev.message
    for _ in range(100):
        if fake_codex.calls()[-1]["argv"][-3:] == ["resume", gpt_agent.session_id,
                                                     "and then docs"]:
            break
        await asyncio.sleep(0.05)
    assert fake_codex.calls()[-1]["argv"][-3:] == ["resume", gpt_agent.session_id,
                                                     "and then docs"]
    assert not any(c["argv"][:1] == ["stop"] for c in
                   [json.loads(l) for l in (tmp_path / "claude_state.json.calls")
                    .read_text().splitlines()])
