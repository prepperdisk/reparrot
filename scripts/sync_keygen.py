"""Generate the ed25519 key pair that signs catalog snapshots.

  python scripts/sync_keygen.py

Private key -> the web service's SYNC_SIGNING_KEY environment variable (keep it secret; never commit it).
Public key  -> shipped on every Prepper Disk so it can verify snapshots, including ones from a USB stick.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _sync  # noqa: E402

priv, pub = _sync.generate_keypair()
print(f"""SYNC_SIGNING_KEY (private, set on the web service only):
  {priv}

Public key (for devices):
  {pub}

Key id: {_sync.key_id_for(pub)}""")
