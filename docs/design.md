# Reparrot — System Design

**Manuals, guides and videos to help you repair it.**

Status: living document · Last updated: 2026-12-20 (Chevrolet, GMC, owner uploads, catalog refresh, video look, site password, disk installer, caching, public-domain guides, Hyundai, Kia, Volkswagen, Ford, Lincoln) · Source: `docs/design.md` (PDF: `docs/Reparrot-Design.pdf`)

## 1. Purpose and scope

Reparrot helps people find the owner's manuals, service guides and how-to repair videos for the things they own:
vehicles, generators and household appliances. People can **search** ("2018 Camry", "dryer not heating") or
**browse** a hierarchy (category → brand → model → year).

The same software runs in two places:

- **Online** at reparrot.com. Manual links go straight to the publisher's PDF, and Reparrot stores no files.
- **On a Prepper Disk**, a device that keeps working without internet. Manuals are kept on the disk; one that
  isn't stored yet is downloaded the first time someone opens it, then kept.

A disk keeps its catalog current by "phoning home" to the web version and downloading a snapshot (section 8).

Current content, model years 2000–2027:

- **Toyota:** 48 models, 556 model-years, about 4,250 direct-PDF documents.
- **Honda:** 21 models, 286 model-years, about 600 direct PDFs, plus links to Honda's interactive manuals.
- **Chevrolet:** 60 models, 545 model-years, about 1,450 direct PDFs.
- **GMC:** 18 models, 220 model-years, about 740 direct PDFs.
- **Audi:** 48 models, 511 model-years. These are links to Audi's manual site, not PDFs (section 5).
- **Videos:** 46 Creative Commons repair videos across six appliance categories.

## 2. System overview

![System architecture](diagrams/architecture.svg)

| Component | Technology | Where |
|---|---|---|
| Web UI | Plain HTML, CSS and JavaScript; hash routing; no build step | `public/` |
| API and file server | Python 3, Flask, psycopg 3; run by gunicorn | `api/index.py` |
| Configuration | `config.toml`, overridden by environment variables | `api/_config.py` |
| Manual store (device mode) | Files keyed by sha256(URL), atomic writes | `api/_storage.py` |
| Catalog snapshots | Deterministic gzipped JSON, optional ed25519 signature | `api/_sync.py` |
| Database | PostgreSQL 17 with `pg_trgm` and `unaccent` | `db/schema.sql` |
| Data loading | Seed, import, prefetch and snapshot scripts | `scripts/` |
| Hosting | Render web service and Render Postgres; Cloudflare DNS | Render dashboard |
| Automation | GitHub Actions (nightly snapshot, monthly catalog refresh, design PDF) | `.github/workflows/` |

Design principles:

- **One codebase, two modes.** Device mode adds behaviour around opening a manual; everything else is shared.
- **Link to the source; don't rehost** (online). Copies are made only on a disk, and only of files Reparrot already lists.
- **Serverless-compatible.** The app keeps no local state in online mode, so it also runs on Vercel (`vercel.json`).
- **Re-runnable everything.** The schema, seed and import are idempotent; running any of them twice is harmless.

## 3. Modes and configuration

The mode is the `mode` setting at the top of `config.toml` (`"online"` or `"device"`). The `REPARROT_MODE`
environment variable overrides it; Render runs online mode. A Prepper Disk ships with `mode = "device"`.

