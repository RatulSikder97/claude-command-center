"""`fleetdeck` entry point."""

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
        prog="fleetdeck",
        description="Multi-project terminal command center for Claude Code agents.",
    )
    p.add_argument("--demo", action="store_true",
                   help="run with simulated agents (no Claude Code calls)")
    p.add_argument("--config", type=Path, help="path to config.yaml")
    p.add_argument("--version", action="version", version=f"fleetdeck {__version__}")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("doctor", help="check the environment and Claude Code CLI")
    sub.add_parser("init-config", help="write a default config.yaml if none exists")
    use = sub.add_parser("use", help="switch the account plain `claude` / `codex` use in your "
                                     "terminals (and FleetDeck's active account)")
    use.add_argument("account", nargs="?", help="account name (omit to show the current one)")
    shs = sub.add_parser("shell-setup", help="install the shell hook that lets FleetDeck switch "
                                             "your terminals' account")
    shs.add_argument("--uninstall", action="store_true")
    shs.add_argument("--shell", choices=["zsh", "bash"])
    acc = sub.add_parser("accounts", help="list Claude / Codex accounts and their login state")
    acc.add_argument("--discover", action="store_true",
                     help="also look for ~/.claude-* and ~/.codex-* folders")
    acc.add_argument("--save", action="store_true",
                     help="with --discover: add signed-in accounts to config.yaml")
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

    print(f"fleetdeck {__version__}")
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


def _accounts(config: Path, *, discover: bool, save: bool) -> int:
    from .accounts import discover as discover_accounts, probe, resolve_env

    settings = load_settings(config)

    async def go():
        kw = dict(claude_binary=settings.claude_binary, codex_binary=settings.codex_binary)
        configured = settings.effective_accounts()
        statuses = [await probe(a, env=await resolve_env(a), **kw) for a in configured]
        found = await discover_accounts(**kw) if discover else []
        return statuses, found

    statuses, found = asyncio.run(go())
    active = settings.active(settings.effective_accounts())
    print("Configured accounts" + ("" if settings.accounts else " (automatic)") + ":")
    for s in statuses:
        mark = "●" if s.logged_in else ("○" if s.logged_in is False else "?")
        star = " ← active" if s.account.name == active.name else ""
        where = s.account.home or "default location"
        print(f"  {mark} {s.account.icon} {s.account.name:14} {s.account.provider:6} "
              f"{s.label or s.error or '':32} {where}{star}")
        if s.detail and not s.logged_in:
            print(f"      {s.detail}")
    if discover:
        known = {(a.provider, a.home) for a in settings.effective_accounts()}
        new = [s for s in found if (s.account.provider, s.account.home) not in known]
        print("\nDiscovered:" if new else "\nNo new accounts found.")
        for s in new:
            mark = "●" if s.logged_in else "○"
            print(f"  {mark} {s.account.icon} {s.account.name:14} {s.account.provider:6} "
                  f"{s.label or s.detail or ''}  {s.account.home or 'default location'}")
        if save and new:
            settings.accounts = settings.effective_accounts() + [s.account for s in new]
            save_settings(settings, config)
            print(f"\nSaved {len(new)} account(s) to {config}")
    return 0


