"""Prepper Disk registration and per-device quotas (web side), plus the message format both sides sign.

Every disk boots the same card image, so nothing on it can prove a request comes from a real disk.
What this gives instead: each disk has its own credential, every caller is rate-limited, visible and
revocable, and minting many identities is slow (registration limits per IP and overall).

Registration (once, at first boot, when online):
  1. GET  /api/devices/challenge -> {"nonce"}  (server-signed, valid 10 min; disks have no RTC, so no
     client timestamps)
  2. POST /api/devices/register {public_key, board_serial, machine_id, software, nonce,
     image_key_id, proof, signature}
       proof     = HMAC-SHA256(shared image key, message)   -> "this is our card image"
       signature = ed25519(device private key, message)     -> "I hold this device's key"
     -> {"device_id", "token"}   (the token is shown once; only its sha256 is stored)
  Re-registering with the same public key (lost token) rotates the token for the same device.
  A new key with the same board serial (re-flashed card) replaces the older device.

Sync calls then send "Authorization: Bearer <token>". Enforced only when the web service has
DEVICE_IMAGE_KEYS set, so it can be switched on without a deploy-order problem.
"""
import base64
import datetime as dt
import hashlib
import hmac
import secrets
import time

PROTOCOL = "reparrot-register-v1"
NONCE_TTL_S = 600
TOKEN_PREFIX = "rpd_"


# ---------- shared by both sides ----------
def image_key_id(image_key: str) -> str:
    return hashlib.sha256(image_key.encode()).hexdigest()[:12]


def register_message(public_key: str, board_serial: str, machine_id: str, nonce: str) -> bytes:
    return "\n".join([PROTOCOL, public_key, board_serial or "", machine_id or "", nonce]).encode()


def image_proof(image_key: str, message: bytes) -> str:
    return hmac.new(image_key.encode(), message, hashlib.sha256).hexdigest()


# ---------- web side ----------
class RegistrationError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _nonce_key(image_keys: list[str]) -> bytes:
    # Derived from the image keys so there's no extra secret to configure; rotating keys voids nonces.
    return hashlib.sha256(b"reparrot-nonce\0" + "\0".join(sorted(image_keys)).encode()).digest()


