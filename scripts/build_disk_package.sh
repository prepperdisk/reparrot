#!/usr/bin/env bash
# Build the Prepper Disk install package: dist/reparrot-disk-<version>.tar.gz
# On the disk:  tar xzf reparrot-disk-*.tar.gz && cd reparrot-disk && sudo ./install.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="$(date -u +%Y.%m.%d)-$(git rev-parse --short HEAD 2>/dev/null || echo dev)"
git diff --quiet 2>/dev/null || VERSION="$VERSION-modified"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
PKG="$STAGE/reparrot-disk"
mkdir -p "$PKG/app/scripts" "$PKG/app/db" "$PKG/app/tools"
cp deploy/disk/install.sh deploy/disk/*.service deploy/disk/*.timer deploy/disk/nginx-reparrot.conf "$PKG/"
cp deploy/disk/tools/*.sh "$PKG/app/tools/"
cp -R api public "$PKG/app/"
cp scripts/device_sync.py scripts/prefetch.py "$PKG/app/scripts/"
cp db/schema.sql "$PKG/app/db/"
cp config.toml requirements.txt "$PKG/app/"
find "$PKG" -name __pycache__ -prune -exec rm -rf {} + ; find "$PKG" -name .DS_Store -delete
echo "$VERSION" > "$PKG/VERSION"; cp "$PKG/VERSION" "$PKG/app/VERSION"
cat > "$PKG/README.txt" <<TXT
Reparrot for Prepper Disks, version $VERSION

Install or upgrade (Raspberry Pi OS 64-bit Bookworm, with internet while it runs):

  tar xzf reparrot-disk-$VERSION.tar.gz
  cd reparrot-disk
  sudo ./install.sh                         # asks whether to pre-load manuals
  sudo ./install.sh --image-key image.key   # also install this card image's key (when device access is on)

Then open http://<disk>/reparrot/
TXT
mkdir -p dist
OUT="dist/reparrot-disk-$VERSION.tar.gz"
COPYFILE_DISABLE=1 tar -C "$STAGE" -czf "$OUT" reparrot-disk
echo "$OUT ($(du -h "$OUT" | cut -f1))"
