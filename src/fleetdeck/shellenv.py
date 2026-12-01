"""Make plain `claude` / `codex` in your other terminals use the chosen account.

FleetDeck writes ``terminal-env.sh`` (which CLAUDE_CONFIG_DIR / CODEX_HOME to
use). A tiny shell hook, installed once into ~/.zshrc or ~/.bashrc, sources it
before every prompt, so open terminals switch on their next command.

* No secrets in files: token accounts read the macOS Keychain when sourced.
* Pinned shells are left alone: if CLAUDE_CONFIG_DIR / CODEX_HOME was already
  set when the shell started (e.g. a "Claude B" terminal profile), that shell
  keeps it.
* Installing edits your rc file only between marker lines, after you confirm,
  and keeps a backup.
"""

from __future__ import annotations

import os
import shlex
import shutil
import time
from pathlib import Path

from . import paths
from .config import Account

BEGIN = "# >>> fleetdeck terminal accounts >>>"
END = "# <<< fleetdeck terminal accounts <<<"
SUPPORTED = ("zsh", "bash")


def env_file() -> Path:
    return paths.home_dir() / "terminal-env.sh"


def hook_file(shell: str) -> Path:
    return paths.home_dir() / f"shell.{shell}"


def rc_file(shell: str) -> Path:
    return Path(os.path.expanduser("~/.zshrc" if shell == "zsh" else "~/.bashrc"))


def detect_shell() -> str | None:
    name = os.path.basename(os.environ.get("SHELL", ""))
    return name if name in SUPPORTED else None


# ---------------------------------------------------------------- env file
ProjectMap = list[tuple[str, Account]]  # (project path, account) pairs


def _provider_block(provider: str, default: Account | None,
                    projects: ProjectMap) -> list[str]:
    """Shell code choosing this provider's account: the project folder you're in
    wins over the global choice; shells pinned at startup are left alone."""
    var = "CLAUDE_CONFIG_DIR" if provider == "claude" else "CODEX_HOME"
    marker = "CLAUDE" if provider == "claude" else "CODEX"

    def assign(acc: Account | None) -> str:
        home = shlex.quote(acc.home) if acc and acc.home else "''"
        tok = (shlex.quote(acc.token_keychain) if provider == "claude" and acc
               and acc.token_keychain else "''")
        name = shlex.quote(acc.name if acc else "default")
        return f"_fd_home={home}; _fd_tok={tok}; _fd_name={name}"

    lines = [f'if [ -z "$_FLEETDECK_PIN_{marker}" ]; then', "  " + assign(default)]
    mine = sorted(((path, a) for path, a in projects if a.provider == provider),
                  key=lambda pa: len(pa[0]), reverse=True)  # most specific folder first
    if mine:
        lines.append('  case "$PWD/" in')
        for path, acc in mine:
            pattern = shlex.quote(path.rstrip("/") + "/") + "*"
            lines.append(f"    {pattern}) {assign(acc)} ;;")
        lines.append("  esac")
    lines.append(f'  if [ -n "$_fd_home" ]; then export {var}="$_fd_home"; '
                 f"else unset {var}; fi")
    if provider == "claude":
        # a token login: read the Keychain at prompt time (never stored in a file)
        lines.append('  if [ -n "$_fd_tok" ]; then export CLAUDE_CODE_OAUTH_TOKEN='
                     '"$(security find-generic-password -s "$_fd_tok" -w 2>/dev/null)"; '
                     "export _FLEETDECK_SET_TOKEN=1; "
                     'elif [ -n "$_FLEETDECK_SET_TOKEN" ]; then '
                     "unset CLAUDE_CODE_OAUTH_TOKEN _FLEETDECK_SET_TOKEN; fi")
    lines.append(f'  export _FLEETDECK_MANAGED_{marker}="$_fd_name"')
    lines.append("fi")
    return lines


def render_env(claude: Account | None, codex: Account | None,
               projects: ProjectMap | None = None) -> str:
    projects = projects or []
    lines = ["# Managed by FleetDeck: which account plain `claude` / `codex` use.",
             "# Switch with Ctrl+A (global) or u on a project in FleetDeck, or",
             "# `fleetdeck use <account>`. Inside a project folder, its account wins.",
             f"# claude: {claude.name if claude else 'default'}    "
             f"codex: {codex.name if codex else 'default'}",
             f"# project accounts: {len(projects)}"]
    lines += _provider_block("claude", claude, projects)
    lines += _provider_block("codex", codex, projects)
    lines.append("unset _fd_home _fd_tok _fd_name")
    return "\n".join(lines) + "\n"


