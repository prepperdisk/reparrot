#!/usr/bin/env bash
# Remove Reparrot from this disk. Keeps the database, manuals and settings unless --purge is given.
set -euo pipefail
APP_DIR=/library/www/html/reparrot
DATA_DIR=/library/reparrot-data
PURGE=0; [ "${1:-}" = "--purge" ] && PURGE=1
[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo $0 $*"; exit 1; }
if [ "$PURGE" -eq 1 ]; then
  read -r -p "Delete Reparrot's database, all downloaded manuals and owner uploads? Type yes: " ok
  [ "$ok" = yes ] || { echo "Cancelled."; exit 1; }
fi
systemctl disable --now reparrot.service reparrot-sync.timer 2>/dev/null || true
systemctl stop reparrot-sync.service reparrot-prefetch.service 2>/dev/null || true
rm -f /etc/systemd/system/reparrot.service /etc/systemd/system/reparrot-sync.service /etc/systemd/system/reparrot-sync.timer
systemctl daemon-reload
# nginx: remove our location file, or our include line
rm -f /etc/nginx/conf.d/reparrot-nginx.conf /etc/nginx/snippets/reparrot.conf
for f in $(grep -rls "# reparrot (added by Reparrot's install.sh)" /etc/nginx 2>/dev/null); do
  # drop our marker line and the include after it
  awk '/# reparrot \(added by Reparrot.s install.sh\)/ { skip = 2 } skip > 0 { skip--; next } { print }' "$f" > "$f.tmp" \
    && cat "$f.tmp" > "$f" && rm -f "$f.tmp"
done
nginx -t >/dev/null 2>&1 && systemctl reload nginx
rm -rf "$APP_DIR"
if [ "$PURGE" -eq 1 ]; then
  runuser -u postgres -- dropdb --if-exists reparrot
  runuser -u postgres -- psql -qc "DROP ROLE IF EXISTS reparrot"
  rm -rf "$DATA_DIR" /etc/reparrot
  userdel reparrot 2>/dev/null || true
  echo "Reparrot removed, including its data."
else
  echo "Reparrot removed. Kept: database 'reparrot', $DATA_DIR, /etc/reparrot (re-install picks them up)."
fi
