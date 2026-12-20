"""Prepper Disk: keep the local catalog current from the web version ("phone home").

  python scripts/device_sync.py              register if needed, then update if a new snapshot exists
  python scripts/device_sync.py --status     show this disk's identity and catalog version
  python scripts/device_sync.py --register   (re-)register only

Run it at boot and daily (systemd timer or cron). Safe to run any time: an unchanged catalog costs one
small request, and an update replaces the catalog in a single transaction, so losing power mid-update
leaves the old catalog intact. Downloaded manuals are untouched (they're stored by URL).

Identity: on first run the disk makes its own ed25519 key pair and registers with the server, proving
it runs the official card image with the shared image key ([sync] image_key_file, never in git).
Everything lives in [sync] identity_dir (default data/device/), readable only by this user.
"""
import argparse
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

import psycopg
import requests
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _config  # noqa: E402
import _devices  # noqa: E402
import _sync  # noqa: E402

SOFTWARE = f"reparrot-disk/schema{_sync.SCHEMA_VERSION}"
TIMEOUT = 60


class SyncError(Exception):
    pass


# ---------- identity ----------
def _read_first(*paths: str) -> str:
    for p in paths:
        try:
            v = Path(p).read_text().strip().strip("\x00")
            if v:
                return v
        except OSError:
            pass
    return ""


def board_serial() -> str:
    """Raspberry Pi CPU serial (unique per board). Identifies the board; it isn't a secret."""
    v = _read_first("/sys/firmware/devicetree/base/serial-number")
    if v:
        return v
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.lower().startswith("serial"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


class Identity:
    def __init__(self, cfg):
        self.dir = cfg.identity_dir
        self.path = self.dir / "identity.json"
        self.data = json.loads(self.path.read_text()) if self.path.is_file() else {}

    def keypair(self) -> tuple[str, str]:
        if not self.data.get("private_key"):
            self.data["private_key"], self.data["public_key"] = _sync.generate_keypair()
            self.save()
        return self.data["private_key"], self.data["public_key"]

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)

    @property
    def token(self) -> str | None:
        return self.data.get("token")


def register(cfg, ident: Identity, http: requests.Session) -> None:
    if not cfg.image_key:
        raise SyncError("No image key: save it in the file named by [sync] image_key_file in config.toml "
                        "(default data/device/image.key), or set REPARROT_IMAGE_KEY")
    priv, pub = ident.keypair()
    serial, machine = board_serial(), _read_first("/etc/machine-id")
    r = http.get(f"{cfg.sync_server}/api/devices/challenge", timeout=TIMEOUT)
    if r.status_code == 404:
        raise SyncError("Server doesn't require registration (device access is off); nothing to do")
    r.raise_for_status()
    nonce = r.json()["nonce"]
    msg = _devices.register_message(pub, serial, machine, nonce)
    signature, _ = _sync.sign(priv, msg)
    body = {"public_key": pub, "board_serial": serial, "machine_id": machine, "software": SOFTWARE,
            "nonce": nonce, "image_key_id": _devices.image_key_id(cfg.image_key),
            "proof": _devices.image_proof(cfg.image_key, msg), "signature": signature}
    r = http.post(f"{cfg.sync_server}/api/devices/register", json=body, timeout=TIMEOUT)
    if r.status_code != 200:
        raise SyncError(f"Registration refused ({r.status_code}): {_error(r)}")
    res = r.json()
    ident.data.update(device_id=res["device_id"], token=res["token"], server=cfg.sync_server)
    ident.save()
    print(f"Registered with {cfg.sync_server} as device #{res['device_id']} ({res['status']})", file=sys.stderr)


def _error(r: requests.Response) -> str:
    try:
        return r.json().get("error", r.text[:200])
    except ValueError:
        return r.text[:200]


# ---------- applying a snapshot ----------
def current_state(conn) -> dict | None:
    try:
        row = conn.execute("SELECT version, sha256, schema_version, applied_at, source FROM sync_state").fetchone()
    except psycopg.errors.UndefinedTable:
        conn.rollback()
        raise SyncError("Local database is missing the sync tables; run db/schema.sql") from None
    return dict(zip(["version", "sha256", "schema_version", "applied_at", "source"], row)) if row else None


def verify_manifest(cfg, manifest: dict) -> None:
    if manifest.get("format") != _sync.FORMAT:
        raise SyncError("Not a Reparrot snapshot manifest")
    if int(manifest["schema_version"]) > _sync.SCHEMA_VERSION:
        raise SyncError(f"Snapshot needs schema {manifest['schema_version']}; this disk's software supports "
                        f"{_sync.SCHEMA_VERSION}. A software update is needed.")
    if cfg.snapshot_public_key:
        msg = _sync.signing_message(manifest["version"], manifest["sha256"], int(manifest["schema_version"]))
        if not manifest.get("signature") or not _sync.verify(cfg.snapshot_public_key, msg, manifest["signature"]):
            raise SyncError("Snapshot signature missing or invalid; refusing it")


