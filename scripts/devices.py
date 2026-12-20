"""Manage registered Prepper Disks (web database).

  python scripts/devices.py                    list devices (newest first) and today's activity
  python scripts/devices.py revoke 42 [--reason "leaked token"]
  python scripts/devices.py restore 42
  python scripts/devices.py revoke-image-key <key_id>   revoke every device registered with that image key

Database from config.toml / DATABASE_URL (for Render, use its external URL).
"""
import argparse
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _config  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for name in ("revoke", "restore"):
        p = sub.add_parser(name)
        p.add_argument("device_id", type=int)
        p.add_argument("--reason", default="revoked by admin")
    p = sub.add_parser("revoke-image-key")
    p.add_argument("key_id")
    p.add_argument("--reason", default="image key retired")
    ap.add_argument("--limit", type=int, default=50)
    args = ap.parse_args()

    with psycopg.connect(_config.load().database_url) as conn:
        if args.cmd == "revoke":
            n = conn.execute("UPDATE device SET revoked_at = now(), revoked_reason = %s WHERE id = %s",
                             (args.reason, args.device_id)).rowcount
            print(f"Revoked {n} device(s)")
        elif args.cmd == "restore":
            n = conn.execute("UPDATE device SET revoked_at = NULL, revoked_reason = NULL WHERE id = %s",
                             (args.device_id,)).rowcount
            print(f"Restored {n} device(s)")
        elif args.cmd == "revoke-image-key":
            n = conn.execute("""UPDATE device SET revoked_at = now(), revoked_reason = %s
                                WHERE image_key_id = %s AND revoked_at IS NULL""",
                             (args.reason, args.key_id)).rowcount
            print(f"Revoked {n} device(s) registered with image key {args.key_id}")
        else:
            total, active, seen = conn.execute(
                """SELECT count(*), count(*) FILTER (WHERE revoked_at IS NULL),
                          count(*) FILTER (WHERE last_seen_at > now() - interval '1 day') FROM device""").fetchone()
            print(f"{total} devices, {active} active, {seen} seen in the last 24h\n")
            print(f"{'id':>5}  {'registered':16}  {'last seen':16}  {'board serial':18}  {'catalog':26}  status")
            for r in conn.execute(
                    """SELECT id, to_char(created_at, 'YYYY-MM-DD HH24:MI'), to_char(last_seen_at, 'YYYY-MM-DD HH24:MI'),
                              coalesce(board_serial, '-'), coalesce(last_version, '-'),
                              coalesce('revoked: ' || revoked_reason, 'active')
                       FROM device ORDER BY id DESC LIMIT %s""", (args.limit,)):
                print(f"{r[0]:>5}  {r[1]:16}  {r[2] or '-':16}  {r[3][:18]:18}  {r[4]:26}  {r[5]}")
            hot = conn.execute(
                """SELECT bucket, count FROM rate_counter WHERE window_start >= date_trunc('day', now())
                   ORDER BY count DESC LIMIT 5""").fetchall()
            if hot:
                print("\nBusiest counters today:", ", ".join(f"{b}={c}" for b, c in hot))


if __name__ == "__main__":
    main()