| Setting | Environment variable | Default | Used in |
|---|---|---|---|
| `mode` | `REPARROT_MODE` | `online` | both |
| `[database] url` | `DATABASE_URL` | `postgresql://localhost/reparrot` | both |
| `[device] storage_dir` | `REPARROT_STORAGE_DIR` | `data/manuals` | device |
| `[device] fetch_missing` | `REPARROT_FETCH_MISSING` | `true` | device |
| `[device] max_file_mb` | | `250` (downloads and uploads) | device |
| `[device] uploads` | `REPARROT_UPLOADS` | `true` | device (always off online) |
| `[device] download_timeout_s` | | `180` | device |
| (secret, env only) | `SYNC_BUILD_TOKEN` | unset, so build endpoint is off | online |
| (secret, env only) | `SYNC_SIGNING_KEY` | unset, so snapshots are unsigned | online |
| `[cache] enabled` | `REPARROT_CACHE` | `auto` (on online, off on a disk) | both |
| `[cache] ttl_s` | `REPARROT_CACHE_TTL` | `300` | both |
| (secret, env only) | `SITE_PASSWORD` | unset, so the site is public | both |
| (secret, env only) | `DEVICE_IMAGE_KEYS` | unset, so sync is open and registration is off | online |
| (secret, env only) | `CF_ORIGIN_SECRET` | unset, so `CF-Connecting-IP` is trusted as is | online |
| (env only) | `DEVICE_IP_SALT` | derived from the image keys | online |
| `[sync] manifest_per_hour`, `snapshot_per_day` | | `12`, `10` per device | online |
| `[sync] registrations_per_ip_per_day`, `registrations_per_hour` | | `5`, `100` | online |
| `[sync] server` | `REPARROT_SYNC_SERVER` | `https://reparrot.com` | device |
| `[sync] image_key_file` | `REPARROT_IMAGE_KEY_FILE` (or `REPARROT_IMAGE_KEY`, the key itself) | `data/device/image.key` (on the card, never in git) | device |
| `[sync] identity_dir` | `REPARROT_IDENTITY_DIR` | `data/device` | device |
| `[sync] snapshot_public_key` | `REPARROT_SNAPSHOT_PUBLIC_KEY` | empty, so signatures aren't required | device |

`REPARROT_CONFIG` points at a different config file. Secrets are never read from `config.toml`, so they can't be
committed by mistake.

## 4. Data model

![Data model](diagrams/data-model.svg)

- **category** is a tree: Automobiles → Cars / Trucks / SUVs & Minivans; Household Appliances → Washers, Dryers…
- **product_model** belongs to one manufacturer and one category; **product_variant** is a model-year (plus an
  optional trim or variant).
- **resource** is anything you can open: a manual, guide, warranty booklet or video.
    - It attaches to a variant (year-specific manual), a model, or a category (how-to videos that span brands).
    A CHECK constraint requires at least one.
    - `link_kind` says what the URL is: `direct` (the PDF itself), `portal` (a publisher page) or `search` (a
    search page). Only `direct` PDFs can be stored on a disk.
    - Video fields: `topic` and `sort_order` (grouping and troubleshooting order), `author`, `license`,
    `duration_seconds`, `published_on`, `thumbnail_url`, `language` (spoken), `brands[]`.
- **model_search** (view) flattens maker + model + category into one lower-cased search text with trigram indexes.
- **sync_snapshot**, **device** and **rate_counter** are web-only bookkeeping for disk updates and device
  access (section 8). **sync_state** is disk-only: which snapshot the local catalog came from.
- **owner_upload** is disk-only: manuals an owner added by hand (section 6). Rows name the brand, model and year
  by slug rather than by catalog id and are not part of snapshots, so a catalog update never touches them.

Schema changes are made in `db/schema.sql`, which is idempotent (`IF NOT EXISTS`, guarded `ALTER`s) and run with
`psql -f`. The schema is at version 6 (catalog tables unchanged since 4). Bump `SCHEMA_VERSION` in `api/_sync.py` when catalog tables change.

## 5. Data ingestion

**Toyota (`scripts/seed_toyota.py`).**

1. NHTSA vPIC (`GetModelsForMakeYear`, vehicle types car, truck, MPV) lists Toyota models for each year.
2. For each model-year, Toyota's downloads API
   (`toyota.com/service/tcom/cs/manuals/downloads/<model>/<year>`) returns direct PDF links on
   `assets.sipb.toyota.com`. Aliases cover naming differences (for example `C-HR`, and hybrid-only years filed as `<model> hv`).
