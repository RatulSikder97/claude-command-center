# Roadmap

Ideas are ranked by how much they help someone running several Claude Code agents.
Every feature has to use public `claude` CLI behaviour that has been verified
against the real CLI, or need no CLI support at all.

## 0.2 (released)

- [x] **Follow-up prompts** (`m`): continue a finished session with a new instruction
- [x] **Task chains**: run B after A completes, and cancel B if A fails
- [x] **Adaptive polling**: slower polling when the terminal is unfocused or idle

## Next

- [ ] **Review & PR**: for a finished worktree agent, diff its branch against the base and open a PR with `gh pr create`, always after confirmation and never merging
- [ ] **Agent timeline**: state history per agent (how long it waited on each prompt)
- [ ] **Compact layout** for terminals under 100 columns ([#1](https://github.com/RatulSikder97/claude-command-center/issues/1), good first issue)
- [ ] **Per-project concurrency limit** ([#2](https://github.com/RatulSikder97/claude-command-center/issues/2), good first issue)
- [ ] **Task history export** ([#3](https://github.com/RatulSikder97/claude-command-center/issues/3), good first issue)
- [ ] **Homebrew tap**: `brew install claude-center`

## Not planned (and why)

- **Token or cost counters, progress bars:** the CLI doesn't report them in a structured way, and the dashboard doesn't guess.
- **Auto-approving permission prompts:** never. The dashboard's job is to make sure you notice them.

Have an idea? Open an issue or start a Discussion.
