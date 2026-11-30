## What & why

## How it was tested
- [ ] `.venv/bin/pytest -q` passes
- [ ] Tried it in `claude-center --demo` (and against a real CLI if it touches the adapter)

## Checklist
- [ ] No new Claude Code CLI flags or JSON fields assumed without checking `claude --help` / docs
- [ ] Nothing bypasses Claude Code's permission prompts
- [ ] New UI text that can contain user data goes through `redact()`
