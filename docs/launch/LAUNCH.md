# Launch plan

Goal: real users and GitHub stars. Stars follow three things:

1. **A README that sells in five seconds.** The GIF is above the fold, with a one-line install and `--demo`.
2. **Concentrated launch-day traffic.** Show HN + Reddit + X on the same day pushes the repo onto GitHub Trending, and Trending brings the long tail.
3. **Showing up where Claude Code users already are.**

---

## Phase 0: before you post anything (about 1 hour)

- [ ] Push to `github.com/RatulSikder97/claude-command-center` (public).
- [ ] **About box:** "Mission control for Claude Code: run, watch and steer background agents across all your projects from one terminal."
- [ ] **Topics:** `claude` `claude-code` `ai-agents` `tui` `textual` `terminal` `developer-tools` `python` `cli` `anthropic`
- [ ] **Settings → Social preview:** upload `docs/images/social-preview.png`. This is the card shown on X, LinkedIn, Slack and Discord.
- [ ] **Publish to PyPI** so `pipx install claude-command-center` works. Without it the README's first command fails, and that kills conversion.
  - Do it once: on pypi.org, add a *pending trusted publisher* (owner `RatulSikder97`, repo `claude-command-center`, workflow `release.yml`, environment `pypi`).
  - Then `git tag v0.1.0 && git push --tags`.
- [ ] Create GitHub release **v0.1.0** with the CHANGELOG text and attach `demo.gif`.
- [ ] Enable **Discussions** (for questions) and **private vulnerability reporting**.
- [ ] Pin 2–3 `good first issue`s (ideas: compact layout for <100 cols, per-project concurrency limit, export task history to CSV). New contributors star what they touch.
- [ ] Test the install on a clean machine or container: `pipx install claude-command-center && claude-center --demo`.

## Phase 1: launch day (Tuesday–Thursday)

Post in this order within about two hours, starting **08:00–09:00 US Eastern** (18:00–19:00 Bangladesh time).