3. toyota.com throttles bursts, so lookups use 2 workers with exponential backoff.
4. A variant's toyota.com documents are replaced only when every lookup for it succeeded, so a throttled run
   never deletes good data.
5. `--only` limits a run to certain models; `--check` samples links.

**Honda (`scripts/seed_honda.py`).** Same NHTSA step. Honda's Owner's Manuals page (mygarage.honda.com) is a
Salesforce site, and its public calls (no login) supply the rest:

1. `FindProductController.getProductChooserData` lists every year, model and trim with Honda's model code.
2. Honda's names ("Civic Sedan", "Civic Coupe") are matched to NHTSA's ("Civic") by leading words, longest
   match winning.
3. `OwnManualsApiController.getManualByModelIdAuto` returns a model-year's manuals for every body style, mostly
   direct PDFs on `content.services.honda.com`. Newer models also list an "Interactive Owner's Manual" web
   page, stored as a manufacturer-site link.
4. The Salesforce app version is read from the live page on each run, because it changes when Honda deploys.

**Chevrolet and GMC (`scripts/seed_gm.py`).** Same NHTSA step. The Manuals & Guides pages on chevrolet.com
and gmc.com query a public search index (no login) in which every PDF carries years, brands, a document kind
and GM model codes:

1. One query per brand and year, one request a second, returns every document for that year.
2. Model codes are matched to NHTSA names: exact (`SIERRA`), then base model (`SILVERADO_HD` to Silverado),
   then broader codes (`BOLT` to Bolt EV and Bolt EUV). A few names are mapped by hand (`S-10 Pickup` is `S10`).
3. A model with no documents of its own gets its base model's (Yukon XL gets Yukon's, which cover both).
4. GM-wide inserts tagged with three or more brands are skipped, as are medium-duty papers on pickup pages.

**Audi (`scripts/seed_audi.py`).** Same NHTSA step. Audi's manual site (ownersmanual.audi.com, model year
2008+) is protected by a CAPTCHA and anti-bot challenge, so Reparrot does not collect from it. Each model-year
gets one manufacturer-site link there, where the owner enters a VIN. A disk can't fetch these, so it prompts the owner to upload their own copy (section 6).

**Hyundai and Kia (`scripts/seed_hyundai.py`, `scripts/seed_kia.py`, shared `scripts/_hmg_manuals.py`).**
Same NHTSA step. Both manual sites (ownersmanual.hyundai.com, ownersmanual.kia.com) run one app on a public
JSON API, and their robots.txt allows crawling. For the U.S. (country `B28`, `en_US`) the scripts list the
models, each model's years and project codes, then each year's manuals:

- A direct PDF (`full_pdf/<code>/<year>/en_US`), or
- an older PDF viewer whose PDF file name is read from the viewer's script, or
- web pages only (many newer Kia years), stored as a publisher-site link that disks can't keep yet.

Site names are matched to NHTSA's, ignoring powertrain suffixes (Hybrid, (P)HEV, Electric). Aliases cover
export names (Kia Cerato → Forte, K9 → K900). Coverage is what the sites list, mostly 2014 on.
First run: Hyundai 132 PDFs and 1 link; Kia 54 PDFs and 75 links.

**Volkswagen (`scripts/seed_vw.py`).** Like Audi: VW of America shows manuals (2012 on) only by VIN on
vw.com, so each model-year links there and disks prompt the owner to upload a copy.

**Ford and Lincoln (`scripts/seed_ford.py`).** Links only, like Audi and VW, for a different reason:
ford.com, lincoln.com and Ford's document server (fordservicecontent.com) answer automated requests with
HTTP 403 from their bot protection, even for robots.txt. Each model-year from 2014 (where the sites' pickers
start) links to the brand's Owner Manuals page, where the owner picks year and model and can download
the PDF; disks prompt for an upload.

