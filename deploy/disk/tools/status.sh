#!/usr/bin/env bash
# Reparrot on this disk: services, catalog version, stored manuals, recent errors.
ENV_FILE=/etc/reparrot/reparrot.env
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo $0"; exit 1; }
echo "Services:"
for u in reparrot.service reparrot-sync.timer reparrot-prefetch.service; do
  printf '  %-26s %s\n' "$u" "$(systemctl is-active "$u" 2>/dev/null)"
done
echo "Next catalog check: $(systemctl show reparrot-sync.timer -p NextElapseUSecRealtime --value 2>/dev/null)"
echo
runuser -u reparrot -- bash -c 'set -a; . "$0"; set +a; cd "$1" && exec .venv/bin/python scripts/device_sync.py --status' "$ENV_FILE" "$APP_DIR"
echo
. "$ENV_FILE"
echo "Stored manuals: $(find "$REPARROT_STORAGE_DIR" -name '*.pdf' -not -path '*/uploads/*' 2>/dev/null | wc -l) ($(du -sh "$REPARROT_STORAGE_DIR" 2>/dev/null | cut -f1))"
echo "Owner uploads:  $(find "$REPARROT_STORAGE_DIR/uploads" -name '*.pdf' 2>/dev/null | wc -l)"
echo "Free space:     $(df -h --output=avail "$REPARROT_STORAGE_DIR" | tail -1 | tr -d ' ')"
echo
echo "Recent errors:"
journalctl -u reparrot -u reparrot-sync -p warning -n 5 --no-pager -o short 2>/dev/null | sed 's/^/  /'
