"""Seed Toyota models/years from NHTSA vPIC and attach direct PDF manuals from Toyota's owners site.

Usage:
  python scripts/seed_toyota.py   # database from config.toml or DATABASE_URL [--from 2000] [--to 2027] [--check 40]

Sources
  * Models & model years: NHTSA vPIC (vpic.nhtsa.dot.gov) GetModelsForMakeYear
  * Manuals: the JSON endpoint toyota.com's own "Manuals & Warranties" page calls,
    /service/tcom/cs/manuals/downloads/{model name}/{year}, which returns direct PDF links
    hosted on assets.sipb.toyota.com (owner's manuals, quick reference, navigation, warranty).
"""
import argparse
import collections
import concurrent.futures as cf
import os
import random
import re
import sys
import time
import urllib.parse

import psycopg
import requests
from psycopg.types.json import Jsonb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "api"))
import _config  # noqa: E402
from build_snapshot import build_after_data_change  # noqa: E402

VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles/GetModelsForMakeYear/make/{make}/modelyear/{year}/vehicletype/{vtype}?format=json"
TOYOTA_DOCS = "https://www.toyota.com/service/tcom/cs/manuals/downloads/{model}/{year}"
UA = {"User-Agent": "Mozilla/5.0 (compatible; reparrot-seed/1.0)"}

VTYPES = {"car": "cars", "truck": "trucks", "mpv": "suvs-vans"}  # NHTSA type -> our category

# NHTSA model name -> names Toyota's manuals endpoint knows it by. Each name is also tried
# with " hv" (Toyota files hybrid-only years, e.g. 2021+ Venza, 2025+ Camry, under "<model> hv").
TOYOTA_ALIASES = {
    "Camry Solara": ["solara"],
    "Corolla Matrix": ["matrix"],
    "Prius Prime (PHEV)": ["prius prime", "prius phv"],
    "RAV4 Prime (PHEV)": ["rav4 prime", "rav4 phv"],
    "Crown": ["crown", "toyota crown"],
    "Crown Signia": ["crown signia", "toyota crown signia"],
    "Corolla": ["corolla", "corolla hatchback"],
    "Yaris": ["yaris", "yaris hatchback", "yaris liftback"],
    "Supra": ["supra", "gr supra"],
    "MR2": ["mr2", "mr2 spyder"],
    "RAV4": ["rav4", "rav4 ev"],
    "C-HR": ["c-hr", "c hr"],
}
# Data sections in Toyota's response -> our resource_type
SECTION_TYPE = {
    "ownerManuals": "owners_manual",
    "omotaOwnersManualOverTheAir": "owners_manual",
    "navigationManuals": "navigation_manual",
    "warrantyGuides": "warranty",
    "driversExcerpts": "other",
}

session = requests.Session()
session.headers.update(UA)


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def toyota_names(model: str) -> list[str]:
    base = TOYOTA_ALIASES.get(model, [re.sub(r"[-\s]+", " ", model.lower()).strip()])
    out = []
    for b in base:
        out += [b, f"{b} hv"]
    return list(dict.fromkeys(out))


def fetch_nhtsa(year: int, vtype: str) -> list[dict]:
    r = session.get(VPIC.format(make="toyota", year=year, vtype=vtype), timeout=30)
    r.raise_for_status()
    return r.json().get("Results", [])


def get_json(url: str, attempts: int = 6):
    """GET with exponential backoff; toyota.com throttles bursts. Returns None if it never succeeds."""
    for attempt in range(attempts):
        try:
            r = session.get(url, timeout=30)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            time.sleep(min(60, 2 ** attempt + random.random()))
    return None


