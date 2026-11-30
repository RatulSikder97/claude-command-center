"""Regenerate README/blog screenshots and the demo GIF from demo mode.

    .venv/bin/python scripts/make_media.py          # writes docs/images/*

Needs `rsvg-convert` (librsvg) for PNGs and `ffmpeg` for the GIF. Everything
shown is simulated demo data; nothing touches Claude Code.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from fleetdeck.adapters.demo import demo_fleet, ensure_demo_workspace, seed_demo_tasks
from fleetdeck.config import Settings
from fleetdeck.db import Store
from fleetdeck.ui.app import CommandCenterApp

OUT = Path(__file__).resolve().parent.parent / "docs" / "images"

# Neutral shell for the Terminal tab: never put the author's own shell
# config (prompt, banner, username) into published images.
os.environ.update(SHELL="/bin/sh", ENV="", PS1="$ ", HOME=os.environ.get("HOME", "/tmp"))
SIZE = (200, 46)


CHROME_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome", "chromium", "chromium-browser",
]


def _chrome() -> str | None:
    for c in CHROME_PATHS:
        if Path(c).exists() or shutil.which(c):
            return c
    return None


def _svg_size(svg: Path) -> tuple[float, float]:
    import re
    head = svg.read_text()[:2000]
    m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', head)
    return (float(m.group(1)), float(m.group(2))) if m else (1600.0, 900.0)


def to_png(svg: Path, png: Path, width: int = 1800) -> None:
    """Headless Chrome loads Textual's Fira Code webfont, so spacing is exact;
    falls back to rsvg-convert (system monospace) when Chrome is missing."""
    chrome = _chrome()
    if chrome:
        w, h = _svg_size(svg)
        scale = width / w
        html = svg.with_suffix(".html")
        html.write_text(
            "<!doctype html><html><head><style>html,body{margin:0;background:#11111b}"
            f"svg{{width:{width}px;height:{h * scale:.0f}px;display:block}}</style></head>"
            f"<body>{svg.read_text()}</body></html>")
        subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--virtual-time-budget=4000", f"--window-size={width},{int(h * scale)}",
                        f"--screenshot={png}", html.as_uri()],
                       check=True, capture_output=True)
        return
    subprocess.run(["rsvg-convert", "-w", str(width), "-b", "#11111b", "-o", str(png), str(svg)],
                   check=True)


async def capture(tmp: Path) -> tuple[dict[str, Path], list[Path]]:
    ws = ensure_demo_workspace(tmp / "ws")
    store = Store(tmp / "demo.db")
    for i, (name, group, path) in enumerate(ws):
        store.add_project(name, path, group, pinned=i in (0, 3), test_command="echo '42 passed'")
    seed_demo_tasks(store, ws)
    by_name = {p.name: p.id for p in store.list_projects()}
    p1 = by_name["acme-billing-api"]
    store.add_task(p1, "Idempotency keys", "Add idempotency keys to POST /invoices", priority=2)
    store.add_task(p1, "Rate limiting", "Per-tenant rate limiting middleware", priority=3)
    store.add_task(by_name["data-pipeline"], "Speed up nightly ETL",
                   "Profile and speed up the nightly ETL job", priority=1)
    app = CommandCenterApp(Settings(refresh_interval=0.6), store,
                           demo_fleet(ws, speed=2.5, seed=7),
                           config_path=tmp / "config.yaml", demo=True)
    shots: dict[str, Path] = {}
    frames: list[Path] = []

    async with app.run_test(size=SIZE) as pilot:
        async def wait(n: int = 1) -> None:
            for _ in range(n):
                await pilot.pause(0.35)

        def shot(name: str) -> None:
            p = tmp / f"{name}.svg"
            app.save_screenshot(str(p))
            shots[name] = p

        def frame(hold: int = 1) -> None:
            p = tmp / f"frame_{len(frames):03d}.svg"
            app.save_screenshot(str(p))
            frames.extend([p] * hold)

        await wait(8)
        app.log_activity("info", "Demo mode: agents, logs and timings are simulated.")
        await wait(2)
        frame(4)
        shot("dashboard")

        # walk down the list: details follow the cursor
        for _ in range(3):
            await pilot.press("down")
            await wait()
            frame(2)
        await pilot.press("up", "up", "up")
        await wait()
        shot("permission")
        frame(3)

        # live log preview in the details panel
        await pilot.press("space")
        await wait(3)
        frame(4)
        shot("logs-panel")

        # files tab
        await pilot.press("down")
        await wait(2)
        app.query_one("#details").show_tab("tab-files")
        await wait(3)
        frame(3)
        shot("files")

        # filter
        await pilot.press("f")
        for ch in "billing":
            await pilot.press(ch)
            await pilot.pause(0.08)
            frame(1)
        await wait()
        frame(3)
        await pilot.press("escape")
        app.query_one("#agent-filter").value = ""
        app.query_one("#agents").focus()
        await wait()

        # terminal tab: a real shell in the agent's directory
        await pilot.press("ctrl+t")
        await wait(3)
        for ch in "git status -s && ls src\r":
            await pilot.press({"\r": "enter", " ": "space", "&": "ampersand",
                               "-": "minus"}.get(ch, ch))
            if ch in " \r":
                frame(1)
        await wait(3)
        frame(5)
        shot("terminal")
        await pilot.press("ctrl+right_square_bracket")
        await wait()

        # task queues
        await pilot.press("4")
        await wait(2)
        frame(4)
        shot("tasks")

        # new agent form
        await pilot.press("1")
        await wait()
        await pilot.press("n")
        await wait()
        prompt = "Add OpenTelemetry tracing to the billing service"
        area = app.screen.query_one("#prompt")
        for i in range(0, len(prompt), 4):
            area.text = prompt[: i + 4]
            await pilot.pause(0.05)
            frame(1)
        frame(4)
        shot("new-agent")
        await pilot.press("escape")
        await wait()

        # command palette
        await pilot.press("ctrl+p")
        await wait()
        for ch in "stop":
            await pilot.press(ch)
            await pilot.pause(0.08)
        await wait(2)
        frame(4)
        shot("palette")
        await pilot.press("escape")
        await wait()

        # help
        await pilot.press("question_mark")
        await wait()
        shot("help")
        frame(4)
        await pilot.press("escape")
        await wait(2)
        frame(3)
    return shots, frames


def main() -> int:
    if shutil.which("ffmpeg") is None or (_chrome() is None and not shutil.which("rsvg-convert")):
        print("needs ffmpeg plus Chrome/Chromium (or rsvg-convert)", file=sys.stderr)
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        shots, frames = asyncio.run(capture(tmp))
        for name, svg in shots.items():
            to_png(svg, OUT / f"{name}.png")
            print("wrote", OUT / f"{name}.png")
        # GIF: render frames, then a two-pass palette for crisp text
        fdir = tmp / "frames"
        fdir.mkdir()
        cache: dict[Path, Path] = {}
        for i, svg in enumerate(frames):
            if svg not in cache:
                png = tmp / f"{svg.stem}.png"
                to_png(svg, png, width=1280)
                cache[svg] = png
            shutil.copy(cache[svg], fdir / f"{i:04d}.png")
        gif = OUT / "demo.gif"
        palette = tmp / "palette.png"
        src = ["-framerate", "4", "-i", str(fdir / "%04d.png")]
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *src,
                        "-vf", "palettegen=max_colors=128:stats_mode=diff", str(palette)],
                       check=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *src, "-i", str(palette),
                        "-lavfi", "paletteuse=dither=none", "-loop", "0", str(gif)], check=True)
        print("wrote", gif, f"({gif.stat().st_size // 1024} kB, {len(frames)} frames)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
