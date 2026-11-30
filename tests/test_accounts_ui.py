"""Accounts in the UI: switcher, sidebar filter, column, forms, details."""

import pytest

from fleetdeck.adapters.demo import DemoBackend, demo_fleet, ensure_demo_workspace, seed_demo_tasks
from fleetdeck.config import Settings
from fleetdeck.ui.app import CommandCenterApp
from fleetdeck.ui.widgets.sidebar import Scope

SIZE = (200, 46)


@pytest.fixture
def ws(tmp_path, store):
    ws = ensure_demo_workspace(tmp_path / "ws")
    for name, group, path in ws:
        store.add_project(name, path, group)
    seed_demo_tasks(store, ws)
    return ws


def make(tmp_path, store, ws, *, multi=True):
    backend = demo_fleet(ws, seed=3) if multi else DemoBackend(ws, seed=3)
    return CommandCenterApp(Settings(refresh_interval=0.5), store, backend,
                            config_path=tmp_path / "c.yaml", demo=True)


async def settle(pilot, n=3):
    for _ in range(n):
        await pilot.pause(0.3)


async def test_single_account_has_no_account_ui(tmp_path, store, ws):
    app = make(tmp_path, store, ws, multi=False)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert "account" not in [k for k, _, _ in app.query_one("#agents")._cols]
        assert app.query_one("#header").account == ""
        tree = app.query_one("#sidebar").tree
        assert not any(n.data.kind == "accounts" for n in tree.root.children)


async def test_accounts_column_sidebar_and_filter(tmp_path, store, ws):
    app = make(tmp_path, store, ws)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert "account" in [k for k, _, _ in app.query_one("#agents")._cols]
        assert {a.account for a in app.snapshot.agents} == {"claude", "work", "chatgpt"}
        tree = app.query_one("#sidebar").tree
        group = next(n for n in tree.root.children if n.data.kind == "accounts")
        assert [c.data.account for c in group.children] == ["claude", "work", "chatgpt"]
        app.focus_project  # noqa: B018 (exists)
        app.scope = Scope("account", account="chatgpt")
        app._render_all()
        visible = app._visible_agents()
        assert visible and all(a.account == "chatgpt" for a in visible)


async def test_ctrl_a_switches_active_account(tmp_path, store, ws):
    app = make(tmp_path, store, ws)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        assert app.query_one("#header").account == "claude"
        await pilot.press("ctrl+a")
        await settle(pilot, 1)
        assert app.screen.__class__.__name__ == "AccountSwitcher"
        await pilot.press("down", "down", "enter")
        await settle(pilot, 1)
        assert app.fleet.active_name == "chatgpt"
        assert app.query_one("#header").account == "chatgpt"
        assert app.dispatcher.fleet.active_name == "chatgpt"
        assert not (tmp_path / "c.yaml").exists()  # demo never writes config


async def test_new_agent_form_uses_active_account(tmp_path, store, ws):
    app = make(tmp_path, store, ws)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        app.fleet.active_name = "chatgpt"
        app.settings.max_concurrent_agents = 50
        await pilot.press("n")
        await settle(pilot, 1)
        form = app.screen
        assert form.query_one("#account").value == "chatgpt"
        assert "gpt" in form.query_one("#model").placeholder
        form.query_one("#prompt").text = "Write a migration guide"
        await pilot.press("ctrl+s")
        await settle(pilot, 3)
        task = next(t for t in app.store.list_tasks() if t.prompt == "Write a migration guide")
        assert task.account == "chatgpt"


async def test_codex_agent_details_show_tokens(tmp_path, store, ws):
    app = make(tmp_path, store, ws)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        table = app.query_one("#agents")
        agents = app._visible_agents()
        idx = next(i for i, a in enumerate(agents) if a.account == "chatgpt")
        table.focus()
        table.move_cursor(row=idx)
        await settle(pilot, 1)
        from rich.console import Console
        details = app.query_one("#details")
        console = Console(width=80, record=True, file=open("/dev/null", "w"))
        console.print(details._overview(app.selected_agent, None))
        text = console.export_text()
        assert "Tokens" in text and "Codex" in text and " out" in text
