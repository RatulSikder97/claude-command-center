import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from fleetdeck.db import Store

HERE = Path(__file__).parent


@pytest.fixture(autouse=True)
def fast_stop_settle(monkeypatch):
    """The real settle delay (4 s) is for the live CLI; tests use the stub."""
    import fleetdeck.services.dispatcher as dmod
    monkeypatch.setattr(dmod, "STOP_SETTLE_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CENTER_HOME", raising=False)
    monkeypatch.setenv("FLEETDECK_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """Path to an executable stub `claude` plus helpers to seed/inspect it."""
    state = tmp_path / "fake_state.json"
    state.write_text(json.dumps({"sessions": []}))
    exe = tmp_path / "claude"
    exe.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_claude.py'} \"$@\"\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_CLAUDE_STATE", str(state))

    class Fake:
        path = str(exe)

        @staticmethod
        def seed(sessions):
            state.write_text(json.dumps({"sessions": sessions}))

        @staticmethod
        def sessions():
            return json.loads(state.read_text())["sessions"]

        @staticmethod
        def calls():
            p = Path(str(state) + ".calls")
            if not p.exists():
                return []
            return [json.loads(line) for line in p.read_text().splitlines()]

    return Fake()


@pytest.fixture
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, env=env)
    (repo / "a.txt").write_text("one\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True, env=env)
    return repo
