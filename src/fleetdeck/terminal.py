"""Embedded interactive shells: a pty-backed process rendered through pyte.

A TerminalSession is UI-agnostic. It owns the shell process and a VT screen,
reads output on the asyncio event loop (no threads), and calls ``on_output``
whenever the screen changes. The Textual widget lives in
ui/widgets/terminal.py.
"""

from __future__ import annotations

import asyncio
import fcntl
import os
import signal
import struct
import subprocess
import termios
from typing import Callable

import pyte

# Textual key name -> bytes for the shell (xterm sequences).
KEYS: dict[str, bytes] = {
    "enter": b"\r",
    "tab": b"\t",
    "shift+tab": b"\x1b[Z",
    "backspace": b"\x7f",
    "ctrl+h": b"\x08",
    "escape": b"\x1b",
    "up": b"\x1b[A",
    "down": b"\x1b[B",
    "right": b"\x1b[C",
    "left": b"\x1b[D",
    "home": b"\x1b[H",
    "end": b"\x1b[F",
    "insert": b"\x1b[2~",
    "delete": b"\x1b[3~",
    "pageup": b"\x1b[5~",
    "pagedown": b"\x1b[6~",
    "ctrl+left": b"\x1b[1;5D",
    "ctrl+right": b"\x1b[1;5C",
    "f1": b"\x1bOP", "f2": b"\x1bOQ", "f3": b"\x1bOR", "f4": b"\x1bOS",
    "f5": b"\x1b[15~", "f6": b"\x1b[17~", "f7": b"\x1b[18~", "f8": b"\x1b[19~",
    "f9": b"\x1b[20~", "f10": b"\x1b[21~", "f11": b"\x1b[23~", "f12": b"\x1b[24~",
    "ctrl+space": b"\x00",
    "ctrl+at": b"\x00",
    "ctrl+left_square_bracket": b"\x1b",
    "ctrl+backslash": b"\x1c",
    "ctrl+circumflex_accent": b"\x1e",
    "ctrl+underscore": b"\x1f",
}

# Leaves the terminal (returns focus to the dashboard); never sent to the shell.
LEAVE_KEY = "ctrl+right_square_bracket"


def key_to_bytes(key: str, character: str | None) -> bytes | None:
    """Translate a Textual key event into what a real terminal would send."""
    if key in KEYS:
        return KEYS[key]
    if key.startswith("ctrl+") and len(key) == 6 and key[5].isalpha():
        return bytes([ord(key[5].lower()) - 96])  # ctrl+a .. ctrl+z
    if key.startswith(("alt+", "meta+")) and character:
        return b"\x1b" + character.encode()
    if character:
        return character.encode("utf-8", "replace")
    return None


def default_shell() -> str:
    shell = os.environ.get("SHELL", "")
    return shell if shell and os.path.exists(shell) else "/bin/sh"


class _Screen(pyte.Screen):
    """pyte screen that answers the shell's queries (cursor position etc.)."""

    def __init__(self, cols: int, rows: int, reply: Callable[[str], None]) -> None:
        super().__init__(cols, rows)
        self._reply = reply

    def write_process_input(self, data: str) -> None:  # pyte hook
        self._reply(data)


class TerminalSession:
    def __init__(self, cwd: str, *, env: dict[str, str | None] | None = None,
                 cols: int = 80, rows: int = 24, shell: str | None = None,
                 on_output: Callable[[], None] | None = None) -> None:
        self.cwd = cwd
        self.shell = shell or default_shell()
        self.on_output = on_output
        self.cols, self.rows = max(2, cols), max(2, rows)
        self.screen = _Screen(self.cols, self.rows, lambda s: self.write(s.encode()))
        self.stream = pyte.ByteStream(self.screen)
        self.exit_code: int | None = None
        self._loop = asyncio.get_running_loop()

        master, slave = os.openpty()
        self._set_size(slave)
        # None means "make sure this is NOT set" (e.g. a default-location account
        # must not inherit CLAUDE_CONFIG_DIR from whoever started FleetDeck)
        self.env_key = tuple(sorted((env or {}).items(), key=lambda kv: kv[0]))
        full_env = {k: v for k, v in {**os.environ, **(env or {})}.items() if v is not None}
        full_env.update({"TERM": "xterm-256color", "COLORTERM": "truecolor",
                         "FLEETDECK_TERMINAL": "1"})
        full_env.pop("COLUMNS", None)
        full_env.pop("LINES", None)
        self.proc = subprocess.Popen(
            [self.shell],
            cwd=cwd, env=full_env,
            stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True,  # own session + process group
            preexec_fn=_make_controlling_tty,
            close_fds=True,
        )
        os.close(slave)
        self.fd = master
        os.set_blocking(master, False)
        self._loop.add_reader(master, self._on_readable)

    # ------------------------------------------------------------ io
    @property
    def alive(self) -> bool:
        return self.fd >= 0 and self.proc.poll() is None

    def _on_readable(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:  # EOF: the shell exited
            self._detach()
            self.exit_code = self.proc.poll()
        else:
            self.stream.feed(data)
        if self.on_output:
            self.on_output()

    def write(self, data: bytes) -> None:
        if self.fd < 0:
            return
        try:
            os.write(self.fd, data)
        except OSError:
            pass

    def paste(self, text: str) -> None:
        self.write(b"\x1b[200~" + text.encode() + b"\x1b[201~")

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = max(2, cols), max(2, rows)
        if (cols, rows) == (self.cols, self.rows):
            return
        self.cols, self.rows = cols, rows
        self.screen.resize(rows, cols)
        if self.fd >= 0:
            self._set_size(self.fd)  # the kernel sends SIGWINCH to the shell

    def _set_size(self, fd: int) -> None:
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.rows, self.cols, 0, 0))
        except OSError:
            pass

    # ------------------------------------------------------------ lifecycle
    def _detach(self) -> None:
        if self.fd >= 0:
            try:
                self._loop.remove_reader(self.fd)
            except Exception:  # noqa: BLE001 — loop may be closing
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = -1

    def close(self) -> None:
        """Hang up the shell (and everything it started) and free the pty."""
        if self.proc.poll() is None:
            for sig in (signal.SIGHUP, signal.SIGTERM):
                try:
                    os.killpg(self.proc.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    self.proc.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    continue
            else:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        self._detach()
        try:
            self.proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
        self.exit_code = self.proc.poll()


def _make_controlling_tty() -> None:
    # Runs in the child after setsid(): make the pty (already on fd 0) the
    # controlling terminal so job control and Ctrl+C work in the shell.
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    except OSError:
        pass


class TerminalManager:
    """One shell per directory, kept alive while the dashboard runs."""

    def __init__(self) -> None:
        self.sessions: dict[str, TerminalSession] = {}

    def get(self, cwd: str) -> TerminalSession | None:
        s = self.sessions.get(cwd)
        return s

    def open(self, cwd: str, **kw) -> TerminalSession:
        """The folder's shell; a new one if its environment (account) changed."""
        old = self.sessions.get(cwd)
        key = tuple(sorted((kw.get("env") or {}).items(), key=lambda kv: kv[0]))
        if old is not None and old.alive and old.env_key == key:
            return old
        if old is not None:
            old.close()
        s = TerminalSession(cwd, **kw)
        self.sessions[cwd] = s
        return s

    def close_all(self) -> None:
        for s in list(self.sessions.values()):
            s.close()
        self.sessions.clear()
