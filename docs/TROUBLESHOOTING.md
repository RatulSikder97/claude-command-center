# Troubleshooting

Start with `fleetdeck doctor`. It checks Python, git, the CLI and the
JSON listing for every configured environment, and the database.

### "Claude Code CLI 'claude' not found"
Claude Code isn't on the `PATH` the dashboard sees. Set an absolute path:
```yaml
claude_binary: /Users/you/.local/bin/claude
```

### Header shows "CLI unreachable"
`claude agents --json --all` failed or timed out. The exact error is in the
activity feed. Run it yourself:
```bash
claude agents --json --all
```
If the call is slow on a loaded machine, raise `command_timeout`.

### Launch fails with "Workspace not trusted"
Claude Code refuses background sessions in directories you haven't trusted.
Run `claude` once in that project, accept the trust prompt, then retry the
task (`y` in the Tasks view).

### An agent shows "Waiting for input" / "Permission required" forever
That's correct. Claude Code is waiting for you, and the dashboard will
**never** approve on your behalf. Select it and press `Enter` to attach,
answer the prompt, then press `←` on an empty prompt (or `Ctrl+Z`) to return.

### I can't attach / stop / view logs for a session
Only **background** sessions (those with a short `id`) can be controlled by
id. Interactive sessions running in another terminal are listed for
visibility only.

### Logs say "Couldn't read logs … control.sock"
The session's process has exited, so `claude logs` has nothing live to read.
Use `claude --resume <sessionId>` (shown in the details panel) to reopen the
conversation, or press `r` to respawn it.

### Tasks stay "queued"
- Dispatch is paused: the header says `dispatch paused`. Press `z`.
- You're at capacity: active background sessions ≥ `max_concurrent_agents`.
  Sessions you started outside the dashboard count too.
- The project directory no longer exists. The task fails with
  "project path missing".

### A task went "failed: session no longer listed"
The session disappeared from `claude agents --json --all` (for example it was
removed with `claude rm`) more than 45 s after launch. Retry it with `y`.

### Two agents edited the same files
Set `worktree_isolation: always`, or tick *Isolate in git worktree* when
launching, or enable *Always isolate* on the project (`e` in Projects).
Worktrees are created by Claude Code (`--worktree`) and removed by
`claude rm` when that is safe.

### Ctrl+1 … Ctrl+5 do nothing
Most terminals don't send distinct codes for Ctrl+digit. Use the plain digit
keys `1`–`5`, which are bound by default, or rebind under `keybindings:`.

### Colours look wrong
Use a true-colour terminal (iTerm2, WezTerm, Kitty, Ghostty, recent
Terminal.app). Inside tmux, add `set -g default-terminal "tmux-256color"` and
`set -as terminal-features ",*:RGB"`.

### Desktop notifications don't appear
macOS uses `osascript`: allow notifications for your terminal app in System
Settings → Notifications. Linux needs `notify-send`. Enable them with
`notifications.desktop: true`.

### Reset everything
```bash
rm -rf ~/.config/fleetdeck   # projects, tasks, history, settings
```
This doesn't touch Claude Code's own data or any running agents.

### A second Claude account shows "not signed in"
If you signed it in with `claude setup-token` (a long-lived token rather than a
stored login), store the token in the Keychain and point the account at it:
```bash
security add-generic-password -s claude-account-b -a "$USER" -w '<token>'
```
```yaml
accounts:
  - {name: b, provider: claude, home: ~/.claude-b, token_keychain: claude-account-b}
```
FleetDeck reads the item only at runtime and never stores the token.

### Codex agents
- Only runs started from FleetDeck appear; Codex has no machine-readable session list.
- `codex exec` waits for stdin when it isn't closed; FleetDeck always closes it.
  If you script Codex yourself, use `< /dev/null`.
- Codex can't ask for approval in non-interactive mode. Plan mode runs it
  read-only; other modes use `workspace-write`. Full access is never used.
- Warnings like "Skill descriptions were shortened" or MCP auth errors come from
  your own Codex config and don't stop the run.