def fetch_toyota_docs(model: str, year: int) -> tuple[list[dict], bool]:
    """All PDF documents Toyota lists for this model/year, merged across name variants.
    Returns (docs, complete) where complete is False if any lookup failed."""
    docs: dict[str, dict] = {}
    complete = True
    for name in toyota_names(model):
        body = get_json(TOYOTA_DOCS.format(model=urllib.parse.quote(name), year=year))
        if body is None:
            print(f"  ! failed {name} {year}", file=sys.stderr)
            complete = False
        data = (body or {}).get("data") or {}
        for section, pubs in data.items():
            if not isinstance(pubs, list):
                continue
            rtype = SECTION_TYPE.get(section, "other")
            for pub in pubs:
                for d in pub.get("documents") or []:
                    link = d.get("contentLink") or ""
                    if (d.get("format") or "").upper() != "PDF" or not link.startswith("http"):
                        continue
                    title = (pub.get("pubTitle") or d.get("title") or "").strip()
                    title = re.sub(r"\s{2,}", " ", title)
                    t = rtype
                    if t == "owners_manual" and re.search(r"quick reference|quick guide", title, re.I):
                        t = "quick_start"
                    docs.setdefault(link, {
                        "type": t, "title": title or f"{year} Toyota {model} document",
                        "url": link, "external_id": pub.get("pubNumber"),
                        "language": pub.get("language") or "en",
                    })
    return list(docs.values()), complete


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="y0", type=int, default=2000)
    ap.add_argument("--to", dest="y1", type=int, default=2027)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--only", nargs="*", help="Only refresh these NHTSA model names, e.g. --only C-HR Venza")
    ap.add_argument("--check", type=int, default=40, help="HEAD-check a random sample of N PDF links")
    args = ap.parse_args()

    # 1) Models and years from NHTSA
    years: dict[str, set[int]] = collections.defaultdict(set)
    cat_votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    nhtsa_ids: dict[str, int] = {}
    make_id = None
    for year in range(args.y0, args.y1 + 1):
        for vtype, cat in VTYPES.items():
            for row in fetch_nhtsa(year, vtype):
                name = row["Model_Name"].strip()
                years[name].add(year)
                cat_votes[name][cat] += 1
                nhtsa_ids[name] = row["Model_ID"]
                make_id = row["Make_ID"]
    if args.only:
        keep = {o.lower() for o in args.only}
        years = {m: ys for m, ys in years.items() if m.lower() in keep}
    pairs = [(m, y) for m, ys in years.items() for y in sorted(ys)]
    print(f"NHTSA: {len(years)} models, {len(pairs)} model-years", file=sys.stderr)

    # 2) Direct PDFs from Toyota, in parallel
    docs: dict[tuple[str, int], list[dict]] = {}
    incomplete: set[tuple[str, int]] = set()
    with cf.ThreadPoolExecutor(args.workers) as ex:
        futs = {ex.submit(fetch_toyota_docs, m, y): (m, y) for m, y in pairs}
        for i, f in enumerate(cf.as_completed(futs), 1):
            docs[futs[f]], ok = f.result()
            if not ok:
                incomplete.add(futs[f])
            if i % 50 == 0:
                print(f"  toyota docs: {i}/{len(pairs)}", file=sys.stderr)

    # 3) Write
    dsn = _config.load().database_url
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT slug, id FROM category")
        cats = dict(cur.fetchall())
        cur.execute(
            """INSERT INTO manufacturer (slug, name, website, external_ids)
               VALUES ('toyota', 'Toyota', 'https://www.toyota.com', %s)
               ON CONFLICT (slug) DO UPDATE SET external_ids = EXCLUDED.external_ids RETURNING id""",
            (Jsonb({"nhtsa_make_id": make_id}),))
        mfr_id = cur.fetchone()[0]

        # Earlier versions stored model-level toyota.com portal links; drop those.
        cur.execute("""DELETE FROM resource r USING product_model pm
                       WHERE r.model_id = pm.id AND pm.manufacturer_id = %s
                         AND r.source = 'toyota.com' AND r.link_kind <> 'direct' AND r.type <> 'video'""",
                    (mfr_id,))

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
                # Replace this year's toyota.com manuals with the fresh list (hand-added links are kept)
                cur.execute("""DELETE FROM resource WHERE variant_id = %s AND source = 'toyota.com'
                               AND type <> 'video'""", (vid,))
                for d in docs.get((name, y), []):
                    cur.execute(
                        """INSERT INTO resource (variant_id, type, link_kind, title, url, language, is_official,
                                                 source, external_id, file_format)
                           VALUES (%s, %s, 'direct', %s, %s, %s, true, 'toyota.com', %s, 'PDF')
                           ON CONFLICT (model_id, variant_id, url) DO NOTHING""",
                        (vid, d["type"], d["title"], d["url"], d["language"], d["external_id"]))
                    n_res += cur.rowcount
        conn.commit()

        # 4) Spot-check a sample of PDF links and record the result
        cur.execute("SELECT id, url FROM resource WHERE source = 'toyota.com' AND link_kind = 'direct'")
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
    ok = sum(1 for _, s, ct in results if s == 200 and ("pdf" in ct or "octet-stream" in ct))
    print(f"Seeded {n_res} direct PDF links across {len(pairs)} model-years.", file=sys.stderr)
    print(f"Link check: {ok}/{len(results)} sampled links returned 200 with a PDF/binary body.", file=sys.stderr)
    print(f"{len(empty)} model-years with no Toyota documents.", file=sys.stderr)
    by_model = collections.Counter(e.rsplit(' ', 1)[0] for e in empty)
    print("  " + ", ".join(f"{m} ({n})" for m, n in by_model.most_common()), file=sys.stderr)
    build_after_data_change()  # so Prepper Disks pick up the change


if __name__ == "__main__":
    main()