**Public-domain guides (`scripts/seed_public_guides.py`).** A hand-checked list of U.S. Government works,
organized by topic under one catalog brand, "Guides & Field Manuals". It is marked `public_domain`, which
keeps it out of brand lists. Topics are models without model years, with documents attached to the model,
and each title ends with its publisher, e.g. "(🪖 U.S. Army, 1941)". The topics are Generator & Power Outage
Safety, Generators & Field Power, Military Generator Sets, and Vehicle & Engine Maintenance:

- Generator safety from CPSC, Ready.gov/FEMA, CDC and OSHA.
- Military manuals for generators and field power (TM 5-685, FM 5-424, FM 3-34.480), tactical generators
  (30 kW and 60 kW Tactical Quiet, 10 kW MEP-003A), and vehicle and engine maintenance (1940s War Department
  TMs and a 1946 Navy diesel manual).
- Post-1950 military manuals are included only if marked "Approved for public release; distribution is
  unlimited". The 1940s War Department manuals predate that system and are published by GPO on govinfo.gov.
- Sources allow scripted downloads (govinfo.gov, cpsc.gov, ready.gov, the UNT web archive of
  armypubs.army.mil, archive.org), so disks can store copies. CDC and OSHA refuse them, so those two are
  publisher-site links that disks don't try to store.
- Re-running replaces each listed model's documents. `--check` tests every direct link.

**Shared code.** `scripts/_vehicle_seed.py` holds the NHTSA step, the idempotent write, the link check and
the snapshot rebuild. A brand supplies only its document lookup. NHTSA blocks bursts, so it is queried one
request at a time with backoff; don't run several seeders at once.

**Videos (`scripts/import_videos.py`).**

- Reads `db/seed/cc_repair_videos.csv` (category, topic, title, channel, url, video id, duration, published,
  license, language, brands, description). Each video was checked by hand to carry YouTube's CC BY license.
- Upserts by URL and removes videos no longer listed. Re-running it is a no-op.
- Spoken language comes from the video's original audio track; non-English videos get an "X audio" tag.

**After either script** finishes, it rebuilds the sync snapshot so disks see the change (section 8).

**Prefetch (`scripts/prefetch.py`, device).** Bulk-downloads direct PDFs into a disk's store before it ships,
with filters for type, make, model and years, and a dry run that estimates size. Estimates: everything is about
33 GB; owner's manuals and quick references from 2015 on are about 21 GB. Files already stored are skipped.

## 6. Request flows

**Browse and search.** The UI calls the JSON API and renders pages client-side (`#/c/<category>`,
`#/b/<brand>`, `#/p/<maker>/<model>/<year>`, `#/videos/<category>`, `#/search?q=`).

Search pulls out a year if one is given, then requires every word to match:

- models are matched by substring or trigram similarity over `model_search`;
- videos are matched by word start;
- words of 2 letters or fewer must match whole words;
- fuzzy matching applies only to words of 4 or more letters, so "ge" doesn't match "charge".

The type-ahead mixes models and videos.

### Opening a manual

![Opening a manual](diagrams/manual-open.svg)

**Device-mode safety.**

- `/files/<id>` only ever downloads URLs already in the database, so it can't be used to fetch arbitrary
  addresses.
- Downloads are capped in size, must start with `%PDF-`, are written to a temporary file and renamed into
  place, and are de-duplicated with a per-URL lock (8 simultaneous opens produce one download).

### Owner uploads (disk only)

Some manuals can't be downloaded automatically. Audi's site needs a CAPTCHA and a VIN, and some years have no
public PDF at all. On a disk, the owner can add the manual themselves:

