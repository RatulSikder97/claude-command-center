"""Find and inspect signed-in Claude Code / Codex accounts.

Read-only by design: discovery only looks at directories that already contain
a config marker, and only runs `claude auth status --json` / `codex login
status`. It never logs in, logs out, or edits anything.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import Account
from .proc import CommandNotFound, run

CLAUDE_MARKERS = (".claude.json",)
CODEX_MARKERS = ("auth.json", "config.toml")


@dataclass(slots=True)
class AccountStatus:
    account: Account
    logged_in: bool | None  # None = couldn't tell
    label: str = ""  # email for Claude, "ChatGPT" / "API key" for Codex
    detail: str = ""  # plan / org
    error: str | None = None


async def probe(account: Account, *, claude_binary: str = "claude",
                codex_binary: str = "codex", timeout: float = 15.0,
                env: dict[str, str] | None = None) -> AccountStatus:
    env = account.env if env is None else env
    try:
        if account.provider == "claude":
            code, out, err = await run([claude_binary, "auth", "status", "--json"], env=env,
                                       timeout=timeout)
            try:
                data = json.loads(out)
            except json.JSONDecodeError:
                return AccountStatus(account, None, error=(err or out).strip()[:200] or
                                     f"exit {code}")
            plan = data.get("subscriptionType") or data.get("planTier") or ""
            org = data.get("orgName") or ""
            detail = " · ".join(x for x in (str(plan).capitalize() if plan else "", org) if x)
            logged = bool(data.get("loggedIn"))
            label = data.get("email") or ""
            if not logged and account.home and not account.token_keychain:
                detail = "not signed in; if it uses `claude setup-token`, set token_keychain"
            return AccountStatus(account, logged, label=label or
                                 ("" if not logged else data.get("authMethod") or ""),
                                 detail=detail)
        code, out, err = await run([codex_binary, "login", "status"], env=env, timeout=timeout)
        text = (out + err).strip()
        low = text.lower()
        logged = "logged in" in low and "not logged in" not in low
        label = "ChatGPT" if "chatgpt" in low else ("API key" if "api key" in low else "")
        return AccountStatus(account, logged, label=label,
                             detail=text.splitlines()[0][:80] if text else "")
    except CommandNotFound as exc:
        return AccountStatus(account, None, error=f"{exc} not installed")


# --------------------------------------------------------------- runtime env
_TOKEN_CACHE: dict[str, str] = {}


async def read_keychain(service: str) -> str | None:
    """Read a generic password from the macOS Keychain (None if unavailable)."""
    if sys.platform != "darwin":
        return None
    try:
        code, out, _ = await run(["security", "find-generic-password", "-s", service, "-w"],
                                 timeout=10)
    except CommandNotFound:
        return None
    token = out.strip()
    return token if code == 0 and token else None


async def resolve_env(account: Account, *, reader=read_keychain) -> dict[str, str]:
    """Full environment for this account's processes, including a token from
    the Keychain when configured. Cached in memory only; never persisted."""
    env = account.env
    if account.provider == "claude" and account.token_keychain:
        token = _TOKEN_CACHE.get(account.token_keychain)
        if token is None:
            token = await reader(account.token_keychain)
            if token:
                _TOKEN_CACHE[account.token_keychain] = token
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    return env


def _candidates(home: Path) -> list[Account]:
    out: list[Account] = [Account("claude", "claude", None)]
    for d in sorted(home.glob(".claude-*")):
        if d.is_dir() and any((d / m).exists() for m in CLAUDE_MARKERS):
            out.append(Account(d.name.removeprefix(".claude-") or d.name, "claude", str(d)))
    if any((home / ".codex" / m).exists() for m in CODEX_MARKERS):
        out.append(Account("chatgpt", "codex", None))
    for d in sorted(home.glob(".codex-*")):
        if d.is_dir() and any((d / m).exists() for m in CODEX_MARKERS):
            out.append(Account("chatgpt-" + d.name.removeprefix(".codex-"), "codex", str(d)))
    return out


async def discover(home: Path | None = None, **kw) -> list[AccountStatus]:
    """Probe the default locations plus ~/.claude-* and ~/.codex-* folders."""
    cands = _candidates(home or Path(os.path.expanduser("~")))
    return list(await asyncio.gather(*(probe(a, **kw) for a in cands)))
