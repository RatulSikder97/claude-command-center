#!/usr/bin/env bash
# Publish the website to the server: ./site/deploy.sh [ssh-host]
# Copies index.html, install.sh and the screenshots, then (re)starts the container.
set -euo pipefail
HOST="${1:-${FLEETDECK_SITE_HOST:-contabo}}"
DEST="/opt/fleetdeck-site"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT

mkdir -p "$BUILD/public/assets"
cp "$ROOT/site/index.html" "$BUILD/public/"
cp "$ROOT/install.sh" "$BUILD/public/install.sh"
for f in demo.gif dashboard.png tasks.png terminal.png logs-panel.png accounts.png social-preview.png; do
  cp "$ROOT/docs/images/$f" "$BUILD/public/assets/"
done
cp "$ROOT/site/nginx.conf" "$ROOT/site/compose.yaml" "$BUILD/"
chmod -R a+rX "$BUILD"

ssh "$HOST" "mkdir -p $DEST"
rsync -az --delete "$BUILD/" "$HOST:$DEST/"
ssh "$HOST" "cd $DEST && docker compose up -d --remove-orphans && docker exec fleetdeck-site nginx -t 2>&1 | tail -1 && docker exec fleetdeck-site nginx -s reload"
echo "deployed to $HOST:$DEST"
