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
    command_timeout: float = 15.0
    default_model: str | None = None
    default_permission_mode: str = "default"
    worktree_isolation: str = "auto"
    show_interactive_sessions: bool = True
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

        if "theme" in data:
            s.theme = str(data["theme"])
        if "dispatch_paused" in data:
            s.dispatch_paused = bool(data["dispatch_paused"])
        if "show_interactive_sessions" in data:
            s.show_interactive_sessions = bool(data["show_interactive_sessions"])
        if data.get("claude_binary"):
            s.claude_binary = str(data["claude_binary"])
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
