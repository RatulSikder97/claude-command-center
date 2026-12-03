#!/usr/bin/env bash
# Publish the website: ./site/deploy.sh [ssh-host]
# Builds site/ into a temp dir (cache-busting css/js, filling in the CSP hash),
# copies it to the server and (re)starts the nginx container.
set -euo pipefail
HOST="${1:-${FLEETDECK_SITE_HOST:-contabo}}"
DEST="/opt/fleetdeck-site"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SITE="$ROOT/site"
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT

mkdir -p "$BUILD/public"
rsync -a --exclude deploy.sh --exclude compose.yaml --exclude nginx.conf --exclude headers.conf \
  "$SITE/" "$BUILD/public/"
cp "$ROOT/install.sh" "$BUILD/public/install.sh"
cp "$SITE/nginx.conf" "$SITE/compose.yaml" "$BUILD/"

# cache-bust EVERY asset URL with a hash of the whole site, so a deploy never
# serves stale or mis-typed copies from Cloudflare's edge cache
HASH="$(cd "$SITE" && find . -type f ! -name deploy.sh -print0 | sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -c1-10)"
python3 - "$BUILD/public" "$HASH" <<'PY'
import pathlib, re, sys
root, ver = pathlib.Path(sys.argv[1]), sys.argv[2]
asset = re.compile(r'(/(?:assets/[^"\s?#)]+|favicon\.svg|favicon\.ico|apple-touch-icon\.png|'
                   r'site\.webmanifest|icon-\d+\.png))(\?v=dev)?(?=["\s,#)])')
for name in ("index.html", "404.html", "site.webmanifest"):
    f = root / name
    f.write_text(asset.sub(lambda m: f"{m.group(1)}?v={ver}", f.read_text()))
css = root / "assets" / "site.css"
css.write_text(re.sub(r'url\("([^"?]+)"\)', lambda m: f'url("{m.group(1)}?v={ver}")', css.read_text()))
PY
# CSP: allow exactly the inline JSON-LD block, by hash
JSONLD_HASH="$(python3 - "$SITE/index.html" <<'PY'
import base64, hashlib, re, sys
html = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
print(base64.b64encode(hashlib.sha256(m.group(1).encode()).digest()).decode() if m else "")
PY
)"
sed "s#sha256-JSONLD#sha256-$JSONLD_HASH#" "$SITE/headers.conf" > "$BUILD/headers.conf"
chmod -R a+rX "$BUILD"

ssh "$HOST" "mkdir -p $DEST"
rsync -az --delete "$BUILD/" "$HOST:$DEST/"
ssh "$HOST" "cd $DEST && docker compose up -d --force-recreate --remove-orphans >/dev/null 2>&1 && sleep 1 && docker exec fleetdeck-site nginx -t 2>&1 | tail -1"
# (recreate, not reload: the config files are single-file bind mounts, and rsync swaps
#  their inode, so a reload would keep reading the old config)
echo "deployed to $HOST:$DEST (assets v=$HASH)"
