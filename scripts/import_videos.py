"""Import category-level how-to videos from a curated CSV (default: db/seed/cc_repair_videos.csv).

CSV columns: category (slug), topic, title, channel, url, video_id, duration_seconds, published,
license, language (ISO code, blank = unknown), brands (";"-separated), description. Row order is display order within each category.

Re-running is safe: rows are upserted by URL, and category videos from this source that are no
longer in the CSV are removed.

  python scripts/import_videos.py [path/to/videos.csv]
"""
import csv
import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
import _config  # noqa: E402
from build_snapshot import build_after_data_change  # noqa: E402

SOURCE = "youtube.com"


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "db/seed/cc_repair_videos.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    with psycopg.connect(_config.load().database_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT slug, id FROM category")
        cats = dict(cur.fetchall())
        missing = sorted({r["category"] for r in rows} - cats.keys())
        if missing:
            sys.exit(f"Unknown category slugs {missing}; run db/schema.sql first or fix the CSV.")

        urls = []
        for i, r in enumerate(rows):
            vid = r.get("video_id", "").strip()
            cur.execute(
                """INSERT INTO resource (category_id, type, link_kind, title, url, is_official, source,
                                         external_id, file_format, topic, sort_order, description, author,
                                         license, duration_seconds, published_on, thumbnail_url, brands, language)
                   VALUES (%(cat)s, 'video', 'direct', %(title)s, %(url)s, false, %(source)s, %(vid)s,
                           'YouTube', %(topic)s, %(order)s, %(desc)s, %(author)s, %(license)s,
                           %(secs)s, %(pub)s, %(thumb)s, %(brands)s, %(lang)s)
                   ON CONFLICT (model_id, variant_id, url) DO UPDATE SET
                     category_id = EXCLUDED.category_id, title = EXCLUDED.title, topic = EXCLUDED.topic,
                     sort_order = EXCLUDED.sort_order, description = EXCLUDED.description,
                     author = EXCLUDED.author, license = EXCLUDED.license,
                     duration_seconds = EXCLUDED.duration_seconds, published_on = EXCLUDED.published_on,
                     thumbnail_url = EXCLUDED.thumbnail_url, brands = EXCLUDED.brands,
                     external_id = EXCLUDED.external_id, language = EXCLUDED.language""",
                dict(cat=cats[r["category"]], title=r["title"].strip(), url=r["url"].strip(), source=SOURCE,
                     vid=vid or None, topic=r["topic"].strip() or "Other", order=i,
                     desc=r.get("description", "").strip() or None, author=r["channel"].strip(),
                     license=r.get("license", "").strip() or None,
                     secs=int(r["duration_seconds"]) if r.get("duration_seconds") else None,
                     pub=r.get("published") or None,
                     thumb=f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg" if vid else None,
                     brands=[b.strip() for b in r.get("brands", "").split(";") if b.strip()],
                     lang=(r.get("language") or "").strip() or "und"))
            urls.append(r["url"].strip())

        cur.execute("""DELETE FROM resource WHERE category_id IS NOT NULL AND type = 'video'
                       AND source = %s AND NOT (url = ANY(%s))""", (SOURCE, urls))
        removed = cur.rowcount
        conn.commit()
    print(f"Imported {len(rows)} videos from {path.name}; removed {removed} no longer listed.", file=sys.stderr)
    build_after_data_change()  # so Prepper Disks pick up the change


if __name__ == "__main__":
    main()
