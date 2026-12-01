"""Embedded terminal (pty + pyte) and arrow-key panel navigation."""

import asyncio
import os
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")

from fleetdeck.adapters.demo import DemoBackend, ensure_demo_workspace  # noqa: E402
from fleetdeck.config import Settings  # noqa: E402
from fleetdeck.terminal import TerminalManager, TerminalSession, key_to_bytes  # noqa: E402
from fleetdeck.ui.app import CommandCenterApp  # noqa: E402

SIZE = (160, 44)


@pytest.fixture(autouse=True)
def plain_shell(monkeypatch):
    # deterministic shell: no user rc files, simple prompt
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("PS1", "$ ")
    monkeypatch.setenv("ENV", "")


async def wait_screen(session, text, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if any(text in line for line in session.screen.display):
            return True
        await asyncio.sleep(0.05)
    return False


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# ------------------------------------------------------------------ core
def test_key_mapping():
    assert key_to_bytes("enter", None) == b"\r"
    assert key_to_bytes("ctrl+c", None) == b"\x03"
    assert key_to_bytes("ctrl+a", None) == b"\x01"
    assert key_to_bytes("up", None) == b"\x1b[A"
    assert key_to_bytes("alt+b", "b") == b"\x1bb"
    assert key_to_bytes("a", "a") == b"a"
    assert key_to_bytes("ü", "ü") == "ü".encode()
    assert key_to_bytes("f5", None) == b"\x1b[15~"


async def test_session_runs_commands_in_its_directory(tmp_path):
    s = TerminalSession(str(tmp_path), cols=80, rows=12)
    try:
        s.write(b"echo hi-$((40+2)); basename \"$PWD\"\r")
        assert await wait_screen(s, "hi-42")
        assert await wait_screen(s, tmp_path.name)
    finally:
        s.close()


async def test_ctrl_c_resize_and_exit(tmp_path):
    s = TerminalSession(str(tmp_path), cols=80, rows=12)
    try:
        s.write(b"sleep 30\r")
        await asyncio.sleep(0.3)
        s.write(key_to_bytes("ctrl+c", None))
        s.write(b"echo interrupted\r")
        assert await wait_screen(s, "interrupted")
        s.resize(100, 20)
        s.write(b"stty size\r")
        assert await wait_screen(s, "20 100")
        s.write(b"exit\r")
        end = time.time() + 3
        while s.alive and time.time() < end:
            await asyncio.sleep(0.05)
        assert not s.alive and s.proc.poll() == 0
    finally:
        s.close()


async def test_close_kills_shell_and_children(tmp_path):
    s = TerminalSession(str(tmp_path))
    s.write(b"sleep 60 &\r")
    await asyncio.sleep(0.3)
    pid = s.proc.pid
    s.close()
    assert not _alive(pid)


async def test_manager_reuses_live_session_and_replaces_dead(tmp_path):
    m = TerminalManager()
    a = m.open(str(tmp_path))
    assert m.open(str(tmp_path)) is a
    a.close()
    b = m.open(str(tmp_path))
    assert b is not a and b.alive
    m.close_all()
    assert not b.alive and m.sessions == {}


# ------------------------------------------------------------------ UI
@pytest.fixture
def app(tmp_path, store):
    ws = ensure_demo_workspace(tmp_path / "ws")
    for name, group, path in ws:
        store.add_project(name, path, group)
    return CommandCenterApp(Settings(refresh_interval=0.5), store, DemoBackend(ws, seed=3),
                            config_path=tmp_path / "c.yaml", demo=True)


async def settle(pilot, n=2):
    for _ in range(n):
        await pilot.pause(0.3)


async def test_ctrl_t_opens_shell_in_agent_dir_and_keys_go_to_shell(app):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        agent = app.selected_agent
        await pilot.press("ctrl+t")
        await settle(pilot, 2)
        view = app.query_one("#terminal")
        assert app.focused is view
        session = view.session
        assert session is not None and session.cwd == agent.cwd
        # app shortcuts (q = quit, s = stop, n = new agent) must reach the shell
        for key in ["e", "c", "h", "o", "space", "q", "s", "n", "enter"]:
            await pilot.press(key)
        assert await wait_screen(session, "qsn")
        assert app.is_running and app.screen is app.screen_stack[0]
        # Ctrl+] leaves the terminal
        await pilot.press("ctrl+right_square_bracket")
        await settle(pilot, 1)
        assert app.focused is app.query_one("#agents")
        pid = session.proc.pid
        app.terminals.close_all()
        assert not _alive(pid)


async def test_terminal_follows_selected_agent(app):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        app.query_one("#details").show_tab("tab-terminal")
        await settle(pilot, 2)
        first = app.query_one("#terminal").session
        table = app.query_one("#agents")
        table.focus()
        agents = app._visible_agents()
        other = next(i for i, a in enumerate(agents) if a.cwd != first.cwd)
        table.move_cursor(row=other)
        await settle(pilot, 2)
        second = app.query_one("#terminal").session
        assert second.cwd == agents[other].cwd and second is not first
        assert first.alive  # previous shell kept for when you come back
        app.terminals.close_all()


async def test_quit_closes_shells(app):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        await pilot.press("ctrl+t")
        await settle(pilot, 2)
        pid = app.query_one("#terminal").session.proc.pid
        await pilot.press("ctrl+q")  # priority quit still works inside the terminal
        await settle(pilot, 2)
    assert not _alive(pid)


async def test_arrow_keys_move_between_panels(app):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        app.query_one("#agents").focus()
        await pilot.press("left")
        assert app._panel_of(app.focused) == "sidebar"
        await pilot.press("left")  # already leftmost: stays
        assert app._panel_of(app.focused) == "sidebar"
        await pilot.press("right")
        assert app._panel_of(app.focused) == "center"
        await pilot.press("right")
        assert app._panel_of(app.focused) == "details"
        details = app.query_one("#details")
        assert details.active_tab == "tab-overview"
        await pilot.press("right")  # inside the tab bar, → switches tabs
        await settle(pilot, 1)
        assert details.active_tab == "tab-logs" and app._panel_of(app.focused) == "details"
        await pilot.press("left")  # back to the first tab
        await settle(pilot, 1)
        assert details.active_tab == "tab-overview"
        await pilot.press("left")  # on the first tab, ← returns to the agent list
        assert app._panel_of(app.focused) == "center"


async def test_arrows_in_filter_edit_text_not_panels(app):
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        await pilot.press("f")
        for ch in "abc":
            await pilot.press(ch)
        await pilot.press("left", "left")
        f = app.query_one("#agent-filter")
        assert app.focused is f and f.cursor_position == 1


# ------------------------------------------- per-project account in terminals
async def wait_for_line(session, needle, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        for line in session.screen.display:
            if needle in line:
                return line.strip()
        await asyncio.sleep(0.05)
    return None


async def test_each_project_terminal_uses_its_own_account(tmp_path, store, monkeypatch):
    """Regression: every project's terminal showed the last-chosen account."""
    from fleetdeck import shellenv
    from fleetdeck.config import Account
    from fleetdeck.services.fleet import Fleet, Member
    from fleetdeck.ui.widgets.sidebar import Scope

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("FLEETDECK_HOME", str(home / ".config" / "fleetdeck"))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/leaked/from/parent")  # must not leak in
    ws = ensure_demo_workspace(tmp_path / "ws")
    for name, group, path in ws:
        store.add_project(name, path, group)
    work = Account("work", "claude", str(home / ".claude-work"))
    other = Account("other", "claude", str(home / ".claude-other"))
    fleet = Fleet([Member(Account("claude", "claude"), DemoBackend(ws, seed=1)),
                   Member(work, DemoBackend(ws, seed=2, initial=[], interactive=False)),
                   Member(other, DemoBackend(ws, seed=3, initial=[], interactive=False))])
    # a FleetDeck hook in ~/.zshrc whose GLOBAL choice is "other": must not win
    shellenv.install("zsh")
    shellenv.select(other, [m.account for m in fleet])
    app = CommandCenterApp(Settings(refresh_interval=0.5), store, fleet,
                           config_path=tmp_path / "c.yaml", demo=False)
    p_work, p_default = app.projects[0], app.projects[1]
    store.update_project(p_work.id, account="work")
    probe = 'D=${CLAUDE_CONFIG_DIR:-/default}; echo "ACCT=${D##*/}"\r'

    async def terminal_for(project):
        sidebar = app.query_one("#sidebar")
        sidebar.select_scope(Scope("project", project.id))
        app.scope = sidebar.scope
        app._render_all()
        app.query_one("#details").show_tab("tab-terminal")
        app._sync_terminal(start=True)
        await asyncio.sleep(0.8)
        s = app.query_one("#terminal").session
        s.write(probe.encode())
        return await wait_for_line(s, "ACCT=.") or await wait_for_line(s, "ACCT=default")

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, 3)
        assert (await terminal_for(store.get_project(p_work.id))).endswith("ACCT=.claude-work")
        assert (await terminal_for(store.get_project(p_default.id))).endswith("ACCT=default")
        # change the project's account: its terminal restarts on the new login
        store.update_project(p_work.id, account="other")
        assert (await terminal_for(store.get_project(p_work.id))).endswith("ACCT=.claude-other")
        app.terminals.close_all()


def test_blank_cells_are_not_underlined():
    import pyte
    from fleetdeck.termrender import char_style
    screen = pyte.Screen(10, 2)
    stream = pyte.Stream(screen)
    stream.feed("\x1b[4mab\x1b[K")  # underline on, text, erase rest of line
    assert "underline" in char_style(screen.buffer[0][0])
    assert "underline" not in char_style(screen.buffer[0][5])
