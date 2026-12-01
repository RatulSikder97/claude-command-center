"""Switching the account used by plain `claude` / `codex` in other terminals.
Everything runs against a temporary HOME; the real ~/.zshrc is never touched."""

import os
import shutil
import subprocess
import sys

import pytest
import yaml

from fleetdeck import shellenv
from fleetdeck.config import Account

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shells")


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("FLEETDECK_HOME", str(h / ".config" / "fleetdeck"))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    return h


@pytest.fixture
def accounts(home):
    return [Account("claude", "claude"), Account("b", "claude", str(home / ".claude-b")),
            Account("tok", "claude", str(home / ".claude-t"), token_keychain="claude-account-t"),
            Account("chatgpt", "codex"), Account("gpt2", "codex", str(home / ".codex-2"))]


def shell_env(home, **extra):
    return {"HOME": str(home), "PATH": os.environ["PATH"],
            "FLEETDECK_HOME": os.environ["FLEETDECK_HOME"], **extra}


def run(shell, home, script, **extra):
    hook = shellenv.hook_file(shell)
    r = subprocess.run([shell, "-c", f". {hook}; {script}"], env=shell_env(home, **extra),
                       capture_output=True, text=True, timeout=20)
    return r.stdout.strip()


def test_env_file_never_contains_secrets_and_keeps_other_provider(home, accounts):
    by = {a.name: a for a in accounts}
    shellenv.select(by["tok"], accounts)
    shellenv.select(by["gpt2"], accounts)
    text = shellenv.env_file().read_text()
    assert "_fd_tok=claude-account-t" in text and "security find-generic-password" in text
    assert "find-generic-password -s claude-account-t -w" not in text.replace('"$_fd_tok"', "")
    assert "CODEX_HOME=" in text and ".codex-2" in text
    assert (shellenv.env_file().stat().st_mode & 0o777) == 0o600
    assert shellenv.read_selection() == {"claude": "tok", "codex": "gpt2"}
    shellenv.select(by["b"], accounts)  # switching Claude keeps the Codex choice
    assert shellenv.read_selection() == {"claude": "b", "codex": "gpt2"}


def test_install_is_idempotent_with_backup_and_uninstall(home):
    (home / ".zshrc").write_text("export EDITOR=vim\n")
    rc, backup = shellenv.install("zsh")
    assert rc == home / ".zshrc" and backup and backup.read_text() == "export EDITOR=vim\n"
    text = rc.read_text()
    assert text.startswith("export EDITOR=vim\n") and text.count(shellenv.BEGIN) == 1
    assert shellenv.install("zsh")[1] is None  # no second block, no second backup
    assert rc.read_text().count(shellenv.BEGIN) == 1
    assert shellenv.uninstall("zsh")
    assert rc.read_text() == "export EDITOR=vim\n"
    assert not shellenv.uninstall("zsh")


@pytest.mark.parametrize("shell", [s for s in ("zsh", "bash") if shutil.which(s)])
def test_open_terminal_switches_on_next_prompt_and_pinned_stays(home, accounts, shell):
    shellenv.install(shell)
    by = {a.name: a for a in accounts}
    shellenv.select(by["b"], accounts)
    shellenv.select(by["gpt2"], accounts)
    out = run(shell, home, 'echo "$CLAUDE_CONFIG_DIR|$CODEX_HOME"')
    assert out == f"{home}/.claude-b|{home}/.codex-2"
    # switch while the shell is open: the next prompt (the hook) picks it up
    selector = (f"{sys.executable} -c \"from fleetdeck import shellenv; "
                "from fleetdeck.config import Account; "
                "shellenv.select(Account('claude','claude'), [Account('claude','claude')])\"")
    out = run(shell, home, f'echo "a=$CLAUDE_CONFIG_DIR"; {selector}; _fleetdeck_sync; '
                           'echo "b=${CLAUDE_CONFIG_DIR:-default}"')
    assert out.splitlines() == [f"a={home}/.claude-b", "b=default"]
    # a shell started with its own CLAUDE_CONFIG_DIR (e.g. a "Claude B" profile) stays put
    shellenv.select(by["b"], accounts)
    assert run(shell, home, 'echo "$CLAUDE_CONFIG_DIR"', CLAUDE_CONFIG_DIR="/pinned") == "/pinned"


