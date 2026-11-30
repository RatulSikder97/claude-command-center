#!/usr/bin/env bash
# Install claude-center as an isolated CLI tool.
# Prefers uv, falls back to pipx, then to a private venv in ~/.local/share.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_HOME="${CLAUDE_CENTER_HOME:-${XDG_CONFIG_HOME:-$HOME/.config}/claude-center}"

say() { printf '\033[1;35m◆\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

find_python() {
  for py in python3.13 python3.12 python3; do
    if command -v "$py" >/dev/null 2>&1 &&
       "$py" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
      echo "$py"; return 0
    fi
  done
  return 1
}

if command -v uv >/dev/null 2>&1; then
  say "Installing with uv tool…"
  uv tool install --force --python ">=3.12" "$HERE"
elif command -v pipx >/dev/null 2>&1; then
  PY="$(find_python)" || die "Python 3.12+ is required."
  say "Installing with pipx ($PY)…"
  pipx install --force --python "$PY" "$HERE"
else
  PY="$(find_python)" || die "Python 3.12+ is required (or install uv: https://docs.astral.sh/uv/)."
  VENV="${XDG_DATA_HOME:-$HOME/.local/share}/claude-center/venv"
  say "Installing into $VENV…"
  "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install --quiet --upgrade pip
  "$VENV/bin/pip" install --quiet "$HERE"
  mkdir -p "$HOME/.local/bin"
  ln -sf "$VENV/bin/claude-center" "$HOME/.local/bin/claude-center"
  case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) say "Add ~/.local/bin to your PATH." ;; esac
fi

mkdir -p "$CONFIG_HOME" && chmod 700 "$CONFIG_HOME"
if [ ! -f "$CONFIG_HOME/config.yaml" ]; then
  cp "$HERE/config.sample.yaml" "$CONFIG_HOME/config.yaml"
  chmod 600 "$CONFIG_HOME/config.yaml"
  say "Wrote $CONFIG_HOME/config.yaml"
fi

command -v claude >/dev/null 2>&1 || say "Claude Code CLI not found — try \`claude-center --demo\` meanwhile."
say "Done. Run: claude-center doctor   then   claude-center"
