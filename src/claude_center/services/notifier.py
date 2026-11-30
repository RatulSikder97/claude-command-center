"""Turns status transitions into notifications."""

from __future__ import annotations

import asyncio
import shutil
import sys
from dataclasses import dataclass

from ..config import Notifications
from ..models import AgentStatus
from ..proc import run
from .monitor import Transition

_NOTIFY_ON = {
    AgentStatus.PERMISSION: ("warning", "needs permission"),
    AgentStatus.WAITING: ("warning", "is waiting for input"),
    AgentStatus.COMPLETED: ("success", "completed"),
    AgentStatus.FAILED: ("error", "failed"),
}


@dataclass(slots=True)
class Notice:
    level: str  # info | success | warning | error
    title: str
    message: str
    project_id: int | None = None


def notices_for(transitions: list[Transition]) -> list[Notice]:
    out: list[Notice] = []
    for t in transitions:
        if t.old is None:  # first sighting at startup: not news
            continue
        spec = _NOTIFY_ON.get(t.new)
        if spec is None:
            continue
        level, verb = spec
        detail = f" ({t.agent.waiting_for})" if t.agent.waiting_for else ""
        where = f" · {t.agent.project_name}" if t.agent.project_name else ""
        out.append(Notice(level, t.agent.display_name, f"{verb}{detail}{where}",
                          t.agent.project_id))
    return out


async def desktop_notify(title: str, message: str) -> None:
    """Fire-and-forget OS notification. Text goes via argv, never a shell."""
    try:
        if sys.platform == "darwin" and shutil.which("osascript"):
            script = ("on run argv\n display notification (item 2 of argv) "
                      "with title (item 1 of argv)\nend run")
            await run(["osascript", "-e", script, title, message], timeout=5)
        elif shutil.which("notify-send"):
            await run(["notify-send", "--", title, message], timeout=5)
    except Exception:  # noqa: BLE001 — notifications are best effort
        pass


class Notifier:
    def __init__(self, prefs: Notifications) -> None:
        self.prefs = prefs

    def external(self, notices: list[Notice]) -> list[asyncio.Future]:
        futures = []
        if self.prefs.desktop:
            for n in notices:
                if n.level in ("warning", "error", "success"):
                    futures.append(asyncio.ensure_future(
                        desktop_notify(f"Claude · {n.title}", n.message)))
        return futures
