"""Resizable panels: drag dividers, [ ] { } keys, zoom, persisted widths."""

import pytest

from fleetdeck.adapters.demo import DemoBackend, ensure_demo_workspace
from fleetdeck.config import Settings, load_settings
from fleetdeck.ui.app import CommandCenterApp

SIZE = (200, 46)


def make_app(tmp_path, store, *, demo=True, settings=None):
    ws = ensure_demo_workspace(tmp_path / "ws")
    if not store.list_projects():
        for name, group, path in ws:
            store.add_project(name, path, group)
    return CommandCenterApp(settings or Settings(refresh_interval=0.5), store,
                            DemoBackend(ws, seed=3), config_path=tmp_path / "c.yaml", demo=demo)


async def settle(pilot, n=2):
    for _ in range(n):
        await pilot.pause(0.25)


def w(app, sel):
    return app.query_one(sel).outer_size.width


async def test_bracket_keys_resize_details_and_sidebar(tmp_path, store):
    app = make_app(tmp_path, store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        app.query_one("#agents").focus()
        d0, s0 = w(app, "#details"), w(app, "#sidebar")
        await pilot.press("right_square_bracket", "right_square_bracket")
        await settle(pilot)
        assert w(app, "#details") == d0 + 8
        await pilot.press("left_square_bracket")
        await settle(pilot)
        assert w(app, "#details") == d0 + 4
        await pilot.press("right_curly_bracket")
        await settle(pilot)
        assert w(app, "#sidebar") == s0 + 2


async def test_resizing_never_squeezes_the_agent_list(tmp_path, store):
    app = make_app(tmp_path, store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        app.query_one("#agents").focus()
        for _ in range(60):
            await pilot.press("right_square_bracket")
        await settle(pilot)
        assert w(app, "#center") >= CommandCenterApp.MIN_CENTER
        for _ in range(60):
            await pilot.press("left_square_bracket")
        await settle(pilot)
        assert w(app, "#details") >= CommandCenterApp.MIN_WIDTH["details"]


async def test_drag_divider_widens_details(tmp_path, store):
    app = make_app(tmp_path, store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        before = w(app, "#details")
        await pilot.mouse_down("#split-right", offset=(0, 5))
        await pilot.hover("#split-right", offset=(-20, 5))
        await pilot.mouse_up("#split-right", offset=(-20, 5))
        await settle(pilot)
        after = w(app, "#details")
        assert after >= before + 15, (before, after)
        # everything still fits on screen: nothing pushed past the right edge
        total = sum(w(app, s) for s in ("#sidebar", "#split-left", "#center",
                                         "#split-right", "#details"))
        assert total <= SIZE[0], total
        assert not app.screen.get_selected_text(), "drag must not select text"
        # demo mode never writes the real config
        assert not (tmp_path / "c.yaml").exists()


async def test_zoom_toggles_full_width_details(tmp_path, store):
    app = make_app(tmp_path, store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        app.query_one("#agents").focus()
        normal = w(app, "#details")
        await pilot.press("backslash")
        await settle(pilot)
        assert not app.query_one("#center").display and not app.query_one("#sidebar").display
        assert w(app, "#details") >= SIZE[0] - 2
        app.query_one("#details ContentTabs").focus()
        await pilot.press("backslash")
        await settle(pilot)
        assert app.query_one("#center").display and app.query_one("#sidebar").display
        assert w(app, "#details") == normal


async def test_widths_are_saved_and_restored(tmp_path, store):
    app = make_app(tmp_path, store, demo=False)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        app.query_one("#agents").focus()
        await pilot.press("right_square_bracket", "right_curly_bracket")
        await settle(pilot)
        details_w, sidebar_w = w(app, "#details"), w(app, "#sidebar")
    saved = load_settings(tmp_path / "c.yaml")
    assert (saved.details_width, saved.sidebar_width) == (details_w, sidebar_w)

    app2 = make_app(tmp_path, store, demo=False, settings=saved)
    async with app2.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        assert (w(app2, "#details"), w(app2, "#sidebar")) == (details_w, sidebar_w)


async def test_bracket_keys_go_to_terminal_when_focused(tmp_path, store, monkeypatch):
    import sys
    if sys.platform == "win32":
        pytest.skip("needs a POSIX pty")
    monkeypatch.setenv("SHELL", "/bin/sh")
    app = make_app(tmp_path, store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        await pilot.press("ctrl+t")
        await settle(pilot, 2)
        d0 = w(app, "#details")
        await pilot.press("right_square_bracket")
        await settle(pilot)
        assert w(app, "#details") == d0  # typed into the shell, not a resize
        app.terminals.close_all()


@pytest.mark.parametrize("cols", [130, 150])
async def test_drag_far_left_never_overflows(tmp_path, store, cols):
    app = make_app(tmp_path, store)
    async with app.run_test(size=(cols, 40)) as pilot:
        await settle(pilot, 3)
        await pilot.mouse_down("#split-right", offset=(0, 5))
        await pilot.hover("#split-right", offset=(-45, 5))
        await pilot.mouse_up("#split-right", offset=(-45, 5))
        await settle(pilot)
        total = sum(w(app, s) for s in ("#sidebar", "#split-left", "#center",
                                         "#split-right", "#details"))
        assert total <= cols, total
        assert w(app, "#center") >= CommandCenterApp.MIN_CENTER


async def test_zoom_moves_focus_into_details_and_back(tmp_path, store):
    app = make_app(tmp_path, store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        app.query_one("#agents").focus()
        await pilot.press("backslash")
        await settle(pilot)
        assert app._panel_of(app.focused) == "details"
        await pilot.press("backslash")
        await settle(pilot)
        assert app.focused is app.query_one("#agents")


async def test_leave_terminal_while_zoomed_then_restore(tmp_path, store, monkeypatch):
    import sys
    if sys.platform == "win32":
        pytest.skip("needs a POSIX pty")
    monkeypatch.setenv("SHELL", "/bin/sh")
    app = make_app(tmp_path, store)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        await pilot.press("ctrl+t")
        await settle(pilot, 2)
        app.query_one("#details ContentTabs").focus()
        await pilot.press("backslash")  # zoom (from the tab bar)
        await settle(pilot)
        assert app.focused is app.query_one("#terminal")
        await pilot.press("ctrl+right_square_bracket")
        await settle(pilot)
        assert type(app.focused).__name__ == "ContentTabs"
        await pilot.press("backslash")  # restore
        await settle(pilot)
        assert app.query_one("#center").display
        assert app.focused is app.query_one("#agents")
        app.terminals.close_all()
