-- Reparrot: product manual & video directory
-- Schema version 6 (catalog tables unchanged since v4). Bump SCHEMA_VERSION in api/_sync.py whenever this file changes the catalog tables.
-- Hierarchy: category (tree) -> manufacturer -> product_model -> product_variant (year/trim/etc.) -> resources

CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS unaccent;

-- Categories form a tree, e.g. Automobiles > Cars, Household Appliances > Refrigerators
CREATE TABLE IF NOT EXISTS category (
    id          serial PRIMARY KEY,
    parent_id   int REFERENCES category(id) ON DELETE CASCADE,
    slug        text NOT NULL UNIQUE,
    name        text NOT NULL,
    sort_order  int  NOT NULL DEFAULT 0
);

-- Manufacturers (brands). One manufacturer can span many categories.
CREATE TABLE IF NOT EXISTS manufacturer (
    id          serial PRIMARY KEY,
    slug        text NOT NULL UNIQUE,
    name        text NOT NULL,
    website     text,
    external_ids jsonb NOT NULL DEFAULT '{}'   -- e.g. {"nhtsa_make_id": 448}
);

-- A model line, e.g. Toyota Camry, Generac GP3500, Whirlpool WRF555SDFZ
CREATE TABLE IF NOT EXISTS product_model (
    id              serial PRIMARY KEY,
    manufacturer_id int  NOT NULL REFERENCES manufacturer(id) ON DELETE CASCADE,
    category_id     int  NOT NULL REFERENCES category(id),
    slug            text NOT NULL,
    name            text NOT NULL,
    external_ids    jsonb NOT NULL DEFAULT '{}',
    UNIQUE (manufacturer_id, slug)
);

-- A specific variant: for vehicles a model year; for appliances a revision/sub-model.
-- year is nullable so appliances without model years still fit.
CREATE TABLE IF NOT EXISTS product_variant (
    id          serial PRIMARY KEY,
    model_id    int  NOT NULL REFERENCES product_model(id) ON DELETE CASCADE,
    year        smallint,
    variant     text NOT NULL DEFAULT '',     -- trim / sub-model / part number suffix
    attributes  jsonb NOT NULL DEFAULT '{}',  -- free-form specs (engine, fuel, wattage...)
    UNIQUE (model_id, year, variant)
);

-- Manuals, videos and other help resources.
-- Attach to a variant (most specific) or to a whole model (applies to all variants).
DO $$ BEGIN
CREATE TYPE resource_type AS ENUM (
    'owners_manual', 'service_manual', 'quick_start', 'parts_catalog',
    'warranty', 'wiring_diagram', 'video', 'other'
);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
-- How trustworthy/direct the link is
DO $$ BEGIN
CREATE TYPE link_kind AS ENUM (
    'direct',      -- links straight to the PDF/video
    'portal',      -- official manufacturer page where the doc can be found
    'search'       -- a search URL (e.g. YouTube results), a starting point only
);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE TABLE IF NOT EXISTS resource (
    id            serial PRIMARY KEY,
    model_id      int REFERENCES product_model(id)   ON DELETE CASCADE,
    variant_id    int REFERENCES product_variant(id) ON DELETE CASCADE,
    type          resource_type NOT NULL,
    link_kind     link_kind NOT NULL DEFAULT 'direct',
    title         text NOT NULL,
    url           text NOT NULL,
    language      text NOT NULL DEFAULT 'en',
    is_official   boolean NOT NULL DEFAULT false,
    source        text,                       -- where we learned of it
    last_checked  timestamptz,
    http_status   smallint,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CHECK (model_id IS NOT NULL OR variant_id IS NOT NULL),
    UNIQUE NULLS NOT DISTINCT (model_id, variant_id, url)
);

CREATE INDEX IF NOT EXISTS resource_variant_idx ON resource(variant_id);
CREATE INDEX IF NOT EXISTS resource_model_idx   ON resource(model_id);
CREATE INDEX IF NOT EXISTS model_category_idx   ON product_model(category_id);
CREATE INDEX IF NOT EXISTS variant_model_idx    ON product_variant(model_id);

-- Search: one row per model with a denormalized text blob, trigram-indexed for fuzzy match
CREATE OR REPLACE VIEW model_search AS
SELECT pm.id            AS model_id,
       pm.slug          AS model_slug,
       pm.name          AS model_name,
       m.slug           AS manufacturer_slug,
       m.name           AS manufacturer_name,
       c.slug           AS category_slug,
       c.name           AS category_name,
       min(v.year)      AS min_year,
       max(v.year)      AS max_year,
       lower(m.name || ' ' || pm.name || ' ' || c.name) AS search_text
