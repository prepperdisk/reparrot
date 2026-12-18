# Reparrot

Find owner's manuals, service guides and how-to videos for automobiles, generators and household appliances.

## Layout

| Path | What |
|---|---|
| `db/schema.sql` | Postgres schema (idempotent — safe to re-run) + base category tree |
| `scripts/seed_toyota.py` | Seeds Toyota models/years from NHTSA vPIC, then pulls **direct PDF links** (owner's manuals, quick reference, navigation, warranty) from the JSON endpoint behind toyota.com's Manuals & Warranties page |
| `api/index.py` | Flask JSON API + `/files/<id>` (also serves `public/` in local dev). Vercel runs it as a Python function. |
| `api/_config.py`, `api/_storage.py` | Config loader and on-device manual store (`_` = not a Vercel function) |
| `config.toml` | Mode (online/device), database, device storage settings |
| `scripts/prefetch.py` | Pre-download manuals into the device store |
| `db/seed/cc_repair_videos.csv` | Curated Creative Commons how-to videos (category, topic, attribution) |
| `scripts/import_videos.py` | Loads that CSV into the database (re-runnable) |
| `public/` | Static frontend (no build step) |

## Data model

```
category (tree: Automobiles > Cars, Generators > Portable, ...)
manufacturer ── product_model ── product_variant (model year / sub-model)
                     │                  │
                     └──── resource ────┘   (attach to a whole model or one variant)
```

`resource.type` is the kind of document (owners_manual, service_manual, video, ...).
`resource.link_kind` says how direct the link is: `direct` (the PDF/video itself), `portal`
(official manufacturer page that hosts it) or `search` (a search-results starting point).

### Toyota manual source

`GET https://www.toyota.com/service/tcom/cs/manuals/downloads/{model name}/{year}` (model name lowercase,
space-separated, e.g. `land cruiser`) returns publications with `contentLink` PDFs on `assets.sipb.toyota.com`.
Hybrid-only years are filed under `<model> hv`, so the seeder queries both and merges. It's an undocumented
endpoint, so it may change; re-running the seeder is safe — a model-year is only replaced when every lookup for
it succeeded.

## How-to videos

Category-level repair videos (e.g. "dishwasher won't drain") live in
[`db/seed/cc_repair_videos.csv`](db/seed/cc_repair_videos.csv), one row per video, in display order:

| Column | Notes |
|---|---|
| `category` | Category slug: `washers`, `dryers`, `dishwashers`, `refrigerators`, `ranges-ovens`, `vacuums`, ... |
| `topic` | The problem it solves; videos are grouped by this on the site (e.g. `Won't drain`) |
| `title`, `channel`, `url`, `video_id` | Exactly as on YouTube; title + channel + license are what CC BY attribution requires |
| `duration_seconds`, `published`, `license`, `brands` (`;`-separated), `description` | |
| `language` | Original spoken language (ISO code, e.g. `es`); blank = unknown. Non-English videos get a tag on the site |

Edit the CSV, then `.venv/bin/python scripts/import_videos.py`. Rows are upserted by URL and videos removed
from the CSV are removed from the site. All current videos were verified on YouTube as
"Creative Commons Attribution license (reuse allowed)". In device mode videos still link to YouTube;
local copies are a planned next step.

## Modes: online vs. on-device

Set `mode` in [`config.toml`](config.toml) (or the `REPARROT_MODE` env var):

| | `online` (hosted, e.g. Vercel) | `device` (Prepper Disk) |
|---|---|---|
| Manual links | Straight to the publisher's PDF | `/files/<id>` on this server |
| Opening a manual | Browser loads it from the publisher | Served from local storage; if missing, downloaded once (when online), verified as a PDF, stored, then served |
| No connection & not stored | n/a | Friendly "not available offline yet" page |

Device settings live under `[device]`: `storage_dir` (default `data/manuals`), `fetch_missing`
(set `false` for a strictly offline disk), `max_file_mb`, `download_timeout_s`. Files are stored by a
hash of their source URL, so a guide shared by many models is kept once. Only URLs already in the
database are ever downloaded.

Pre-load a disk before it ships (skips files already stored; safe to interrupt and re-run):

```sh
.venv/bin/python scripts/prefetch.py --dry-run                                   # count + size estimate
.venv/bin/python scripts/prefetch.py --types owners_manual quick_start --from 2015
.venv/bin/python scripts/prefetch.py --make toyota --models camry rav4
```

Rough sizes (Dec 2026): all Toyota PDFs ≈ 33 GB; owner's manuals + quick references 2015+ ≈ 21 GB.

## Local dev

```sh
brew install postgresql@17 && brew services start postgresql@17
createdb reparrot
psql reparrot -f db/schema.sql
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/seed_toyota.py          # ~6 min; 2 workers + backoff because toyota.com throttles bursts
.venv/bin/python scripts/import_videos.py        # how-to videos from db/seed/cc_repair_videos.csv
.venv/bin/python api/index.py                    # http://127.0.0.1:5055
```

Database and mode come from `config.toml`; `DATABASE_URL` / `REPARROT_MODE` env vars override it.

## Deploying to Vercel

1. Create a Postgres database (Vercel Marketplace → Neon, or any hosted Postgres) and set `DATABASE_URL` on the project.
2. Run `psql "$DATABASE_URL" -f db/schema.sql` and `DATABASE_URL=... python scripts/seed_toyota.py` against it.
3. `vercel deploy` — `public/` is served statically and `/api/*` is routed to `api/index.py`.
