"""Accounts: config, defaults, runtime env (Keychain token), discovery."""

import json
import stat
import sys

import pytest
import yaml

from fleetdeck.accounts import _TOKEN_CACHE, discover, probe, resolve_env
from fleetdeck.config import Account, Settings, save_settings


def test_accounts_config_parsing():
    s = Settings.from_dict({
        "active_account": "work",
        "accounts": [
            {"name": "personal"},
            {"name": "work", "provider": "claude", "home": "~/.claude-work",
             "token_keychain": "claude-account-work", "env": {"FOO": "1"}},
            {"name": "gpt", "provider": "codex", "home": "~/.codex-2"},
            {"name": "bad", "provider": "gemini"},
            {"name": "work"},
            {"provider": "claude"},
            {"name": "leaky", "env": {"ANTHROPIC_API_KEY": "sk-ant-xxx", "OK": "1"}},
        ],
    })
    names = [a.name for a in s.accounts]
    assert names == ["personal", "work", "gpt", "leaky"]
    work = s.account("work")
    assert work.env["CLAUDE_CONFIG_DIR"].endswith("/.claude-work") and "~" not in work.env[
        "CLAUDE_CONFIG_DIR"]
    assert work.env["FOO"] == "1" and work.token_keychain == "claude-account-work"
    assert s.account("gpt").env == {"CODEX_HOME": s.account("gpt").home}
    assert s.account("leaky").env == {"OK": "1"}  # secret dropped from env
    errs = " ".join(s.load_errors)
    assert "gemini" in errs or "provider" in errs
    assert "duplicate" in errs and "needs a name" in errs and "Keychain" in errs
    assert s.active().name == "work"


def test_default_accounts_follow_installed_clis():
    s = Settings()
    assert [a.name for a in s.effective_accounts(codex_available=False)] == ["claude"]
    both = s.effective_accounts(codex_available=True)
    assert [(a.name, a.provider) for a in both] == [("claude", "claude"), ("chatgpt", "codex")]
    assert s.active(both).name == "claude"  # first is active when unset
    s.active_account = "missing"
    assert s.active(both).name == "claude"


async def test_keychain_token_is_injected_but_never_saved(tmp_path):
    _TOKEN_CACHE.clear()
    calls = []

    async def fake_reader(service):
        calls.append(service)
        return "tok-123"

    acc = Account("b", "claude", str(tmp_path / ".claude-b"), token_keychain="claude-account-b")
    env = await resolve_env(acc, reader=fake_reader)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-123"
    assert env["CLAUDE_CONFIG_DIR"].endswith(".claude-b")
    await resolve_env(acc, reader=fake_reader)
    assert calls == ["claude-account-b"]  # cached in memory
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in acc.env  # static env has no secret

    s = Settings(accounts=[acc])
    path = save_settings(s, tmp_path / "c.yaml")
    text = path.read_text()
    assert "tok-123" not in text and "claude-account-b" in text
    assert yaml.safe_load(text)["accounts"][0]["token_keychain"] == "claude-account-b"
    _TOKEN_CACHE.clear()


async def test_codex_accounts_never_get_claude_token(tmp_path):
    _TOKEN_CACHE.clear()

    async def reader(service):
        return "tok"

    env = await resolve_env(Account("g", "codex", None, token_keychain="x"), reader=reader)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env


def _stub(path, body):
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


@pytest.fixture
def fake_clis(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    claude = _stub(bin_dir / "claude", '''
import json, os
d = os.environ.get("CLAUDE_CONFIG_DIR", "default")
logged = d == "default" or d.endswith("-work") or bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))
print(json.dumps({"loggedIn": logged, "authMethod": "claude.ai" if logged else "none",
                  "email": "me@example.invalid" if logged else None,
                  "subscriptionType": "max" if logged else None, "orgName": "Org"}))
''')
    codex = _stub(bin_dir / "codex", '''
import os
print("Logged in using ChatGPT" if not os.environ.get("CODEX_HOME") else "Not logged in")
''')
    return claude, codex


async def test_probe_and_discover(tmp_path, fake_clis):
    claude, codex = fake_clis
    home = tmp_path / "home"
    (home / ".claude-work").mkdir(parents=True)
    (home / ".claude-work" / ".claude.json").write_text("{}")
    (home / ".claude-b").mkdir()
    (home / ".claude-b" / ".claude.json").write_text("{}")
    (home / ".claude-tools").mkdir()  # no marker -> ignored
    (home / ".codex").mkdir()
    (home / ".codex" / "auth.json").write_text("{}")
    (home / ".codex-2").mkdir()
    (home / ".codex-2" / "config.toml").write_text("")

    found = await discover(home, claude_binary=claude, codex_binary=codex)
    by = {s.account.name: s for s in found}
    assert set(by) == {"claude", "work", "b", "chatgpt", "chatgpt-2"}
    assert by["claude"].logged_in and by["work"].logged_in
    assert by["work"].detail.startswith("Max")
    assert by["b"].logged_in is False and "token_keychain" in by["b"].detail
    assert by["chatgpt"].logged_in and by["chatgpt"].label == "ChatGPT"
    assert by["chatgpt-2"].logged_in is False

    st = await probe(Account("x", "claude", None), claude_binary="/nonexistent/claude")
    assert st.logged_in is None and "not installed" in st.error
