"""Subprocess helper: async, bounded, killable, never inherits the TTY."""

from __future__ import annotations

import asyncio
import os
import signal
from typing import Mapping, Sequence

_LIVE: set[asyncio.subprocess.Process] = set()


class CommandNotFound(RuntimeError):
    pass


async def run(
    argv: Sequence[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str | None] | None = None,
    timeout: float = 15.0,
    stdin_data: bytes | None = None,
    track: bool = True,
) -> tuple[int, str, str]:
    """Run ``argv`` and return (returncode, stdout, stderr).

    Returns code 124 on timeout (the process group is killed). Raises
    CommandNotFound if the executable does not exist. ``track=False`` keeps the
    process out of kill_all(), for commands that must not die with the UI
    (e.g. `claude --bg`, which may still be handing off its session).
    """
    full_env: dict[str, str] = dict(os.environ)
    for key, value in (env or {}).items():  # None = make sure it's NOT set
        if value is None:
            full_env.pop(key, None)
        else:
            full_env[key] = value
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=full_env,
            stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,  # own process group: clean kill, no TTY signals
        )
    except FileNotFoundError as exc:
        raise CommandNotFound(argv[0]) from exc
    if track:
        _LIVE.add(proc)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin_data), timeout=timeout)
    except asyncio.TimeoutError:
        if track:
            _kill(proc)
            await proc.wait()
        # untracked (e.g. `claude --bg`): stop waiting but let it finish its
        # hand-off; killing its process group could take the session with it.
        return 124, "", f"timed out after {timeout:.0f}s: {' '.join(argv[:3])}"
    except asyncio.CancelledError:
        if track:
            _kill(proc)
        raise
    finally:
        _LIVE.discard(proc)
    return (
        proc.returncode if proc.returncode is not None else -1,
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
    )


def _kill(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def kill_all() -> None:
    """Terminate helper subprocesses still running (used on shutdown).

    This only affects short-lived helper commands spawned by the dashboard;
    Claude background sessions are owned by Claude Code's supervisor and keep
    running after the dashboard exits.
    """
    for proc in list(_LIVE):
        _kill(proc)
