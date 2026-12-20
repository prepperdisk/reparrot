#!/usr/bin/env bash
# Install or upgrade Reparrot on a Prepper Disk (Raspberry Pi OS 64-bit, Bookworm), in on-device mode.
#
#   sudo ./install.sh [--image-key FILE] [--preload none|recent|all] [--yes]
#
# Expects PostgreSQL and Python 3 to be installed already (it checks). Needs internet while it runs, for
# Reparrot's Python libraries (pip) and the first catalog download. Safe to re-run: an upgrade
# replaces the code and keeps the database, downloaded manuals, owner uploads and this disk's identity.
#
#   Code      /library/www/html/reparrot        (served by the disk's nginx at http://<disk>/reparrot/)
#   Data      /library/reparrot-data            (manuals, owner uploads, device identity; not web-served)
#   Settings  /etc/reparrot/reparrot.env
#   Services  reparrot.service (the app), reparrot-sync.timer (daily catalog update)
set -euo pipefail

APP_DIR=/library/www/html/reparrot
DATA_DIR=/library/reparrot-data
PREFIX=/reparrot
PORT=5055
SERVER=https://www.reparrot.com
ENV_FILE=/etc/reparrot/reparrot.env
IMAGE_KEY=""
PRELOAD=""
ASSUME_YES=0
FORCE=0

usage() { sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do
  case "$1" in
    --image-key) IMAGE_KEY="$2"; shift 2 ;;
    --preload)   PRELOAD="$2"; shift 2 ;;
    --server)    SERVER="${2%/}"; shift 2 ;;
    --port)      PORT="$2"; shift 2 ;;
    --yes|-y)    ASSUME_YES=1; shift ;;
    --force)     FORCE=1; shift ;;      # install on an OS other than Pi OS Bookworm arm64
    -h|--help)   usage 0 ;;
    *) echo "Unknown option: $1"; usage 1 ;;
  esac
done
case "$PRELOAD" in ""|none|recent|all) ;; *) echo "--preload must be none, recent or all"; exit 1 ;; esac

PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33mWarning:\033[0m %s\n' "$*"; }
die()  { printf '\033[31mError:\033[0m %s\n' "$*" >&2; exit 1; }
# Run a command as the reparrot user with the settings file loaded (as the services see it)
as_reparrot() { runuser -u reparrot -- bash -c 'set -a; . "$0"; set +a; exec "$@"' "$ENV_FILE" "$@"; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo $0 $*"
[ -f "$PKG_DIR/app/api/index.py" ] || die "Run this from the unpacked package (app/ not found next to install.sh)"

# ---------- 1. Check the system ----------
step "Checking the system"
. /etc/os-release
ARCH="$(uname -m)"
echo "  ${PRETTY_NAME:-unknown OS} on $ARCH"
if [ "${VERSION_CODENAME:-}" != "bookworm" ] || [ "$ARCH" != "aarch64" ]; then
  [ "$FORCE" -eq 1 ] || die "Built for Raspberry Pi OS 64-bit (Bookworm, aarch64). Use --force to try anyway."
  warn "Not Pi OS Bookworm arm64; continuing because of --force."
fi
command -v nginx >/dev/null || die "nginx isn't installed. This installer adds Reparrot to the disk's existing nginx."
[ -d /library/www/html ] || die "/library/www/html doesn't exist; is this a Prepper Disk image?"

# ---------- 2. PostgreSQL and Python (already on the disk) ----------
step "Checking PostgreSQL and Python"
command -v curl >/dev/null || die "curl is missing (apt install curl)"
PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "python3 not found"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "Python 3.11 or newer is needed (found $("$PY" -V 2>&1))"
"$PY" -c 'import venv, ensurepip' 2>/dev/null || die "Python can't create virtualenvs; install python3-venv (apt install python3-venv)"
echo "  $("$PY" -V)"
id postgres >/dev/null 2>&1 && command -v psql >/dev/null || die "PostgreSQL not found (no postgres user or psql)"
systemctl is-active --quiet postgresql || systemctl start postgresql || die "PostgreSQL isn't running and wouldn't start"
runuser -u postgres -- psql -qtAc "SELECT 1" >/dev/null 2>&1 || die "Can't connect to PostgreSQL as the postgres user over the local socket"
EXT="$(runuser -u postgres -- psql -qtAc "SELECT count(*) FROM pg_available_extensions WHERE name IN ('pg_trgm', 'unaccent')")"
[ "$EXT" = 2 ] || die "PostgreSQL lacks the pg_trgm and unaccent extensions (they come with postgresql-contrib)"
echo "  $(runuser -u postgres -- psql -qtAc "SHOW server_version" | cut -d' ' -f1 | sed 's/^/PostgreSQL /')"

# ---------- 3. User and folders ----------
step "Creating the reparrot user and folders"
id reparrot >/dev/null 2>&1 || useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin reparrot
install -d -o reparrot -g reparrot -m 755 "$DATA_DIR" "$DATA_DIR/manuals"
install -d -o reparrot -g reparrot -m 700 "$DATA_DIR/device"
install -d -m 755 /etc/reparrot

# ---------- 4. Code ----------
step "Installing Reparrot to $APP_DIR"
VERSION="$(cat "$PKG_DIR/VERSION" 2>/dev/null || echo unknown)"
install -d -m 755 "$APP_DIR"
# Replace the code but keep the virtualenv, so upgrades don't re-download every Python package
find "$APP_DIR" -mindepth 1 -maxdepth 1 ! -name .venv -exec rm -rf {} +
cp -a "$PKG_DIR/app/." "$APP_DIR/"
chown -R root:root "$APP_DIR"
echo "  version $VERSION"

step "Setting up Python packages"
[ -x "$APP_DIR/.venv/bin/python" ] || "$PY" -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

# ---------- 5. Settings ----------
step "Writing settings ($ENV_FILE)"
if [ -n "$IMAGE_KEY" ]; then
  [ -s "$IMAGE_KEY" ] || die "Image key file not found or empty: $IMAGE_KEY"
  install -o reparrot -g reparrot -m 600 "$IMAGE_KEY" "$DATA_DIR/device/image.key"
  echo "  image key installed"
elif [ ! -s "$DATA_DIR/device/image.key" ]; then
  echo "  no image key (fine while the website's device access is off; add one later with --image-key)"
fi
if [ ! -f "$ENV_FILE" ]; then
  cat > "$ENV_FILE" <<EOF
# Reparrot on this disk. Read by reparrot.service and reparrot-sync.service.
REPARROT_MODE=device
DATABASE_URL=postgresql:///reparrot?host=/var/run/postgresql
REPARROT_STORAGE_DIR=$DATA_DIR/manuals
REPARROT_IDENTITY_DIR=$DATA_DIR/device
REPARROT_IMAGE_KEY_FILE=$DATA_DIR/device/image.key
REPARROT_SYNC_SERVER=$SERVER
REPARROT_FETCH_MISSING=true
REPARROT_UPLOADS=true
EOF
  echo "  created"
else
  echo "  kept existing settings"
fi
chown root:reparrot "$ENV_FILE"; chmod 640 "$ENV_FILE"

# ---------- 6. Database ----------
step "Setting up the database"
runuser -u postgres -- psql -qtAc "SELECT 1 FROM pg_roles WHERE rolname = 'reparrot'" | grep -q 1 \
  || runuser -u postgres -- psql -qc "CREATE ROLE reparrot LOGIN"
runuser -u postgres -- psql -qtAc "SELECT 1 FROM pg_database WHERE datname = 'reparrot'" | grep -q 1 \
  || runuser -u postgres -- createdb -O reparrot reparrot
# Extensions need a superuser; the rest of the schema is created by (and owned by) reparrot
runuser -u postgres -- psql -q -d reparrot -c "CREATE EXTENSION IF NOT EXISTS pg_trgm; CREATE EXTENSION IF NOT EXISTS unaccent;"
as_reparrot psql -q -v ON_ERROR_STOP=1 -d reparrot -f "$APP_DIR/db/schema.sql" 2>&1 | grep -v NOTICE || true
as_reparrot psql -qtAc "SELECT count(*) FROM category" -d reparrot >/dev/null || die "Database setup failed"

# ---------- 7. Services ----------
step "Installing services"
for unit in reparrot.service reparrot-sync.service reparrot-sync.timer; do
  sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@PORT@|$PORT|g" "$PKG_DIR/$unit" > "/etc/systemd/system/$unit"
done
systemctl daemon-reload
systemctl enable reparrot.service reparrot-sync.timer >/dev/null 2>&1
systemctl restart reparrot.service
systemctl start reparrot-sync.timer

# ---------- 8. nginx ----------
step "Adding Reparrot to nginx at $PREFIX/"
SNIPPET="$(sed -e "s|@PREFIX@|$PREFIX|g" -e "s|@PORT@|$PORT|g" "$PKG_DIR/nginx-reparrot.conf")"
MARK="# reparrot (added by Reparrot's install.sh)"
MODIFIED=""
nginx_ok() { nginx -t >/dev/null 2>&1; }
# Internet-in-a-Box style: conf.d files are included inside the server block and hold bare location
# blocks (no "server {" of their own). Then our location file goes there too.
iiab_style() {
  local f
  for f in /etc/nginx/conf.d/*.conf; do
    [ -f "$f" ] || continue
    grep -qE '^[[:space:]]*location[[:space:]]' "$f" && ! grep -qE '^[[:space:]]*server[[:space:]]*\{' "$f" && return 0
  done
  return 1
}
add_include() {   # otherwise: include a snippet in the server block whose root is /library/www/html
  install -d /etc/nginx/snippets
  printf '%s\n' "$SNIPPET" > /etc/nginx/snippets/reparrot.conf
  NGINX_FILE="$(grep -rlsE 'root[[:space:]]+/library/www/html/?[[:space:]]*;' /etc/nginx/sites-enabled /etc/nginx/conf.d /etc/nginx/nginx.conf | head -1 || true)"
  [ -n "$NGINX_FILE" ] || die "Couldn't find the nginx server block for /library/www/html. Add 'include snippets/reparrot.conf;' to it by hand."
  NGINX_FILE="$(readlink -f "$NGINX_FILE")"   # sites-enabled entries are usually symlinks
  if ! grep -q "$MARK" "$NGINX_FILE"; then
    cp -a "$NGINX_FILE" "$NGINX_FILE.before-reparrot"
    MODIFIED="$NGINX_FILE"
    # Our include goes right after the first "root /library/www/html;" line
    awk -v mark="$MARK" '!done && /root[ \t]+\/library\/www\/html\/?[ \t]*;/ {
        print; print "    " mark; print "    include snippets/reparrot.conf;"; done = 1; next } { print }' \
      "$NGINX_FILE.before-reparrot" > "$NGINX_FILE"
  fi
}
undo_nginx() {
  if [ -n "$MODIFIED" ]; then mv "$MODIFIED.before-reparrot" "$MODIFIED"; MODIFIED=""; fi
  rm -f /etc/nginx/conf.d/reparrot-nginx.conf
}
if iiab_style; then
  printf '%s\n' "$SNIPPET" > /etc/nginx/conf.d/reparrot-nginx.conf
  NGINX_FILE=/etc/nginx/conf.d/reparrot-nginx.conf
  if ! nginx_ok; then rm -f "$NGINX_FILE"; add_include; fi   # conf.d wasn't server-level after all
else
  add_include
fi
if nginx_ok; then
  systemctl reload nginx
  echo "  $NGINX_FILE"
else
  nginx -t || true
  undo_nginx
  die "nginx rejected the change (undone). See the message above."
fi

# ---------- 9. First catalog download ----------
step "Downloading the catalog from $SERVER"
for i in 1 2 3 4 5 6 7 8 9 10; do
  curl -fsS -o /dev/null "http://127.0.0.1:$PORT/api/health" && break; sleep 1
done
if systemctl start reparrot-sync.service; then
  journalctl -u reparrot-sync.service -n 3 --no-pager -o cat | sed 's/^/  /'
else
  warn "Catalog download failed (no internet?). It retries daily; or run: sudo systemctl start reparrot-sync.service"
  journalctl -u reparrot-sync.service -n 10 --no-pager -o cat | sed 's/^/  /'
fi

# ---------- 10. Pre-load manuals ----------
prefetch() { as_reparrot "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/prefetch.py" "$@"; }
if [ -z "$PRELOAD" ]; then
  if [ "$ASSUME_YES" -eq 1 ] || [ ! -t 0 ]; then
    PRELOAD=none
  else
    step "Pre-loading manuals"
    echo "  Free space: $(df -h --output=avail "$DATA_DIR" | tail -1 | tr -d ' ')"
    echo "  Manuals not pre-loaded are downloaded the first time someone opens them (when online)."
    echo "    1) none"
    echo "    2) recent: owner's manuals and quick references, 2015 on ($(prefetch --types owners_manual quick_start --from 2015 --dry-run 2>&1 | grep -o '~[0-9.]* [GMK]B' || echo '?'))"
    echo "    3) all: every manual ($(prefetch --dry-run 2>&1 | grep -o '~[0-9.]* [GMK]B' || echo '?'))"
    # 4) a curated list of the most popular manuals will go here
    read -r -p "  Choose 1-3 [1]: " ans
    case "$ans" in 2) PRELOAD=recent ;; 3) PRELOAD=all ;; *) PRELOAD=none ;; esac
  fi
fi
case "$PRELOAD" in
  recent) ARGS="--types owners_manual quick_start --from 2015" ;;
  all)    ARGS="" ;;
  *)      ARGS="-" ;;
esac
if [ "$ARGS" != "-" ]; then
  systemctl stop reparrot-prefetch.service 2>/dev/null || true
  systemctl reset-failed reparrot-prefetch.service 2>/dev/null || true
  # In the background: it can take hours. Interrupting is safe; re-running skips what's stored.
  systemd-run --quiet --unit=reparrot-prefetch --uid=reparrot --gid=reparrot -p EnvironmentFile="$ENV_FILE" \
    -p WorkingDirectory="$APP_DIR" "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/prefetch.py" $ARGS
  echo "  Pre-loading ($PRELOAD) in the background. Follow it with: journalctl -fu reparrot-prefetch"
fi

# ---------- Done ----------
step "Checking"
if curl -fsS "http://127.0.0.1$PREFIX/api/health" >/dev/null; then
  echo "  Reparrot is running: http://$(hostname -I 2>/dev/null | awk '{print $1}')$PREFIX/   (also http://$(hostname).local$PREFIX/)"
else
  warn "nginx isn't serving $PREFIX/ yet. Check: systemctl status reparrot; journalctl -u reparrot -n 50"
fi
cat <<EOF

  Status        sudo $APP_DIR/tools/status.sh
  App logs      journalctl -u reparrot -f
  Update now    sudo systemctl start reparrot-sync.service
  Settings      $ENV_FILE  (restart after editing: sudo systemctl restart reparrot)
  Uninstall     sudo $APP_DIR/tools/uninstall.sh   (--purge also deletes the database and manuals)
EOF
