# Changelog

## Unreleased

- **Website:** [fleetdeck.nexis.sh](https://fleetdeck.nexis.sh), with install instructions for every method (source in `site/`, deployed with `site/deploy.sh`).
- **One-line install:** `curl -fsSL https://fleetdeck.nexis.sh/install.sh | bash`. `install.sh` now installs the latest PyPI release when piped from the web, and the local source tree when run from a checkout.
- README: every install method with upgrade and uninstall commands, the account manager, and the `u` / `Ctrl+A` keys.

## 0.3.1 — 2026-12-01

- **Add account from the app** (`Ctrl+A` → Add account, or **+ add account** in the sidebar): choose Claude Code or Codex (ChatGPT) and a name. FleetDeck installs the CLI if it's missing (official installer, shown and confirmed first, no sudo), runs the CLI's own sign-in in your terminal with a separate config folder, verifies it, then saves and starts polling the account. No restart needed.
- In the account switcher: `l` signs an account in again, and `Del` removes it from FleetDeck (it stays signed in on disk).
- FleetDeck now starts even when Claude Code or Codex isn't installed, and tells you how to add it from inside the app.
- **Manage accounts from the sidebar:** Enter on an account (or a second click) opens its manager, with status, folder, login type, agents, projects, and actions: use as active, sign in again, sign out, show only its agents, remove. A new "⚙ manage accounts" row opens the full list, which also gains `o` (sign out).
- **Sign out (revoke a login):** runs the CLI's own `claude auth logout` / `codex logout` for that account's folder only, after confirming. It warns when it's your default login, and never inherits a stray `CLAUDE_CONFIG_DIR`. Token (Keychain) accounts are refused with instructions; FleetDeck never touches Keychain secrets.
- **Removing an account** resets the projects that used it to follow the active account, and updates terminal folders.
- **Fix:** an account added from the UI shows up in the sidebar right away.
- **Fix:** adding or removing an account while accounts were being checked or polled could crash that background task.
- **Fix:** the sidebar could ignore a click right after a refresh.
- **Fix: each project's Terminal tab now uses that project's own account.** Before, every project's terminal showed the last-chosen account. The terminal used the selected agent's account (and folder) instead of the picked project's, reused an already-open shell after the account changed, and could be overridden by the FleetDeck shell hook or a `CLAUDE_CONFIG_DIR` inherited from the parent. The embedded shell now gets an exact, pinned account environment, restarts when its project's account changes, and shows the account in its status bar (`◆ work`).
- **Fix:** the sidebar no longer briefly jumps to "All projects" on every refresh (which could also re-target the terminal).
- **Fix:** blank areas of the embedded terminal are no longer drawn underlined (seen in `claude`'s `/status` screen).
- **`Ctrl+A` follows what you're looking at:** with a project selected (sidebar or Projects view) it changes only that project's account, and the global default stays put. Press `g` in that picker for the global switcher. The header chip shows which applies (`◆ work · acme-web-console`).
- **Per-project accounts from the panel:** press `u` on a project (sidebar, Projects view, or one of its agents) to pick its account, or "follow the active account". Its agents launch on that account, the sidebar shows a badge, the Projects view has an Account column, and with terminal switching set up, `cd` into the project folder makes plain `claude` / `codex` use that account (the most specific folder wins; pinned shells stay put).
- **Switch your terminals' account:** after a one-time `fleetdeck shell-setup` (or `i` in the switcher), choosing an account also switches plain `claude` / `codex` in every open terminal from its next prompt. New `fleetdeck use [account]` does the same from any terminal. Shells started with their own `CLAUDE_CONFIG_DIR` / `CODEX_HOME` stay pinned. Tokens are never written to files. The in-app Terminal tab uses the selected agent's account.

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
