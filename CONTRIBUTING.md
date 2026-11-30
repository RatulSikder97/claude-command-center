# Contributing

Thanks for helping! Issues and PRs are welcome.

## Setup

```bash
git clone https://github.com/RatulSikder97/fleetdeck
cd fleetdeck
uv venv -p 3.12 .venv && uv pip install --python .venv -e '.[dev]'
.venv/bin/pytest -q            # ~35 s, no Claude Code needed
.venv/bin/fleetdeck --demo # simulated agents
```

## Ground rules

1. **Only public `claude` CLI behaviour.** Verify a command or JSON field with
   `claude --help` or the docs before using it. Never read
   `~/.claude/jobs`, sockets or credentials.
2. **Never fabricate.** If the CLI doesn't report something (model, tokens,
   progress), show `—`.
3. **Never weaken permissions.** No bypass flags, no auto-approving prompts.
4. **Redact.** Anything rendered that can contain user data goes through
   `fleetdeck.redact.redact`.
5. **Tests.** Adapter changes need an integration test against
   `tests/fake_claude.py`. UI changes need a pilot test in `tests/test_ui.py`.

## Layout

| Path | What |
|---|---|
| `src/fleetdeck/adapters/` | `Backend` protocol, real CLI adapter, demo backend |
| `src/fleetdeck/services/` | monitor (polling), dispatcher (queues), notifier |
| `src/fleetdeck/ui/` | Textual app, widgets, views, modals, TCSS |
| `scripts/make_media.py` | regenerates `docs/images/*` from demo mode |

## Releasing

Bump `version` in `pyproject.toml` and `src/fleetdeck/__init__.py`,
update `CHANGELOG.md`, then tag `vX.Y.Z` and push. CI publishes to PyPI.
