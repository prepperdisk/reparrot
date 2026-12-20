"""Build a catalog snapshot for Prepper Disks to download (run nightly, and after data changes).

Does nothing if the catalog hasn't changed since the latest snapshot (use --force to rebuild).
Database from config.toml / DATABASE_URL; signs with SYNC_SIGNING_KEY when set.

  python scripts/build_snapshot.py [--force]
"""
import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _config  # noqa: E402
import _sync  # noqa: E402


def build(force: bool = False, quiet: bool = False) -> dict:
    cfg = _config.load()
    with psycopg.connect(cfg.database_url) as conn:
        result = _sync.build_snapshot(conn, cfg.sync_signing_key, force=force)
    m = result["manifest"]
    if not quiet or result["created"]:
        print(f"Snapshot {'created' if result['created'] else 'unchanged'}: {m['version']} "
              f"({m['size_bytes'] / 1024:.0f} KB, {sum(m['counts'].values())} rows, "
              f"{'signed' if m['signature'] else 'unsigned'})", file=sys.stderr)
    return result


def build_after_data_change() -> None:
    """Called at the end of the seed/import scripts; never fails them."""
    try:
        build(quiet=False)
    except Exception as e:  # noqa: BLE001
        print(f"Note: snapshot not rebuilt ({e}). Run db/schema.sql, then scripts/build_snapshot.py.",
              file=sys.stderr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="build even if nothing changed")
    build(force=ap.parse_args().force)
