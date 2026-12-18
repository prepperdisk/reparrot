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
    return Config(
        mode=mode,
        database_url=env.get("DATABASE_URL", db.get("url", "postgresql://localhost/reparrot")),
        storage_dir=storage.resolve(),
        fetch_missing=_bool(fetch) if fetch is not None else bool(dev.get("fetch_missing", True)),
        max_file_bytes=int(dev.get("max_file_mb", 250)) * 1024 * 1024,
        download_timeout_s=float(dev.get("download_timeout_s", 180)),
    )
