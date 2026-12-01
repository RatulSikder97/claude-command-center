"""Install a provider CLI and run its own sign-in flow.

Only the vendors' documented commands are used (checked 2026-12-01):

  Claude Code  native   curl -fsSL https://claude.ai/install.sh | bash   (recommended,
                        auto-updates; installs to ~/.local/bin/claude)
               Homebrew brew install --cask claude-code
               npm      npm install -g @anthropic-ai/claude-code@latest
  Codex        npm      npm install -g @openai/codex
               Homebrew brew install --cask codex

  sign in      CLAUDE_CONFIG_DIR=<dir> claude auth login [--claudeai|--console|--sso]
               CODEX_HOME=<dir>        codex login [--device-auth]
  sign out     CLAUDE_CONFIG_DIR=<dir> claude auth logout
               CODEX_HOME=<dir>        codex logout

Nothing here runs by itself: the UI shows the exact command and asks first.
Never uses sudo. FleetDeck never sees passwords or tokens; the CLI stores them.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

PROVIDER_LABEL = {"claude": "Claude Code", "codex": "Codex (ChatGPT)"}

CLAUDE_LOGIN_METHODS = {
    "claudeai": ("Claude subscription (Pro / Max / Team)", ["--claudeai"]),
    "console": ("Anthropic Console (API billing)", ["--console"]),
    "sso": ("Single sign-on (SSO)", ["--sso"]),
}
CODEX_LOGIN_METHODS = {
    "browser": ("Sign in with ChatGPT (browser)", []),
    "device": ("Device code (sign in on another device)", ["--device-auth"]),
}

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")


@dataclass(frozen=True, slots=True)
class InstallPlan:
    provider: str
    method: str  # native | brew | npm
    argv: list[str]

    @property
    def display(self) -> str:
        if self.argv[:2] == ["/bin/bash", "-c"]:
            return self.argv[2]
        return " ".join(self.argv)


def install_plans(provider: str, which: Callable[[str], str | None] = shutil.which
                  ) -> list[InstallPlan]:
    """Official install options available on this machine, best first."""
    plans: list[InstallPlan] = []
    if provider == "claude":
        if which("curl") and which("bash"):
            plans.append(InstallPlan("claude", "native", [
                "/bin/bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash"]))
        if which("brew"):
            plans.append(InstallPlan("claude", "brew",
                                     ["brew", "install", "--cask", "claude-code"]))
        if which("npm"):
            plans.append(InstallPlan("claude", "npm",
                                     ["npm", "install", "-g", "@anthropic-ai/claude-code@latest"]))
    elif provider == "codex":
        if which("npm"):
            plans.append(InstallPlan("codex", "npm", ["npm", "install", "-g", "@openai/codex"]))
        if which("brew"):
            plans.append(InstallPlan("codex", "brew", ["brew", "install", "--cask", "codex"]))
    return plans


def find_binary(provider: str, configured: str,
                which: Callable[[str], str | None] = shutil.which) -> str | None:
    """The CLI's path, also where installers put it when that isn't on PATH yet."""
    found = which(configured)
    if found:
        return found
    name = "claude" if provider == "claude" else "codex"
    home = Path(os.path.expanduser("~"))
    candidates = [home / ".local" / "bin" / name, Path("/opt/homebrew/bin") / name,
                  Path("/usr/local/bin") / name]
    npm_prefix = os.environ.get("NPM_CONFIG_PREFIX")
    if npm_prefix:
        candidates.append(Path(npm_prefix) / "bin" / name)
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return None


def default_home(provider: str, name: str) -> str:
    base = "~/.claude-" if provider == "claude" else "~/.codex-"
    return os.path.expanduser(base + name)


def validate_name(name: str, taken: set[str]) -> str | None:
    if not _NAME.match(name):
        return "Use lowercase letters, digits, - or _ (e.g. work, personal-2)."
    if name in taken:
        return f"An account named {name!r} already exists."
    return None


def login_argv(provider: str, binary: str, method: str) -> list[str]:
    if provider == "claude":
        flags = CLAUDE_LOGIN_METHODS.get(method, CLAUDE_LOGIN_METHODS["claudeai"])[1]
        return [binary, "auth", "login", *flags]
    flags = CODEX_LOGIN_METHODS.get(method, CODEX_LOGIN_METHODS["browser"])[1]
    return [binary, "login", *flags]


def logout_argv(provider: str, binary: str) -> list[str]:
    return [binary, "auth", "logout"] if provider == "claude" else [binary, "logout"]


def prepare_home(home: str | None) -> None:
    """Create a fresh config folder (0700) for a new login."""
    if home:
        Path(home).mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(home, 0o700)
        except OSError:
            pass
