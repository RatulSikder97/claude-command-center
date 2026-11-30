# Changelog

## 0.1.1 — 2026-11-30

- **Fix:** quitting (`q`, `Ctrl+Q`, or clicking Quit) left the dashboard frozen instead of exiting. An internal attribute shadowed a Textual flag of the same name, which made the app drop its own exit message.
- Added regression tests that launch the real program in a terminal and require `q` / `Ctrl+Q` to exit cleanly and restore the terminal.

## 0.1.0 — 2026-11-30

First public release.

- Five-panel dashboard: header, project sidebar, agent table, details, activity feed
- Live status from `claude agents --json --all`: running, waiting, permission, planning, completed, failed, idle
- Launch, attach, logs (VT-rendered), diff, stop, respawn and remove for background agents
- Per-project task queues with priorities, templates, pause/resume, retry and a concurrency cap
- Git worktree isolation, per-environment `CLAUDE_CONFIG_DIR` (office / personal)
- Secret redaction, Catppuccin themes, rebindable keys, command palette
- `--demo` mode with simulated agents; `doctor`, `add-project` and `init-config` commands
