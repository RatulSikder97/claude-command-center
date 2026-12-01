"""Add account from the UI: install the CLI if missing, run its own sign-in,
verify, then save and start polling. Uses stub CLIs (no real logins)."""

import stat
import sys

import pytest
import yaml

from fleetdeck import installer
from fleetdeck.adapters.claude_cli import ClaudeCLIBackend
from fleetdeck.config import Account, Settings
from fleetdeck.services.fleet import Fleet, Member
from fleetdeck.ui.app import CommandCenterApp

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX stubs")
SIZE = (180, 46)

CLAUDE_STUB = '''
import json, os, sys
home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.fake-claude-default")
marker = os.path.join(home, ".fake-login")
args = sys.argv[1:]
if args[:2] == ["auth", "login"]:
    if os.environ.get("FAKE_LOGIN_FAIL"):
        sys.exit(1)
    os.makedirs(home, exist_ok=True)
    open(marker, "w").write(" ".join(args[2:]))
    sys.exit(0)
if args[:2] == ["auth", "logout"]:
    if os.path.exists(marker):
        os.remove(marker)
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    ok = os.path.exists(marker)
    print(json.dumps({"loggedIn": ok, "email": "u@example.invalid" if ok else None,
                      "authMethod": "claude.ai" if ok else "none"}))
    sys.exit(0)
if args[:1] == ["agents"]:
    print("[]"); sys.exit(0)
if args[:1] == ["--version"]:
    print("2.1.333 (Claude Code)"); sys.exit(0)
sys.exit(2)
'''

CODEX_STUB = '''
import os, sys
home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.fake-codex-default")
auth = os.path.join(home, "auth.json")
args = sys.argv[1:]
if args[:2] == ["login", "status"]:
    print("Logged in using ChatGPT" if os.path.exists(auth) else "Not logged in"); sys.exit(0)
if args[:1] == ["logout"]:
    if os.path.exists(auth):
        os.remove(auth)
    sys.exit(0)
if args[:1] == ["login"]:
    if os.environ.get("FAKE_LOGIN_FAIL"):
        sys.exit(1)
    os.makedirs(home, exist_ok=True); open(auth, "w").write("{}"); sys.exit(0)
if args[:1] == ["--version"]:
    print("codex-cli 0.155.1"); sys.exit(0)
sys.exit(2)
'''


def _stub(path, body):
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


