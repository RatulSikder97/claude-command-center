# Security

claude-center runs locally and only calls the public `claude` CLI and `git`.
It never passes permission-bypass flags and never answers Claude Code's
permission prompts. Logs, diffs and errors are redacted before display.

Found a vulnerability? Please **don't open a public issue**. Use GitHub's
[private vulnerability reporting](../../security/advisories/new) instead.
