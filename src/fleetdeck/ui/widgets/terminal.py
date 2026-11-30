"""Interactive terminal widget for the details panel (Terminal tab)."""

from __future__ import annotations

from rich.text import Text
from textual import events
from textual.message import Message
from textual.widget import Widget

from ...termrender import char_style
from ...terminal import LEAVE_KEY, TerminalSession, key_to_bytes


class TerminalView(Widget, can_focus=True):
    """Shows one TerminalSession and forwards every key to it while focused.

    Ctrl+] leaves the terminal (focus returns to the agent list). Ctrl+Q still
    quits the dashboard. Everything else, including Ctrl+C, Tab and the arrow
    keys, goes to the shell.
    """

    DEFAULT_CSS = """
    TerminalView {
        height: 1fr;
        background: $background;
    }
    """

    class Leave(Message):
        """Posted when the user presses Ctrl+] inside the terminal."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.session: TerminalSession | None = None
        self.placeholder: Text = Text("")

    # ------------------------------------------------------------ binding
    def attach(self, session: TerminalSession | None, placeholder: Text | None = None) -> None:
        if self.session is not None and self.session is not session:
            self.session.on_output = None
        self.session = session
        if placeholder is not None:
            self.placeholder = placeholder
        if session is not None:
            session.on_output = self.refresh
            if self.size.width and self.size.height:
                session.resize(self.size.width, self.size.height)
        self.refresh()

    # ------------------------------------------------------------ render
    def render(self) -> Text:
        s = self.session
        if s is None:
            return self.placeholder
        screen = s.screen
        show_cursor = self.has_focus and s.alive and not screen.cursor.hidden
        lines: list[Text] = []
        for y in range(screen.lines):
            row = screen.buffer[y]
            line = Text(no_wrap=True, overflow="crop")
            run, run_style = "", None
            for x in range(screen.columns):
                ch = row[x]
                style = char_style(ch)
                if show_cursor and y == screen.cursor.y and x == screen.cursor.x:
                    style = (style + " reverse").strip()
                if style != run_style and run:
                    line.append(run, style=run_style or "")
                    run = ""
                run_style = style
                run += ch.data or " "
            if run:
                line.append(run.rstrip() if run_style == "" else run, style=run_style or "")
            lines.append(line)
        if not s.alive:
            lines.append(Text(f"[shell exited ({s.exit_code})] press Enter to start a new one",
                              style="dim italic"))
        return Text("\n").join(lines)

    def on_resize(self, event: events.Resize) -> None:
        if self.session is not None:
            self.session.resize(event.size.width, event.size.height)

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()

    # ------------------------------------------------------------ input
    async def on_key(self, event: events.Key) -> None:
        if event.key == LEAVE_KEY:
            event.stop()
            event.prevent_default()
            self.post_message(self.Leave())
            return
        s = self.session
        if s is None:
            return
        event.stop()
        event.prevent_default()
        if not s.alive:
            if event.key == "enter":
                self.post_message(self.Restart())
            return
        data = key_to_bytes(event.key, event.character)
        if data:
            s.write(data)

    def on_paste(self, event: events.Paste) -> None:
        if self.session is not None and self.session.alive:
            event.stop()
            self.session.paste(event.text)

    def on_click(self, event: events.Click) -> None:
        self.focus()

    class Restart(Message):
        """Posted when Enter is pressed on an exited shell."""
