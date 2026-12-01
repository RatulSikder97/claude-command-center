"""YAML settings with validated defaults."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import paths
from .models import SAFE_PERMISSION_MODES

# action id -> default keys (comma separated alternatives, Textual syntax).
# Ctrl+digit is only delivered by terminals with an extended keyboard
# protocol (kitty, WezTerm, Ghostty, recent iTerm2), so plain digits are
# bound as fallbacks.
DEFAULT_KEYBINDINGS: dict[str, str] = {
    "new_agent": "n",
    "add_project": "p",
    "attach": "enter",
    "preview": "space",
    "logs": "l",
    "diff": "d",
    "stop": "s",
    "restart": "r",
    "search": "f,slash",
    "pin": "t",
    "new_task": "a",
    "run_tests": "x",
    "toggle_dispatch": "z",
    "follow_up": "m",
    "terminal": "ctrl+t",
    "switch_account": "ctrl+a",
    "project_account": "u",
    "details_wider": "right_square_bracket",
    "details_narrower": "left_square_bracket",
    "sidebar_wider": "right_curly_bracket",
    "sidebar_narrower": "left_curly_bracket",
    "zoom_details": "backslash",
    "refresh": "ctrl+r",
    "view_dashboard": "ctrl+1,1",
    "view_projects": "ctrl+2,2",
    "view_sessions": "ctrl+3,3",
    "view_tasks": "ctrl+4,4",
    "view_settings": "ctrl+5,5",
    "help": "question_mark",
    "quit": "q",
}

THEMES = (
    "catppuccin-mocha",
    "catppuccin-macchiato",
    "catppuccin-frappe",
    "catppuccin-latte",
    "tokyo-night",
    "nord",
    "dracula",
    "gruvbox",
    "rose-pine",
)

WORKTREE_MODES = ("auto", "always", "never")


@dataclass
class Notifications:
    toast: bool = True
    bell: bool = False
    desktop: bool = False  # macOS osascript / notify-send


@dataclass
class Environment:
    """Extra environment for `claude` invocations (e.g. CLAUDE_CONFIG_DIR to
    keep an office account separate from a personal one)."""

    env: dict[str, str] = field(default_factory=dict)


PROVIDERS = ("claude", "codex")


@dataclass
class Account:
    """A signed-in CLI account. ``home`` is CLAUDE_CONFIG_DIR (claude) or
    CODEX_HOME (codex); None means the CLI's default location."""

    name: str
    provider: str = "claude"
    home: str | None = None
    # macOS Keychain item holding a long-lived token from `claude setup-token`;
    # read only at runtime, passed as CLAUDE_CODE_OAUTH_TOKEN, never stored.
    token_keychain: str | None = None
    extra_env: dict[str, str] = field(default_factory=dict)

    @property
    def env(self) -> dict[str, str]:
        """Static environment (no secrets); see accounts.resolve_env for tokens."""
        out = dict(self.extra_env)
        if self.home:
            out["CLAUDE_CONFIG_DIR" if self.provider == "claude" else "CODEX_HOME"] = self.home
        return out

    @property
    def icon(self) -> str:
        return "◆" if self.provider == "claude" else "◎"


def default_accounts(codex_available: bool) -> list[Account]:
    out = [Account("claude", "claude", None)]
    if codex_available:
        out.append(Account("chatgpt", "codex", None))
    return out