- Model-year pages with no storable PDF show an **"Add the manual for your …"** box: why it's missing (for Audi,
  the CAPTCHA), the steps (open the maker's site when online, download the PDF), and an upload form. Pages
  that already have a PDF offer the same form, folded away.
- `POST /api/uploads` takes the PDF with brand, model, year, title and type. The year must be in the catalog,
  the file must start with `%PDF-` and fit within `max_file_mb`. It's written to a temporary file and renamed
  into `<storage_dir>/uploads/<sha256>.pdf`, so identical files are kept once.
- Uploads are listed with the model-year's other documents, marked "Added by you", and can be removed. The
  file is deleted when nothing else refers to it.
- Uploads are a disk feature only. The public site never accepts them, which avoids moderation and copyright
  questions; the endpoints return 404 there.

**Videos** link to YouTube. Making local copies for disks is on the roadmap.

## 7. API

| Method and path | Purpose |
|---|---|
| `GET /api/health` | Status, mode, database host, model and resource counts (Render health check) |
| `GET /api/config` | Mode, and `fetch_missing` and `uploads` on a disk (the UI shows a mode badge) |
| `GET /api/categories`, `GET /api/categories/<slug>` | Category tree with counts and each top-level category's brands; a category's brands, models and videos |
| `GET /api/manufacturers`, `GET /api/manufacturers/<slug>` | Brands; a brand's models |
| `GET /api/models/<maker>/<model>` | A model's years and resources (with `stored` flags on a disk) |
| `GET /api/search?q=` | Matching models, videos, and documents filed on a whole model (the public-domain guides; matched on title and document number such as "TM 9-2810") |
| `GET /api/videos` | All videos grouped by category and topic |
| `GET /api/guides` | Public-domain guide topics with document counts and their first few titles, for the home page. Brands marked `public_domain` are left out of brand lists |
| `GET /files/<id>` | Online: redirect to the source. Device: the flow in section 6 |
| `POST /api/uploads`, `DELETE /api/uploads/<id>` | Add or remove an owner's manual (device, uploads on) |
| `GET /files/upload/<id>` | Serve an owner's upload (device, uploads on) |
| `GET /api/devices/challenge` | Short-lived, server-signed registration nonce (online, device access on) |
| `POST /api/devices/register` | Register a disk; returns `{device_id, token}` (online, device access on) |
| `GET /api/sync/manifest` | Latest snapshot description; ETag, so `304` when unchanged. Device token required when access is on |
| `GET /api/sync/snapshot/<version>.json.gz` | A snapshot file; immutable; `latest.json.gz` redirects. Device token required when access is on |
| `POST /api/sync/build` | Build a snapshot now; bearer `SYNC_BUILD_TOKEN`; 404 when unset (online only) |

Errors are logged with a traceback and returned as JSON: `503` if the database is unreachable, `500` otherwise.
Everything else under `/` is the static UI.

## 8. Device updates ("phone home")

![Catalog sync](diagrams/sync-sequence.svg)

**Approach:** a one-way pull of a full, versioned snapshot. The catalog is small (about 105 KB gzipped for about
5,500 rows), so sending all of it is simpler and safer than tracking individual changes. This holds until the
catalog is around 100 times bigger; a change feed could be added then behind the same manifest.

**Snapshot format.**

- Gzipped JSON: `{"format": "reparrot-snapshot", "format_version": 1, "schema_version": N, "tables": {name:
  {"columns", "rows"}}}`.
- Tables are listed parents first: category, manufacturer, product_model, product_variant, resource.
- Serialization is deterministic (sorted keys, fixed gzip timestamp), so the same data gives the same bytes and
  the same sha256. That is how "nothing changed" is detected.
- The version name is `<UTC timestamp>-<first 8 hex of sha256>`.

**When snapshots are built.**

- At the end of the vehicle seeders and `import_videos.py`.
- Nightly by GitHub Actions at 08:17 UTC, which calls `POST /api/sync/build` and retries while a sleeping
  instance wakes up.
- On the first manifest request if none exists.
- By hand with `scripts/build_snapshot.py`.

An unchanged catalog never creates a new snapshot. The newest 14 are kept. They are stored in the database
because hosted filesystems don't survive deploys. A Postgres advisory lock prevents two builders from racing.

**Integrity and trust.**

- Disks only call HTTPS endpoints. They never hold database credentials.
- Every download is checked against the manifest's sha256.
- With `SYNC_SIGNING_KEY` set, each snapshot is signed (ed25519) over format, schema version, version name and
  sha256. A disk with `snapshot_public_key` set refuses unsigned or badly signed snapshots.
  `scripts/sync_keygen.py` makes the key pair.
- A disk refuses a snapshot whose `schema_version` is newer than its software and reports "software update
  needed" rather than applying it partly.

### Device access: limiting scraping

**The constraint.** Every disk boots a copy of the same card, so nothing on the card can prove a request
comes from a real disk. A secret in the image belongs to anyone who copies the card, and any ID a disk reports
can be invented. The goal is therefore: every caller is identified, rate-limited and revocable, and minting
identities is slow. It is not a guarantee that only real disks get in. (Tying a disk to a purchase, for example
an order number entered at setup, is the stronger next tier; registration can accept that later without
changing disks.)

**How it works** (switched on by setting `DEVICE_IMAGE_KEYS` on the web service; until then sync stays open):

1. **First run.** The disk makes its own ed25519 key pair and reads its board serial (Raspberry Pi CPU serial)
   and the shared image key from the card.
2. **Registration.** It fetches a server-signed nonce (disks have no real-time clock, so client timestamps can't
   be trusted). It then posts its public key and serial, an HMAC of the message using the image key ("this is
   our card image"), and a signature with its own key ("I hold this identity").
3. **Token.** The server returns a device token. Only its sha256 is stored, and the disk keeps it in a file
   only its user can read.
4. **Registration limits.** New identities are limited per network per day (default 5) and overall per hour
   (default 100). Re-registering an existing key, for example after losing the token, rotates its token and
   doesn't count. A new key from the same board serial (a re-flashed card) retires the old identity.
5. **Sync.** Calls carry `Authorization: Bearer <token>`. They are checked against revocation and per-device
   quotas (default 12 manifest checks an hour, 10 snapshot downloads a day), and over-quota calls get `429` with
   `Retry-After`. A disk whose token is unknown re-registers automatically.
6. **Admin.** `scripts/devices.py` lists devices and today's busiest counters, revokes or restores a device,
   or revokes every device registered with a leaked image key.

**Rotating the image key.** Each new card image can get a new key (`sync_keygen.py --image-key`).
`DEVICE_IMAGE_KEYS` holds several keys separated by commas, so old and new images both work during a
changeover. Already-registered disks keep working because their token, not the image key, is what sync checks.

**Client IPs behind Cloudflare.** Per-network limits use `CF-Connecting-IP`. Because anyone can send that header
straight to the Render URL, a Cloudflare Transform Rule adds `X-Reparrot-Origin: <CF_ORIGIN_SECRET>` to every
request. With the secret set, the header is trusted only when it is present. IPs are stored only as salted hashes.

**What it doesn't stop:** the public website shows the same catalog to anyone. Protecting the website itself is
Cloudflare's job (rate limiting and bot rules on `/api/*`).

**Disk side** (`scripts/device_sync.py`, run at boot and daily):

1. register if needed;
2. fetch the manifest with `If-None-Match`;
3. on a change, download and verify the snapshot;
4. replace the catalog tables and record the version in `sync_state`, all in one transaction, so losing power
   mid-update leaves the old catalog intact.

`--status` shows the identity and catalog version. Downloaded PDFs are untouched because they're keyed by URL.

## 9. Deployment and operations

**Prepper Disk (device).** `scripts/build_disk_package.sh` builds `dist/reparrot-disk-<version>.tar.gz`
(about 50 KB). On a disk with internet (Raspberry Pi OS 64-bit Bookworm, with nginx serving `/library/www/html`, PostgreSQL and
Python already installed),
`sudo ./install.sh` from the unpacked package:

1. checks the PostgreSQL and Python 3.11+ already on the disk (running, with the `pg_trgm` and `unaccent`
   extensions, and able to make a virtualenv), installs nothing from apt, and creates a `reparrot` system user;
2. puts the code in `/library/www/html/reparrot` (with its virtualenv) and data in `/library/reparrot-data`
   (manuals, owner uploads, device identity), which is outside the web root; settings go in
   `/etc/reparrot/reparrot.env`;
3. creates the `reparrot` database (owned by `reparrot`, peer authentication over the local socket; a superuser
   adds the two extensions) and runs `db/schema.sql`;
4. installs `reparrot.service` (gunicorn on 127.0.0.1:5055) and `reparrot-sync.timer` (daily, randomized by up to
   6 hours so clones don't call home together);
5. adds a `/reparrot/` location to nginx. On Internet-in-a-Box-style images it drops a file in `conf.d`, otherwise
   it includes a snippet in the `/library/www/html` server block. nginx sends `X-Forwarded-Prefix`, which the
   app trusts only in device mode, and the UI uses relative URLs. A change nginx rejects is undone;
6. downloads the catalog, then optionally pre-loads manuals in the background (`reparrot-prefetch`): none,
   owner's manuals and quick references from 2015 on (about 15 GB), or everything (about 62 GB).
   A curated list of popular manuals is planned.

Re-running it upgrades: code is replaced, while the database, data, settings and identity stay.
`tools/status.sh` and `tools/uninstall.sh` (`--purge` removes data) are installed with the code.

**Render (online).**

- Web service on branch `main`. Build: `pip install -r requirements.txt`. Start:
  `gunicorn --chdir api index:app --bind 0.0.0.0:$PORT --workers 2 --timeout 120`.
- Health check: `/api/health`.
- Environment: `DATABASE_URL` (the Render **internal** database URL), `SYNC_BUILD_TOKEN`, and optionally
  `SYNC_SIGNING_KEY`, `DEVICE_IMAGE_KEYS` and `CF_ORIGIN_SECRET`.
- Every push to `main` redeploys.

**Database changes.** Run `db/schema.sql` against the Render database (external URL) before deploying code that
needs it, then re-run seed or import scripts as needed. All of them are safe to repeat.

**Cloudflare.** reparrot.com is proxied by Cloudflare to the Render service (Render's custom-domain setup).

**Caching.** With `[cache]` on (the website's default):

- Catalog API responses (categories, brands, models, search, videos) are kept in each worker's memory for
  `ttl_s` (5 minutes), in a capped LRU. Seed writes therefore show within 5 minutes. `/api/health` reports
  hits and misses.
- They're sent `Cache-Control: private, max-age=ttl_s`: the browser may reuse them, Cloudflare may not (that
  matters while `SITE_PASSWORD` is on).
- The UI keeps responses for the same time, so pages already seen open instantly.
- It's off on disks, whose pages show live "On this device" and upload state. If turned on there, uploads,
  removals and new downloads clear it.
- Always on: database connections come from a pool (`psycopg-pool`) instead of being opened per query, and
  the UI keeps the current page up while the next loads, dimming it only after 250 ms. A slow earlier page
  can't overwrite a newer one.
- At launch, once the password is off, Cloudflare edge caching of `/api/*` GETs is the next step for volume.

- Cloudflare tells browsers to keep CSS and JS for hours, so the app serves `index.html` with `no-cache` and
  loads `app.js?v=<hash>` and `styles.css?v=<hash>`. A new hash after every change means visitors get it on
  their next page load.

- A Transform Rule adds the `X-Reparrot-Origin` request header (value `CF_ORIGIN_SECRET`).
- A rate-limiting rule on `/api/*` protects the public site.

**GitHub Actions.**

- `nightly-snapshot.yml` (secret `SYNC_BUILD_TOKEN`).
- `monthly-catalog-refresh.yml` re-runs every brand's seed against the production database on the 3rd of each
  month (secret `DATABASE_URL`, the external URL; optional `SYNC_SIGNING_KEY`). It picks up new NHTSA models
  and years and newly published manuals. Seeds run one at a time, and a failed one doesn't stop the rest; the
  job fails at the end so GitHub emails a notice. "Run workflow" can run chosen seeds by hand.
- `design-doc.yml` rebuilds this PDF when its sources change.
- Scheduled workflows run only on the repository's **default branch**, which should be `main`.

**Logging.**

- At startup the app logs its mode and database, then the outcome of a database check: OK, can't connect, no
  tables, or no products.
- Every failed request is logged with a traceback.
- A missing `DATABASE_URL`, the most common setup mistake, is called out by name.

**Local development.** Homebrew PostgreSQL 17 and a `.venv`. Run `python api/index.py`
(`REPARROT_MODE=device` for disk behaviour). See `README.md`.

## 10. Security and licensing

- **No database credentials on disks.** Each disk holds only its own device token and key pair, plus the shared
  image key, which is treated as eventually public. The build endpoint needs a token, compared in constant time,
  and is disabled without one.
- **Site password** (pre-launch). With `SITE_PASSWORD` set, every page and API call needs a sign-in at `/login`.
  The cookie is an HMAC of the password (HttpOnly, 30 days), so changing the password signs everyone out. Every
  try counts toward a limit of 20 per address per hour, checked before the password. Pages carry
  `X-Robots-Tag: noindex`. Still open: `/api/health` (Render's check) and `/api/sync/*` and `/api/devices/*`,
  so Prepper Disks keep updating; set `DEVICE_IMAGE_KEYS` to lock those down as well.
- **Device access** (section 8): per-device tokens stored hashed, quotas, registration limits, revocation.
- **This repository is public.** Image keys, tokens and signing keys must never be committed.
- **No open proxy.** Device mode fetches only URLs that are already in the catalog, as direct PDFs, with size
  and content checks.
- **Owner uploads** exist only on a disk, whose web UI is reachable only on the disk's own network. They're
  checked as PDFs and size-limited, stored under content-hash names (never the uploaded file name), and
  served with a PDF content type.
- **Secrets** live only in environment variables (Render, GitHub secrets), never in `config.toml` or git.
- **Content.**
    - Manuals stay the publisher's. Online mode links to them; a disk keeps a copy for its owner's offline use.
    - Where a publisher blocks automated access (Audi's CAPTCHA), Reparrot doesn't get around it. It links to the
    site, and on a disk the owner can download their own manual and upload it.
    - Videos are Creative Commons Attribution (verified on each video's page) and credited by channel.
    - Before making local video copies, re-check licenses. One video (Don Bishop's dryer thermostat) has a
    description that contradicts its CC BY label.

## 11. Roadmap and open questions

1. On the disk: a systemd timer for `device_sync.py`, and a "Check for updates" button in the UI.
2. Stronger device access if needed: activation with an order number at setup.
3. Local copies of videos for disks, with attribution kept alongside.
4. More brands, and generators, which have no data yet.
5. A periodic link checker that fills in `last_checked` and `http_status`.
6. Batched writes in the vehicle seeders. It currently writes in one long transaction at the end, which is slow over
   the network.
7. Optional: applying a snapshot from a USB stick, for disks that rarely go online.

Open questions: how often disks are online; the disk-space budget for automatic pre-downloads of newly listed
manuals.

## 12. Keeping this document current

This file is the source of truth for the design.

- Edit `docs/design.md` for text, and `docs/diagrams.py` for diagrams.
- Run `python docs/build.py` to regenerate the SVGs and `docs/Reparrot-Design.pdf`, then commit them together.
- If someone edits the text on GitHub without rebuilding, the `design-doc` workflow rebuilds the PDF and commits it.

Update this document whenever a change affects components, modes, data model, APIs, sync or deployment.
