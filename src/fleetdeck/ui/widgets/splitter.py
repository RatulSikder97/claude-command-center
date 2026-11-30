"""Draggable vertical divider between dashboard panels."""

from __future__ import annotations

from rich.text import Text
from textual import events
from textual.message import Message
from textual.widget import Widget


class Splitter(Widget):
    """A 1-column handle. Drag it with the mouse to resize the neighbouring
    panel; the app decides which panel and enforces limits."""

    # The screen starts a text selection on mouse-down before widgets see it;
    # a drag on the divider must never select the panels' text.
    ALLOW_SELECT = False

    DEFAULT_CSS = """
    Splitter {
        width: 1;
        height: 1fr;
        color: $panel-lighten-2;
    }
    Splitter:hover, Splitter.-dragging {
        color: $primary;
        background: $primary 25%;
    }
    """

    class Dragged(Message):
        def __init__(self, splitter: "Splitter", screen_x: int, done: bool) -> None:
            self.splitter = splitter
            self.screen_x = screen_x
            self.done = done
            super().__init__()

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self._dragging = False

    def render(self) -> Text:
        mid = max(0, self.size.height // 2 - 1)
        rows = ["│"] * max(1, self.size.height)
        for i in range(mid, min(mid + 3, len(rows))):
            rows[i] = "┃"  # grip
        return Text("\n".join(rows))

    def on_mouse_down(self, event: events.MouseDown) -> None:
        self._dragging = True
        self.add_class("-dragging")
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._dragging:
            self.post_message(self.Dragged(self, event.screen_x, done=False))
            event.stop()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if self._dragging:
            self._dragging = False
            self.remove_class("-dragging")
            self.release_mouse()
            self.post_message(self.Dragged(self, event.screen_x, done=True))
            event.stop()