@dataclass
class Settings:
    theme: str = "catppuccin-mocha"
    refresh_interval: float = 2.0
    # used while the terminal is unfocused or nothing is running / queued
    idle_refresh_interval: float = 10.0
    git_refresh_interval: float = 5.0
    log_refresh_interval: float = 2.0
    log_lines: int = 400
    max_concurrent_agents: int = 4
    dispatch_paused: bool = False
    claude_binary: str = "claude"
    codex_binary: str = "codex"
    # empty = automatic (your default Claude login, plus ChatGPT via Codex if installed)
    accounts: list[Account] = field(default_factory=list)
    active_account: str | None = None  # default account for new agents
    # switching the active account also switches plain `claude` / `codex` in your
    # other terminals (needs the one-time shell hook: `fleetdeck shell-setup`)
    terminal_follows_active: bool = True
    command_timeout: float = 15.0
    default_model: str | None = None
    default_permission_mode: str = "default"
    worktree_isolation: str = "auto"
    show_interactive_sessions: bool = True
    # panel widths in columns (None = automatic); set by dragging the dividers
    sidebar_width: int | None = None
    details_width: int | None = None
    notifications: Notifications = field(default_factory=Notifications)
    environments: dict[str, Environment] = field(
        default_factory=lambda: {
            "default": Environment(),
            "office": Environment(),
            "personal": Environment(),
        }
    )
    keybindings: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_KEYBINDINGS))
    # validation problems found while loading; never written back to disk
    load_errors: list[str] = field(default_factory=list, repr=False, compare=False)

    # ------------------------------------------------------------------ io
    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Settings":
        data = dict(data or {})
        s = cls()
        errors: list[str] = []

        def num(key: str, lo: float, hi: float, cast=float) -> None:
            if key in data:
                try:
                    v = cast(data[key])
                except (TypeError, ValueError):
                    errors.append(f"{key}: not a number")
                    return
                setattr(s, key, min(hi, max(lo, v)))

        num("refresh_interval", 0.5, 300)
        num("idle_refresh_interval", 1, 600)
        num("git_refresh_interval", 1, 600)
        num("log_refresh_interval", 0.5, 300)
        num("log_lines", 20, 10_000, int)
        num("max_concurrent_agents", 1, 64, int)
        num("command_timeout", 2, 300)
        for key in ("sidebar_width", "details_width"):
            if data.get(key) is not None:
                num(key, 16, 400, int)

        if "theme" in data:
            s.theme = str(data["theme"])
        if "dispatch_paused" in data:
            s.dispatch_paused = bool(data["dispatch_paused"])
        if "show_interactive_sessions" in data:
            s.show_interactive_sessions = bool(data["show_interactive_sessions"])
        if data.get("claude_binary"):
            s.claude_binary = str(data["claude_binary"])
        if data.get("codex_binary"):
            s.codex_binary = str(data["codex_binary"])
        accounts = data.get("accounts")
        if isinstance(accounts, list):
            seen: set[str] = set()
            for i, spec in enumerate(accounts):
                if not isinstance(spec, dict) or not spec.get("name"):
                    errors.append(f"accounts[{i}]: needs a name")
                    continue
                name = str(spec["name"]).strip()
                provider = str(spec.get("provider", "claude"))
                if provider not in PROVIDERS:
                    errors.append(f"accounts.{name}: provider must be one of {PROVIDERS}")
                    continue
                if name in seen:
                    errors.append(f"accounts.{name}: duplicate name")
                    continue
                seen.add(name)
                home = spec.get("home")
                env = spec.get("env") or {}
                if not isinstance(env, dict) or any(
                        "TOKEN" in str(k).upper() or "KEY" in str(k).upper() for k in env):
                    errors.append(f"accounts.{name}: put secrets in the Keychain "
                                  "(token_keychain), not in env")
                    env = {k: v for k, v in (env if isinstance(env, dict) else {}).items()
                           if "TOKEN" not in str(k).upper() and "KEY" not in str(k).upper()}
                s.accounts.append(Account(
                    name, provider, os.path.expanduser(str(home)) if home else None,
                    token_keychain=str(spec["token_keychain"]) if spec.get("token_keychain")
                    else None,
                    extra_env={str(k): os.path.expanduser(str(v)) for k, v in env.items()}))
        if data.get("active_account"):
            s.active_account = str(data["active_account"])
        if "terminal_follows_active" in data:
            s.terminal_follows_active = bool(data["terminal_follows_active"])
        if data.get("default_model"):
            s.default_model = str(data["default_model"])
        if "default_permission_mode" in data:
            mode = str(data["default_permission_mode"])
            if mode in SAFE_PERMISSION_MODES:
                s.default_permission_mode = mode
            else:
                errors.append(
                    f"default_permission_mode: {mode!r} not allowed "
                    f"(use one of {', '.join(SAFE_PERMISSION_MODES)})"
                )
        if "worktree_isolation" in data:
            wt = str(data["worktree_isolation"])
            if wt in WORKTREE_MODES:
                s.worktree_isolation = wt
            else:
                errors.append(f"worktree_isolation: {wt!r} invalid")

        n = data.get("notifications") or {}
        if isinstance(n, dict):
            s.notifications = Notifications(
                toast=bool(n.get("toast", True)),
                bell=bool(n.get("bell", False)),
                desktop=bool(n.get("desktop", False)),
            )

        envs = data.get("environments")
        if isinstance(envs, dict):
            merged = dict(s.environments)
            for name, spec in envs.items():
                spec = spec or {}
                env = spec.get("env", {}) if isinstance(spec, dict) else {}
                merged[str(name)] = Environment(
                    env={str(k): os.path.expanduser(str(v)) for k, v in (env or {}).items()}
                )
            s.environments = merged

        kb = data.get("keybindings")
        if isinstance(kb, dict):
            for action, keys in kb.items():
                if action in DEFAULT_KEYBINDINGS and keys:
                    s.keybindings[action] = str(keys)
                else:
                    errors.append(f"keybindings: unknown action {action!r}")

        s.load_errors = errors
        return s

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("load_errors", None)
        return d

    def effective_accounts(self, codex_available: bool | None = None) -> list[Account]:
        if self.accounts:
            return list(self.accounts)
        if codex_available is None:
            import shutil
            codex_available = shutil.which(self.codex_binary) is not None
        return default_accounts(codex_available)

    def account(self, name: str | None, accounts: list[Account] | None = None) -> Account | None:
        pool = accounts if accounts is not None else self.effective_accounts()
        if name:
            for a in pool:
                if a.name == name:
                    return a
        return None

    def active(self, accounts: list[Account] | None = None) -> Account:
        pool = accounts if accounts is not None else self.effective_accounts()
        return self.account(self.active_account, pool) or pool[0]

    def env_for(self, environment: str) -> dict[str, str]:
        env = self.environments.get(environment) or self.environments.get("default")
        return dict(env.env) if env else {}


def load_settings(path: Path | None = None) -> Settings:
    path = path or paths.config_path()
    if not path.exists():
        return Settings()
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as exc:
        s = Settings()
        s.load_errors = [f"config.yaml is not valid YAML: {exc}"]
        return s
    if not isinstance(data, dict):
        s = Settings()
        s.load_errors = ["config.yaml must be a mapping"]
        return s
    return Settings.from_dict(data)


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    path = path or paths.config_path()
    paths.ensure_private_dir(path.parent)
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(yaml.safe_dump(settings.to_dict(), sort_keys=False))
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path
