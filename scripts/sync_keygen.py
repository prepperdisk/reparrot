"""Generate the ed25519 key pair that signs catalog snapshots, or (--image-key) a shared card-image key.

  python scripts/sync_keygen.py
  python scripts/sync_keygen.py --image-key

Private key -> the web service's SYNC_SIGNING_KEY environment variable (keep it secret; never commit it).
Public key  -> shipped on every Prepper Disk so it can verify snapshots, including ones from a USB stick.
"""
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _devices  # noqa: E402
import _sync  # noqa: E402

if "--image-key" in sys.argv:
    key = secrets.token_urlsafe(32)
    print(f"""Image key (one per card image; never commit it, the repo is public):
  {key}

Key id: {_devices.image_key_id(key)}

On the master card:  save it as data/device/image.key (one line).
On the web service:  add it to DEVICE_IMAGE_KEYS (comma-separated; keep the old key there until
                     disks from the old image have registered, then remove it).""")
    sys.exit(0)

priv, pub = _sync.generate_keypair()
print(f"""SYNC_SIGNING_KEY (private, set on the web service only):
  {priv}

Public key (for devices):
  {pub}

Key id: {_sync.key_id_for(pub)}""")
