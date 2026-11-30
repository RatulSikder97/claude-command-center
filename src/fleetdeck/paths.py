"""Filesystem locations. Override everything with FLEETDECK_HOME."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

# Before the rename the app was "claude-command-center" (command claude-center).
LEGACY_ENV = "CLAUDE_CENTER_HOME"
LEGACY_DIRNAME = "claude-center"


def _config_base() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return Path(xdg).expanduser() if xdg else Path.home() / ".config"


def home_dir() -> Path:
    override = os.environ.get("FLEETDECK_HOME") or os.environ.get(LEGACY_ENV)
    if override:
        return Path(override).expanduser()
    return _config_base() / "fleetdeck"


def legacy_home() -> Path:
    return _config_base() / LEGACY_DIRNAME


def migrate_legacy_home() -> Path | None:
    """Copy ~/.config/claude-center to ~/.config/fleetdeck once.

    Copies (never moves), so the old folder stays as a backup. Returns the
    source path if a migration happened.
    """
    if os.environ.get("FLEETDECK_HOME") or os.environ.get(LEGACY_ENV):
        return None  # explicit location: nothing to migrate
    new, old = home_dir(), legacy_home()
    if new.exists() or not old.is_dir():
        return None
    shutil.copytree(old, new, ignore=shutil.ignore_patterns("demo.db*", "demo-workspace"))
    try:
        new.chmod(0o700)
    except OSError:
        pass
    return old


def config_path() -> Path:
    return home_dir() / "config.yaml"


def db_path(demo: bool = False) -> Path:
    return home_dir() / ("demo.db" if demo else "center.db")


def ensure_private_dir(path: Path) -> Path:
    """Create ``path`` (0700) so config, history and logs stay user-private."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path
