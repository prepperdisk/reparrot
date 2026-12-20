"""Catalog snapshots: how Prepper Disks (device mode) update their local database from the web.

The web version (online mode) builds a snapshot of the catalog tables, stores it in sync_snapshot,
and serves it from /api/sync/*. A disk compares the manifest's version with its own, downloads
the snapshot when it changed, checks the SHA-256 (and the signature, when configured), and
replaces its catalog in one transaction.

Snapshot file: gzipped JSON, deterministic (same data -> same bytes -> same sha256):
  {"format": "reparrot-snapshot", "format_version": 1, "schema_version": N,
   "tables": {"category": {"columns": [...], "rows": [[...], ...]}, ...}}
Tables are listed parents-first, so they can be loaded in order.
"""
import base64
import datetime as dt
import decimal
import gzip
import hashlib
import io
import json
import uuid

FORMAT = "reparrot-snapshot"
FORMAT_VERSION = 1
SCHEMA_VERSION = 4  # bump with any catalog change in db/schema.sql
TABLES = ["category", "manufacturer", "product_model", "product_variant", "resource"]  # parents first
KEEP_SNAPSHOTS = 14
_LOCK_ID = 0x5EED5  # pg advisory lock so two builders (cron + import) don't race

MANIFEST_COLS = "version, sha256, schema_version, size_bytes, counts, signature, key_id, created_at"


# ---------- building ----------
def _jsonable(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


def build_payload(conn) -> tuple[bytes, dict]:
    """Serialize the catalog tables to deterministic gzipped JSON. Returns (bytes, row counts)."""
    tables = {}
    for t in TABLES:
        cur = conn.execute(f"SELECT * FROM {t} ORDER BY id")  # noqa: S608 - fixed table names
        cols = [d.name for d in cur.description]
        tables[t] = {"columns": cols, "rows": [[_jsonable(v) for v in row] for row in cur]}
    doc = {"format": FORMAT, "format_version": FORMAT_VERSION, "schema_version": SCHEMA_VERSION,
           "tables": tables}
    raw = json.dumps(doc, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, compresslevel=9) as gz:  # mtime=0: deterministic
        gz.write(raw)
    return buf.getvalue(), {t: len(tables[t]["rows"]) for t in TABLES}


def build_snapshot(conn, signing_key: str | None = None, force: bool = False) -> dict:
    """Build and store a snapshot unless the catalog is unchanged since the latest one.

    Returns {"created": bool, "manifest": {...}}. The caller's connection is committed.
    """
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_ID,))
    data, counts = build_payload(conn)
    sha = hashlib.sha256(data).hexdigest()
    latest = conn.execute(f"SELECT {MANIFEST_COLS} FROM sync_snapshot ORDER BY id DESC LIMIT 1").fetchone()
    if latest and _row(latest)["sha256"] == sha and not force:
        conn.commit()
        return {"created": False, "manifest": manifest_from_row(_row(latest))}

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    latest_at = _row(latest)["created_at"].astimezone(dt.timezone.utc) if latest else None
    if latest_at and now <= latest_at:  # rebuilt within the same second: keep versions unique and ordered
        now = latest_at + dt.timedelta(seconds=1)
    version = f"{now:%Y%m%dT%H%M%SZ}-{sha[:8]}"
    signature = key_id = None
    if signing_key:
        signature, key_id = sign(signing_key, signing_message(version, sha, SCHEMA_VERSION))
    conn.execute(
        """INSERT INTO sync_snapshot (version, sha256, schema_version, size_bytes, counts, signature,
                                      key_id, created_at, data)
           VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)""",
        (version, sha, SCHEMA_VERSION, len(data), json.dumps(counts), signature, key_id, now, data))
    conn.execute("""DELETE FROM sync_snapshot WHERE id NOT IN
                    (SELECT id FROM sync_snapshot ORDER BY id DESC LIMIT %s)""", (KEEP_SNAPSHOTS,))
    row = conn.execute(f"SELECT {MANIFEST_COLS} FROM sync_snapshot WHERE version = %s", (version,)).fetchone()
    conn.commit()
    return {"created": True, "manifest": manifest_from_row(_row(row))}


def _row(r) -> dict:
    """Accept dict rows or tuple rows."""
    if isinstance(r, dict):
        return r
    return dict(zip([c.strip() for c in MANIFEST_COLS.split(",")], r))


def manifest_from_row(r: dict) -> dict:
    created = r["created_at"]
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "schema_version": r["schema_version"],
        "version": r["version"],
        "created_at": (created.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
                       if hasattr(created, "astimezone") else created),
        "sha256": r["sha256"],
        "size_bytes": r["size_bytes"],
        "counts": r["counts"],
        "signature": r["signature"],
        "key_id": r["key_id"],
        "snapshot_url": f"/api/sync/snapshot/{r['version']}.json.gz",
    }


# ---------- signing (ed25519) ----------
def signing_message(version: str, sha256: str, schema_version: int) -> bytes:
    """What gets signed: binds the version name, schema and exact file contents together."""
    return f"{FORMAT}\n{FORMAT_VERSION}\n{schema_version}\n{version}\n{sha256}".encode()


def key_id_for(public_key_b64: str) -> str:
    return hashlib.sha256(base64.b64decode(public_key_b64)).hexdigest()[:16]


def sign(private_key_b64: str, message: bytes) -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(private_key_b64))
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(key.sign(message)).decode(), key_id_for(base64.b64encode(pub).decode())


def verify(public_key_b64: str, message: bytes, signature_b64: str) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64)).verify(
            base64.b64decode(signature_b64), message)
        return True
    except (InvalidSignature, ValueError):
        return False


def generate_keypair() -> tuple[str, str]:
    """(private_b64, public_b64)"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                           serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()