@pytest.fixture
def clis(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    return {"claude": _stub(bin_dir / "claude", CLAUDE_STUB),
            "codex": _stub(bin_dir / "codex", CODEX_STUB), "bin": bin_dir}


def make_app(tmp_path, store, clis, *, codex=True):
    s = Settings(refresh_interval=0.5, claude_binary=clis["claude"],
                 codex_binary=clis["codex"] if codex else str(tmp_path / "missing-codex"))
    claude = ClaudeCLIBackend(clis["claude"])
    fleet = Fleet([Member(Account("claude", "claude"), claude, {})])
    return CommandCenterApp(s, store, fleet, config_path=tmp_path / "c.yaml", demo=False)


async def wait_until(pilot, cond, timeout=10.0):
    for _ in range(int(timeout / 0.1)):
        if cond():
            return True
        await pilot.pause(0.1)
    return cond()


async def settle(pilot, n=3):
    for _ in range(n):
        await pilot.pause(0.3)


# --------------------------------------------------------------- pure parts
def test_install_plans_prefer_official_order():
    have = {"curl", "bash", "brew", "npm"}
    which = lambda n: f"/usr/bin/{n}" if n in have else None  # noqa: E731
    claude = installer.install_plans("claude", which)
    assert [p.method for p in claude] == ["native", "brew", "npm"]
    assert claude[0].display == "curl -fsSL https://claude.ai/install.sh | bash"
    assert claude[1].argv == ["brew", "install", "--cask", "claude-code"]
    codex = installer.install_plans("codex", which)
    assert [p.argv for p in codex] == [["npm", "install", "-g", "@openai/codex"],
                                       ["brew", "install", "--cask", "codex"]]
    assert installer.install_plans("codex", lambda n: None) == []
    assert all("sudo" not in " ".join(p.argv) for p in claude + codex)


def test_login_argv_and_names():
    assert installer.login_argv("claude", "claude", "console") == ["claude", "auth", "login",
                                                                    "--console"]
    assert installer.login_argv("codex", "codex", "device") == ["codex", "login",
                                                                 "--device-auth"]
    assert installer.validate_name("work", {"claude"}) is None
    assert installer.validate_name("claude", {"claude"})
    assert installer.validate_name("Bad Name!", set())
    assert installer.default_home("codex", "x").endswith("/.codex-x")


# ------------------------------------------------------------------ UI flow
async def test_add_codex_account_signs_in_saves_and_polls(tmp_path, store, clis):
    app = make_app(tmp_path, store, clis)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        app.action_add_account()
        await settle(pilot, 1)
        form = app.screen
        assert form.__class__.__name__ == "AddAccountForm"
        form.query_one("#provider").value = "codex"
        await settle(pilot, 1)
        form.query_one("#name").value = "gpt-work"
        await settle(pilot, 1)
        home = form.query_one("#home").value
        assert home.endswith("/.codex-gpt-work")
        await pilot.press("ctrl+s")
        await settle(pilot, 5)
        assert "gpt-work" in app.fleet.members
        assert app.fleet.members["gpt-work"].provider == "codex"
        assert app.account_status["gpt-work"].logged_in
        assert (tmp_path / "home" / ".codex-gpt-work" / "auth.json").exists()
        assert "account" in [k for k, _, _ in app.query_one("#agents")._cols]
    saved = yaml.safe_load((tmp_path / "c.yaml").read_text())
    names = [a["name"] for a in saved["accounts"]]
    assert names == ["claude", "gpt-work"]
    assert saved["accounts"][1]["home"].endswith(".codex-gpt-work")


async def test_failed_sign_in_saves_nothing(tmp_path, store, clis, monkeypatch):
    monkeypatch.setenv("FAKE_LOGIN_FAIL", "1")
    app = make_app(tmp_path, store, clis)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        app.action_add_account()
        await settle(pilot, 1)
        app.screen.query_one("#name").value = "work"
        await pilot.press("ctrl+s")
        await settle(pilot, 5)
        assert "work" not in app.fleet.members
    assert not (tmp_path / "c.yaml").exists() or "work" not in (tmp_path / "c.yaml").read_text()


async def test_missing_cli_is_installed_after_confirmation(tmp_path, store, clis, monkeypatch):
    # an "installer" that drops the codex stub into place, like npm would
    target = tmp_path / "npm-bin" / "codex"
    script = tmp_path / "fake_npm_install.py"
    script.write_text(f"import shutil, os\nos.makedirs({str(target.parent)!r}, exist_ok=True)\n"
                      f"shutil.copy({clis['codex']!r}, {str(target)!r})\n"
                      f"os.chmod({str(target)!r}, 0o755)\n")
    plan = installer.InstallPlan("codex", "npm", [sys.executable, str(script)])
    monkeypatch.setattr(installer, "install_plans",
                        lambda p, which=None: [plan] if p == "codex" else [])
    real_find = installer.find_binary
    monkeypatch.setattr(installer, "find_binary",
                        lambda p, c, which=None: str(target) if p == "codex" and target.exists()
                        else (None if p == "codex" else real_find(p, c)))
    app = make_app(tmp_path, store, clis, codex=False)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        app.action_add_account()
        await settle(pilot, 1)
        form = app.screen
        form.query_one("#provider").value = "codex"
        await settle(pilot, 1)
        assert "isn't installed" in str(form.query_one("#install-note").render())
        form.query_one("#name").value = "gpt"
        await pilot.press("ctrl+s")
        await settle(pilot, 1)
        assert app.screen.__class__.__name__ == "ConfirmModal"  # asks before installing
        await pilot.press("y")
        await settle(pilot, 6)
        assert target.exists() and app.settings.codex_binary == str(target)
        assert "gpt" in app.fleet.members and app.account_status["gpt"].logged_in


async def test_switcher_sign_in_and_remove(tmp_path, store, clis):
    app = make_app(tmp_path, store, clis)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        # register a second, signed-out account directly
        acc = Account("b", "claude", str(tmp_path / "home" / ".claude-b"))
        app._register_account(acc, acc.env)
        await settle(pilot, 1)
        await pilot.press("ctrl+a")
        await settle(pilot, 1)
        await pilot.press("down", "l")  # sign in to "b"
        await settle(pilot, 5)
        assert app.account_status["b"].logged_in
        assert (tmp_path / "home" / ".claude-b" / ".fake-login").read_text() == "--claudeai"
        await pilot.press("ctrl+a")
        await settle(pilot, 1)
        await pilot.press("down", "delete")
        await settle(pilot, 1)
        await pilot.press("y")
        await settle(pilot, 2)
        assert "b" not in app.fleet.members
    saved = yaml.safe_load((tmp_path / "c.yaml").read_text())
    assert [a["name"] for a in saved["accounts"]] == ["claude"]


# ------------------------------------------------------------ manage accounts
def _signed_in(home):
    home.mkdir(parents=True, exist_ok=True)
    (home / ".fake-login").write_text("--claudeai")
    return str(home)


async def test_sidebar_account_manager_signs_out_only_that_account(tmp_path, store, clis,
                                                                   monkeypatch):
    from fleetdeck.ui.widgets.sidebar import Scope
    h = tmp_path / "home"
    default_home = h / ".fake-claude-default"
    _signed_in(default_home)
    leak = tmp_path / "leaked"  # a CLAUDE_CONFIG_DIR inherited from the parent shell
    _signed_in(leak)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(leak))
    app = make_app(tmp_path, store, clis)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        acc = Account("b", "claude", _signed_in(h / ".claude-b"))
        app._register_account(acc, acc.env)
        await settle(pilot, 2)
        sidebar = app.query_one("#sidebar")
        sidebar.select_scope(Scope("account", account="b"))
        sidebar.tree.focus()
        await settle(pilot, 2)
        await pilot.press("enter")  # Enter on an account opens its manager
        await settle(pilot, 1)
        assert app.screen.__class__.__name__ == "AccountManager"
        await pilot.press("o")
        await settle(pilot, 1)
        assert app.screen.__class__.__name__ == "ConfirmModal"
        await pilot.press("y")
        assert await wait_until(pilot, lambda: getattr(app.account_status.get("b"),
                                                        "logged_in", None) is False)
        assert not (h / ".claude-b" / ".fake-login").exists()
        assert app.account_status["b"].logged_in is False
        assert (default_home / ".fake-login").exists()  # other accounts untouched
        # signing out the DEFAULT-location account ignores an inherited CLAUDE_CONFIG_DIR
        app._logout_account("claude")
        await settle(pilot, 1)
        assert app.screen.__class__.__name__ == "ConfirmModal"
        await pilot.press("y")
        assert await wait_until(pilot, lambda: not (default_home / ".fake-login").exists())
        await settle(pilot, 2)
        assert (leak / ".fake-login").exists()
        # the manager now offers "Sign in" instead of "Sign out"
        app._manage_account("b")
        await settle(pilot, 1)
        actions = app.screen._actions
        assert "login" in actions and "logout" not in actions and "activate" not in actions