FROM product_model pm
JOIN manufacturer m ON m.id = pm.manufacturer_id
JOIN category c     ON c.id = pm.category_id
LEFT JOIN product_variant v ON v.model_id = pm.id
GROUP BY pm.id, m.id, c.id;

CREATE INDEX IF NOT EXISTS product_model_name_trgm ON product_model USING gin (lower(name) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS manufacturer_name_trgm  ON manufacturer  USING gin (lower(name) gin_trgm_ops);

-- Base categories
INSERT INTO category (slug, name, parent_id, sort_order) VALUES
  ('automobiles', 'Automobiles', NULL, 1),
  ('generators', 'Generators', NULL, 2),
  ('household-appliances', 'Household Appliances', NULL, 3)
ON CONFLICT (slug) DO NOTHING;

INSERT INTO category (slug, name, parent_id, sort_order)
SELECT s.slug, s.name, p.id, s.ord
FROM (VALUES
  ('cars', 'Cars', 'automobiles', 1),
  ('trucks', 'Trucks', 'automobiles', 2),
  ('suvs-vans', 'SUVs & Vans', 'automobiles', 3),
  ('portable-generators', 'Portable Generators', 'generators', 1),
  ('standby-generators', 'Standby Generators', 'generators', 2),
  ('inverter-generators', 'Inverter Generators', 'generators', 3),
  ('refrigerators', 'Refrigerators', 'household-appliances', 1),
  ('washers', 'Washers', 'household-appliances', 2),
  ('dryers', 'Dryers', 'household-appliances', 3),
  ('dishwashers', 'Dishwashers', 'household-appliances', 4),
  ('ranges-ovens', 'Ranges & Ovens', 'household-appliances', 5),
  ('microwaves', 'Microwaves', 'household-appliances', 6),
  ('vacuums', 'Vacuums', 'household-appliances', 7)
) AS s(slug, name, parent_slug, ord)
JOIN category p ON p.slug = s.parent_slug
ON CONFLICT (slug) DO NOTHING;

-- v2: direct-PDF support
ALTER TYPE resource_type ADD VALUE IF NOT EXISTS 'navigation_manual' AFTER 'service_manual';
ALTER TABLE resource ADD COLUMN IF NOT EXISTS external_id text;   -- publisher's document id, e.g. Toyota pubNumber OM06158U
ALTER TABLE resource ADD COLUMN IF NOT EXISTS file_format text;   -- PDF, MP4, ...

-- v3: how-to videos attached to a whole category (e.g. all dishwashers), with attribution metadata
ALTER TABLE resource ADD COLUMN IF NOT EXISTS category_id int REFERENCES category(id) ON DELETE CASCADE;
ALTER TABLE resource ADD COLUMN IF NOT EXISTS topic text;              -- grouping, e.g. "Won't drain"
ALTER TABLE resource ADD COLUMN IF NOT EXISTS sort_order int NOT NULL DEFAULT 0;
ALTER TABLE resource ADD COLUMN IF NOT EXISTS description text;
ALTER TABLE resource ADD COLUMN IF NOT EXISTS author text;             -- creator / channel (needed for CC attribution)
ALTER TABLE resource ADD COLUMN IF NOT EXISTS license text;            -- e.g. "CC BY"
ALTER TABLE resource ADD COLUMN IF NOT EXISTS duration_seconds int;
ALTER TABLE resource ADD COLUMN IF NOT EXISTS published_on date;
ALTER TABLE resource ADD COLUMN IF NOT EXISTS thumbnail_url text;
ALTER TABLE resource ADD COLUMN IF NOT EXISTS brands text[] NOT NULL DEFAULT '{}';
ALTER TABLE resource DROP CONSTRAINT IF EXISTS resource_check;
ALTER TABLE resource DROP CONSTRAINT IF EXISTS resource_target_check;
ALTER TABLE resource ADD CONSTRAINT resource_target_check
    CHECK (num_nonnulls(model_id, variant_id, category_id) >= 1);
CREATE INDEX IF NOT EXISTS resource_category_idx ON resource(category_id);

-- Categories reorganized: Washers & Dryers split; Vacuums added
INSERT INTO category (slug, name, parent_id, sort_order)
SELECT s.slug, s.name, p.id, s.ord
FROM (VALUES ('washers', 'Washers', 2), ('dryers', 'Dryers', 3), ('dishwashers', 'Dishwashers', 4),
             ('ranges-ovens', 'Ranges & Ovens', 5), ('microwaves', 'Microwaves', 6), ('vacuums', 'Vacuums', 7))
     AS s(slug, name, ord)
JOIN category p ON p.slug = 'household-appliances'
ON CONFLICT (slug) DO UPDATE SET sort_order = EXCLUDED.sort_order;
DELETE FROM category c WHERE c.slug = 'washers-dryers'
  AND NOT EXISTS (SELECT 1 FROM product_model pm WHERE pm.category_id = c.id)
  AND NOT EXISTS (SELECT 1 FROM resource r WHERE r.category_id = c.id);

-- v4: catalog snapshots that Prepper Disks download to update their local database (online mode).
-- Stored in the database because hosted filesystems (Render, Vercel) don't persist across deploys.
CREATE TABLE IF NOT EXISTS sync_snapshot (
    id              serial PRIMARY KEY,
    version         text NOT NULL UNIQUE,        -- e.g. 20261219T030000Z-1a2b3c4d
    sha256          text NOT NULL,               -- of the gzipped file
    schema_version  int  NOT NULL,
    size_bytes      int  NOT NULL,
    counts          jsonb NOT NULL DEFAULT '{}', -- rows per table
    signature       text,                        -- ed25519 (base64) when a signing key is configured
    key_id          text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    data            bytea NOT NULL               -- gzipped JSON
);

-- v5: Prepper Disk registration and per-device quotas (online mode), and the disk's own sync state.
-- A disk registers once (first boot) and gets a device token; sync calls must carry it once the web
-- service has DEVICE_IMAGE_KEYS set. Tokens are stored hashed; IPs are stored as salted hashes.
CREATE TABLE IF NOT EXISTS device (
    id              serial PRIMARY KEY,
    public_key      text NOT NULL UNIQUE,          -- ed25519, generated on the disk at first boot
    board_serial    text,                          -- e.g. Raspberry Pi CPU serial (identifies, doesn't prove)
    machine_id      text,
    software        text,                          -- software version the disk reported
    image_key_id    text,                          -- which shared image key it registered with
    token_hash      text NOT NULL UNIQUE,          -- sha256 of the bearer token
    registered_ip   text,                          -- salted sha256
    created_at      timestamptz NOT NULL DEFAULT now(),
    token_issued_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at    timestamptz,
    last_ip         text,                          -- salted sha256
    last_version    text,                          -- snapshot version it last fetched
    revoked_at      timestamptz,
    revoked_reason  text
);
CREATE INDEX IF NOT EXISTS device_board_serial_idx ON device(board_serial);

-- Fixed-window counters: per device (sync quotas) and per IP / global (registration limits).
CREATE TABLE IF NOT EXISTS rate_counter (
    bucket          text NOT NULL,                 -- e.g. 'manifest:42', 'register-ip:<hash>'
    window_start    timestamptz NOT NULL,
    count           int NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket, window_start)
);

-- Device mode: which snapshot this disk's catalog came from (one row). Written in the same
-- transaction that replaces the catalog, so it can never disagree with the data.
CREATE TABLE IF NOT EXISTS sync_state (
    id              boolean PRIMARY KEY DEFAULT true CHECK (id),
    version         text NOT NULL,
    sha256          text NOT NULL,
    schema_version  int  NOT NULL,
    applied_at      timestamptz NOT NULL DEFAULT now(),
    source          text                           -- server URL, or 'file:<name>'
);

-- v6: manuals an owner adds on a Prepper Disk (device mode), e.g. an Audi manual downloaded by hand
-- because Audi's site needs a CAPTCHA. Keyed by brand/model slugs and year rather than catalog ids,
-- and kept out of sync snapshots, so a catalog update never removes them. Files live in
-- <storage_dir>/uploads/<sha256>.pdf.
CREATE TABLE IF NOT EXISTS owner_upload (
    id                serial PRIMARY KEY,
    manufacturer_slug text NOT NULL,
    model_slug        text NOT NULL,
    year              int,
    type              resource_type NOT NULL DEFAULT 'owners_manual',
    title             text NOT NULL,
    original_name     text,
    sha256            text NOT NULL,
    size_bytes        bigint NOT NULL,
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS owner_upload_model_idx ON owner_upload(manufacturer_slug, model_slug);
