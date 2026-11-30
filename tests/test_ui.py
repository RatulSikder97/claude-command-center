"""Textual pilot tests: the real app driven headlessly."""

import time

import pytest

from claude_center.adapters.claude_cli import ClaudeCLIBackend
from claude_center.adapters.demo import DemoBackend, ensure_demo_workspace
from claude_center.config import Settings
from claude_center.models import TaskStatus
from claude_center.ui.app import CommandCenterApp
from claude_center.ui.widgets.agent_table import AgentTable

SIZE = (180, 50)


@pytest.fixture
def demo_app(tmp_path, store):
    ws = ensure_demo_workspace(tmp_path / "ws")
    for name, group, path in ws:
        store.add_project(name, path, group, test_command="echo ok")
    settings = Settings(refresh_interval=0.5)
    return CommandCenterApp(settings, store, DemoBackend(ws, speed=20, seed=3),
                            config_path=tmp_path / "config.yaml", demo=True)


async def settle(pilot, n=3):
    for _ in range(n):
        await pilot.pause(0.25)


async def test_dashboard_renders_agents_and_projects(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = demo_app.query_one("#agents", AgentTable)
        assert table.row_count >= 6
        assert demo_app.query_one("#header").projects == 5
        assert demo_app.selected_agent is not None
        # details panel follows the cursor
        await pilot.press("down")
        await settle(pilot, 1)
        assert demo_app.query_one("#details").agent.key == demo_app.selected_agent.key


async def test_view_switching_and_help(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        for key, view in [("2", "projects"), ("3", "sessions"), ("4", "tasks"),
                          ("5", "settings"), ("1", "dashboard")]:
            if view == "settings":
                await pilot.press(key)
                await settle(pilot, 1)
                assert demo_app.current_view == "settings"
                demo_app.action_view_dashboard()
                await settle(pilot, 1)
                continue
            await pilot.press(key)
            await settle(pilot, 1)
            assert demo_app.current_view == view
        await pilot.press("question_mark")
        await settle(pilot, 1)
        assert demo_app.screen.__class__.__name__ == "HelpScreen"
        await pilot.press("escape")


async def test_filter_typing_does_not_trigger_shortcuts(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        await pilot.press("f")
        for ch in "stripe":  # contains s, t, r, p, e — all bound keys
            await pilot.press(ch)
        await settle(pilot, 1)
        assert demo_app.filter_text == "stripe"
        assert demo_app.screen is demo_app.screen_stack[0]  # no modal opened
        table = demo_app.query_one("#agents", AgentTable)
        assert table.row_count == 1


async def test_stop_requires_confirmation(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        table = demo_app.query_one("#agents", AgentTable)
        table.focus()
        # pick a controllable running agent
        keys = [a.key for a in demo_app._visible_agents()]
        target = next(a for a in demo_app._visible_agents()
                      if a.controllable and a.status.is_active)
        table.move_cursor(row=keys.index(target.key))
        await settle(pilot, 1)
        await pilot.press("s")
        await settle(pilot, 1)
        assert demo_app.screen.__class__.__name__ == "ConfirmModal"
        await pilot.press("escape")  # cancel → nothing stopped
        await settle(pilot, 2)
        assert demo_app.snapshot.find(target.id).raw_state != "stopped"
        await pilot.press("s")
        await settle(pilot, 1)
        await pilot.press("y")
        await settle(pilot, 4)
        assert demo_app.snapshot.find(target.id).raw_state == "stopped"


async def test_queue_task_via_form_and_dispatch(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        demo_app.settings.max_concurrent_agents = 50
        await pilot.press("a")
        await settle(pilot, 1)
        assert demo_app.screen.__class__.__name__ == "AgentForm"
        demo_app.screen.query_one("#prompt").text = "Write a changelog entry"
        await pilot.press("ctrl+s")
        await settle(pilot, 6)
        tasks = [t for t in demo_app.store.list_tasks() if t.prompt == "Write a changelog entry"]
        assert len(tasks) == 1
        assert tasks[0].status in (TaskStatus.RUNNING, TaskStatus.BLOCKED,
                                   TaskStatus.COMPLETED, TaskStatus.FAILED)
        assert tasks[0].agent_id


async def test_pause_dispatch_toggle(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 1)
        assert not demo_app.settings.dispatch_paused
        await pilot.press("z")
        await settle(pilot, 1)
        assert demo_app.settings.dispatch_paused
        assert demo_app.query_one("#header").paused
        # demo mode never writes the real config
        assert not demo_app.config_path.exists()


async def test_pin_project_from_projects_view(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 1)
        await pilot.press("2")
        await settle(pilot, 1)
        before = demo_app.selected_project
        await pilot.press("t")
        await settle(pilot, 1)
        assert demo_app.store.get_project(before.id).pinned is (not before.pinned)


async def test_tests_run_for_selected_agent(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        agent = demo_app.selected_agent
        await pilot.press("x")
        await settle(pilot, 4)
        assert demo_app.test_runs.get(agent.cwd) is not None
        assert demo_app.test_runs[agent.cwd].passed


async def test_real_cli_backend_in_app(fake_claude, tmp_path, store):
    proj = tmp_path / "proj"
    proj.mkdir()
    p = store.add_project("proj", str(proj), "office")
    fake_claude.seed([
        {"id": "abcd1234", "cwd": str(proj), "kind": "background",
         "startedAt": int(time.time() * 1000), "name": "ccc-proj-t9", "state": "blocked",
         "pid": 1, "status": "waiting", "waitingFor": "permission prompt"},
    ])
    app = CommandCenterApp(Settings(refresh_interval=0.5), store,
                           ClaudeCLIBackend(fake_claude.path),
                           config_path=tmp_path / "c.yaml")
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        a = app.selected_agent
        assert a is not None and a.project_id == p.id and a.pending_approvals == 1
        assert app.query_one("#header").attention == 1
        # logs are redacted before display
        app.query_one("#details").show_tab("tab-logs")
        app._refresh_selected_logs(force=True)
        await settle(pilot, 3)
        log = app.query_one("#log-view")
        shown = "\n".join(strip.text for strip in log.lines)
        assert "work line" in shown and "sk-ant-abcdefghijklmnop" not in shown
    # dashboard never issued anything but documented, read-only/explicit commands
    verbs = {c["argv"][0] for c in fake_claude.calls()}
    assert verbs <= {"--version", "agents", "logs"}


# ------------------------------------------------- UI review regressions
async def test_single_click_never_attaches(demo_app, monkeypatch):
    called = []
    monkeypatch.setattr(demo_app, "action_attach", lambda: called.append(1))
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        await pilot.click("#agents", offset=(4, 2))
        await pilot.click("#agents", offset=(4, 2))  # second click on highlighted row
        await settle(pilot, 1)
        assert called == []
        demo_app.query_one("#agents").focus()
        await pilot.press("enter")
        await settle(pilot, 1)
        assert called == [1]


async def test_sidebar_keeps_collapsed_groups(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        sidebar = demo_app.query_one("#sidebar")
        office = next(n for n in sidebar.tree.root.children if n.data.kind == "office")
        office.collapse()
        await settle(pilot, 1)
        sidebar._rebuild(force=True)
        await settle(pilot, 1)
        office = next(n for n in sidebar.tree.root.children if n.data.kind == "office")
        assert not office.is_expanded


async def test_focus_project_moves_tree_cursor(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        pid = demo_app.projects[-1].id
        demo_app.focus_project(pid)
        await settle(pilot, 2)
        tree = demo_app.query_one("#sidebar").tree
        assert tree.cursor_node.data.project_id == pid
        assert demo_app.scope.project_id == pid


async def test_missing_binary_does_not_crash(tmp_path, store):
    from claude_center.adapters.claude_cli import ClaudeCLIBackend
    app = CommandCenterApp(Settings(refresh_interval=0.5), store,
                           ClaudeCLIBackend("/nonexistent/claude"),
                           config_path=tmp_path / "c.yaml")
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        assert app.query_one("#header").healthy is False
        res = await app.backend.stop("abcd1234", {})
        assert not res.ok and "not found" in res.message
    assert app.return_code in (0, None)


async def test_tests_in_deleted_directory_do_not_crash(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        project = demo_app.projects[0]
        demo_app._run_tests(project, "/nonexistent/dir")
        await settle(pilot, 2)
        run = demo_app.test_runs["/nonexistent/dir"]
        assert not run.passed and "does not exist" in run.output
    assert demo_app.return_code in (0, None)


async def test_settings_keep_custom_theme_and_clamp(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 1)
        demo_app.theme = "monokai"
        demo_app.action_view_settings()
        await settle(pilot, 1)
        demo_app.query_one("#set-refresh").value = "1e400"
        s = demo_app.query_one("#settings").collect()
        assert s.theme == "monokai"
        assert s.refresh_interval <= 300


# ------------------------------------------------- v0.2: follow-ups, chains, polling
def _select(app, predicate):
    table = app.query_one("#agents", AgentTable)
    agents = app._visible_agents()
    target = next(a for a in agents if predicate(a))
    table.move_cursor(row=[a.key for a in agents].index(target.key))
    table.focus()
    return target


async def test_follow_up_refused_for_busy_agent(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        _select(demo_app, lambda a: a.controllable and a.status.is_active)
        await settle(pilot, 1)
        await pilot.press("m")
        await settle(pilot, 1)
        assert demo_app.screen is demo_app.screen_stack[0]  # no form for a busy agent


async def test_follow_up_to_finished_agent_creates_resume_task(demo_app):
    from claude_center.models import AgentStatus
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        agents = demo_app.snapshot.agents
        target = next(a for a in agents if a.controllable and not a.status.is_active
                      and a.project_id) if any(
            a.controllable and not a.status.is_active for a in agents) else None
        if target is None:  # make one finish deterministically
            bg = next(a for a in agents if a.controllable)
            await demo_app.backend.stop(bg.id, {})
            demo_app.poll_now()
            await settle(pilot, 3)
        target = _select(demo_app, lambda a: a.controllable and not a.status.is_active)
        await settle(pilot, 1)
        await pilot.press("m")
        await settle(pilot, 1)
        assert demo_app.screen.__class__.__name__ == "FollowUpForm"
        demo_app.screen.query_one("#prompt").text = "Now add a changelog entry"
        await pilot.press("ctrl+s")
        await settle(pilot, 5)
        task = next(t for t in demo_app.store.list_tasks() if t.is_follow_up)
        assert task.resume_session == target.session_id and task.resume_agent == target.id
        assert task.status in (TaskStatus.RUNNING, TaskStatus.COMPLETED, TaskStatus.BLOCKED,
                               TaskStatus.FAILED)
        assert demo_app.snapshot.find(target.id).status is not AgentStatus.STOPPED or \
            task.status is not TaskStatus.QUEUED


async def test_run_after_queues_until_prerequisite_done(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        demo_app.settings.max_concurrent_agents = 50
        demo_app.settings.dispatch_paused = True  # keep the prerequisite queued
        prereq = demo_app.store.add_task(demo_app.projects[0].id, "Refactor first", "refactor")
        await pilot.press("n")
        await settle(pilot, 1)
        form = demo_app.screen
        form.query_one("#prompt").text = "Write docs for the change"
        form.query_one("#after").value = prereq.id
        await pilot.press("ctrl+s")
        await settle(pilot, 3)
        task = next(t for t in demo_app.store.list_tasks() if t.prompt == "Write docs for the change")
        assert task.depends_on == prereq.id
        assert task.status is TaskStatus.QUEUED  # "Launch now" still waits for #prereq
        assert demo_app.store.next_queued().id == prereq.id


def test_poll_due_policy():
    from claude_center.services.monitor import poll_due
    assert poll_due(10.0, 7.9, base=2, idle_interval=10, idle=False)
    assert not poll_due(10.0, 7.9, base=2, idle_interval=10, idle=True)
    assert poll_due(20.0, 10.0, base=2, idle_interval=10, idle=True)
    # idle never polls faster than the base interval
    assert not poll_due(20.0, 17.0, base=5, idle_interval=1, idle=True)
    assert poll_due(22.0, 17.0, base=5, idle_interval=1, idle=True)


async def test_blur_slows_polling_and_focus_refreshes(demo_app):
    async with demo_app.run_test(size=SIZE) as pilot:
        await settle(pilot, 2)
        demo_app.on_app_blur()
        assert demo_app._is_idle()
        last = demo_app._last_poll
        demo_app._poll_tick()  # base interval passed, but idle interval hasn't
        assert demo_app._last_poll == last
        demo_app.on_app_focus()
        assert demo_app._last_poll > last or demo_app._polling


# ------------------------------------------------- responsive agent table
def test_fit_columns_priority_and_growth():
    from claude_center.ui.widgets.agent_table import COMPACT, fit_columns
    narrow = [k for k, _, _ in fit_columns(COMPACT, 50)]
    assert narrow[:3] == ["st", "agent", "status"] and "model" not in narrow
    wide = fit_columns(COMPACT, 400)
    assert [k for k, _, _ in wide] == [k for k, _, _ in COMPACT]
    agent_w = dict((k, w) for k, _, w in wide)["agent"]
    assert agent_w > dict((k, w) for k, _, w in COMPACT)["agent"]  # spare width used
    for width in (40, 60, 80, 100, 120):
        cols = fit_columns(COMPACT, width)
        used = sum(w + 2 for k, _, w in cols)
        assert used <= width or {k for k, _, _ in cols} <= {"st", "agent", "status"}


@pytest.mark.parametrize("size", [(110, 36), (150, 40), (200, 50)])
async def test_agent_table_fits_without_horizontal_scroll(demo_app, size):
    async with demo_app.run_test(size=size) as pilot:
        await settle(pilot, 3)
        table = demo_app.query_one("#agents", AgentTable)
        assert table.row_count >= 6
        assert table.virtual_size.width <= table.scrollable_content_region.width + 1, (
            f"table {table.virtual_size.width} > visible {table.scrollable_content_region.width}")
        keys = [k for k, _, _ in table._cols]
        assert keys[:3] == ["st", "agent", "status"]
