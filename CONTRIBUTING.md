# Contributing

Thanks for helping! Issues and PRs are welcome.

## Setup

```bash
git clone https://github.com/RatulSikder97/claude-command-center
cd claude-command-center
uv venv -p 3.12 .venv && uv pip install --python .venv -e '.[dev]'
.venv/bin/pytest -q            # ~35 s, no Claude Code needed
.venv/bin/claude-center --demo # simulated agents
```

## Ground rules

1. **Only public `claude` CLI behaviour.** Verify a command or JSON field with
   `claude --help` or the docs before using it. Never read
   `~/.claude/jobs`, sockets or credentials.
2. **Never fabricate.** If the CLI doesn't report something (model, tokens,
   progress), show `—`.
3. **Never weaken permissions.** No bypass flags, no auto-approving prompts.
4. **Redact.** Anything rendered that can contain user data goes through
   `claude_center.redact.redact`.
5. **Tests.** Adapter changes need an integration test against
   `tests/fake_claude.py`. UI changes need a pilot test in `tests/test_ui.py`.

## Layout

| Path | What |
|---|---|
| `src/claude_center/adapters/` | `Backend` protocol, real CLI adapter, demo backend |
| `src/claude_center/services/` | monitor (polling), dispatcher (queues), notifier |
| `src/claude_center/ui/` | Textual app, widgets, views, modals, TCSS |
| `scripts/make_media.py` | regenerates `docs/images/*` from demo mode |

## Releasing

Bump `version` in `pyproject.toml` and `src/claude_center/__init__.py`,
update `CHANGELOG.md`, then tag `vX.Y.Z` and push. CI publishes to PyPI.