def read_selection() -> dict[str, str]:
    """{'claude': name, 'codex': name}: the global choice in the env file."""
    out: dict[str, str] = {}
    try:
        for line in env_file().read_text().splitlines():
            if line.startswith("# claude: "):
                parts = line[2:].split()
                out = {parts[0].rstrip(":"): parts[1], parts[2].rstrip(":"): parts[3]}
    except (OSError, IndexError):
        pass
    return out


def write_env(claude: Account | None, codex: Account | None,
              projects: ProjectMap | None = None) -> Path:
    path = env_file()
    paths.ensure_private_dir(path.parent)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(render_env(claude, codex, projects))
    os.chmod(tmp, 0o600)
    tmp.replace(path)  # atomic: a prompt never sources a half-written file
    return path


def project_map(projects, accounts: list[Account]) -> ProjectMap:
    """(path, account) for projects that have their own account."""
    by = {a.name: a for a in accounts}
    return [(p.path, by[p.account]) for p in projects if p.account and p.account in by]


def select(account: Account | None, accounts: list[Account],
           projects: ProjectMap | None = None) -> Path:
    """Point terminals at ``account`` for its provider (keeping the other
    provider's choice) and refresh the per-project folders. ``account=None``
    only refreshes the project folders."""
    current = read_selection()
    by_name = {a.name: a for a in accounts}
    claude = by_name.get(current.get("claude", ""))
    codex = by_name.get(current.get("codex", ""))
    if account is not None and account.provider == "claude":
        claude = account
    elif account is not None:
        codex = account
    return write_env(claude, codex, projects)


# ------------------------------------------------------------------- hooks
def render_hook(shell: str) -> str:
    env = str(env_file())
    pin = ('[ -n "$CLAUDE_CONFIG_DIR" ] && [ -z "$_FLEETDECK_MANAGED_CLAUDE" ] && '
           "export _FLEETDECK_PIN_CLAUDE=1\n"
           '[ -n "$CODEX_HOME" ] && [ -z "$_FLEETDECK_MANAGED_CODEX" ] && '
           "export _FLEETDECK_PIN_CODEX=1\n")
    sync = f'_fleetdeck_sync() {{ [ -r {shlex.quote(env)} ] && . {shlex.quote(env)}; }}\n'
    if shell == "zsh":
        reg = ("autoload -Uz add-zsh-hook\n"
               "add-zsh-hook precmd _fleetdeck_sync\n")
    else:
        reg = ('case ";${PROMPT_COMMAND:-};" in *";_fleetdeck_sync;"*) ;; '
               '*) PROMPT_COMMAND="_fleetdeck_sync${PROMPT_COMMAND:+;$PROMPT_COMMAND}" ;; '
               "esac\n")
    return ("# FleetDeck: keep `claude` / `codex` on the account chosen in FleetDeck.\n"
            "# Shells started with their own CLAUDE_CONFIG_DIR / CODEX_HOME stay pinned.\n"
            + pin + sync + reg + "_fleetdeck_sync\n")


def rc_block(shell: str) -> str:
    hook = hook_file(shell)
    return (f"{BEGIN}\n[ -f {shlex.quote(str(hook))} ] && . {shlex.quote(str(hook))}\n{END}\n")


def is_installed(shell: str) -> bool:
    try:
        return BEGIN in rc_file(shell).read_text()
    except OSError:
        return False


def install(shell: str) -> tuple[Path, Path | None]:
    """Write the hook and add the guarded block to the rc file (idempotent).
    Returns (rc_file, backup_path_or_None)."""
    if shell not in SUPPORTED:
        raise ValueError(f"unsupported shell {shell!r} (zsh or bash)")
    paths.ensure_private_dir(paths.home_dir())
    hook = hook_file(shell)
    hook.write_text(render_hook(shell))
    os.chmod(hook, 0o600)
    if not env_file().exists():
        write_env(None, None)
    rc = rc_file(shell)
    if is_installed(shell):
        return rc, None
    backup = None
    if rc.exists():
        backup = rc.with_name(f"{rc.name}.fleetdeck-backup-{time.strftime('%Y%m%d%H%M%S')}")
        shutil.copy2(rc, backup)
        text = rc.read_text()
        sep = "" if text.endswith("\n") or not text else "\n"
        rc.write_text(text + sep + "\n" + rc_block(shell))
    else:
        rc.write_text(rc_block(shell))
    return rc, backup


def uninstall(shell: str) -> bool:
    rc = rc_file(shell)
    try:
        text = rc.read_text()
    except OSError:
        return False
    if BEGIN not in text:
        return False
    start = text.index(BEGIN)
    end = text.index(END, start) + len(END)
    rest = text[:start].rstrip("\n") + "\n" + text[end:].lstrip("\n")
    rc.write_text(rest if rest.strip() else "")
    return True