def test_cli_use_switches_and_saves(home, tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text(yaml.safe_dump({"accounts": [
        {"name": "claude", "provider": "claude"},
        {"name": "b", "provider": "claude", "home": str(home / ".claude-b")}]}))
    env = {**os.environ, "HOME": str(home)}
    r = subprocess.run([sys.executable, "-m", "fleetdeck", "--config", str(cfg), "use", "b"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "uses" in r.stdout and "shell-setup" in r.stdout  # hook not installed yet
    assert shellenv.read_selection()["claude"] == "b"
    assert yaml.safe_load(cfg.read_text())["active_account"] == "b"
    r = subprocess.run([sys.executable, "-m", "fleetdeck", "--config", str(cfg), "use"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert "claude → b" in r.stdout
    r = subprocess.run([sys.executable, "-m", "fleetdeck", "--config", str(cfg), "use", "nope"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2


async def test_switcher_switches_terminals_and_sets_up_hook(home, tmp_path, store):
    from fleetdeck.adapters.demo import DemoBackend, ensure_demo_workspace
    from fleetdeck.config import Settings
    from fleetdeck.services.fleet import Fleet, Member
    from fleetdeck.ui.app import CommandCenterApp

    ws = ensure_demo_workspace(tmp_path / "ws")
    a, b = Account("claude", "claude"), Account("b", "claude", str(home / ".claude-b"))
    fleet = Fleet([Member(a, DemoBackend(ws, seed=1)),
                   Member(b, DemoBackend(ws, seed=2, initial=[], interactive=False))])
    app = CommandCenterApp(Settings(refresh_interval=0.5), store, fleet,
                           config_path=tmp_path / "c.yaml", demo=False)
    async with app.run_test(size=(160, 44)) as pilot:
        for _ in range(3):
            await pilot.pause(0.3)
        await pilot.press("ctrl+a")
        await pilot.pause(0.5)
        await pilot.press("i")  # set up terminals
        await pilot.pause(0.5)
        assert app.screen.__class__.__name__ == "ConfirmModal"
        await pilot.press("y")
        await pilot.pause(0.5)
        assert shellenv.is_installed("zsh")
        await pilot.press("ctrl+a")
        await pilot.pause(0.5)
        await pilot.press("down", "enter")  # use "b"
        await pilot.pause(0.5)
        assert app.fleet.active_name == "b"
        assert shellenv.read_selection()["claude"] == "b"
        assert app._terminal_account("claude") == "b"


# ------------------------------------------------------- project-wise accounts
@pytest.mark.parametrize("shell", [s for s in ("zsh", "bash") if shutil.which(s)])
def test_project_folder_uses_its_account(home, accounts, shell):
    by = {a.name: a for a in accounts}
    api, web, nested = home / "code" / "api", home / "code" / "web", home / "code" / "api" / "svc"
    for d in (api, web, nested, home / "code" / "api-old"):
        d.mkdir(parents=True)
    shellenv.install(shell)
    projects = [(str(api), by["b"]), (str(nested), by["claude"]), (str(web), by["gpt2"])]
    shellenv.select(by["tok"], accounts, projects)  # global claude = token account

    def where(d):
        return run(shell, home, f'cd {d} && _fleetdeck_sync && '
                                'echo "${CLAUDE_CONFIG_DIR:-default}|${CODEX_HOME:-default}"')

    assert where(api) == f"{home}/.claude-b|default"
    assert where(api / "..") == f"{home}/.claude-t|default"  # outside: global choice
    assert where(nested) == "default|default"  # most specific project wins
    assert where(home / "code" / "api-old") == f"{home}/.claude-t|default"  # no prefix bleed
    assert where(web) == f"{home}/.claude-t|{home}/.codex-2"  # codex mapped separately
    # a pinned shell ignores project folders too
    out = run(shell, home, f'cd {api} && _fleetdeck_sync && echo "$CLAUDE_CONFIG_DIR"',
              CLAUDE_CONFIG_DIR="/pinned")
    assert out == "/pinned"


async def test_u_sets_project_account_everywhere(home, tmp_path, store):
    from fleetdeck.adapters.demo import DemoBackend, ensure_demo_workspace
    from fleetdeck.config import Settings
    from fleetdeck.services.fleet import Fleet, Member
    from fleetdeck.ui.app import CommandCenterApp

    ws = ensure_demo_workspace(tmp_path / "ws")
    for name, group, path in ws:
        store.add_project(name, path, group)
    a, b = Account("claude", "claude"), Account("b", "claude", str(home / ".claude-b"))
    fleet = Fleet([Member(a, DemoBackend(ws, seed=1)),
                   Member(b, DemoBackend(ws, seed=2, initial=[], interactive=False))])
    app = CommandCenterApp(Settings(refresh_interval=0.5), store, fleet,
                           config_path=tmp_path / "c.yaml", demo=False)
    async with app.run_test(size=(170, 44)) as pilot:
        for _ in range(3):
            await pilot.pause(0.3)
        await pilot.press("2")  # Projects view
        await pilot.pause(0.4)
        project = app.selected_project
        await pilot.press("u")
        await pilot.pause(0.4)
        assert app.screen.__class__.__name__ == "ProjectAccountPicker"
        await pilot.press("down", "down", "enter")  # follow / claude / -> b
        await pilot.pause(0.6)
        assert store.get_project(project.id).account == "b"
        env = shellenv.env_file().read_text()
        assert f"'{project.path}/'*)" in env or f"{project.path}/*)" in env
        # the new-agent form defaults to the project's account
        await pilot.press("1")
        await pilot.pause(0.3)
        app.focus_project(project.id)
        await pilot.pause(0.4)
        await pilot.press("n")
        await pilot.pause(0.4)
        assert app.screen.query_one("#account").value == "b"
        await pilot.press("escape")
        await pilot.pause(0.3)
        # sidebar shows the badge
        tree = app.query_one("#sidebar").tree
        labels = []
        def walk(n):
            for c in n.children:
                labels.append(str(c.label))
                walk(c)
        walk(tree.root)
        assert any(project.name in l and "◆b" in l for l in labels)
        # back to following the active account
        app.focus_project(project.id)
        await pilot.pause(0.3)
        await pilot.press("u")
        await pilot.pause(0.4)
        await pilot.press("up", "up", "enter")
        await pilot.pause(0.5)
        assert store.get_project(project.id).account is None
