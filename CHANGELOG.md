# Changelog

## 0.3.0 — 2026-12-01

- **Multiple accounts:** connect several Claude Code logins (separate `CLAUDE_CONFIG_DIR`s, including `claude setup-token` logins via a Keychain item) and ChatGPT via Codex CLI. `Ctrl+A` (or clicking the header chip) switches the active account, which is the default for new agents. Projects and individual launches can choose an account. The sidebar has an Accounts filter and the agent list an Account column. `fleetdeck accounts --discover [--save]` finds existing logins.
- **Codex (ChatGPT) agents:** launch (`codex exec --json`, detached, logged), follow up in the same thread (`exec resume`), attach (`codex resume`), stop and read logs. Real token counts come from Codex's own events. Only the read-only and workspace-write sandboxes are used; bypass flags are refused.
- **Renamed to FleetDeck.** It now covers more than Claude Code: the package is `fleetdeck` (formerly `claude-command-center`), the command is `fleetdeck`, and the repo is github.com/RatulSikder97/fleetdeck (old links redirect). `claude-center` still works as an alias. Settings and history are copied automatically from `~/.config/claude-center` to `~/.config/fleetdeck` (the old folder is kept), and `CLAUDE_CENTER_HOME` is still honoured.
- **Terminal tab** (`Ctrl+T`): a real interactive shell (pty + VT emulation) in the selected agent's directory, or the project's when no agent is selected. There's one shell per directory, kept while the dashboard runs. Keys (Ctrl+C, Tab, arrows…) go to the shell; `Ctrl+]` returns to the agent list; shells are closed on quit.
- **Resizable panels:** drag the dividers between Projects, Agents and Details, or use `[` `]` (Details) and `{` `}` (Projects). Widths are saved in config.yaml and restored on start. The agent list always keeps at least 50 columns. `\` zooms Details to full width, which is handy for the terminal and logs.
- **Arrow-key navigation:** `←`/`→` move between Projects, Agents and Details. Inside Details they switch tabs, and `←` on the first tab goes back. Text fields and the terminal keep their arrow keys.
- **Visual refresh:** titled panels (live agent count, focused panel highlighted), header status chips, a two-line details header (status, task, agent · project · branch), tab icons, sectioned overview with a "what does this agent need" call to action, and empty states with key badges.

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
