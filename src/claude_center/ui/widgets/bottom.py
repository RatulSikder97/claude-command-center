"""Bottom panel: activity feed + notifications (shortcuts live in the Footer)."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import RichLog

from ...models import Activity
from ...redact import redact
from ..style import clock

ICONS = {"success": "✓", "warning": "▲", "error": "✗", "info": "·"}


class ActivityFeed(RichLog):
    def __init__(self, **kw) -> None:
        super().__init__(wrap=False, markup=False, highlight=False, max_lines=500, **kw)
        self.can_focus = False

    def add(self, item: Activity) -> None:
        styler = self.app.styler  # type: ignore[attr-defined]  # CommandCenterApp
        color = styler.level(item.level)
        t = Text()
        t.append(clock(item.ts) + " ", style="dim")
        t.append(ICONS.get(item.level, "·") + " ", style=f"bold {color}")
        t.append(redact(item.message), style=color if item.level != "info" else "")
        self.write(t)