def apply_snapshot(conn, data: bytes, manifest: dict, source: str) -> dict:
    """Replace the catalog tables with the snapshot's contents in one transaction."""
    if hashlib.sha256(data).hexdigest() != manifest["sha256"]:
        raise SyncError("Downloaded snapshot doesn't match its checksum")
    doc = json.loads(gzip.decompress(data))
    if doc.get("format") != _sync.FORMAT or doc.get("schema_version") != manifest["schema_version"]:
        raise SyncError("Snapshot contents don't match the manifest")

    with conn.transaction():
        coltypes = {}
        for t in _sync.TABLES:
            cols = conn.execute("""SELECT column_name, udt_name FROM information_schema.columns
                                   WHERE table_schema = 'public' AND table_name = %s""", (t,)).fetchall()
            coltypes[t] = dict(cols)
            missing = set(doc["tables"][t]["columns"]) - set(coltypes[t])
            if missing:
                raise SyncError(f"Local database lacks {t}.{', '.join(sorted(missing))}; run db/schema.sql")
        conn.execute("TRUNCATE " + ", ".join(_sync.TABLES) + " RESTART IDENTITY CASCADE")
        counts = {}
        for t in _sync.TABLES:  # parents first
            cols = doc["tables"][t]["columns"]
            is_json = [coltypes[t][c] in ("json", "jsonb") for c in cols]
            rows = [[Jsonb(v) if j and v is not None else v for v, j in zip(row, is_json)]
                    for row in doc["tables"][t]["rows"]]
            if rows:
                with conn.cursor() as cur:
                    cur.executemany(f"INSERT INTO {t} ({', '.join(cols)}) "  # noqa: S608 - fixed names
                                    f"VALUES ({', '.join(['%s'] * len(cols))})", rows)
            conn.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                         f"(SELECT coalesce(max(id), 0) + 1 FROM {t}), false)")
            counts[t] = len(rows)
        conn.execute("""INSERT INTO sync_state (id, version, sha256, schema_version, applied_at, source)
                        VALUES (true, %s, %s, %s, now(), %s)
                        ON CONFLICT (id) DO UPDATE SET version = EXCLUDED.version, sha256 = EXCLUDED.sha256,
                          schema_version = EXCLUDED.schema_version, applied_at = now(), source = EXCLUDED.source""",
                     (manifest["version"], manifest["sha256"], manifest["schema_version"], source))
    return counts


# ---------- online sync ----------
def sync(cfg, conn, http: requests.Session) -> str:
    ident = Identity(cfg)
    state = current_state(conn)
    for attempt in (1, 2):
        headers = {}
        if ident.token:
            headers["Authorization"] = f"Bearer {ident.token}"
        if state:
            headers["If-None-Match"] = f'"{state["sha256"]}"'
        r = http.get(f"{cfg.sync_server}/api/sync/manifest", headers=headers, timeout=TIMEOUT)
        if r.status_code in (401, 403) and attempt == 1:
            if r.status_code == 403 and "revoked" in _error(r):
                raise SyncError("This disk has been revoked by the server")
            register(cfg, ident, http)  # first run, or the token was lost/rotated
            continue
        break
    if r.status_code == 304:
        return f"Up to date ({state['version']})"
    if r.status_code == 429:
        raise SyncError(f"Server says too many requests; retry after {r.headers.get('Retry-After', '?')}s")
    if r.status_code != 200:
        raise SyncError(f"Manifest request failed ({r.status_code}): {_error(r)}")
    manifest = r.json()
    if state and manifest["sha256"] == state["sha256"]:
        return f"Up to date ({state['version']})"
    verify_manifest(cfg, manifest)
    r = http.get(cfg.sync_server + manifest["snapshot_url"], headers={k: v for k, v in headers.items()
                                                                     if k == "Authorization"}, timeout=TIMEOUT)
    if r.status_code != 200:
        raise SyncError(f"Snapshot download failed ({r.status_code}): {_error(r)}")
    counts = apply_snapshot(conn, r.content, manifest, cfg.sync_server)
    return (f"Updated {state['version'] if state else '(none)'} → {manifest['version']}: "
            + ", ".join(f"{n} {t}" for t, n in counts.items()))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--register", action="store_true")
    args = ap.parse_args()
    cfg = _config.load()
    if not cfg.device:
        print("Note: config mode is 'online'; this command is for Prepper Disks (mode = \"device\").",
              file=sys.stderr)
    http = requests.Session()
    http.headers["User-Agent"] = SOFTWARE
    try:
        with psycopg.connect(cfg.database_url) as conn:
            if args.status:
                ident, state = Identity(cfg), current_state(conn)
                print(json.dumps({"server": cfg.sync_server, "device_id": ident.data.get("device_id"),
                                  "registered": bool(ident.token), "image_key": bool(cfg.image_key),
                                  "board_serial": board_serial() or None,
                                  "requires_signed_snapshots": bool(cfg.snapshot_public_key),
                                  "catalog": state}, indent=2, default=str))
            elif args.register:
                register(cfg, Identity(cfg), http)
            else:
                print(sync(cfg, conn, http))
    except (SyncError, requests.RequestException) as e:
        print(f"Sync failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
