"""Download manuals into the on-device store ahead of time (e.g. before shipping a Prepper Disk).

Uses the same config.toml (storage_dir, database) as the site. Files already stored are skipped,
so it's safe to re-run or interrupt.

  python scripts/prefetch.py --dry-run                       # how many files / how much space
  python scripts/prefetch.py --types owners_manual quick_start
  python scripts/prefetch.py --make toyota --models camry rav4 --from 2015
"""
import argparse
import concurrent.futures as cf
import sys
import time
from pathlib import Path

import psycopg
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _config  # noqa: E402
from _storage import FetchError, ManualStore  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--types", nargs="*", help="resource types, e.g. owners_manual quick_start warranty")
    ap.add_argument("--make", help="manufacturer slug, e.g. toyota")
    ap.add_argument("--models", nargs="*", help="model slugs, e.g. camry rav4")
    ap.add_argument("--from", dest="y0", type=int)
    ap.add_argument("--to", dest="y1", type=int)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true", help="only report counts and estimated size")
    args = ap.parse_args()

    cfg = _config.load()
    store = ManualStore(cfg.storage_dir, cfg.max_file_bytes, cfg.download_timeout_s)

    where, params = ["r.link_kind = 'direct'", "upper(r.file_format) = 'PDF'"], {}
    if args.types:
        where.append("r.type::text = ANY(%(types)s)"); params["types"] = args.types
    if args.make:
        where.append("m.slug = %(make)s"); params["make"] = args.make
    if args.models:
        where.append("pm.slug = ANY(%(models)s)"); params["models"] = args.models
    if args.y0:
        where.append("v.year >= %(y0)s"); params["y0"] = args.y0
    if args.y1:
        where.append("v.year <= %(y1)s"); params["y1"] = args.y1
    sql = f"""SELECT DISTINCT r.url FROM resource r
              LEFT JOIN product_variant v ON v.id = r.variant_id
              JOIN product_model pm ON pm.id = coalesce(r.model_id, v.model_id)
              JOIN manufacturer m ON m.id = pm.manufacturer_id
              WHERE {' AND '.join(where)}"""
    with psycopg.connect(cfg.database_url) as conn:
        urls = [u for (u,) in conn.execute(sql, params)]

    todo = [u for u in urls if not store.has(u)]
    print(f"{len(urls)} files match, {len(urls) - len(todo)} already stored, {len(todo)} to download "
          f"-> {cfg.storage_dir}", file=sys.stderr)

    if args.dry_run:
        # Estimate size from a sample of HEAD requests
        sample = todo[:: max(1, len(todo) // 25)][:25]
        sizes = []
        for u in sample:
            try:
                h = requests.head(u, timeout=20, allow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
                sizes.append(int(h.headers.get("content-length", 0)))
            except (requests.RequestException, ValueError):
                pass
        if sizes:
            est = sum(sizes) / len(sizes) * len(todo)
            print(f"Estimated download: ~{est / 1e9:.1f} GB (avg {sum(sizes) / len(sizes) / 1e6:.1f} MB/file)",
                  file=sys.stderr)
        return

    done = failed = 0
    started = time.time()

    def get(u):
        for attempt in range(4):
            try:
                return store.fetch(u).stat().st_size
            except FetchError as e:
                err = e
                time.sleep(2 ** attempt * 2)
        raise err

    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(get, u): u for u in todo}
        total_bytes = 0
        for f in cf.as_completed(futs):
            try:
                total_bytes += f.result()
                done += 1
            except FetchError as e:
                failed += 1
                print(f"  ! {futs[f]}: {e}", file=sys.stderr)
            if (done + failed) % 25 == 0:
                print(f"  {done + failed}/{len(todo)}  {total_bytes / 1e9:.2f} GB  "
                      f"{time.time() - started:.0f}s", file=sys.stderr)
    print(f"Downloaded {done} files ({total_bytes / 1e9:.2f} GB), {failed} failed.", file=sys.stderr)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
