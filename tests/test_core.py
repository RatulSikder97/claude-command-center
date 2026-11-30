"""Unit tests: status mapping, redaction, config, store, git parsing."""

import textwrap

import pytest

from fleetdeck.config import DEFAULT_KEYBINDINGS, Settings, load_settings, save_settings
from fleetdeck.gitinfo import parse_numstat, parse_porcelain, snapshot
from fleetdeck.models import AgentStatus, TaskStatus
from fleetdeck.redact import MASK, redact
from fleetdeck.status import derive_status


# ------------------------------------------------------------------ status
@pytest.mark.parametrize(
    "kw,expected",
    [
        (dict(kind="background", state="working", status="busy", waiting_for=None),
         AgentStatus.RUNNING),
        (dict(kind="background", state="working", status=None, waiting_for=None),
         AgentStatus.RUNNING),
        (dict(kind="background", state="blocked", status="waiting",
              waiting_for="permission prompt"), AgentStatus.PERMISSION),
        (dict(kind="background", state="blocked", status="waiting",
              waiting_for="sandbox request"), AgentStatus.PERMISSION),
        (dict(kind="background", state="blocked", status="waiting",
              waiting_for="input needed"), AgentStatus.WAITING),
        (dict(kind="background", state="blocked", status=None, waiting_for=None),
         AgentStatus.WAITING),
        (dict(kind="background", state="done", status="idle", waiting_for=None),
         AgentStatus.COMPLETED),
        (dict(kind="background", state="failed", status=None, waiting_for=None),
         AgentStatus.FAILED),
        (dict(kind="background", state="stopped", status=None, waiting_for=None),
         AgentStatus.STOPPED),
        (dict(kind="interactive", state=None, status="idle", waiting_for=None),
         AgentStatus.IDLE),
        (dict(kind="interactive", state=None, status="busy", waiting_for=None),
         AgentStatus.RUNNING),
        (dict(kind="interactive", state=None, status="waiting", waiting_for="dialog open"),
         AgentStatus.WAITING),
        (dict(kind="interactive", state=None, status=None, waiting_for=None),
         AgentStatus.UNKNOWN),
    ],
)
def test_derive_status(kw, expected):
    assert derive_status(**kw) is expected


def test_planning_only_when_launched_in_plan_mode():
    base = dict(kind="background", state="working", status="busy", waiting_for=None)
    assert derive_status(**base) is AgentStatus.RUNNING
    assert derive_status(**base, permission_mode="plan") is AgentStatus.PLANNING
    # plan mode never masks a permission prompt
    assert derive_status(kind="background", state="blocked", status="waiting",
                         waiting_for="permission prompt",
                         permission_mode="plan") is AgentStatus.PERMISSION


# ------------------------------------------------------------------ redact
@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-api03-AbCdEfGhIjKlMnOpQrStUv",
        "ghp_1234567890abcdefghijABCDEFGHIJ",
        "AKIAIOSFODNN7EXAMPLE",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        "xoxb-123456789012-abcdefghij",
    ],
)
def test_redact_tokens(secret):
    out = redact(f"value {secret} end")
    assert secret not in out and MASK in out


def test_redact_key_values_and_urls():
    text = "DATABASE_PASSWORD=hunter2 api_key: 'abcd1234' postgres://app:s3cret@db/app"
    out = redact(text)
    assert "hunter2" not in out and "abcd1234" not in out and "s3cret" not in out
    assert "postgres://app:" in out  # structure kept


def test_redact_private_key_and_bearer():
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIE\nabc\n-----END RSA PRIVATE KEY-----"
    assert "MIIE" not in redact(pem)
    assert "abcdefghijklmnopqrstu" not in redact("Authorization: Bearer abcdefghijklmnopqrstu")


def test_redact_leaves_normal_text():
    text = "Edit(src/app.py) +24 −6 — tokens are fine as a word"
    assert redact(text) == text


# ------------------------------------------------------------------ config
def test_settings_defaults_and_validation(tmp_path):
    s = Settings.from_dict({
        "max_concurrent_agents": 100, "refresh_interval": 0.01,
        "default_permission_mode": "bypassPermissions",
        "keybindings": {"stop": "ctrl+k", "bogus": "x"},
        "environments": {"office": {"env": {"CLAUDE_CONFIG_DIR": "~/.claude-office"}}},
    })
    assert s.max_concurrent_agents == 64
    assert s.refresh_interval == 0.5
    assert s.default_permission_mode == "default"  # unsafe mode refused
    assert any("bypassPermissions" in e for e in s.load_errors)
    assert s.keybindings["stop"] == "ctrl+k"
    assert s.keybindings["new_agent"] == DEFAULT_KEYBINDINGS["new_agent"]
    assert s.env_for("office")["CLAUDE_CONFIG_DIR"].endswith(".claude-office")
    assert not s.env_for("office")["CLAUDE_CONFIG_DIR"].startswith("~")
    assert s.env_for("nonexistent") == {}


def test_default_max_concurrency_is_four():
    assert Settings().max_concurrent_agents == 4


def test_settings_roundtrip(tmp_path):
    p = tmp_path / "c.yaml"
    s = Settings(theme="nord", max_concurrent_agents=6)
    save_settings(s, p)
    assert (p.stat().st_mode & 0o777) == 0o600
    loaded = load_settings(p)
    assert loaded.theme == "nord" and loaded.max_concurrent_agents == 6
    assert "load_errors" not in p.read_text()


