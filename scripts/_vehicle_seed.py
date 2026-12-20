"""Shared seeding for vehicle brands: models and years from NHTSA vPIC, documents from a brand-specific
lookup, written idempotently, then a link spot-check and a snapshot rebuild.

A brand script supplies a Brand (names, source) and fetch_docs(model, year) -> (docs, complete):
  docs: [{"type", "title", "url", "external_id", "language", "link_kind" (default "direct"),
          "file_format" (default "PDF")}]
  complete: False if any lookup failed; that model-year's existing documents are then kept as they are.
"""
import argparse
import collections
import concurrent.futures as cf
import os
import random
import re
import sys
import time
from dataclasses import dataclass
from typing import Callable

import psycopg
import requests
from psycopg.types.json import Jsonb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "api"))
import _config  # noqa: E402
from build_snapshot import build_after_data_change  # noqa: E402

VPIC = ("https://vpic.nhtsa.dot.gov/api/vehicles/GetModelsForMakeYear/make/{make}/modelyear/{year}"
        "/vehicletype/{vtype}?format=json")
UA = {"User-Agent": "Mozilla/5.0 (compatible; reparrot-seed/1.0)"}
VTYPES = {"car": "cars", "truck": "trucks", "mpv": "suvs-vans"}  # NHTSA type -> our category

session = requests.Session()
session.headers.update(UA)


@dataclass(frozen=True)
class Brand:
    slug: str           # manufacturer slug, e.g. "honda"
    name: str           # "Honda"
    website: str
    nhtsa_make: str     # make name in vPIC
    source: str         # resource.source for documents this script owns, e.g. "honda.com"


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def get_json(url: str, attempts: int = 6, method: str = "GET", **kw):
    """Request with exponential backoff (sources throttle bursts). Returns None if it never succeeds."""
    for attempt in range(attempts):
        try:
            r = session.request(method, url, timeout=60, **kw)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            time.sleep(min(60, 2 ** attempt + random.random()))
    return None


def fetch_nhtsa(make: str, year: int, vtype: str) -> list[dict]:
    """One request at a time with backoff: vPIC blocks bursts."""
    body = get_json(VPIC.format(make=make, year=year, vtype=vtype), attempts=7)
    if body is None:
        raise SystemExit(f"NHTSA vPIC unreachable for {make} {year} {vtype} (blocked or down); try again later")
    return body.get("Results", [])