def make_nonce(image_keys: list[str]) -> str:
    body = f"{int(time.time())}.{secrets.token_urlsafe(12)}"
    mac = hmac.new(_nonce_key(image_keys), body.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{body}.{mac}"


def check_nonce(image_keys: list[str], nonce: str) -> bool:
    try:
        ts, rand, mac = nonce.split(".")
        want = hmac.new(_nonce_key(image_keys), f"{ts}.{rand}".encode(), hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(mac, want) and 0 <= time.time() - int(ts) <= NONCE_TTL_S
    except (ValueError, AttributeError):
        return False


def hash_ip(ip: str | None, salt: str) -> str | None:
    return hashlib.sha256(f"{salt}\0{ip}".encode()).hexdigest()[:24] if ip else None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def bump(conn, bucket: str, window: str) -> int:
    """Count one event in the current fixed window ('hour' or 'day'); returns the new count."""
    now = dt.datetime.now(dt.timezone.utc)
    start = now.replace(minute=0, second=0, microsecond=0)
    if window == "day":
        start = start.replace(hour=0)
    return conn.execute(
        """INSERT INTO rate_counter (bucket, window_start, count) VALUES (%s, %s, 1)
           ON CONFLICT (bucket, window_start) DO UPDATE SET count = rate_counter.count + 1
           RETURNING count""", (bucket, start)).fetchone()[0]


def seconds_left(window: str) -> int:
    now = dt.datetime.now(dt.timezone.utc)
    if window == "hour":
        return 3600 - (now.minute * 60 + now.second)
    return 86400 - (now.hour * 3600 + now.minute * 60 + now.second)


def cleanup(conn) -> int:
    """Drop counters older than two days (called by the nightly build)."""
    return conn.execute("DELETE FROM rate_counter WHERE window_start < now() - interval '2 days'").rowcount


def register(conn, cfg, body: dict, ip: str | None) -> dict:
    """Validate a registration and issue a token. Commits. Raises RegistrationError."""
    from _sync import verify  # ed25519 verify, shared with snapshot signatures

    keys = cfg.device_image_keys
    pub = str(body.get("public_key", ""))
    serial = str(body.get("board_serial") or "")[:64]
    machine = str(body.get("machine_id") or "")[:64]
    software = str(body.get("software") or "")[:64]
    nonce = str(body.get("nonce", ""))
    try:
        if len(base64.b64decode(pub, validate=True)) != 32:
            raise ValueError
    except ValueError:
        raise RegistrationError(400, "public_key must be a base64 ed25519 public key") from None

    if not check_nonce(keys, nonce):
        raise RegistrationError(400, "Missing or expired nonce; get a new one from /api/devices/challenge")
    msg = register_message(pub, serial, machine, nonce)
    by_id = {image_key_id(k): k for k in keys}
    key = by_id.get(str(body.get("image_key_id", "")))
    if not key or not hmac.compare_digest(image_proof(key, msg), str(body.get("proof", ""))):
        raise RegistrationError(403, "Unrecognized card image")
    if not verify(pub, msg, str(body.get("signature", ""))):
        raise RegistrationError(403, "Bad device signature")

    ip_h = hash_ip(ip, cfg.device_ip_salt)
    existing = conn.execute("SELECT id, revoked_at FROM device WHERE public_key = %s", (pub,)).fetchone()
    if existing and existing[1]:
        raise RegistrationError(403, "This device has been revoked")
    if not existing:  # only brand-new identities count against the limits
        if ip_h and bump(conn, f"register-ip:{ip_h}", "day") > cfg.registrations_per_ip_per_day:
            conn.rollback()
            raise RegistrationError(429, "Too many registrations from this network today")
        if bump(conn, "register-all", "hour") > cfg.registrations_per_hour:
            conn.rollback()
            raise RegistrationError(429, "Registration is busy; try again later")

    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    if existing:
        conn.execute("""UPDATE device SET token_hash = %s, token_issued_at = now(), software = %s,
                        image_key_id = %s, last_ip = %s WHERE id = %s""",
                     (hash_token(token), software, image_key_id(key), ip_h, existing[0]))
        device_id, status = existing[0], "token rotated"
    else:
        device_id = conn.execute(
            """INSERT INTO device (public_key, board_serial, machine_id, software, image_key_id,
                                   token_hash, registered_ip, last_ip)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (pub, serial or None, machine or None, software, image_key_id(key), hash_token(token),
             ip_h, ip_h)).fetchone()[0]
        status = "registered"
        if serial:  # same board, new key: the card was re-flashed. Retire the older identity.
            conn.execute("""UPDATE device SET revoked_at = now(), revoked_reason = 'replaced by #' || %s
                            WHERE board_serial = %s AND id <> %s AND revoked_at IS NULL""",
                         (device_id, serial, device_id))
    conn.commit()
    return {"device_id": device_id, "token": token, "status": status}


def authenticate(conn, cfg, auth_header: str, kind: str, ip: str | None):
    """Check a sync call's device token and quota. Returns (device_id, None) or (None, (status, msg, retry))."""
    token = auth_header.removeprefix("Bearer ").strip() if auth_header.startswith("Bearer ") else ""
    if not token.startswith(TOKEN_PREFIX):
        return None, (401, "Device token required; register at /api/devices/register", None)
    row = conn.execute("SELECT id, revoked_at FROM device WHERE token_hash = %s",
                       (hash_token(token),)).fetchone()
    if not row:
        return None, (401, "Unknown device token; register again", None)
    if row[1]:
        return None, (403, "This device has been revoked", None)
    device_id = row[0]
    limit, window = ((cfg.manifest_per_hour, "hour") if kind == "manifest"
                     else (cfg.snapshot_per_day, "day"))
    if bump(conn, f"{kind}:{device_id}", window) > limit:
        conn.commit()
        return None, (429, f"Too many {kind} requests from this device", seconds_left(window))
    conn.execute("UPDATE device SET last_seen_at = now(), last_ip = %s WHERE id = %s",
                 (hash_ip(ip, cfg.device_ip_salt), device_id))
    conn.commit()
    return device_id, None
