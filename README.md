# Reparrot

Find owner's manuals, service guides and how-to videos for automobiles, generators and household appliances.

## Layout

| Path | What |
|---|---|
| `db/schema.sql` | Postgres schema (idempotent — safe to re-run) + base category tree |
| `scripts/seed_toyota.py` | Seeds Toyota models/years from NHTSA vPIC, then pulls **direct PDF links** (owner's manuals, quick reference, navigation, warranty) from the JSON endpoint behind toyota.com's Manuals & Warranties page |
| `api/index.py` | Flask JSON API (also serves `public/` in local dev). Vercel runs it as a Python function. |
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

## Local dev

```sh
brew install postgresql@17 && brew services start postgresql@17
createdb reparrot
psql reparrot -f db/schema.sql
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/seed_toyota.py          # ~10 min; 2 workers + backoff because toyota.com throttles bursts
.venv/bin/python api/index.py                    # http://127.0.0.1:5055
```

`DATABASE_URL` defaults to `postgresql://localhost/reparrot`.

## Deploying to Vercel

1. Create a Postgres database (Vercel Marketplace → Neon, or any hosted Postgres) and set `DATABASE_URL` on the project.
2. Run `psql "$DATABASE_URL" -f db/schema.sql` and `DATABASE_URL=... python scripts/seed_toyota.py` against it.
3. `vercel deploy` — `public/` is served statically and `/api/*` is routed to `api/index.py`.
