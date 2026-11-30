# Changelog

## 0.2.0 — 2026-11-30

- **Follow-ups** (`m`): send a new prompt to a finished agent without attaching. The live session is stopped, the dispatcher waits until Claude Code has released it, then it's resumed in place with `claude --bg --resume`. Follow-ups for a busy agent wait in the queue. If Claude Code forks a copy anyway, it's reported.
- **Task chains:** "Run after" on new tasks. A dependent starts only once its prerequisite completes, and is cancelled if the prerequisite fails or is cancelled.
- **Adaptive polling:** 2 s while you're watching and something is active; `idle_refresh_interval` (10 s) while the terminal is unfocused or nothing is running or queued; an immediate refresh on focus.
- Database schema v2, migrated automatically from v0.1.0.
- Session matching ignores runs that started before the current attempt was claimed, so a previous turn's "done" state can't complete a new task.
- **Responsive agent table:** shows as many columns as fit, in priority order, and gives spare width to names and tasks. The details panel scales with the window. No more columns cut off behind a horizontal scrollbar.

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
