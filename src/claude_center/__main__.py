"""`claude-center` entry point."""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
from pathlib import Path

from . import __version__, paths
from .config import Settings, load_settings, save_settings


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="claude-center",
        description="Multi-project terminal command center for Claude Code agents.",
    )
    p.add_argument("--demo", action="store_true",
                   help="run with simulated agents (no Claude Code calls)")
    p.add_argument("--config", type=Path, help="path to config.yaml")
    p.add_argument("--version", action="version", version=f"claude-center {__version__}")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("doctor", help="check the environment and Claude Code CLI")
    sub.add_parser("init-config", help="write a default config.yaml if none exists")
    ap = sub.add_parser("add-project", help="register a project directory")
    ap.add_argument("path")
    ap.add_argument("--name")
    ap.add_argument("--group", choices=["office", "personal"], default="personal")
    ap.add_argument("--test-command", default="")
    return p


def _doctor(config: Path) -> int:
    from .adapters.base import BackendError
    from .adapters.claude_cli import ClaudeCLIBackend

    settings = load_settings(config)
    ok = True

    def line(good: bool, label: str, detail: str = "") -> None:
        nonlocal ok
        ok &= good
        print(f"  {'✓' if good else '✗'} {label}" + (f" — {detail}" if detail else ""))

    print(f"claude-center {__version__}")
    line(sys.version_info >= (3, 12), "Python ≥ 3.12", sys.version.split()[0])
    line(True, "config", str(config) + ("" if config.exists()
                                                         else " (not created; defaults)"))
    for err in settings.load_errors:
        line(False, "config error", err)
    line(shutil.which("git") is not None, "git on PATH", shutil.which("git") or "missing")
    binary = shutil.which(settings.claude_binary)
    line(binary is not None, "Claude Code CLI", binary or f"{settings.claude_binary!r} not found")
    if binary:
        be = ClaudeCLIBackend(settings.claude_binary, settings.command_timeout)

        async def probe() -> None:
            v = await be.version()
            line(v is not None, "claude --version", v or "failed")
            for name in sorted(settings.environments):
                env = settings.env_for(name)
                try:
                    sessions = await be.list_sessions(env)
                    bg = sum(1 for s in sessions if s.get("kind") == "background")
                    line(True, f"claude agents --json --all [{name}]",
                         f"{len(sessions)} sessions ({bg} background)")
                except BackendError as exc:
                    line(False, f"claude agents --json --all [{name}]", str(exc))

        asyncio.run(probe())
    from .db import Store
    try:
        store = Store(paths.db_path())
        line(True, "database", f"{paths.db_path()} ({len(store.list_projects())} projects)")
        store.close()
    except Exception as exc:  # noqa: BLE001 — report any DB failure
        line(False, "database", str(exc))
    print("\nAll good." if ok else "\nSome checks failed — see docs/TROUBLESHOOTING.md.")
    return 0 if ok else 1


def _demo_store():
    from .adapters.demo import DemoBackend, ensure_demo_workspace, seed_demo_tasks
    from .db import Store

    home = paths.ensure_private_dir(paths.home_dir())
    workspace = ensure_demo_workspace(home / "demo-workspace")
    db = paths.db_path(demo=True)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(str(db) + suffix)
        except FileNotFoundError:
            pass
    store = Store(db)
    for i, (name, group, path) in enumerate(workspace):
        p = store.add_project(name, path, group, pinned=i in (0, 3),
                              test_command="python3 -c \"print('3 passed')\"")
        if i == 0:
            store.add_task(p.id, "Add idempotency keys", "Add idempotency keys to POST /invoices",
                           priority=2)
            store.add_task(p.id, "Rate limiting", "Add per-tenant rate limiting middleware",
                           priority=3)
        if i == 2:
            store.add_task(p.id, "Speed up nightly job", "Profile and speed up the nightly ETL",
                           priority=1)
    seed_demo_tasks(store, workspace)
    store.log("info", "Demo mode: agents, logs and timings are simulated.")
    return store, DemoBackend(workspace)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    config = (args.config or paths.config_path()).expanduser()
    if args.cmd == "doctor":
        return _doctor(config)
    if args.cmd == "init-config":
        if config.exists():
            print(f"{config} already exists")
            return 0
        save_settings(Settings(), config)
        print(f"wrote {config}")
        return 0
    if args.cmd == "add-project":
        from .db import Store
        path = os.path.realpath(os.path.expanduser(args.path))
        if not os.path.isdir(path):
            print(f"not a directory: {args.path}", file=sys.stderr)
            return 2
        paths.ensure_private_dir(paths.home_dir())
        store = Store(paths.db_path())
        try:
            p = store.add_project(args.name or os.path.basename(path), path, args.group,
                                  test_command=args.test_command)
        except Exception as exc:  # noqa: BLE001 — e.g. already registered
            print(f"could not add project: {exc}", file=sys.stderr)
            return 1
        print(f"added {p.name} ({p.group}) → {p.path}")
        return 0

    settings = load_settings(config)
    paths.ensure_private_dir(paths.home_dir())

    from .ui.app import CommandCenterApp

    if args.demo:
        store, backend = _demo_store()
        settings.dispatch_paused = False
    else:
        from .adapters.claude_cli import ClaudeCLIBackend
        from .db import Store

        if shutil.which(settings.claude_binary) is None:
            print(f"Claude Code CLI {settings.claude_binary!r} not found on PATH.\n"
                  "Install Claude Code, set claude_binary in config.yaml, or try "
                  "`claude-center --demo`.", file=sys.stderr)
            return 2
        store = Store(paths.db_path())
        backend = ClaudeCLIBackend(settings.claude_binary, settings.command_timeout)
    app = CommandCenterApp(settings, store, backend, config_path=config, demo=args.demo)
    try:
        app.run()
    finally:
        store.close()
    return app.return_code or 0


if __name__ == "__main__":
    sys.exit(main())
