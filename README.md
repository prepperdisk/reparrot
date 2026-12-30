# Reparrot

Find owner's manuals, service guides and how-to videos for automobiles, generators and household appliances.

## Layout

| Path | What |
|---|---|
| `db/schema.sql` | Postgres schema (idempotent — safe to re-run) + base category tree |
| `scripts/seed_toyota.py` | Seeds Toyota models/years from NHTSA vPIC, then pulls **direct PDF links** (owner's manuals, quick reference, navigation, warranty) from the JSON endpoint behind toyota.com's Manuals & Warranties page |
| `scripts/seed_gm.py` | Same for Chevrolet and GMC: **direct PDF links** from the public search index behind GM's Manuals & Guides pages |
| `scripts/seed_honda.py` | Same for Honda: **direct PDF links** from the public calls behind Honda's Owner's Manuals page (mygarage.honda.com) |
| `scripts/seed_hyundai.py`, `scripts/seed_kia.py` | Same for Hyundai and Kia, from the public API behind their U.S. owner's manual sites (`scripts/_hmg_manuals.py`). Hyundai is nearly all **direct PDFs**; newer Kia years are often web pages only (links) |
| `scripts/seed_vw.py` | Volkswagen models/years from NHTSA; each year (2012+) links to VW's manual site, which needs the VIN (no PDFs) |
| `scripts/seed_ford.py` | Ford and Lincoln models/years from NHTSA; each year (2014+) links to the brand's Owner Manuals page. ford.com, lincoln.com and Ford's document server refuse automated requests, so no PDFs |
| `scripts/seed_audi.py` | Audi models/years from NHTSA; each year links to Audi's official manual site (no PDFs; see below) |
| `scripts/seed_public_guides.py` | Public-domain guides by topic (generator & outage safety, generators & field power, military generator sets, vehicle & engine maintenance) from CPSC, FEMA, CDC, OSHA, the U.S. Army and Navy. A hand-checked list; `--check` tests every link |
| `scripts/_vehicle_seed.py` | Shared by the vehicle seeders: NHTSA lookup, idempotent writes, link check, snapshot rebuild |
| `api/index.py` | Flask JSON API + `/files/<id>` (also serves `public/` in local dev). Vercel runs it as a Python function. |
| `api/_config.py`, `api/_storage.py` | Config loader and on-device manual store (`_` = not a Vercel function) |
| `config.toml` | Mode (online/device), database, device storage settings |
| `scripts/prefetch.py` | Pre-download manuals into the device store |
| `db/seed/cc_repair_videos.csv` | Curated Creative Commons how-to videos (category, topic, attribution) |
| `scripts/import_videos.py` | Loads that CSV into the database (re-runnable) |
| `api/_sync.py`, `scripts/build_snapshot.py`, `scripts/sync_keygen.py` | Catalog snapshots for Prepper Disk updates |
| `.github/workflows/nightly-snapshot.yml` | Nightly snapshot build (GitHub Actions) |
| `.github/workflows/monthly-catalog-refresh.yml` | Monthly re-run of every brand seed against production (secret `DATABASE_URL`) |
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

### Honda manual source

Honda's Owner's Manuals page on mygarage.honda.com is a Salesforce site. Without logging in, it calls two Apex
actions (`POST /s/sfsites/aura`): `FindProductController.getProductChooserData` lists every year/model/trim with
Honda's model code, and `OwnManualsApiController.getManualByModelIdAuto` (division `A`) returns a model-year's
manuals, mostly direct PDFs on `content.services.honda.com`. One call covers every body style (Civic coupe,
sedan, hatchback). Honda's names ("Civic Sedan") are matched to NHTSA's ("Civic") by leading words. The
Salesforce app version (`fwuid`) is read from the live page on each run, because it changes when Honda deploys.
Newer models also list an "Interactive Owner's Manual" web page, stored as a manufacturer-site link.

### Chevrolet and GMC (GM) manual source

The Manuals & Guides pages on chevrolet.com and gmc.com query a public search index
(`contentdelivery.ext.gm.com/.../gma-public/select`, no login). Every PDF is tagged with its years, brands, a
document kind (owner's manual, "Getting to Know Your" quick reference, infotainment, warranty) and GM model
codes (`SILVERADO`, `SIERRA_HD`, `YUKON`). `seed_gm.py` sends one query per brand and year, one a second, and
matches codes to NHTSA names: exact first (`SIERRA`), then base model (`SILVERADO_HD` goes to Silverado),
then broader codes (`BOLT` goes to Bolt EV and Bolt EUV). A model with nothing of its own gets its base model's
papers (Yukon XL gets Yukon's, which cover both). A few NHTSA names are mapped by hand (`S-10 Pickup` is `S10`).
GM-wide inserts tagged with three or more brands are skipped. The index goes back to about 2000. Gaps are mostly
models GM never sold in the US (Optra, Matiz, Onix) and manuals not yet published.

### Audi

Audi's manual site (ownersmanual.audi.com, model year 2008+) sits behind a CAPTCHA/anti-bot challenge, so
Reparrot doesn't collect PDFs from it. Each Audi model-year links to that site, where the owner enters a VIN.
Reparrot can't download these for a disk. Instead, on a Prepper Disk each Audi page prompts the owner to
download their manual from Audi's site and upload it (see owner uploads below).

### NHTSA vPIC

vPIC blocks bursts of requests (an "Access Denied" page for a while), so seeders query it one request at a time
with backoff. Don't run several seeders at once.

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

**Owner uploads (disk only).** With `[device] uploads = true` (the default; `REPARROT_UPLOADS`), owners can
add their own PDF manuals from any model-year page. Pages with no downloadable PDF (every Audi year, and
years a maker doesn't publish) show an "Add the manual for your …" prompt with steps; for Audi it explains
the CAPTCHA and VIN. Uploads go to `<storage_dir>/uploads/`, are listed as "Added by you", can be removed,
and survive catalog updates (table `owner_upload`, not part of sync snapshots). The public site never
accepts uploads.

Pre-load a disk before it ships (skips files already stored; safe to interrupt and re-run):

```sh
.venv/bin/python scripts/prefetch.py --dry-run                                   # count + size estimate
.venv/bin/python scripts/prefetch.py --types owners_manual quick_start --from 2015
.venv/bin/python scripts/prefetch.py --make toyota --models camry rav4
```

Rough sizes (Dec 2026): all Toyota PDFs ≈ 33 GB (owner's manuals + quick references 2015+ ≈ 21 GB); Honda
≈ 11 GB; Chevrolet ≈ 5.3 GB; GMC ≈ 2.5 GB.

## Installing on a Prepper Disk

```sh
scripts/build_disk_package.sh            # -> dist/reparrot-disk-<version>.tar.gz (~50 KB)
```

Copy that to the disk (Raspberry Pi OS 64-bit Bookworm with nginx serving `/library/www/html`, and PostgreSQL
and Python 3.11+ already installed; internet while installing, for pip and the first catalog download), then:

```sh
tar xzf reparrot-disk-*.tar.gz && cd reparrot-disk
sudo ./install.sh                         # [--image-key image.key] [--preload none|recent|all] [--yes]
```

Reparrot is then at `http://<disk>/reparrot/`. Code goes in `/library/www/html/reparrot`, and data (manuals,
uploads, the disk's identity) in `/library/reparrot-data`, outside the web root. Settings are in
`/etc/reparrot/reparrot.env`. Services: `reparrot` (the app, behind nginx) and `reparrot-sync.timer` (daily
catalog update). The installer asks whether to pre-load manuals: none, recent (owner's manuals and quick
references 2015+, ~15 GB) or all (~62 GB); that runs in the background (`journalctl -fu reparrot-prefetch`).
Re-run a newer package to upgrade; data and settings are kept. On the disk: `sudo
/library/www/html/reparrot/tools/status.sh`, and `tools/uninstall.sh` (`--purge` also deletes data). Install
on one master card, then clone it: each clone registers itself on first sync.

## Caching

`[cache]` in `config.toml` (`REPARROT_CACHE`, `REPARROT_CACHE_TTL`): catalog API responses are kept in memory
and in the browser for `ttl_s` (default 5 minutes). It's on for the website by default and off on Prepper Disks
(`enabled = "auto"`). New data from the seed scripts appears within `ttl_s`. `/api/health` shows cache hits and
misses.

## Keeping the site private (pre-launch)

Set `SITE_PASSWORD` on the Render web service to require a password for the whole site (a sign-in page at
`/login`, remembered for 30 days; 20 tries per address per hour). Remove it to open the site. Changing it signs
everyone out. `/api/health` and the Prepper Disk sync endpoints stay open so health checks and disks keep
working; set `DEVICE_IMAGE_KEYS` to require device tokens for sync too.

## Design document

The system design, with diagrams, is in [`docs/design.md`](docs/design.md) (PDF: [`docs/Reparrot-Design.pdf`](docs/Reparrot-Design.pdf)).
After editing it or `docs/diagrams.py`, run `pip install -r requirements-dev.txt` once, then `python docs/build.py`, and commit
the results together. If you forget, the `design-doc` GitHub workflow rebuilds the PDF and commits it.

## Device updates ("phone home")

The web version (`mode = "online"`) publishes the whole catalog as one versioned snapshot; a Prepper Disk
(`mode = "device"`) checks the version, downloads the snapshot only when it changed, verifies it, and
replaces its catalog in one transaction. Downloaded manual/video files are untouched (they're keyed by URL).
The disk-side sync is the next step; this is the web side.

| Endpoint (online mode only; 404 on a disk) | |
|---|---|
| `GET /api/sync/manifest` | `version`, `sha256`, `size_bytes`, `schema_version`, `counts`, `signature`, `snapshot_url`. ETag → `304` when unchanged. |
| `GET /api/sync/snapshot/<version>.json.gz` | The snapshot (gzipped JSON, ~110 KB). Immutable; cached forever. |
| `GET /api/sync/snapshot/latest.json.gz` | Redirects to the newest one |
| `POST /api/sync/build` | Builds now. `Authorization: Bearer $SYNC_BUILD_TOKEN`; disabled if the token isn't set. |

**When snapshots are built:** automatically at the end of `seed_toyota.py` and `import_videos.py`; nightly
by the GitHub Action (a safety net for other changes); on the first manifest request if none exists; or by
hand with `scripts/build_snapshot.py`. An unchanged catalog never creates a new snapshot. The last 14 are kept
(in the `sync_snapshot` table, since hosted filesystems don't persist).

**Format:** `{"format": "reparrot-snapshot", "format_version": 1, "schema_version": N, "tables": {table: {"columns",
"rows"}}}`, tables parents-first. Same data → byte-identical file → same `sha256`. A disk refuses a snapshot whose
`schema_version` is newer than its software. Bump `SCHEMA_VERSION` in `api/_sync.py` when the catalog schema changes.

**Signing (optional, recommended before USB-stick updates):** `scripts/sync_keygen.py` prints a key pair. Put the
private key in the web service's `SYNC_SIGNING_KEY` env var; ship the public key on disks. The signature covers
format, schema version, version name and sha256.

**Device access (anti-scraping):** set `DEVICE_IMAGE_KEYS` on the web service and sync requires a per-device
token. Disks register on first run (`scripts/device_sync.py`) using the shared image key on the card
(`data/device/image.key`, never committed; this repo is public). Per-device quotas and per-network registration
limits apply. `scripts/devices.py` lists and revokes devices. Details are in `docs/design.md` §8.

**Environment (web service):** `SYNC_BUILD_TOKEN` (any long random string, also a GitHub Actions secret),
`SYNC_SIGNING_KEY` (optional). Secrets never go in `config.toml`.

## Local dev

```sh
brew install postgresql@17 && brew services start postgresql@17
createdb reparrot
psql reparrot -f db/schema.sql
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/seed_toyota.py          # ~6 min; 2 workers + backoff because toyota.com throttles bursts
.venv/bin/python scripts/seed_honda.py           # Honda manuals (direct PDFs)
.venv/bin/python scripts/seed_gm.py              # Chevrolet + GMC manuals (direct PDFs); --make gmc for one
.venv/bin/python scripts/seed_hyundai.py         # Hyundai manuals (direct PDFs)
.venv/bin/python scripts/seed_kia.py             # Kia manuals (PDFs, or links where Kia only has web pages)
.venv/bin/python scripts/seed_audi.py            # Audi models/years + links to Audi's manual site
.venv/bin/python scripts/seed_vw.py              # Volkswagen models/years + links to VW's manual site
.venv/bin/python scripts/seed_ford.py            # Ford + Lincoln models/years + links to their manual pages
.venv/bin/python scripts/seed_public_guides.py   # generator safety + military manuals (public domain)
.venv/bin/python scripts/import_videos.py        # how-to videos from db/seed/cc_repair_videos.csv
.venv/bin/python api/index.py                    # http://127.0.0.1:5055
```

Database and mode come from `config.toml`; `DATABASE_URL` / `REPARROT_MODE` env vars override it.

## Deploying to Vercel

1. Create a Postgres database (Vercel Marketplace → Neon, or any hosted Postgres) and set `DATABASE_URL` on the project.
2. Run `psql "$DATABASE_URL" -f db/schema.sql` and `DATABASE_URL=... python scripts/seed_toyota.py` against it.
3. `vercel deploy` — `public/` is served statically and `/api/*` is routed to `api/index.py`.
