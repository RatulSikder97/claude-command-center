"""Quitting must actually exit, and restore the terminal.

Regression: an app attribute named `_closing` shadowed Textual's MessagePump
flag of the same name, so post_message() silently dropped the ExitApp message
and `q` left the dashboard frozen on screen.
"""

import os
import select
import signal
import struct
import sys
import time

import pytest

from fleetdeck.ui.app import CommandCenterApp

pty = pytest.importorskip("pty")
fcntl = pytest.importorskip("fcntl")
termios = pytest.importorskip("termios")


def test_app_does_not_shadow_textual_internals():
    from textual.app import App
    import inspect
    import re
    ours = set(re.findall(r"self\.(_[a-z][a-z0-9_]*)\s*(?::[^=]+)?=",
                          inspect.getsource(CommandCenterApp)))
    theirs = set()
    for cls in App.__mro__:
        try:
            theirs |= set(re.findall(r"self\.(_[a-z][a-z0-9_]*)", inspect.getsource(cls)))
        except (TypeError, OSError):
            pass
    assert not ours & theirs, f"shadows Textual internals: {sorted(ours & theirs)}"


def _run_in_pty(keys: bytes, wait: float = 5.0) -> tuple[int | None, bytes]:
    pid, fd = pty.fork()
    if pid == 0:  # child: the real entry point, demo mode, isolated home (inherited env)
        os.environ["TERM"] = "xterm-256color"
        os.execv(sys.executable, [sys.executable, "-m", "fleetdeck", "--demo"])
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 150, 0, 0))
    buf = b""

    def pump(sec: float) -> None:
        nonlocal buf
        end = time.time() + sec
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                try:
                    buf += os.read(fd, 65536)
                except OSError:
                    return

    pump(wait)
    os.write(fd, keys)
    deadline = time.time() + 10
    status = None
    while time.time() < deadline:
        done, st = os.waitpid(pid, os.WNOHANG)
        if done:
            status = os.waitstatus_to_exitcode(st)
            break
        pump(0.1)
    if status is None:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    pump(0.2)
    os.close(fd)
    return status, buf


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")
@pytest.mark.parametrize("keys", [b"q", b"\x11"], ids=["q", "ctrl+q"])
def test_real_process_quits_and_restores_terminal(keys):
    status, out = _run_in_pty(keys)
    assert b"FleetDeck" in out, "app never rendered"
    assert status == 0, f"did not exit cleanly (status={status})"
    assert b"\x1b[?1049l" in out, "alternate screen was not restored"


async def test_handlers_are_noops_during_shutdown(tmp_path, store):
    """Regression (CI, macOS/3.12): a RowHighlighted queued before quit was
    handled after widgets were removed -> NoMatches('#views') traceback."""
    from types import SimpleNamespace

    from fleetdeck.adapters.demo import DemoBackend, ensure_demo_workspace
    from fleetdeck.config import Settings
    from fleetdeck.ui.widgets.sidebar import ALL

    ws = ensure_demo_workspace(tmp_path / "ws")
    for name, group, path in ws:
        store.add_project(name, path, group)
    app = CommandCenterApp(Settings(refresh_interval=0.5), store, DemoBackend(ws),
                           config_path=tmp_path / "c.yaml", demo=True)
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(1)
        # remove the widgets the handlers query, then mark teardown in progress
        await app.query_one("#views").remove()
        app._running = False
        try:
            app._agent_highlighted()
            app._update_details()
            app._filter_submitted()
            app._filter_changed(SimpleNamespace(value="x"))
            app._scope_changed(SimpleNamespace(scope=ALL))
            app.on_tabbed_content_tab_activated(SimpleNamespace(pane=SimpleNamespace(id="tab-logs")))
            app._agent_attach_requested(SimpleNamespace(via_keyboard=True))
            app._poll_tick()
            app.on_app_focus()
        finally:
            app._running = True
        app.exit()


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pty")
def test_real_process_quit_from_terminal_leaves_no_orphan_shell(tmp_path, monkeypatch):
    """Open the embedded shell (Ctrl+T), make it record its pid, quit with
    Ctrl+Q: the app must exit cleanly and the shell must be gone."""
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("ENV", "")
    pidfile = tmp_path / "shell.pid"
    keys = b"\x14"  # ctrl+t opens the terminal tab and focuses the shell
    pid_cmd = f"echo $$ > {pidfile}\r".encode()
    status, out = _run_in_pty_sequence([(keys, 2.0), (pid_cmd, 1.0), (b"\x11", 0)])
    assert status == 0, f"did not exit cleanly (status={status})"
    assert b"\x1b[?1049l" in out
    pid = int(pidfile.read_text().strip())
    time.sleep(0.3)
    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    assert not alive, f"embedded shell {pid} survived quit"


def _run_in_pty_sequence(steps, wait: float = 5.0):
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["TERM"] = "xterm-256color"
        os.execv(sys.executable, [sys.executable, "-m", "fleetdeck", "--demo"])
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 150, 0, 0))
    buf = b""

    def pump(sec):
        nonlocal buf
        end = time.time() + sec
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                try:
                    buf += os.read(fd, 65536)
                except OSError:
                    return

    pump(wait)
    for data, after in steps:
        os.write(fd, data)
        pump(after)
    deadline = time.time() + 10
    status = None
    while time.time() < deadline:
        done, st = os.waitpid(pid, os.WNOHANG)
        if done:
            status = os.waitstatus_to_exitcode(st)
            break
        pump(0.1)
    if status is None:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    pump(0.2)
    os.close(fd)
    return status, buf
