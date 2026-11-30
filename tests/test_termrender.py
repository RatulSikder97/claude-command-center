"""`claude logs` prints a terminal-screen dump; it must render as readable lines."""

from claude_center.termrender import render, render_lines, strip_escapes

ESC = "\x1b"

# Same escape repertoire as real Claude Code 2.1.332 `claude logs` output:
# save/restore cursor, clear screen, home, absolute positioning, cursor down,
# column moves, truecolor SGR, carriage returns instead of newlines.
SCREEN = (
    f"{ESC}7{ESC}8{ESC}[2J{ESC}[H{ESC}[H\r"
    f"{ESC}[1B{ESC}[38;2;215;119;87m ▐▛███▛█{ESC}[39m   Claude Code v2.1.332\r"
    f"{ESC}[2B{ESC}[38;2;153;153;153m❯ {ESC}[38;2;255;255;255mFix the flaky test{ESC}[0m\r"
    f"{ESC}[2B⏺{ESC}[1COK, done{ESC}[K\r"
    f"{ESC}[1BDATABASE_PASSWORD=hunter2secret\r"
    f"{ESC}[40;1H{ESC}[38;2;136;136;136m{'─' * 30}{ESC}[0m\r"
    f"{ESC}[41;3H⏸ plan mode on"
)


def test_renders_cursor_positioned_screen():
    lines = [l.plain for l in render_lines(SCREEN)]
    assert " ▐▛███▛█   Claude Code v2.1.332" in lines
    assert "❯ Fix the flaky test" in lines
    assert "⏺ OK, done" in lines
    assert "  ⏸ plan mode on" in lines
    assert not any("\x1b" in l or "[38;2" in l for l in lines)
    # long blank stretches collapse to a single blank line
    assert all(lines[i] or lines[i + 1] for i in range(len(lines) - 1))


def test_keeps_truecolor_styles():
    first = next(l for l in render_lines(SCREEN) if "Claude Code" in l.plain)
    assert any("#d77757" in str(span.style) for span in first.spans)


def test_redacts_rendered_lines():
    out = render(SCREEN).plain
    assert "hunter2secret" not in out and "‹redacted›" in out


def test_plain_text_logs_still_render():
    out = render("Session abc · name\nline one\nline two\n").plain
    assert out.splitlines() == ["Session abc · name", "line one", "line two"]


def test_tail_and_empty():
    assert render("").plain == ""
    out = render("\n".join(f"l{i}" for i in range(50)), tail=3).plain
    assert out.splitlines() == ["l47", "l48", "l49"]


def test_strip_escapes_fallback():
    assert strip_escapes(f"{ESC}[31mred{ESC}[0m\rnext") == "red\nnext"
