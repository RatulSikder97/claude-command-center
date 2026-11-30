# claude-command-center → **fleetdeck**

This project was renamed to **[FleetDeck](https://github.com/RatulSikder97/fleetdeck)**
(it now covers Claude Code *and* Codex/ChatGPT agents, across multiple accounts).

```bash
pipx install fleetdeck        # new installs
pipx upgrade claude-command-center   # existing installs: pulls in fleetdeck
```

This package contains no code. It depends on `fleetdeck` and keeps the
`claude-center` command working. Your settings move automatically from
`~/.config/claude-center` to `~/.config/fleetdeck`.
