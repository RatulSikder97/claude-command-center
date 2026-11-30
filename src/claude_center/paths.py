"""Filesystem locations. Override everything with CLAUDE_CENTER_HOME."""

from __future__ import annotations

import os
from pathlib import Path


def home_dir() -> Path:
    override = os.environ.get("CLAUDE_CENTER_HOME")
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "claude-center"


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