| # | Where | Why | Notes |
|---|---|---|---|
| 1 | **Hacker News: Show HN** | Biggest single star source for dev tools | Post the GitHub URL, not the blog. Write the first comment yourself (below). Answer every comment for the first 3 hours. Don't ask friends to upvote; HN detects voting rings. |
| 2 | **r/ClaudeAI** | The exact audience, and a very large one | Video/GIF post plus a text comment. Use the "Built with Claude" / showcase flair. |
| 3 | **r/ClaudeCode** | Power users running multiple agents | Same post, tailored first line |
| 4 | **X / Twitter thread** | Reach via the Claude Code dev community | Attach the GIF natively (don't link it). Tag `@AnthropicAI` and `@textualizeio`; Textual's team often reshares good Textual apps. |
| 5 | **LinkedIn** | Your professional network, plus the AI-engineering crowd | Native video/GIF, story format |
| 6 | **Claude Developers Discord** (Anthropic's official server) | Builders who'll actually try it | Showcase/projects channel only; read the rules |
| 7 | **Textual Discord** (`#show-and-tell`) | Textual community loves real apps | Mention you hit their screenshot/pilot APIs hard |

## Phase 2: days 2–7

| Where | Notes |
|---|---|
| **dev.to** (canonical) | Post `BLOG_POST.md` as-is; front matter and cover are set. Tags: `claude, ai, productivity, opensource`. |
| **Hashnode / Medium** | Cross-post with the canonical URL pointing at dev.to |
| **r/commandline** | Frame it as a TUI: lead with the GIF, mention Textual and keyboard-first |
| **r/Python** | Use the required "Showcase" post format (What it does / Target audience / Comparison) |
| **r/opensource**, **r/coolgithubprojects** | Short post + GIF |
| **r/vibecoding**, **r/ChatGPTCoding** | "How I run 4 coding agents in parallel without losing track" |
| **Newsletters** | Submit to PyCoder's Weekly, Python Weekly, Console.dev (devtools), TLDR (AI/dev), Changelog News. Each is one form. |
| **Awesome lists (PRs)** | `hesreallyhim/awesome-claude-code`, `rothgar/awesome-tuis`, `Textualize`'s awesome list, `agarrharr/awesome-cli-apps` |
| **Product Hunt** | Optional, about a week later once you have a few users and testimonials. Developer Tools category. |
| **YouTube / Loom** | 90-second screen recording with your voice. Embed it in the README later. |

## Phase 3: keep it alive

- Ship a visible improvement every week or two and post a short "v0.x: new thing" update with a GIF on X and r/ClaudeAI.
- Reply to every issue within a day. Early responsiveness turns users into contributors.
- When someone says "this is great", ask them to star it.
- Collect "what people want" from comments into public issues; it signals momentum.

Realistic expectations: a decent Show HN plus r/ClaudeAI typically brings in tens to a few hundred stars. Getting into the thousands takes Trending plus a few follow-up launches. Momentum compounds; a single post rarely does it alone.

---

## Copy to paste

### Show HN

**Title** (80 chars max):
```
Show HN: Claude Command Center – a TUI to run and watch Claude Code agents
```
**URL:** `https://github.com/RatulSikder97/claude-command-center`

**First comment:**
```
Hi HN, I run Claude Code agents in several repos at once, and the painful part
wasn't the agents, it was noticing when one of them needed me. An agent would sit
on a permission prompt for 20 minutes in a tab I wasn't looking at.

claude-center is a Textual TUI on top of Claude Code's background-session CLI
(claude --bg / agents --json / attach). It shows every agent across all
registered projects, sorts the ones waiting on you to the top, and Enter drops you
into the real session (← to come back). It also has per-project task queues with
a concurrency cap, and auto git-worktree isolation when two agents hit the same repo.

Some decisions I'd love feedback on:
- It only shows what the CLI reports: no fake progress bars or token counts.
- It never passes permission-bypass flags or answers prompts for you.
- `claude logs` turned out to be a terminal-screen snapshot (cursor addressing,
  not lines), so it's replayed through a VT emulator (pyte) to display it.

`pipx install claude-command-center && claude-center --demo` runs it with
simulated agents if you want to look before pointing it at real ones.
MIT licensed. Happy to answer anything.
```

### r/ClaudeAI / r/ClaudeCode

**Title:**
```
I built a "mission control" TUI for running multiple Claude Code agents across projects [open source]
```
**Body:**
```
If you run Claude Code in more than one repo at a time, you know the pain:
one agent is stuck on a permission prompt, one finished 10 minutes ago, one failed,
and you only find out by cycling through tabs.

claude-center is a terminal dashboard built on Claude Code's background sessions:

• every agent, every project, one screen. "Needs you" agents float to the top
• Enter attaches to the real session; ← returns to the dashboard
• Space previews live output; d shows the git diff; x runs tests
• per-project task queues with priorities + templates, max-concurrency cap
• auto git worktree when two agents work in the same repo
• separate office/personal accounts via CLAUDE_CONFIG_DIR
• never bypasses permission prompts, redacts secrets from logs

Uses your existing Claude Code login, no API key.
pipx install claude-command-center → claude-center --demo

GitHub: https://github.com/RatulSikder97/claude-command-center
Feedback very welcome. What would you want from a tool like this?
```

### r/Python (Showcase format)

```
What My Project Does
claude-center is a Textual TUI that monitors and controls Claude Code background
agents across many project directories: live status, attach, logs, diffs, task
queues with a concurrency cap, git-worktree isolation.

Target Audience
Developers who run several Claude Code agents in parallel. Production-ready for
local use; MIT licensed; macOS and Linux.

Comparison
Claude Code's built-in agent view lists sessions. claude-center adds a
multi-project layer: grouping and pinning, per-project queues and dispatch,
worktree isolation, per-environment accounts, test runs, secret redaction.

Some fun Python bits: a pyte VT emulator to render `claude logs` screen dumps,
an atomic SQLite claim to avoid double-dispatch races, and Textual pilot tests
that drive the full app headlessly against a fake `claude` binary.

https://github.com/RatulSikder97/claude-command-center
```

### X / Twitter thread

```
1/ I kept losing track of my Claude Code agents. One was stuck on a permission
prompt, one was done, one had failed, all in different tabs.

So I built mission control for them. Open source. 🧵
[attach demo.gif]

2/ claude-center shows every agent across every project in one terminal.
Agents that need you float to the top. Enter drops you into the real session;
← brings you back.
[attach dashboard.png]

3/ Queue work instead of babysitting it: per-project task queues, priorities,
prompt templates, a concurrency cap. A second agent in the same repo gets
its own git worktree automatically.
[attach tasks.png]

4/ Rules I held myself to:
• only show what the CLI actually reports
• never bypass permission prompts
• redact secrets from logs
• quitting never kills your agents

5/ Built with @textualizeio on top of Claude Code's background sessions
(@AnthropicAI). Uses your existing login.

pipx install claude-command-center
claude-center --demo

⭐ https://github.com/RatulSikder97/claude-command-center
```

### LinkedIn

```
I've been running Claude Code agents in parallel across several codebases,
and the bottleneck stopped being the AI. It became me noticing when an agent
needed a decision.

So I built Claude Command Center, an open-source terminal dashboard that:
→ shows every agent across every project on one screen
→ surfaces the ones waiting on a permission prompt or your input
→ lets you jump into any session with one key
→ queues tasks and runs them with a concurrency cap and git-worktree isolation

Two principles I didn't compromise on: it never fabricates progress, and it
never approves anything on your behalf.

It's MIT licensed. If you work with AI coding agents, I'd love your feedback 👇
https://github.com/RatulSikder97/claude-command-center

#AI #ClaudeCode #DeveloperTools #OpenSource #AIEngineering
```

---

## Assets

All images are in `docs/images/` and are regenerated by `scripts/make_media.py`.

| File | Use |
|---|---|
| `demo.gif` | README hero, X post 1, Reddit, LinkedIn |
| `social-preview.png` (1280×640) | GitHub social preview |
| `cover-devto.png` (1000×420) | dev.to / Hashnode cover |
| `dashboard.png`, `logs-panel.png`, `tasks.png`, `new-agent.png`, `palette.png`, `help.png`, `files.png`, `permission.png` | Blog body, thread, Product Hunt gallery |
