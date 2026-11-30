---
title: "I built mission control for Claude Code agents (and open-sourced it)"
published: false
description: "claude-center is a terminal dashboard that runs, watches and steers Claude Code background agents across all your projects. Here's why I built it and what I learned."
tags: claude, ai, productivity, opensource
cover_image: https://raw.githubusercontent.com/RatulSikder97/claude-command-center/main/docs/images/cover-devto.png
canonical_url:
---

![claude-center dashboard](https://raw.githubusercontent.com/RatulSikder97/claude-command-center/main/docs/images/demo.gif)

**TL;DR:** `claude-center` is an open-source terminal dashboard for Claude Code. It shows every agent across all your projects in one place. It tells you which ones are waiting on *you*, lets you jump into any of them with one key, and queues up work so new agents start as others finish.
`pipx install claude-command-center` → [GitHub](https://github.com/RatulSikder97/claude-command-center)

---

## The problem: tab archaeology

My day looks like this: an API refactor running in one repo, a frontend feature in another, a data-pipeline fix in a third, plus something on a side project. Claude Code is great at all of them. Keeping track of all of them was not.

Every agent lived in its own terminal tab. The moments that mattered were invisible:

- an agent sitting on a **permission prompt** for 20 minutes because I was looking at a different tab
- an agent that **finished** and was waiting for its next instruction
- an agent that **failed** early, burning time until I noticed

Claude Code recently added background sessions: `claude --bg`, `claude agents`, `claude attach`. That gave me the primitives to fix this. What I wanted on top of them was a *command center*: a single screen showing every agent, every project, and who needs a human right now.

## What it looks like

![Dashboard with a permission request](https://raw.githubusercontent.com/RatulSikder97/claude-command-center/main/docs/images/dashboard.png)

The screen has five areas:

- **Header:** active agents, how many need you, queued tasks, dispatch state.
- **Projects (left):** pinned, office and personal groups, with live `●running ▲needs-you` counts per project.
- **Agents (centre):** status, project, task, branch, elapsed time and last activity. Agents that need attention sort to the top.
- **Details (right):** the task, a permission banner, live logs, changed files with +/− counts, and test results.
- **Activity (bottom):** a running feed of everything that happened, plus the shortcut bar.

The colours are fixed: 🟢 running, 🟡 waiting for input, 🟠 permission required, 🟣 planning, 🔵 done, 🔴 failed.

## The workflow

**1. Something needs you → you jump in.**
When an agent hits a permission prompt it turns orange, floats to the top, and you get a toast (and optionally a desktop notification). Press `Enter`: the dashboard suspends and you're inside the real Claude Code session. Answer the prompt, press `←`, and you're back on the dashboard.

**2. Peek without switching.**
`Space` previews an agent's live output in the side panel. `d` opens the full git diff of its working tree, and `x` runs the project's test command.

![Live logs](https://raw.githubusercontent.com/RatulSikder97/claude-command-center/main/docs/images/logs-panel.png)

**3. Queue work instead of babysitting it.**
Each project has a task queue with priorities and reusable prompt templates. A dispatcher starts agents as slots free up, capped at 4 concurrent by default, and you can pause it with `z`. If a second agent lands in a repo that already has one working, it automatically gets its **own git worktree**, so they don't trample each other's files.

![Task queues](https://raw.githubusercontent.com/RatulSikder97/claude-command-center/main/docs/images/tasks.png)

**4. Keep work and personal apart.**
Projects belong to environments. Point the office environment at a different `CLAUDE_CONFIG_DIR` and those agents run under a different account.

## Design decisions I care about

### It never lies to you
It's tempting to put progress bars and token counters on a dashboard like this. The CLI doesn't report those, so claude-center doesn't show them. Every status comes from fields `claude agents --json` actually returns (`state`, `status`, `waitingFor`). If something isn't known, the cell says `—`. The model column is only filled in for agents the dashboard launched itself, because only then does it know.

### It never approves anything for you
No `--dangerously-skip-permissions`, no bypass modes; the code refuses to build a command line containing them. Permission prompts are answered by you, inside Claude Code. The dashboard's job is to make sure you *notice* them.

### It's a thin layer over the public CLI
Every integration point is a documented `claude` command: `agents --json --all`, `--bg`, `attach`, `logs`, `stop`, `respawn`, `rm`. Before writing the adapter I checked each one against the real CLI, using `claude --bg --exec` jobs that run without a model and cost nothing. It never reads Claude Code's private files. Quitting the dashboard leaves your agents running, because they belong to Claude Code.

### Secrets don't leak onto your screen
Logs, diffs, errors and the activity history pass through a redactor. API keys, tokens, JWTs, private keys, `password=` values and credentials in URLs are masked before they're rendered or stored.

## Three things that surprised me

**`claude logs` isn't a log, it's a screen.** The output is a snapshot of the session's terminal, drawn with cursor positioning and carriage returns. Rendered naively it's escape-code soup. The fix was to replay it through a VT100 emulator ([pyte](https://github.com/selectel/pyte)) and render the resulting screen, with colours intact.

**Concurrency bugs hide in "simple" dispatchers.** A code review turned up a race: a manual "launch now" and the background poll could both pick up the same queued task and start it twice. The fix was an atomic `UPDATE … WHERE status='queued'` claim, so exactly one caller wins. A similar trap: SQLite reuses row ids, and `claude agents --all` keeps finished sessions listed by name. A new task could look "completed" before it even started. Session names now carry a random suffix.

**Workspace trust is a feature, not a bug.** `claude --bg` refuses to start in a directory you've never trusted. The dashboard surfaces that message instead of hiding it; run `claude` there once and you're set.

## Built with

- [Textual](https://textual.textualize.io/) + [Rich](https://github.com/Textualize/rich) for the UI (Catppuccin themes, command palette, mouse support)
- asyncio for non-blocking polling, SQLite for queues and history
- 78 tests: unit tests, integration tests against a fake `claude` binary that reproduces the real CLI's output formats, and headless UI tests driving the real app

## Try it

```bash
pipx install claude-command-center
claude-center --demo     # simulated agents, touches nothing real
claude-center            # your real agents
```

You need Claude Code 2.1+ and Python 3.12+. It runs on macOS and Linux.

What's next: richer task dependencies, per-project agent limits, and a compact mode for narrow terminals. If you run more than one Claude Code agent at a time, I'd love to hear what you'd want from this.

⭐ **If it's useful, a star on [GitHub](https://github.com/RatulSikder97/claude-command-center) really helps.** Issues and PRs are very welcome.

*claude-center is an independent community project, not affiliated with Anthropic.*