def parse_args(description: str, extra: Callable[[argparse.ArgumentParser], None] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    if extra:
        extra(ap)
    ap.add_argument("--from", dest="y0", type=int, default=2000)
    ap.add_argument("--to", dest="y1", type=int, default=2027)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--only", nargs="*", help="Only refresh these NHTSA model names")
    ap.add_argument("--check", type=int, default=40, help="HEAD-check a random sample of N direct links")
    return ap.parse_args()


def run(brand: Brand, fetch_docs: Callable[[str, int], tuple[list[dict], bool]], args,
        prepare: Callable[[dict[str, set[int]]], None] | None = None) -> None:
    """prepare(models_and_years), if given, runs after the NHTSA step and before any fetch_docs call."""
    # 1) Models and years from NHTSA
    years: dict[str, set[int]] = collections.defaultdict(set)
    cat_votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    nhtsa_ids: dict[str, int] = {}
    make_id = None
    for year in range(args.y0, args.y1 + 1):
        for vtype, cat in VTYPES.items():
            for row in fetch_nhtsa(brand.nhtsa_make, year, vtype):
                name = row["Model_Name"].strip()
                years[name].add(year)
                cat_votes[name][cat] += 1
                nhtsa_ids[name] = row["Model_ID"]
                make_id = row["Make_ID"]
    if args.only:
        keep = {o.lower() for o in args.only}
        years = {m: ys for m, ys in years.items() if m.lower() in keep}
    pairs = [(m, y) for m, ys in years.items() for y in sorted(ys)]
    print(f"NHTSA: {len(years)} {brand.name} models, {len(pairs)} model-years", file=sys.stderr)
    if prepare:
        prepare(years)

    # 2) Documents, in parallel
    docs: dict[tuple[str, int], list[dict]] = {}
    incomplete: set[tuple[str, int]] = set()
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(fetch_docs, m, y): (m, y) for m, y in pairs}
        for i, f in enumerate(cf.as_completed(futs), 1):
            docs[futs[f]], ok = f.result()
            if not ok:
                incomplete.add(futs[f])
            if i % 50 == 0:
                print(f"  {brand.slug} docs: {i}/{len(pairs)}", file=sys.stderr)

    # 3) Write
    with psycopg.connect(_config.load().database_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT slug, id FROM category")
        cats = dict(cur.fetchall())
        cur.execute(
            """INSERT INTO manufacturer (slug, name, website, external_ids) VALUES (%s, %s, %s, %s)
               ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name, website = EXCLUDED.website,
                 external_ids = EXCLUDED.external_ids RETURNING id""",
            (brand.slug, brand.name, brand.website, Jsonb({"nhtsa_make_id": make_id})))
        mfr_id = cur.fetchone()[0]
        # Model-level links from this source were an earlier approach; documents now live on each year.
        cur.execute("""DELETE FROM resource r USING product_model pm
                       WHERE r.model_id = pm.id AND pm.manufacturer_id = %s
                         AND r.source = %s AND r.type <> 'video'""", (mfr_id, brand.source))

        n_res = 0
        for name, ys in sorted(years.items()):
            cat = cat_votes[name].most_common(1)[0][0]
            cur.execute(
                """INSERT INTO product_model (manufacturer_id, category_id, slug, name, external_ids)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (manufacturer_id, slug) DO UPDATE
                     SET name = EXCLUDED.name, category_id = EXCLUDED.category_id, external_ids = EXCLUDED.external_ids
                   RETURNING id""",
                (mfr_id, cats[cat], slugify(name), name, Jsonb({"nhtsa_model_id": nhtsa_ids[name]})))
            model_id = cur.fetchone()[0]
            for y in sorted(ys):
                cur.execute(
                    """INSERT INTO product_variant (model_id, year) VALUES (%s, %s)
                       ON CONFLICT (model_id, year, variant) DO UPDATE SET year = EXCLUDED.year RETURNING id""",
                    (model_id, y))
                vid = cur.fetchone()[0]
                if (name, y) in incomplete:
                    continue  # keep whatever we had; re-run later to fill in
                # Replace this year's documents from this source (hand-added links are kept)
                cur.execute("DELETE FROM resource WHERE variant_id = %s AND source = %s AND type <> 'video'",
                            (vid, brand.source))
                for d in docs.get((name, y), []):
                    cur.execute(
                        """INSERT INTO resource (variant_id, type, link_kind, title, url, language, is_official,
                                                 source, external_id, file_format)
                           VALUES (%s, %s, %s, %s, %s, %s, true, %s, %s, %s)
                           ON CONFLICT (model_id, variant_id, url) DO NOTHING""",
                        (vid, d["type"], d.get("link_kind", "direct"), d["title"], d["url"],
                         d.get("language") or "en", brand.source, d.get("external_id"), d.get("file_format", "PDF")))
                    n_res += cur.rowcount
        conn.commit()

        # 4) Spot-check a sample of direct links and record the result
        cur.execute("SELECT id, url FROM resource WHERE source = %s AND link_kind = 'direct'", (brand.source,))
        rows = cur.fetchall()
        sample = random.sample(rows, min(args.check, len(rows)))

        def head(row):
            for attempt in range(4):
                try:
                    r = session.head(row[1], timeout=30, allow_redirects=True)
                    if r.status_code < 500 and r.status_code != 429:
                        return row[0], r.status_code, r.headers.get("content-type", "")
                except requests.RequestException:
                    pass
                time.sleep(2 ** attempt)
            return row[0], 0, ""

        with cf.ThreadPoolExecutor(args.workers) as ex:
            results = list(ex.map(head, sample))
        for rid, status, _ in results:
            cur.execute("UPDATE resource SET http_status = %s, last_checked = now() WHERE id = %s", (status, rid))
        conn.commit()

    if incomplete:
        print(f"{len(incomplete)} model-years were skipped after repeated failures; re-run to fill them.",
              file=sys.stderr)
    empty = sorted(f"{m} {y}" for (m, y), ds in docs.items() if not ds and (m, y) not in incomplete)
    print(f"Seeded {n_res} {brand.name} document links across {len(pairs)} model-years.", file=sys.stderr)
    if results:
        ok = sum(1 for _, s, ct in results if s == 200 and ("pdf" in ct or "octet-stream" in ct))
        print(f"Link check: {ok}/{len(results)} sampled links returned 200 with a PDF/binary body.", file=sys.stderr)
    print(f"{len(empty)} model-years with no {brand.name} documents.", file=sys.stderr)
    if empty:
        by_model = collections.Counter(e.rsplit(" ", 1)[0] for e in empty)
        print("  " + ", ".join(f"{m} ({n})" for m, n in by_model.most_common()), file=sys.stderr)
    build_after_data_change()  # so Prepper Disks pick up the change
