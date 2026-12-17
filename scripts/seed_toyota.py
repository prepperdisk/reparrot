"""Seed Toyota makes/models/years from the NHTSA vPIC API and attach manual/video links.

Usage:  DATABASE_URL=postgresql://localhost/reparrot python scripts/seed_toyota.py [--from 2000] [--to 2027]
"""
import argparse
import collections
import os
import re
import sys
import urllib.parse

import psycopg
import requests

VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles/GetModelsForMakeYear/make/{make}/modelyear/{year}/vehicletype/{vtype}?format=json"
# NHTSA vehicle type -> our category slug
VTYPES = {
    "car": "cars",
    "truck": "trucks",
    "mpv": "suvs-vans",  # NHTSA: Multipurpose Passenger Vehicle (SUVs, minivans)
}
# Toyota's owner-site slugs differ from NHTSA names for a few models
TOYOTA_SLUG_OVERRIDES = {"4-runner": "4runner", "4runner": "4runner"}


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def fetch(make: str, year: int, vtype: str) -> list[dict]:
    r = requests.get(VPIC.format(make=make, year=year, vtype=vtype), timeout=30)
    r.raise_for_status()
    return r.json().get("Results", [])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="y0", type=int, default=2000)
    ap.add_argument("--to", dest="y1", type=int, default=2027)
    args = ap.parse_args()

    # model name -> {years}, and votes for which category it belongs in
    years: dict[str, set[int]] = collections.defaultdict(set)
    cat_votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    nhtsa_ids: dict[str, int] = {}
    make_id = None

    for year in range(args.y0, args.y1 + 1):
        for vtype, cat in VTYPES.items():
            for row in fetch("toyota", year, vtype):
                name = row["Model_Name"].strip()
                years[name].add(year)
                cat_votes[name][cat] += 1
                nhtsa_ids[name] = row["Model_ID"]
                make_id = row["Make_ID"]
        print(f"{year}: {len(years)} models so far", file=sys.stderr)

    dsn = os.environ.get("DATABASE_URL", "postgresql://localhost/reparrot")
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT slug, id FROM category")
        cats = dict(cur.fetchall())

        cur.execute(
            """INSERT INTO manufacturer (slug, name, website, external_ids)
               VALUES ('toyota', 'Toyota', 'https://www.toyota.com', %s)
               ON CONFLICT (slug) DO UPDATE SET external_ids = EXCLUDED.external_ids
               RETURNING id""",
            (psycopg.types.json.Jsonb({"nhtsa_make_id": make_id}),),
        )
        mfr_id = cur.fetchone()[0]

        n_res = 0
        for name, ys in sorted(years.items()):
            slug = slugify(name)
            cat = cat_votes[name].most_common(1)[0][0]
            cur.execute(
                """INSERT INTO product_model (manufacturer_id, category_id, slug, name, external_ids)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (manufacturer_id, slug) DO UPDATE
                     SET name = EXCLUDED.name, category_id = EXCLUDED.category_id,
                         external_ids = EXCLUDED.external_ids
                   RETURNING id""",
                (mfr_id, cats[cat], slug, name,
                 psycopg.types.json.Jsonb({"nhtsa_model_id": nhtsa_ids[name]})),
            )
            model_id = cur.fetchone()[0]
            toyota_slug = TOYOTA_SLUG_OVERRIDES.get(slug, slug)

            for y in sorted(ys):
                cur.execute(
                    """INSERT INTO product_variant (model_id, year) VALUES (%s, %s)
                       ON CONFLICT (model_id, year, variant) DO UPDATE SET year = EXCLUDED.year
                       RETURNING id""",
                    (model_id, y),
                )
                vid = cur.fetchone()[0]
                q = urllib.parse.quote_plus(f"{y} Toyota {name} owner's guide how to")
                for rtype, kind, title, url, official, source in [
                    ("owners_manual", "portal",
                     f"{y} Toyota {name} Owner's Manual & Warranty Guide (Toyota Owners)",
                     f"https://www.toyota.com/owners/warranty-owners-manuals/vehicle/{toyota_slug}/{y}",
                     True, "toyota.com"),
                    ("video", "search", f"{y} Toyota {name} how-to videos (YouTube)",
                     f"https://www.youtube.com/results?search_query={q}", False, "youtube.com"),
                ]:
                    cur.execute(
                        """INSERT INTO resource (variant_id, type, link_kind, title, url, is_official, source)
                           VALUES (%s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (model_id, variant_id, url) DO NOTHING""",
                        (vid, rtype, kind, title, url, official, source),
                    )
                    n_res += cur.rowcount

            # Model-wide: Toyota's official how-to video library
            cur.execute(
                """INSERT INTO resource (model_id, type, link_kind, title, url, is_official, source)
                   VALUES (%s, 'video', 'portal', %s, %s, true, 'toyota.com')
                   ON CONFLICT (model_id, variant_id, url) DO NOTHING""",
                (model_id, f"Toyota {name} official how-to videos",
                 f"https://www.youtube.com/@Toyota/search?query={urllib.parse.quote_plus(name)}"),
            )
            n_res += cur.rowcount

        conn.commit()
    print(f"Seeded {len(years)} Toyota models, {sum(map(len, years.values()))} model-years, "
          f"{n_res} new resources.", file=sys.stderr)


if __name__ == "__main__":
    main()