def test_invalid_yaml_falls_back(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("theme: [unclosed")
    s = load_settings(p)
    assert s.theme == "catppuccin-mocha" and s.load_errors


def test_sample_config_is_valid():
    from pathlib import Path
    sample = Path(__file__).parent.parent / "config.sample.yaml"
    s = load_settings(sample)
    assert s.load_errors == []


# ------------------------------------------------------------------- store
def test_store_projects_tasks(store, tmp_path):
    p = store.add_project("api", str(tmp_path), "office")
    assert p.environment == "office" and p.path == str(tmp_path.resolve())
    store.update_project(p.id, pinned=True, name="api2")
    assert store.get_project(p.id).pinned and store.get_project(p.id).name == "api2"

    t_low = store.add_task(p.id, "low", "do low", priority=4)
    t_hi = store.add_task(p.id, "hi", "do hi", priority=1)
    assert store.next_queued().id == t_hi.id
    store.update_task(t_hi.id, status=TaskStatus.RUNNING)
    assert store.next_queued().id == t_low.id
    assert store.next_queued(exclude_projects=[p.id]) is None

    store.remove_project(p.id)
    assert store.list_tasks() == []  # cascade


def test_store_templates_seeded(store):
    names = [t.name for t in store.list_templates()]
    assert "Fix failing tests" in names
    store.save_template("Fix failing tests", "new body")
    assert {t.name: t.body for t in store.list_templates()}["Fix failing tests"] == "new body"


def test_store_migration_idempotent(tmp_path):
    from fleetdeck.db import Store
    path = tmp_path / "m.db"
    Store(path).close()
    s = Store(path)  # reopen must not re-run migrations
    from fleetdeck.db import MIGRATIONS
    assert s.conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    s.close()


def test_upgrade_v1_database_keeps_tasks(tmp_path):
    """A database created by v0.1.0 (schema v1) upgrades in place."""
    import sqlite3
    from fleetdeck.db import MIGRATIONS, Store
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0] + "\nPRAGMA user_version = 1;")
    conn.execute("INSERT INTO projects(name, path, created_at) VALUES ('p', '/x', 0)")
    conn.execute("INSERT INTO tasks(project_id, title, prompt, created_at) VALUES (1,'t','do',0)")
    conn.commit()
    conn.close()
    s = Store(path)
    t = s.list_tasks()[0]
    assert t.title == "t" and t.depends_on is None and not t.is_follow_up
    s.close()


def test_store_rejects_unknown_fields(store, tmp_path):
    p = store.add_project("x", str(tmp_path))
    with pytest.raises(KeyError):
        store.update_project(p.id, path="/etc")
    t = store.add_task(p.id, "t", "p")
    with pytest.raises(KeyError):
        store.update_task(t.id, project_id=99)


# --------------------------------------------------------------------- git
def test_parse_porcelain():
    out = textwrap.dedent("""\
        ## feature/x...origin/feature/x [ahead 2, behind 1]
         M src/a.py
        ?? new.txt
        R  old.py -> renamed.py
    """)
    branch, ahead, behind, changes = parse_porcelain(out)
    assert (branch, ahead, behind) == ("feature/x", 2, 1)
    assert [c.path for c in changes] == ["src/a.py", "new.txt", "renamed.py"]


def test_parse_porcelain_new_repo():
    assert parse_porcelain("## No commits yet on main\n")[0] == "main"


def test_parse_numstat():
    stats = parse_numstat("3\t1\tsrc/a.py\n-\t-\timg.png\n1\t0\tsrc/{old => new}.py\n")
    assert stats["src/a.py"] == (3, 1)
    assert stats["img.png"] == (None, None)
    assert stats["src/new.py"] == (1, 0)


async def test_git_snapshot(git_repo):
    (git_repo / "a.txt").write_text("one\ntwo\n")
    (git_repo / "b.txt").write_text("x\n")
    snap = await snapshot(str(git_repo))
    assert snap.is_repo and snap.branch == "main"
    paths = {c.path: c for c in snap.changes}
    assert paths["a.txt"].added == 1 and "b.txt" in paths


async def test_git_snapshot_non_repo(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    assert (await snapshot(str(d))).is_repo is False


# ------------------------------------------------------------- rename migration
def test_legacy_config_is_copied_once(tmp_path, monkeypatch):
    from fleetdeck import paths
    monkeypatch.delenv("FLEETDECK_HOME", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    old = tmp_path / "claude-center"
    old.mkdir()
    (old / "config.yaml").write_text("theme: nord\n")
    (old / "center.db").write_text("db")
    (old / "demo.db").write_text("demo")
    assert paths.migrate_legacy_home() == old
    new = tmp_path / "fleetdeck"
    assert (new / "config.yaml").read_text() == "theme: nord\n"
    assert (new / "center.db").exists() and not (new / "demo.db").exists()
    assert old.exists()  # kept as backup
    assert paths.migrate_legacy_home() is None  # only once


def test_legacy_env_var_still_honoured(tmp_path, monkeypatch):
    from fleetdeck import paths
    monkeypatch.delenv("FLEETDECK_HOME", raising=False)
    monkeypatch.setenv("CLAUDE_CENTER_HOME", str(tmp_path / "x"))
    assert paths.home_dir() == tmp_path / "x"