async def test_single_click_on_account_only_filters(tmp_path, store, clis):
    app = make_app(tmp_path, store, clis)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        acc = Account("b", "claude", str(tmp_path / "home" / ".claude-b"))
        app._register_account(acc, acc.env)
        await settle(pilot, 2)
        tree = app.query_one("#sidebar").tree
        node = next(n for n in tree._tree_nodes.values()
                    if getattr(n.data, "kind", "") == "account" and n.data.account == "b")
        await pilot.click(tree, offset=(6, node.line - tree.scroll_offset.y))
        await settle(pilot, 1)
        assert app.scope.kind == "account" and app.scope.account == "b"
        assert app.screen.__class__.__name__ != "AccountManager"  # first click: filter
        await pilot.pause(0.4)
        await pilot.click(tree, offset=(6, node.line - tree.scroll_offset.y))
        await settle(pilot, 1)
        assert app.screen.__class__.__name__ == "AccountManager"  # again: manage


async def test_token_account_sign_out_is_refused_and_remove_resets_projects(tmp_path, store,
                                                                           clis):
    ws = tmp_path / "proj"
    ws.mkdir()
    pid = store.add_project("proj", str(ws), "office").id
    app = make_app(tmp_path, store, clis)
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        tok = Account("t", "claude", str(tmp_path / "home" / ".claude-t"),
                      token_keychain="claude-account-t")
        app._register_account(tok, {})
        store.update_project(pid, account="t")
        await settle(pilot, 1)
        app._logout_account("t")
        await settle(pilot, 1)
        assert app.screen.__class__.__name__ != "ConfirmModal"  # nothing to run
        app._manage_account("t")
        await settle(pilot, 1)
        await pilot.press("delete")
        await settle(pilot, 1)
        await pilot.press("y")
        await settle(pilot, 2)
        assert "t" not in app.fleet.members
        assert store.get_project(pid).account is None
