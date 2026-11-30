"""Async, read-only git queries with a small TTL cache."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

from .proc import run

_BRACE_RENAME = re.compile(r"\{([^{}]*) => ([^{}]*)\}")


@dataclass(slots=True)
class FileChange:
    path: str
    status: str  # porcelain XY code, e.g. " M", "??", "A "
    added: int | None = None
    deleted: int | None = None


@dataclass(slots=True)
class GitSnapshot:
    is_repo: bool
    root: str | None = None
    branch: str | None = None
    changes: list[FileChange] = field(default_factory=list)
    ahead: int | None = None
    behind: int | None = None
    error: str | None = None
    taken_at: float = 0.0

    @property
    def total_added(self) -> int:
        return sum(c.added or 0 for c in self.changes)

    @property
    def total_deleted(self) -> int:
        return sum(c.deleted or 0 for c in self.changes)


async def _git(cwd: str, *args: str, timeout: float = 8.0) -> tuple[int, str, str]:
    return await run(
        ["git", "-C", cwd, "--no-optional-locks", *args],
        timeout=timeout,
        env={"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "LC_ALL": "C"},
    )


def parse_porcelain(text: str) -> tuple[str | None, int | None, int | None, list[FileChange]]:
    """Parse `git status --porcelain=v1 -b` output."""
    branch = ahead = behind = None
    changes: list[FileChange] = []
    for line in text.splitlines():
        if line.startswith("## "):
            head = line[3:]
            info = ""
            if " [" in head:
                head, info = head.split(" [", 1)
            branch = head.split("...", 1)[0]
            if branch.startswith("No commits yet on "):
                branch = branch.removeprefix("No commits yet on ")
            elif branch.startswith("HEAD (no branch)"):
                branch = "(detached)"
            for part in info.rstrip("]").split(", "):
                if part.startswith("ahead "):
                    ahead = int(part[6:])
                elif part.startswith("behind "):
                    behind = int(part[7:])
        elif len(line) > 3:
            path = line[3:]
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            changes.append(FileChange(path=path.strip('"'), status=line[:2]))
    return branch, ahead, behind, changes


def parse_numstat(text: str) -> dict[str, tuple[int | None, int | None]]:
    out: dict[str, tuple[int | None, int | None]] = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        a, d, path = parts[0], parts[1], parts[-1]
        if " => " in path:  # rename: "dir/{old => new}.py" or "old => new"
            if "{" in path:
                path = _BRACE_RENAME.sub(lambda m: m.group(2), path).replace("//", "/")
            else:
                path = path.split(" => ")[-1]
        out[path] = (int(a) if a.isdigit() else None, int(d) if d.isdigit() else None)
    return out


async def snapshot(cwd: str) -> GitSnapshot:
    code, out, err = await _git(cwd, "rev-parse", "--show-toplevel")
    if code != 0:
        return GitSnapshot(is_repo=False, taken_at=time.time())
    root = out.strip()
    (c1, status_out, e1), (c2, numstat_out, _) = await asyncio.gather(
        _git(cwd, "status", "--porcelain=v1", "-b", "--untracked-files=normal"),
        _git(cwd, "diff", "HEAD", "--numstat"),
    )
    if c1 != 0:
        return GitSnapshot(is_repo=True, root=root, error=e1.strip(), taken_at=time.time())
    branch, ahead, behind, changes = parse_porcelain(status_out)
    stats = parse_numstat(numstat_out) if c2 == 0 else {}
    for ch in changes:
        if ch.path in stats:
            ch.added, ch.deleted = stats[ch.path]
    return GitSnapshot(
        is_repo=True, root=root, branch=branch, changes=changes,
        ahead=ahead, behind=behind, taken_at=time.time(),
    )


async def diff(cwd: str, max_bytes: int = 400_000) -> str:
    """Working-tree diff against HEAD (falls back to the index for new repos)."""
    code, out, err = await _git(cwd, "diff", "HEAD", "--no-color", "--stat", "--patch")
    if code != 0:
        code, out, err = await _git(cwd, "diff", "--no-color", "--stat", "--patch")
    if code != 0:
        return f"git diff failed: {err.strip()}"
    if len(out) > max_bytes:
        out = out[:max_bytes] + f"\n… diff truncated at {max_bytes // 1000} kB …\n"
    return out


async def has_commits(cwd: str) -> bool:
    code, _, _ = await _git(cwd, "rev-parse", "--verify", "--quiet", "HEAD")
    return code == 0


async def repo_root(cwd: str) -> str | None:
    code, out, _ = await _git(cwd, "rev-parse", "--show-toplevel")
    return out.strip() if code == 0 else None


class GitCache:
    """Per-directory snapshot cache so polling never fans out git calls."""

    def __init__(self, ttl: float = 5.0) -> None:
        self.ttl = ttl
        self._data: dict[str, GitSnapshot] = {}
        self._inflight: dict[str, asyncio.Task[GitSnapshot]] = {}

    def peek(self, cwd: str) -> GitSnapshot | None:
        return self._data.get(cwd)

    async def get(self, cwd: str, *, force: bool = False) -> GitSnapshot:
        snap = self._data.get(cwd)
        if snap and not force and time.time() - snap.taken_at < self.ttl:
            return snap
        task = self._inflight.get(cwd)
        if task is None:
            task = asyncio.ensure_future(snapshot(cwd))
            self._inflight[cwd] = task
        try:
            snap = await task
        finally:
            self._inflight.pop(cwd, None)
        self._data[cwd] = snap
        return snap

    def invalidate(self, cwd: str | None = None) -> None:
        if cwd is None:
            self._data.clear()
        else:
            self._data.pop(cwd, None)
