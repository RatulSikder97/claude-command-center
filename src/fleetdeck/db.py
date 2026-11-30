"""SQLite store: projects, task queues, templates, launches and activity.

All access happens on the UI event loop thread; every statement is a small
indexed lookup on a local file, so it never blocks perceptibly.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Iterable

from .models import Activity, Project, Task, TaskStatus, Template
from .redact import redact

MIGRATIONS: list[str] = [
    # v1
    """
    CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        path TEXT NOT NULL UNIQUE,
        grp TEXT NOT NULL DEFAULT 'personal',
        pinned INTEGER NOT NULL DEFAULT 0,
        environment TEXT NOT NULL DEFAULT 'default',
        instructions TEXT NOT NULL DEFAULT '',
        always_worktree INTEGER NOT NULL DEFAULT 0,
        test_command TEXT NOT NULL DEFAULT '',
        env_json TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL
    );
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        prompt TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 2,
        status TEXT NOT NULL DEFAULT 'queued',
        agent_id TEXT,
        agent_name TEXT,
        model TEXT,
        permission_mode TEXT,
        use_worktree INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0,
        error TEXT,
        created_at REAL NOT NULL,
        started_at REAL,
        finished_at REAL
    );
    CREATE INDEX idx_tasks_status ON tasks(status, priority, created_at);
    CREATE TABLE templates (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        body TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    CREATE TABLE launches (
        name TEXT PRIMARY KEY,
        agent_id TEXT,
        project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
        task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
        model TEXT,
        permission_mode TEXT,
        worktree TEXT,
        prompt TEXT,
        launched_at REAL NOT NULL
    );
    CREATE INDEX idx_launches_agent ON launches(agent_id);
    CREATE TABLE activity (
        id INTEGER PRIMARY KEY,
        ts REAL NOT NULL,
        level TEXT NOT NULL,
        message TEXT NOT NULL,
        project_id INTEGER
    );
    CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
    """,
    # v2: task chains + follow-up prompts to existing sessions
    """
    ALTER TABLE tasks ADD COLUMN depends_on INTEGER REFERENCES tasks(id) ON DELETE SET NULL;
    ALTER TABLE tasks ADD COLUMN resume_session TEXT;
    ALTER TABLE tasks ADD COLUMN resume_agent TEXT;
    CREATE INDEX idx_tasks_depends ON tasks(depends_on);
    """,
    # v3: accounts (multiple Claude / Codex logins) + Codex runs we launch
    """
    ALTER TABLE projects ADD COLUMN account TEXT;
    ALTER TABLE tasks ADD COLUMN account TEXT;
    CREATE TABLE codex_runs (
        id TEXT PRIMARY KEY,
        account TEXT NOT NULL,
        name TEXT,
        cwd TEXT NOT NULL,
        pid INTEGER,
        log_path TEXT NOT NULL,
        thread_id TEXT,
        model TEXT,
        sandbox TEXT,
        prompt TEXT,
        started_at REAL NOT NULL,
        stopped INTEGER NOT NULL DEFAULT 0,
        hidden INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_codex_runs_account ON codex_runs(account, hidden);
    CREATE INDEX idx_codex_runs_thread ON codex_runs(thread_id);
    """,
]

DEFAULT_TEMPLATES = {
    "Fix failing tests": "Run the test suite, find the root cause of each failure, fix it, "
    "and re-run until green. Do not delete or skip tests.",
    "Code review": "Review the uncommitted changes and recent commits on this branch for "
    "correctness, security and test coverage. Report findings ranked by severity; "
    "do not modify files.",
    "Add tests": "Identify untested code paths in {area} and add focused unit tests "
    "following the project's existing test conventions.",
    "Refactor": "Refactor {area} for readability without changing behaviour. Keep the "
    "public API stable and keep the build and tests green.",
}


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()
        if self.path != ":memory:":
            # WAL side files hold the same data as the main file.
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.chmod(self.path + suffix, 0o600)
                except OSError:
                    pass

    # ------------------------------------------------------------- schema
    def _migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
            # executescript commits any open transaction itself; wrap the
            # migration and the version bump in one explicit transaction.
            self.conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {i};\nCOMMIT;")
            if i == 1:
                self._seed_templates()

    def _seed_templates(self) -> None:
        now = time.time()
        for name, body in DEFAULT_TEMPLATES.items():
            self.conn.execute(
                "INSERT OR IGNORE INTO templates(name, body, created_at) VALUES (?,?,?)",
                (name, body, now),
            )

    def close(self) -> None:
        self.conn.close()

    # ----------------------------------------------------------- projects
    @staticmethod
    def _project(r: sqlite3.Row) -> Project:
        return Project(
            id=r["id"],
            name=r["name"],
            path=r["path"],
            group=r["grp"],
            pinned=bool(r["pinned"]),
            environment=r["environment"],
            instructions=r["instructions"],
            always_worktree=bool(r["always_worktree"]),
            test_command=r["test_command"],
            env=json.loads(r["env_json"] or "{}"),
            created_at=r["created_at"],
            account=r["account"],
        )

    def list_projects(self) -> list[Project]:
        rows = self.conn.execute(
            "SELECT * FROM projects ORDER BY pinned DESC, lower(name)"
        ).fetchall()
        return [self._project(r) for r in rows]

    def get_project(self, project_id: int) -> Project | None:
        r = self.conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return self._project(r) if r else None

    def add_project(
        self,
        name: str,
        path: str,
        group: str = "personal",
        *,
        environment: str | None = None,
        pinned: bool = False,
        always_worktree: bool = False,
        test_command: str = "",
        instructions: str = "",
        account: str | None = None,
    ) -> Project:
        resolved = str(Path(path).expanduser().resolve())
        cur = self.conn.execute(
            "INSERT INTO projects(name, path, grp, pinned, environment, always_worktree,"
            " test_command, instructions, account, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                name.strip(),
                resolved,
                group,
                int(pinned),
                environment or group,
                int(always_worktree),
                test_command,
                instructions,
                account,
                time.time(),
            ),
        )
        return self.get_project(cur.lastrowid)  # type: ignore[arg-type]  # row was just inserted

    def update_project(self, project_id: int, **fields) -> None:
        mapping = {
            "name": "name",
            "group": "grp",
            "pinned": "pinned",
            "environment": "environment",
            "instructions": "instructions",
            "always_worktree": "always_worktree",
            "test_command": "test_command",
            "account": "account",
        }
        sets, vals = [], []
        for key, value in fields.items():
            if key == "env":
                sets.append("env_json = ?")
                vals.append(json.dumps(value))
            elif key in mapping:
                sets.append(f"{mapping[key]} = ?")
                vals.append(int(value) if isinstance(value, bool) else value)
            else:
                raise KeyError(key)
        if sets:
            vals.append(project_id)
            self.conn.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id = ?", vals)

    def remove_project(self, project_id: int) -> None:
        self.conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    # -------------------------------------------------------------- tasks
    @staticmethod
    def _task(r: sqlite3.Row) -> Task:
        return Task(
            id=r["id"],
            project_id=r["project_id"],
            title=r["title"],
            prompt=r["prompt"],
            priority=r["priority"],
            status=TaskStatus(r["status"]),
            agent_id=r["agent_id"],
            agent_name=r["agent_name"],
            model=r["model"],
            permission_mode=r["permission_mode"],
            use_worktree=bool(r["use_worktree"]),
            attempts=r["attempts"],
            error=r["error"],
            created_at=r["created_at"],
            started_at=r["started_at"],
            finished_at=r["finished_at"],
            depends_on=r["depends_on"],
            resume_session=r["resume_session"],
            resume_agent=r["resume_agent"],
            account=r["account"],
        )

    def add_task(
        self,
        project_id: int,
        title: str,
        prompt: str,
        *,
        priority: int = 2,
        model: str | None = None,
        permission_mode: str | None = None,
        use_worktree: bool = False,
        depends_on: int | None = None,
        resume_session: str | None = None,
        resume_agent: str | None = None,
        account: str | None = None,
    ) -> Task:
        cur = self.conn.execute(
            "INSERT INTO tasks(project_id, title, prompt, priority, model, permission_mode,"
            " use_worktree, depends_on, resume_session, resume_agent, account, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                project_id,
                title.strip() or prompt.strip()[:60],
                prompt,
                max(1, min(4, priority)),
                model,
                permission_mode,
                int(use_worktree),
                depends_on,
                resume_session,
                resume_agent,
                account,
                time.time(),
            ),
        )
        return self.get_task(cur.lastrowid)  # type: ignore[arg-type,return-value]  # just inserted

    def get_task(self, task_id: int) -> Task | None:
        r = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task(r) if r else None

    def list_tasks(
        self, project_id: int | None = None, statuses: Iterable[TaskStatus] | None = None
    ) -> list[Task]:
        q = "SELECT * FROM tasks"
        clauses, vals = [], []
        if project_id is not None:
            clauses.append("project_id = ?")
            vals.append(project_id)
        if statuses:
            st = [s.value for s in statuses]
            clauses.append(f"status IN ({','.join('?' * len(st))})")
            vals.extend(st)
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'blocked' THEN 0 " \
             "WHEN 'dispatching' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END, priority, created_at"
        return [self._task(r) for r in self.conn.execute(q, vals).fetchall()]

    def next_queued(self, exclude_projects: Iterable[int] = (),
                    exclude_tasks: Iterable[int] = ()) -> Task | None:
        """Highest-priority queued task whose dependency (if any) has completed."""
        ex, ext = list(exclude_projects), list(exclude_tasks)
        q = ("SELECT * FROM tasks t WHERE status = 'queued' AND (t.depends_on IS NULL OR"
             " EXISTS (SELECT 1 FROM tasks d WHERE d.id = t.depends_on"
             " AND d.status = 'completed'))")
        if ex:
            q += f" AND project_id NOT IN ({','.join('?' * len(ex))})"
        if ext:
            q += f" AND id NOT IN ({','.join('?' * len(ext))})"
        q += " ORDER BY priority, created_at LIMIT 1"
        r = self.conn.execute(q, [*ex, *ext]).fetchone()
        return self._task(r) if r else None

    def cancel_orphaned_dependents(self) -> list[Task]:
        """Cancel queued tasks whose prerequisite failed or was cancelled."""
        rows = self.conn.execute(
            "SELECT t.* FROM tasks t JOIN tasks d ON d.id = t.depends_on"
            " WHERE t.status = 'queued' AND d.status IN ('failed', 'cancelled')"
        ).fetchall()
        out = []
        now = time.time()
        for r in rows:
            self.conn.execute(
                "UPDATE tasks SET status = 'cancelled', finished_at = ?, error = ?"
                " WHERE id = ? AND status = 'queued'",
                (now, f"prerequisite task #{r['depends_on']} did not complete", r["id"]))
            out.append(self._task(r))
        return out

    def update_task(self, task_id: int, **fields) -> None:
        allowed = {
            "status", "agent_id", "agent_name", "error", "started_at", "finished_at",
            "attempts", "priority", "title", "prompt", "model", "permission_mode",
            "use_worktree", "depends_on", "account",
        }
        sets, vals = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise KeyError(key)
            if isinstance(value, TaskStatus):
                value = value.value
            elif isinstance(value, bool):
                value = int(value)
            sets.append(f"{key} = ?")
            vals.append(value)
        if sets:
            vals.append(task_id)
            self.conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", vals)

    def claim_task(self, task_id: int) -> bool:
        """Atomically move a QUEUED task to DISPATCHING. Exactly one caller wins,
        which makes a double launch of the same task impossible."""
        cur = self.conn.execute(
            "UPDATE tasks SET status = 'dispatching', started_at = ?, finished_at = NULL,"
            " attempts = attempts + 1, error = NULL WHERE id = ? AND status = 'queued'",
            (time.time(), task_id),
        )
        return cur.rowcount == 1

    # --------------------------------------------------------- codex runs
    def add_codex_run(self, run_id: str, *, account: str, name: str, cwd: str,
                      log_path: str, pid: int | None, prompt: str, model: str | None,
                      sandbox: str, thread_id: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO codex_runs(id, account, name, cwd, pid, log_path, thread_id, model,"
            " sandbox, prompt, started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, account, name, cwd, pid, log_path, thread_id, model, sandbox, prompt,
             time.time()))

    def codex_runs(self, account: str | None = None, *, include_hidden: bool = False,
                   thread_id: str | None = None) -> list[sqlite3.Row]:
        q, vals = "SELECT * FROM codex_runs WHERE 1=1", []
        if account is not None:
            q += " AND account = ?"
            vals.append(account)
        if thread_id is not None:
            q += " AND thread_id = ?"
            vals.append(thread_id)
        if not include_hidden:
            q += " AND hidden = 0"
        return self.conn.execute(q + " ORDER BY started_at", vals).fetchall()

    def get_codex_run(self, run_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM codex_runs WHERE id = ?", (run_id,)).fetchone()

    def update_codex_run(self, run_id: str, **fields) -> None:
        allowed = {"pid", "thread_id", "stopped", "hidden"}
        sets = []
        for k in fields:
            if k not in allowed:
                raise KeyError(k)
            sets.append(f"{k} = ?")
        if sets:
            self.conn.execute(f"UPDATE codex_runs SET {', '.join(sets)} WHERE id = ?",
                              [*fields.values(), run_id])

    def delete_task(self, task_id: int) -> None:
        self.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    # ---------------------------------------------------------- templates
    def list_templates(self) -> list[Template]:
        rows = self.conn.execute("SELECT * FROM templates ORDER BY lower(name)").fetchall()
        return [Template(r["id"], r["name"], r["body"], r["created_at"]) for r in rows]

    def save_template(self, name: str, body: str) -> None:
        self.conn.execute(
            "INSERT INTO templates(name, body, created_at) VALUES (?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET body = excluded.body",
            (name.strip(), body, time.time()),
        )

    def delete_template(self, template_id: int) -> None:
        self.conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))

    # ----------------------------------------------------------- launches
    def record_launch(
        self,
        name: str,
        *,
        project_id: int | None,
        task_id: int | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
        worktree: str | None = None,
        prompt: str | None = None,
        agent_id: str | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO launches(name, agent_id, project_id, task_id, model,"
            " permission_mode, worktree, prompt, launched_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (name, agent_id, project_id, task_id, model, permission_mode, worktree, prompt,
             time.time()),
        )

    def bind_launch(self, name: str, agent_id: str) -> None:
        self.conn.execute("UPDATE launches SET agent_id = ? WHERE name = ?", (agent_id, name))

    def launches(self) -> dict[str, sqlite3.Row]:
        """Launch records keyed by session name."""
        rows = self.conn.execute("SELECT * FROM launches").fetchall()
        return {r["name"]: r for r in rows}

    # ----------------------------------------------------------- activity
    def log(self, level: str, message: str, project_id: int | None = None) -> Activity:
        ts = time.time()
        message = redact(message)
        cur = self.conn.execute(
            "INSERT INTO activity(ts, level, message, project_id) VALUES (?,?,?,?)",
            (ts, level, message, project_id),
        )
        # keep history bounded
        if cur.lastrowid and cur.lastrowid % 500 == 0:
            self.conn.execute(
                "DELETE FROM activity WHERE id <= (SELECT max(id) - 5000 FROM activity)"
            )
        return Activity(cur.lastrowid or 0, ts, level, message, project_id)

    def recent_activity(self, limit: int = 100) -> list[Activity]:
        rows = self.conn.execute(
            "SELECT * FROM activity ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [Activity(r["id"], r["ts"], r["level"], r["message"], r["project_id"])
                for r in reversed(rows)]

    # ----------------------------------------------------------------- kv
    def get_kv(self, key: str, default: str | None = None) -> str | None:
        r = self.conn.execute("SELECT v FROM kv WHERE k = ?", (key,)).fetchone()
        return r["v"] if r else default

    def set_kv(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO kv(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
            (key, value),
        )
