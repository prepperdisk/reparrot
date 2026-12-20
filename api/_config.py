"""Load config.toml (path override: REPARROT_CONFIG) with environment-variable overrides.

Files in api/ starting with "_" are helpers, not Vercel functions.
"""
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODES = ("online", "device")


@dataclass(frozen=True)
class Config:
    mode: str
    database_url: str
    storage_dir: Path
    fetch_missing: bool
    max_file_bytes: int
    download_timeout_s: float
    uploads: bool                 # device mode: owners can add their own manuals ([device] uploads)
    cache: bool                   # cache catalog API responses ([cache] enabled; default on online, off on disks)
    cache_ttl_s: int              # how long a cached response is used ([cache] ttl_s)
    cache_max_entries: int        # per worker process ([cache] max_entries)
    # Online mode, sync: secrets come from the environment only, never config.toml
    sync_signing_key: str | None  # SYNC_SIGNING_KEY: base64 ed25519 private key (scripts/sync_keygen.py)
    sync_build_token: str | None  # SYNC_BUILD_TOKEN: bearer token for POST /api/sync/build
    # Online mode, device access. DEVICE_IMAGE_KEYS set => sync calls need a device token.
    device_image_keys: list[str]  # DEVICE_IMAGE_KEYS: comma-separated (old,new while rotating)
    device_ip_salt: str           # DEVICE_IP_SALT: salt for stored IP hashes
    cf_origin_secret: str | None  # CF_ORIGIN_SECRET: header Cloudflare adds; makes CF-Connecting-IP trusted
    site_password: str | None     # SITE_PASSWORD: when set, the whole site needs this password (pre-launch)
    manifest_per_hour: int
    snapshot_per_day: int
    registrations_per_ip_per_day: int
    registrations_per_hour: int
    # Device mode, sync client
    sync_server: str
    image_key: str | None         # REPARROT_IMAGE_KEY (the key itself), or the file at REPARROT_IMAGE_KEY_FILE / [sync] image_key_file
    snapshot_public_key: str | None  # if set, snapshots must carry a valid signature
    identity_dir: Path

    @property
    def device_auth(self) -> bool:
        return bool(self.device_image_keys)

    @property
    def device(self) -> bool:
        return self.mode == "device"


def _bool(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "on")


def load() -> Config:
    path = Path(os.environ.get("REPARROT_CONFIG", ROOT / "config.toml"))
    raw = tomllib.loads(path.read_text()) if path.is_file() else {}
    db = raw.get("database", {})
    dev = raw.get("device", {})
    env = os.environ

    mode = env.get("REPARROT_MODE", raw.get("mode", "online")).strip().lower()
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r} (from {path} or REPARROT_MODE)")

    storage = Path(env.get("REPARROT_STORAGE_DIR", dev.get("storage_dir", "data/manuals")))
    if not storage.is_absolute():
        storage = path.parent / storage

    fetch = env.get("REPARROT_FETCH_MISSING")
    cache = raw.get("cache", {})
    cache_on = cache.get("enabled", "auto")
    if "REPARROT_CACHE" in env:
        cache_on = env["REPARROT_CACHE"]
    # "auto": on for the website; off on a disk, whose pages show live "On this device" and upload state
    cache_on = (mode == "online") if str(cache_on).lower() == "auto" else _bool(str(cache_on))
    sync = raw.get("sync", {})

    def rel(p: str) -> Path:
        p = Path(p)
        return (p if p.is_absolute() else path.parent / p).resolve()

    identity_dir = rel(env.get("REPARROT_IDENTITY_DIR", sync.get("identity_dir", "data/device")))
    image_key = env.get("REPARROT_IMAGE_KEY")
    key_file = rel(env.get("REPARROT_IMAGE_KEY_FILE") or sync.get("image_key_file", "data/device/image.key"))
    if not image_key and key_file.is_file():
        image_key = key_file.read_text().strip()
    image_keys = [k.strip() for k in env.get("DEVICE_IMAGE_KEYS", "").split(",") if k.strip()]
    return Config(
        mode=mode,
        database_url=env.get("DATABASE_URL", db.get("url", "postgresql://localhost/reparrot")),
        storage_dir=storage.resolve(),
        fetch_missing=_bool(fetch) if fetch is not None else bool(dev.get("fetch_missing", True)),
        max_file_bytes=int(dev.get("max_file_mb", 250)) * 1024 * 1024,
        download_timeout_s=float(dev.get("download_timeout_s", 180)),
        # Owner uploads exist only on a disk; the public site never accepts uploads.
        cache=cache_on,
        cache_ttl_s=int(env.get("REPARROT_CACHE_TTL", cache.get("ttl_s", 300))),
        cache_max_entries=int(cache.get("max_entries", 2000)),
        uploads=mode == "device" and (_bool(env["REPARROT_UPLOADS"]) if "REPARROT_UPLOADS" in env
                                      else bool(dev.get("uploads", True))),
        sync_signing_key=env.get("SYNC_SIGNING_KEY") or None,
        sync_build_token=env.get("SYNC_BUILD_TOKEN") or None,
        device_image_keys=image_keys,
        device_ip_salt=env.get("DEVICE_IP_SALT") or "reparrot:" + ",".join(sorted(image_keys)),
        cf_origin_secret=env.get("CF_ORIGIN_SECRET") or None,
        site_password=env.get("SITE_PASSWORD") or None,
        manifest_per_hour=int(sync.get("manifest_per_hour", 12)),
        snapshot_per_day=int(sync.get("snapshot_per_day", 10)),
        registrations_per_ip_per_day=int(sync.get("registrations_per_ip_per_day", 5)),
        registrations_per_hour=int(sync.get("registrations_per_hour", 100)),
        sync_server=env.get("REPARROT_SYNC_SERVER", sync.get("server", "https://reparrot.com")).rstrip("/"),
        image_key=image_key or None,
        snapshot_public_key=env.get("REPARROT_SNAPSHOT_PUBLIC_KEY", sync.get("snapshot_public_key", "")) or None,
        identity_dir=identity_dir,
    )