def _use(config: Path, name: str | None) -> int:
    from . import shellenv

    settings = load_settings(config)
    accounts = settings.effective_accounts()
    shell = shellenv.detect_shell()
    hooked = bool(shell and shellenv.is_installed(shell))
    if not name:
        sel = shellenv.read_selection()
        for provider in ("claude", "codex"):
            names = [a.name for a in accounts if a.provider == provider]
            if not names:
                continue
            current = sel.get(provider) if sel.get(provider) in names else next(
                (a.name for a in accounts if a.provider == provider and not a.home), names[0])
            print(f"{'claude' if provider == 'claude' else 'codex '} → {current}"
                  f"   (accounts: {', '.join(names)})")
        if not hooked:
            print("\nTerminals aren't following yet: run `fleetdeck shell-setup` once.")
        return 0
    account = settings.account(name, accounts)
    if account is None:
        print(f"no account named {name!r}; known: {', '.join(a.name for a in accounts)}",
              file=sys.stderr)
        return 2
    from .db import Store
    store = Store(paths.db_path())
    try:
        shellenv.select(account, accounts, shellenv.project_map(store.list_projects(), accounts))
    finally:
        store.close()
    settings.active_account = account.name
    save_settings(settings, config)
    cli = "claude" if account.provider == "claude" else "codex"
    print(f"{account.icon} {account.name}: `{cli}` in your terminals uses "
          f"{account.home or 'the default login'} (from the next prompt).")
    if not hooked:
        print("Run `fleetdeck shell-setup` once so your terminals follow this.")
    return 0


def _shell_setup(shell: str | None, *, uninstall: bool) -> int:
    from . import shellenv

    shell = shell or shellenv.detect_shell()
    if shell is None:
        print(f"Unsupported shell. Source {shellenv.env_file()} from your prompt hook.",
              file=sys.stderr)
        return 2
    if uninstall:
        removed = shellenv.uninstall(shell)
        print(f"Removed from {shellenv.rc_file(shell)}." if removed else "Nothing to remove.")
        return 0
    if shellenv.is_installed(shell):
        print(f"Already set up in {shellenv.rc_file(shell)}.")
        return 0
    print(f"This adds 3 lines to {shellenv.rc_file(shell)} (backup first):\n")
    print(shellenv.rc_block(shell))
    if input("Continue? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Cancelled.")
        return 1
    rc, backup = shellenv.install(shell)
    print(f"Done. Backup: {backup}" if backup else "Done.")
    print("Open a new terminal (or `source " + str(rc) + "`), then switch with "
          "`fleetdeck use <account>` or Ctrl+A in FleetDeck.")
    return 0


def _demo_store():
    from .adapters.demo import demo_fleet, ensure_demo_workspace, seed_demo_tasks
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
    return store, demo_fleet(workspace)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    migrated = paths.migrate_legacy_home()
    if migrated is not None:
        print(f"fleetdeck: copied your settings and history from {migrated} "
              f"to {paths.home_dir()} (the old folder is kept as a backup).", file=sys.stderr)
    config = (args.config or paths.config_path()).expanduser()
    if args.cmd == "doctor":
        return _doctor(config)
    if args.cmd == "accounts":
        return _accounts(config, discover=args.discover, save=args.save)
    if args.cmd == "use":
        return _use(config, args.account)
    if args.cmd == "shell-setup":
        return _shell_setup(args.shell, uninstall=args.uninstall)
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
        from .adapters.codex_cli import CodexBackend
        from .db import Store
        from .services.fleet import Fleet, Member

        from .installer import find_binary

        # start even if a CLI is missing: Ctrl+A → Add account installs it
        for provider, attr in (("claude", "claude_binary"), ("codex", "codex_binary")):
            found = find_binary(provider, getattr(settings, attr))
            if found and shutil.which(getattr(settings, attr)) is None:
                setattr(settings, attr, found)  # installed, just not on PATH yet
        accounts = settings.effective_accounts(
            find_binary("codex", settings.codex_binary) is not None)
        store = Store(paths.db_path())
        claude = ClaudeCLIBackend(settings.claude_binary, settings.command_timeout)
        runs_dir = paths.home_dir() / "runs"
        backend = Fleet([
            Member(a, claude if a.provider == "claude" else
                   CodexBackend(store, a.name, runs_dir, settings.codex_binary), dict(a.env))
            for a in accounts
        ], active=settings.active_account)
    app = CommandCenterApp(settings, store, backend, config_path=config, demo=args.demo)
    try:
        app.run()
    finally:
        store.close()
    return app.return_code or 0


if __name__ == "__main__":
    sys.exit(main())
