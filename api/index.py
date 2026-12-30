"""Reparrot API. Runs locally (python api/index.py) and on Vercel's Python runtime (exports `app`)."""
import hashlib
import hmac
import html
import logging
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from functools import lru_cache, wraps
from pathlib import Path

import psycopg
from psycopg_pool import ConnectionPool
from flask import Flask, abort, jsonify, make_response, redirect, request, send_file, send_from_directory
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from werkzeug.exceptions import HTTPException

sys.path.insert(0, os.path.dirname(__file__))
import _config  # noqa: E402
import _devices  # noqa: E402
import _sync  # noqa: E402
from _storage import FetchError, ManualStore, UploadError  # noqa: E402

PUBLIC = Path(__file__).resolve().parent.parent / "public"
CONFIG = _config.load()
STORE = ManualStore(CONFIG.storage_dir, CONFIG.max_file_bytes, CONFIG.download_timeout_s) \
    if CONFIG.device else None

app = Flask(__name__, static_folder=None)
if CONFIG.device:
    # On a disk the app sits behind the disk's own nginx at a prefix such as /reparrot/; nginx passes it in
    # X-Forwarded-Prefix so redirects and server-made pages point the right way. (Not trusted online.)
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0, x_prefix=1)
if CONFIG.uploads:
    app.config["MAX_CONTENT_LENGTH"] = CONFIG.max_file_bytes + (1 << 20)  # file plus form fields

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("reparrot")


def _db_host() -> str:
    try:
        info = conninfo_to_dict(CONFIG.database_url)
        return f"{info.get('host', '?')}:{info.get('port', '5432')}/{info.get('dbname', '?')}"
    except Exception:  # noqa: BLE001
        return "unparseable DATABASE_URL"


log.info("Reparrot starting: mode=%s database=%s (DATABASE_URL %s)", CONFIG.mode, _db_host(),
         "set" if os.environ.get("DATABASE_URL") else "NOT set; using config.toml")


def _startup_db_check() -> None:
    """Log whether the database is reachable and seeded, so a bad deploy shows up in the logs at boot."""
    try:
        with psycopg.connect(CONFIG.database_url, connect_timeout=5) as conn:
            models, resources = conn.execute(
                "SELECT (SELECT count(*) FROM product_model), (SELECT count(*) FROM resource)").fetchone()
    except psycopg.OperationalError as e:
        log.error("Database check FAILED: can't connect to %s. Check DATABASE_URL. (%s)",
                  _db_host(), str(e).strip().splitlines()[0])
    except psycopg.errors.UndefinedTable:
        log.error("Database check FAILED: %s has no tables. Run db/schema.sql against it.", _db_host())
    except Exception:  # noqa: BLE001 - never block startup on the check itself
        log.exception("Database check FAILED with an unexpected error")
    else:
        if models:
            log.info("Database check OK: %d models, %d resources", models, resources)
        else:
            log.warning("Database check: connected, but no products. Run scripts/seed_toyota.py.")


_startup_db_check()


@app.errorhandler(Exception)
def handle_error(e):
    """Log every unexpected error with its traceback; give the browser a readable reason."""
    if isinstance(e, HTTPException):
        if request.path.startswith("/api/") and e.code != 404:
            msg = (f"That file is larger than {CONFIG.max_file_bytes // 2**20} MB." if e.code == 413
                   else e.description)
            return jsonify({"error": msg}), e.code
        return e
    log.exception("Error handling %s %s", request.method, request.path)
    if isinstance(e, psycopg.OperationalError):
        msg, status = f"Can't connect to the database ({_db_host()}). Check DATABASE_URL.", 503
    elif isinstance(e, (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedObject)):
        msg, status = "The database is missing its tables. Run db/schema.sql against it.", 500
    else:
        msg, status = "Internal error; see the server logs.", 500
    return jsonify({"error": msg}), status


# Connections are kept open and reused (opening one to a hosted database costs more than most queries).
# Opened on first use, so the app still starts, and reports clearly, when the database is down.
_pool = ConnectionPool(CONFIG.database_url, min_size=1, max_size=8, open=False, timeout=10,
                       kwargs={"row_factory": dict_row}, check=ConnectionPool.check_connection,
                       max_idle=300, name="reparrot")
_pool_lock = threading.Lock()


def _db():
    if _pool.closed:
        with _pool_lock:
            if _pool.closed:
                _pool.open(wait=False)
    return _pool.connection()


def q(sql: str, params=(), one=False):
    with _db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return (rows[0] if rows else None) if one else rows


# ---------- Response cache ([cache] in config.toml; on for the website, off on disks by default) ----------
class _TTLCache:
    """Per-process LRU of finished JSON responses. Entries expire after ttl seconds, so data the seed
    scripts write straight into the database appears within ttl without telling the app."""

    def __init__(self, ttl: int, max_entries: int):
        self.ttl, self.max = ttl, max_entries
        self._d: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key: str) -> bytes | None:
        with self._lock:
            hit = self._d.get(key)
            if hit and hit[0] > time.monotonic():
                self._d.move_to_end(key)
                self.hits += 1
                return hit[1]
            self._d.pop(key, None)
            self.misses += 1
            return None

    def put(self, key: str, body: bytes) -> None:
        with self._lock:
            self._d[key] = (time.monotonic() + self.ttl, body)
            self._d.move_to_end(key)
            while len(self._d) > self.max:
                self._d.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


CACHE = _TTLCache(CONFIG.cache_ttl_s, CONFIG.cache_max_entries) if CONFIG.cache else None


def cache_clear() -> None:
    """After changes the app makes itself (owner uploads, a newly stored manual), so pages show them now."""
    if CACHE is not None:
        CACHE.clear()


def cached(view):
    """Cache a catalog GET by its full path and query. Browsers may reuse it for the same time; "private",
    so a shared cache such as Cloudflare never hands a password-protected page to someone signed out."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if CACHE is None:
            return view(*args, **kwargs)
        key = request.full_path
        body = CACHE.get(key)
        status = "HIT"
        if body is None:
            resp = make_response(view(*args, **kwargs))
            if resp.status_code != 200:
                return resp
            body = resp.get_data()
            CACHE.put(key, body)
            status = "MISS"
        return body, 200, {"Content-Type": "application/json", "X-Cache": status,
                           "Cache-Control": f"private, max-age={CONFIG.cache_ttl_s}"}
    return wrapper


def storable(r: dict) -> bool:
    """Resources the on-device store downloads and serves: direct PDF links."""
    return r.get("link_kind") == "direct" and (r.get("file_format") or "").upper() == "PDF"


def present(resources: list[dict]) -> list[dict]:
    """Shape resource links for the configured mode.

    online: links go straight to the publisher.
    device: direct downloads go through /files/<id>, which serves the stored copy (fetching it
            first if needed); `stored` says whether it's already on the device.
    """
    for r in resources:
        r["stored"] = False
        if CONFIG.device and storable(r):
            r["source_url"] = r["url"]
            r["stored"] = STORE.has(r["url"])
            r["url"] = f"files/{r['id']}"  # relative: the UI may live under a prefix like /reparrot/
    return resources


@app.get("/api/health")
def health():
    """Quick check that the database is reachable and seeded."""
    counts = q("""SELECT (SELECT count(*) FROM product_model) AS models,
                         (SELECT count(*) FROM resource) AS resources""", one=True)
    cache = {"on": CACHE is not None}
    if CACHE is not None:
        cache.update(ttl_s=CACHE.ttl, entries=len(CACHE._d), hits=CACHE.hits, misses=CACHE.misses)
    return jsonify({"status": "ok", "mode": CONFIG.mode, "database": _db_host(), **counts, "cache": cache,
                    **({"warning": "Database has no products; run scripts/seed_toyota.py"}
                       if not counts["models"] else {})})


@app.get("/api/config")
def config():
    return jsonify({"mode": CONFIG.mode, "fetch_missing": CONFIG.fetch_missing if CONFIG.device else None,
                    "uploads": CONFIG.uploads, "max_upload_mb": CONFIG.max_file_bytes // 2**20,
                    "cache_s": CONFIG.cache_ttl_s if CONFIG.cache else 0})


VIDEO_COLS = """r.id, r.title, r.url, r.external_id, r.topic, r.description, r.author, r.license,
                r.duration_seconds, r.published_on, r.thumbnail_url, r.brands, r.language,
                c.slug AS category_slug, c.name AS category_name"""


def _video_rows(where: str = "TRUE", params=()) -> list[dict]:
    rows = q(f"""SELECT {VIDEO_COLS} FROM resource r JOIN category c ON c.id = r.category_id
                 WHERE r.type = 'video' AND {where}
                 ORDER BY c.sort_order, r.sort_order, r.id""", params)
    for r in rows:
        r["published_on"] = r["published_on"].isoformat() if r["published_on"] else None
    return rows


def group_videos(rows: list[dict]) -> list[dict]:
    """[{slug, name, count, topics: [{topic, videos: [...]}]}], keeping curated order."""
    cats: dict[str, dict] = {}
    for v in rows:
        c = cats.setdefault(v["category_slug"], {"slug": v["category_slug"], "name": v["category_name"],
                                                 "count": 0, "topics": {}})
        c["count"] += 1
        c["topics"].setdefault(v["topic"] or "Other", []).append(v)
    return [{**c, "topics": [{"topic": t, "videos": vs} for t, vs in c["topics"].items()]}
            for c in cats.values()]


@app.get("/api/videos")
@cached
def videos():
    return jsonify(group_videos(_video_rows()))


@app.get("/api/categories")
@cached
def categories():
    rows = q("""
        SELECT c.id, c.parent_id, c.slug, c.name,
               (SELECT count(*) FROM product_model pm
                 WHERE pm.category_id = c.id
                    OR pm.category_id IN (SELECT id FROM category k WHERE k.parent_id = c.id)) AS model_count,
               (SELECT count(*) FROM resource r
                 WHERE r.category_id = c.id
                    OR r.category_id IN (SELECT id FROM category k WHERE k.parent_id = c.id)) AS video_count
        FROM category c ORDER BY c.sort_order, c.name""")
    by_id = {r["id"]: {**r, "children": [], "brands": []} for r in rows}
    roots = []
    for r in by_id.values():
        (by_id[r["parent_id"]]["children"] if r["parent_id"] else roots).append(r)
    # Brands with products under each top-level category, for the home page's category cards
    for b in q("""SELECT coalesce(c.parent_id, c.id) AS root, m.slug, m.name, count(*) AS model_count
                  FROM product_model pm JOIN manufacturer m ON m.id = pm.manufacturer_id
                  JOIN category c ON c.id = pm.category_id
                  WHERE NOT m.external_ids ? 'public_domain'  -- the guides collection isn't a brand
                  GROUP BY 1, m.id ORDER BY m.name"""):
        if b["root"] in by_id:
            by_id[b["root"]]["brands"].append({k: b[k] for k in ("slug", "name", "model_count")})
    return jsonify(roots)


@app.get("/api/guides")
@cached
def guides():
    """Public-domain guide topics (scripts/seed_public_guides.py), with a few titles each, for the home page."""
    return jsonify(q("""SELECT m.slug AS manufacturer_slug, pm.slug AS model_slug, pm.name AS model_name,
                               c.name AS category_name, count(r.id) AS doc_count,
                               (array_agg(r.title ORDER BY r.type, r.title))[1:4] AS titles
                        FROM product_model pm JOIN manufacturer m ON m.id = pm.manufacturer_id
                        JOIN category c ON c.id = pm.category_id
                        LEFT JOIN resource r ON r.model_id = pm.id
                        WHERE m.external_ids->>'public_domain' = 'true'
                        GROUP BY pm.id, m.id, c.id ORDER BY c.sort_order DESC, pm.name"""))


@app.get("/api/categories/<slug>")
@cached
def category(slug):
    cat = q("SELECT id, slug, name, parent_id FROM category WHERE slug = %s", (slug,), one=True)
    if not cat:
        abort(404)
    parent = q("SELECT slug, name FROM category WHERE id = %s", (cat["parent_id"],), one=True) \
        if cat["parent_id"] else None
    children = q("""SELECT c.slug, c.name, count(pm.id) AS model_count,
                           (SELECT count(*) FROM resource r WHERE r.category_id = c.id) AS video_count
                    FROM category c LEFT JOIN product_model pm ON pm.category_id = c.id
                    WHERE c.parent_id = %s GROUP BY c.id ORDER BY c.sort_order""", (cat["id"],))
    models = q("""SELECT * FROM model_search
                  WHERE category_slug = %s
                     OR category_slug IN (SELECT slug FROM category WHERE parent_id = %s)
                  ORDER BY manufacturer_name, model_name""", (slug, cat["id"]))
    vids = group_videos(_video_rows("(c.id = %s OR c.parent_id = %s)", (cat["id"], cat["id"])))
    return jsonify({**cat, "parent": parent, "children": children, "models": models, "videos": vids})


@app.get("/api/manufacturers")
@cached
def manufacturers():
    return jsonify(q("""SELECT m.slug, m.name, count(pm.id) AS model_count FROM manufacturer m
                        LEFT JOIN product_model pm ON pm.manufacturer_id = m.id
                        WHERE NOT m.external_ids ? 'public_domain'  -- guides are listed by topic instead
                        GROUP BY m.id ORDER BY m.name"""))


@app.get("/api/manufacturers/<slug>")
@cached
def manufacturer(slug):
    m = q("SELECT slug, name, website FROM manufacturer WHERE slug = %s", (slug,), one=True)
    if not m:
        abort(404)
    m["models"] = q("SELECT * FROM model_search WHERE manufacturer_slug = %s "
                    "ORDER BY category_name, model_name", (slug,))
    return jsonify(m)


@app.get("/api/models/<mfr>/<model>")
@cached
def model(mfr, model):
    m = q("SELECT * FROM model_search WHERE manufacturer_slug = %s AND model_slug = %s",
          (mfr, model), one=True)
    if not m:
        abort(404)
    res_cols = "id, type, link_kind, title, url, is_official, source, language, external_id, file_format"
    m["resources"] = present(q(f"SELECT {res_cols} FROM resource WHERE model_id = %s ORDER BY type, title",
                               (m["model_id"],)))
    variants = q("SELECT id, year, variant, attributes FROM product_variant WHERE model_id = %s "
                 "ORDER BY year DESC NULLS LAST, variant", (m["model_id"],))
    res = q(f"""SELECT variant_id, {res_cols} FROM resource
                WHERE variant_id = ANY(%s) ORDER BY type, title DESC""", ([v["id"] for v in variants],))
    present(res)
    for v in variants:
        v["resources"] = [r for r in res if r["variant_id"] == v["id"]]
    if CONFIG.uploads:
        try:
            ups = q("""SELECT id, year, type, title, size_bytes, created_at FROM owner_upload
                       WHERE manufacturer_slug = %s AND model_slug = %s ORDER BY created_at""", (mfr, model))
        except psycopg.errors.UndefinedTable:  # disk updated without re-running db/schema.sql
            log.warning("owner_upload table missing; run db/schema.sql to enable owner uploads")
            ups = []
        for v in variants:
            v["resources"] += [_upload_resource(u) for u in ups if u["year"] == v["year"]]
    m["variants"] = variants
    return jsonify(m)


# ---------- Owner uploads (device mode): manuals added by hand on a Prepper Disk ----------
UPLOAD_TYPES = {"owners_manual": "Owner's Manual", "service_manual": "Service Manual",
                "quick_start": "Quick Reference Guide", "navigation_manual": "Navigation & Multimedia Manual",
                "warranty": "Warranty Guide", "wiring_diagram": "Wiring Diagram", "parts_catalog": "Parts Catalog",
                "other": "Document"}  # type -> default title suffix


def _upload_resource(u: dict) -> dict:
    """An upload shaped like a catalog resource, so the model page lists it with the others."""
    return {"id": f"u{u['id']}", "upload_id": u["id"], "type": u["type"], "link_kind": "direct",
            "title": u["title"], "url": f"files/upload/{u['id']}", "is_official": False,
            "source": "Added on this disk", "language": None, "external_id": None, "file_format": "PDF",
            "stored": True, "owner": True, "size_bytes": u["size_bytes"]}


def _uploads_only():
    if not CONFIG.uploads:
        abort(404)


@app.post("/api/uploads")
def upload_create():
    _uploads_only()
    if not q("SELECT to_regclass('owner_upload') AS t", one=True)["t"]:
        return jsonify({"error": "This disk's database needs an update before it can take uploads "
                                 "(run db/schema.sql)."}), 503
    f = request.files.get("file")
    make, model_slug = request.form.get("make", ""), request.form.get("model", "")
    year = request.form.get("year") or None
    utype = request.form.get("type") or "owners_manual"
    if not f or not f.filename:
        return jsonify({"error": "Choose a PDF file to upload."}), 400
    if utype not in UPLOAD_TYPES:
        return jsonify({"error": "Unknown document type."}), 400
    m = q("""SELECT ms.manufacturer_name, ms.model_name, ms.model_id FROM model_search ms
             WHERE manufacturer_slug = %s AND model_slug = %s""", (make, model_slug), one=True)
    if not m:
        return jsonify({"error": "Unknown model."}), 404
    if year is not None:
        try:
            year = int(year)
        except ValueError:
            return jsonify({"error": "Bad year."}), 400
        if not q("SELECT 1 FROM product_variant WHERE model_id = %s AND year = %s",
                 (m["model_id"], year), one=True):
            return jsonify({"error": "That model year isn't in the catalog."}), 404
    title = (request.form.get("title") or "").strip()[:200] or \
        f"{year or ''} {m['manufacturer_name']} {m['model_name']} {UPLOAD_TYPES[utype]}".strip()
    try:
        sha, size = STORE.save_upload(f.stream)
    except UploadError as e:
        return jsonify({"error": str(e)}), 400
    row = q("""INSERT INTO owner_upload (manufacturer_slug, model_slug, year, type, title, original_name,
                                         sha256, size_bytes)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id, year, type, title, size_bytes, created_at""",
            (make, model_slug, year, utype, title, f.filename[:200], sha, size), one=True)
    cache_clear()
    log.info("Owner upload #%s: %s (%d KB)", row["id"], title, size // 1024)
    return jsonify(_upload_resource(row)), 201


@app.delete("/api/uploads/<int:uid>")
def upload_delete(uid):
    _uploads_only()
    row = q("DELETE FROM owner_upload WHERE id = %s RETURNING sha256", (uid,), one=True)
    if not row:
        abort(404)
    if not q("SELECT 1 FROM owner_upload WHERE sha256 = %s LIMIT 1", (row["sha256"],), one=True):
        STORE.upload_path(row["sha256"]).unlink(missing_ok=True)  # last reference to this file
    cache_clear()
    return jsonify({"deleted": uid})


@app.get("/files/upload/<int:uid>")
def upload_file(uid):
    _uploads_only()
    row = q("SELECT sha256, title FROM owner_upload WHERE id = %s", (uid,), one=True)
    path = STORE.upload_path(row["sha256"]) if row else None
    if not path or not path.is_file():
        abort(404)
    name = re.sub(r"[^A-Za-z0-9 ._-]+", "", row["title"]).strip() or f"manual-{uid}"
    return send_file(path, mimetype="application/pdf", download_name=f"{name}.pdf", as_attachment=False,
                     conditional=True, max_age=3600)


@app.get("/api/search")
@cached
def search():
    raw = (request.args.get("q") or "").strip().lower()
    if not raw:
        return jsonify({"query": raw, "year": None, "results": []})
    docs = _search_documents(re.sub(r"\s+", " ", raw).split(" ")[:8])
    # Pull a model year out of the query: "2018 camry" -> year=2018, text="camry"
    year = None
    if mt := re.search(r"\b(19[5-9]\d|20\d\d)\b", raw):
        year = int(mt.group(1))
        raw = (raw[:mt.start()] + raw[mt.end():]).strip()
    text = re.sub(r"\s+", " ", raw)
    if not text:
        return jsonify({"query": raw, "year": year, "results": [], "videos": [], "documents": docs})
    # Every word must match the "make model category" text, exactly or fuzzily (typos).
    tokens = text.split(" ")[:8]
    params = {"t": text, "y": year}
    conds = []
    for i, tok in enumerate(tokens):
        params[f"w{i}"] = tok
        conds.append(f"(ms.search_text ILIKE '%%' || %(w{i})s || '%%' "
                     f"OR word_similarity(%(w{i})s, ms.search_text) > 0.5)")
    rows = q(f"""
        SELECT ms.*, greatest(similarity(ms.search_text, %(t)s),
                              similarity(lower(ms.model_name), %(t)s),
                              word_similarity(%(t)s, ms.search_text)) AS score
        FROM model_search ms
        WHERE {' AND '.join(conds)}
          AND (%(y)s::int IS NULL OR %(y)s BETWEEN ms.min_year AND ms.max_year)
        ORDER BY (lower(ms.model_name) = %(t)s) DESC,
                 (ms.search_text ILIKE '%%' || %(t)s || '%%') DESC,
                 score DESC, ms.model_name
        LIMIT 40""", params)
    return jsonify({"query": text, "year": year, "results": rows, "videos": _search_videos(tokens),
                    "documents": docs})


def _search_documents(tokens: list[str]) -> list[dict]:
    """Documents filed on a whole model rather than a model year (the public-domain guides): every word
    must appear in the title, document number, model or brand. "tm 9-2810", "generator safety"."""
    hay = ("lower(r.title || ' ' || coalesce(r.external_id, '') || ' ' || pm.name || ' ' || m.name)")
    params = {f"d{i}": tok for i, tok in enumerate(tokens)}
    conds = [f"{hay} LIKE '%%' || %(d{i})s || '%%'" for i in range(len(tokens))]
    rows = q(f"""SELECT r.id, r.type, r.link_kind, r.title, r.url, r.is_official, r.source, r.language,
                        r.external_id, r.file_format, m.slug AS manufacturer_slug, pm.slug AS model_slug,
                        pm.name AS model_name, m.name AS manufacturer_name
                 FROM resource r JOIN product_model pm ON pm.id = r.model_id
                 JOIN manufacturer m ON m.id = pm.manufacturer_id
                 WHERE r.type <> 'video' AND {' AND '.join(conds)}
                 ORDER BY r.title LIMIT 30""", params)
    return present(rows)


def _search_videos(tokens: list[str]) -> list[dict]:
    """Every word must appear (or nearly appear) in the video's title, topic, description,
    appliance or brands. Apostrophes are ignored so "wont" finds "won't"."""
    hay = ("lower(translate(r.title || ' ' || coalesce(r.topic, '') || ' ' || coalesce(r.description, '')"
           " || ' ' || c.name || ' ' || array_to_string(r.brands, ' '), $$'’$$, ''))")
    params, conds = {}, []
    for i, tok in enumerate(tokens):
        tok = tok.replace("'", "").replace("’", "")
        params[f"v{i}"] = tok
        # Match at the start of a word ("drain" -> "draining"); very short words must match whole
        # ("ge" -> GE, not "charge"). word_similarity catches typos.
        params[f"r{i}"] = r"\m" + re.escape(tok) + (r"\M" if len(tok) <= 2 else "")
        fuzzy = f" OR word_similarity(%(v{i})s, {hay}) > 0.6" if len(tok) >= 4 else ""
        conds.append(f"({hay} ~ %(r{i})s{fuzzy})")
    params["q"] = " ".join(params[f"v{i}"] for i in range(len(tokens)))
    rows = q(f"""SELECT {VIDEO_COLS}, word_similarity(%(q)s, {hay}) AS score
                 FROM resource r JOIN category c ON c.id = r.category_id
                 WHERE r.type = 'video' AND {' AND '.join(conds)}
                 ORDER BY score DESC, c.sort_order, r.sort_order LIMIT 12""", params)
    for r in rows:
        r["published_on"] = r["published_on"].isoformat() if r["published_on"] else None
    return rows


def _file_error(title: str, detail: str, status: int):
    page = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><link rel="stylesheet" href="{request.script_root}/styles.css">
<main class="wrap"><h1>{html.escape(title)}</h1><p class="sub">{html.escape(detail)}</p>
<p><a href="javascript:history.back()">Go back</a></p></main>"""
    return page, status, {"Content-Type": "text/html; charset=utf-8"}


@app.get("/files/<int:rid>")
def file(rid):
    """Serve a manual. Only URLs already in the database are ever fetched."""
    r = q("SELECT url, title, link_kind, file_format FROM resource WHERE id = %s", (rid,), one=True)
    if not r:
        abort(404)
    if not CONFIG.device or not storable(r):
        return redirect(r["url"])
    path = STORE.path_for(r["url"])
    if not path.is_file():
        if not CONFIG.fetch_missing:
            return _file_error("Not stored on this device",
                               f"“{r['title']}” hasn't been downloaded to this device.", 404)
        try:
            path = STORE.fetch(r["url"])
            cache_clear()  # its "On this device" tag changed
        except FetchError as e:
            return _file_error("Manual not available offline yet",
                               f"“{r['title']}” isn't stored on this device, and downloading it failed "
                               f"({e}). Connect to the internet and try again.", 503)
    name = Path(r["url"].split("?")[0]).name or f"manual-{rid}.pdf"
    return send_file(path, mimetype="application/pdf" if path.suffix == ".pdf" else None,
                     download_name=name, as_attachment=False, conditional=True, max_age=86400)


# ---------- Sync (online mode): what Prepper Disks download to update their catalog ----------
SNAPSHOT_NAME = re.compile(r"^(\d{8}T\d{6}Z-[0-9a-f]{8})\.json\.gz$")


def _online_only():
    if CONFIG.device:
        abort(404)  # disks consume snapshots; they never serve them


def _build_snapshot(force: bool = False) -> dict:
    with psycopg.connect(CONFIG.database_url) as conn:
        return _sync.build_snapshot(conn, CONFIG.sync_signing_key, force=force)


def _client_ip() -> str | None:
    """The caller's IP. Cloudflare's CF-Connecting-IP is used unless CF_ORIGIN_SECRET is set and the
    request lacks the matching X-Reparrot-Origin header (i.e. it bypassed Cloudflare)."""
    cf = request.headers.get("CF-Connecting-IP")
    secret = CONFIG.cf_origin_secret
    if cf and (not secret or hmac.compare_digest(request.headers.get("X-Reparrot-Origin", ""), secret)):
        return cf.strip()
    fwd = request.headers.get("X-Forwarded-For")
    return fwd.split(",")[-1].strip() if fwd else request.remote_addr


def _device_gate(kind: str):
    """When device access is on, require a valid device token within quota. Returns (device_id, error)."""
    if not CONFIG.device_auth:
        return None, None
    with psycopg.connect(CONFIG.database_url) as conn:
        device_id, err = _devices.authenticate(conn, CONFIG, request.headers.get("Authorization", ""),
                                               kind, _client_ip())
    if err:
        status, message, retry = err
        resp = jsonify({"error": message})
        resp.status_code = status
        if retry:
            resp.headers["Retry-After"] = str(retry)
        if status == 429:
            log.warning("Device quota hit: %s (%s)", kind, request.headers.get("Authorization", "")[:12])
        return None, resp
    return device_id, None


@app.get("/api/devices/challenge")
def device_challenge():
    """Step 1 of registration: a short-lived, server-signed nonce (disks have no clock to trust)."""
    _online_only()
    if not CONFIG.device_auth:
        abort(404)
    resp = jsonify({"nonce": _devices.make_nonce(CONFIG.device_image_keys), "expires_in": _devices.NONCE_TTL_S})
    resp.cache_control.no_store = True
    return resp


@app.post("/api/devices/register")
def device_register():
    """Step 2: a disk proves it runs our card image and holds its key; gets a device token."""
    _online_only()
    if not CONFIG.device_auth:
        abort(404)
    body = request.get_json(silent=True) or {}
    ip = _client_ip()
    try:
        with psycopg.connect(CONFIG.database_url) as conn:
            result = _devices.register(conn, CONFIG, body, ip)
    except _devices.RegistrationError as e:
        log.warning("Device registration refused (%s): %s", e.status, e)
        return jsonify({"error": str(e)}), e.status
    log.info("Device #%s %s (software %s)", result["device_id"], result["status"], body.get("software"))
    resp = jsonify(result)
    resp.cache_control.no_store = True
    return resp


@app.get("/api/sync/manifest")
def sync_manifest():
    """Latest snapshot's version, checksum and signature. Cheap to poll (ETag -> 304)."""
    _online_only()
    _, denied = _device_gate("manifest")
    if denied:
        return denied
    row = q(f"SELECT {_sync.MANIFEST_COLS} FROM sync_snapshot ORDER BY id DESC LIMIT 1", one=True)
    if row:
        manifest = _sync.manifest_from_row(row)
    else:  # nothing built yet (fresh database): build one now so disks never get "no data"
        log.info("No snapshot yet; building one on first request")
        manifest = _build_snapshot()["manifest"]
    resp = jsonify(manifest)
    resp.set_etag(manifest["sha256"])
    if CONFIG.device_auth:  # per-device answers must not be shared by caches
        resp.cache_control.private = True
        resp.cache_control.no_cache = True
    else:
        resp.cache_control.public = True
        resp.cache_control.max_age = 300
    return resp.make_conditional(request)


@app.get("/api/sync/snapshot/<name>")
def sync_snapshot(name):
    """The snapshot file. Versioned names never change content, so it's cached forever."""
    _online_only()
    if name == "latest.json.gz":
        row = q("SELECT version FROM sync_snapshot ORDER BY id DESC LIMIT 1", one=True)
        if not row:
            abort(404)
        resp = redirect(f"{request.script_root}/api/sync/snapshot/{row['version']}.json.gz")
        resp.cache_control.no_cache = True
        return resp
    m = SNAPSHOT_NAME.match(name)
    if not m:
        abort(404)
    device_id, denied = _device_gate("snapshot")
    if denied:
        return denied
    row = q("SELECT data, sha256 FROM sync_snapshot WHERE version = %s", (m.group(1),), one=True)
    if not row:
        abort(404)  # pruned or never existed: fetch the manifest again
    if device_id:
        q("UPDATE device SET last_version = %s WHERE id = %s RETURNING id", (m.group(1), device_id), one=True)
    resp = app.response_class(bytes(row["data"]), mimetype="application/gzip")
    resp.headers["Content-Disposition"] = f'attachment; filename="reparrot-{name}"'
    resp.headers["Cache-Control"] = ("private, max-age=31536000, immutable" if CONFIG.device_auth
                                     else "public, max-age=31536000, immutable")
    resp.set_etag(row["sha256"])
    return resp.make_conditional(request)


@app.post("/api/sync/build")
def sync_build():
    """Build a snapshot now (the nightly job calls this). Needs SYNC_BUILD_TOKEN; off without it."""
    _online_only()
    token = CONFIG.sync_build_token
    if not token:
        abort(404)
    sent = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(sent.encode(), token.encode()):
        return jsonify({"error": "Invalid or missing token"}), 401
    result = _build_snapshot(force=request.args.get("force") == "1")
    with psycopg.connect(CONFIG.database_url) as conn:
        result["counters_pruned"] = _devices.cleanup(conn)
    log.info("Snapshot build via API: %s %s", "created" if result["created"] else "unchanged",
             result["manifest"]["version"])
    return jsonify(result)


# ---------- Site password (SITE_PASSWORD): keep the whole site private before launch ----------
SITE_COOKIE = "rp_site"
SITE_OPEN_PATHS = ("/api/health", "/api/sync/", "/api/devices/", "/login", "/logo.svg")  # health check, disks
LOGIN_TRIES_PER_HOUR = 20  # per IP


def _site_token() -> str:
    """Cookie value: an HMAC of the password, so changing SITE_PASSWORD signs everyone out."""
    return hmac.new(CONFIG.site_password.encode(), b"reparrot-site-v1", "sha256").hexdigest()


@app.before_request
def _site_gate():
    if not CONFIG.site_password or request.path.startswith(SITE_OPEN_PATHS):
        return None
    if hmac.compare_digest(request.cookies.get(SITE_COOKIE, ""), _site_token()):
        return None
    if request.path.startswith(("/api/", "/files/")):
        return jsonify({"error": "This site is private for now. Sign in first."}), 401
    return redirect(f"{request.script_root}/login")


@app.after_request
def _site_noindex(resp):
    if CONFIG.site_password:
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


def _login_page(error: str = "", status: int = 200):
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>Reparrot — sign in</title><link rel="icon" href="logo.svg?v={_asset_version('logo.svg')}">
<style>
  :root {{ color-scheme: light dark; --bg:#f6f5f1; --card:#fff; --ink:#1b1d1f; --muted:#646a70; --line:#e3e1da;
           --accent:#1f6f5c; --accent-ink:#fff; --err:#b3261e; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --bg:#131516; --card:#1c1f21; --ink:#ecebe7; --muted:#9aa0a5;
           --line:#2c3033; --accent:#5cc3a5; --accent-ink:#0d1f1a; --err:#ff8a80; }} }}
  body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:var(--bg); color:var(--ink);
          font:16px/1.5 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  form {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:28px; width:min(340px, 90vw);
          display:grid; gap:12px; }}
  .brand {{ display:flex; align-items:center; gap:10px; font-weight:700; font-size:22px; }}
  p {{ margin:0; color:var(--muted); font-size:14px; }}
  input {{ font:inherit; padding:10px 12px; border-radius:8px; border:1px solid var(--line); background:var(--bg); color:var(--ink); }}
  button {{ font:inherit; font-weight:600; padding:10px; border:0; border-radius:8px; background:var(--accent);
            color:var(--accent-ink); cursor:pointer; }}
  .err {{ color:var(--err); }}
  .tm {{ font-size:12px; text-align:center; margin-top:6px; }}
</style></head><body>
<form method="post" action="login">
  <div class="brand"><img src="logo.svg?v={_asset_version('logo.svg')}" alt="" width="40" height="40"> Reparrot</div>
  <p>This site isn't public yet. Enter the password to continue.</p>
  {f'<p class="err" role="alert">{html.escape(error)}</p>' if error else ""}
  <input type="password" name="password" placeholder="Password" aria-label="Password" autofocus required
         autocomplete="current-password">
  <button type="submit">Sign in</button>
  <p class="tm">Reparrot.com is a trademark of Stable Ground Technology, LLC</p>
</form></body></html>"""
    return page, status, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"}


@app.get("/login")
def login_form():
    if not CONFIG.site_password:
        return redirect(f"{request.script_root}/")
    return _login_page()


@app.post("/login")
def login_submit():
    if not CONFIG.site_password:
        return redirect(f"{request.script_root}/")
    # Every attempt counts, checked before the password, so guessing stops at the limit.
    bucket = "login:" + (_devices.hash_ip(_client_ip(), CONFIG.device_ip_salt) or "unknown")
    with psycopg.connect(CONFIG.database_url) as conn:
        tries = _devices.bump(conn, bucket, "hour")
    if tries > LOGIN_TRIES_PER_HOUR:
        log.warning("Site sign-in blocked: %d tries this hour from one address", tries)
        return _login_page("Too many tries. Try again in an hour.", 429)
    if hmac.compare_digest(request.form.get("password", "").encode(), CONFIG.site_password.encode()):
        resp = redirect(f"{request.script_root}/")
        resp.set_cookie(SITE_COOKIE, _site_token(), max_age=30 * 86400, httponly=True, samesite="Lax",
                        secure=request.is_secure or request.headers.get("X-Forwarded-Proto") == "https")
        return resp
    log.warning("Wrong site password (%d tries this hour from one address)", tries)
    return _login_page("Wrong password.", 401)


# Static frontend (Vercel serves /public itself; this is for local dev)
def _asset_version(name: str) -> str:
    return hashlib.sha256((PUBLIC / name).read_bytes()).hexdigest()[:10]


@lru_cache(maxsize=1)
def _index_html() -> str:
    """index.html with app.js, styles.css and the logo tagged by content hash. Browsers and Cloudflare may keep those
    files for hours; a new tag after each change makes them fetch the new copy right away."""
    page = (PUBLIC / "index.html").read_text()
    for name in ("app.js", "styles.css", "logo.svg"):
        page = page.replace(f'"{name}"', f'"{name}?v={_asset_version(name)}"')
    return page


@app.get("/")
@app.get("/<path:p>")
def static_files(p="index.html"):
    if p.startswith(("api/", "files/")):
        abort(404)
    if not (PUBLIC / p).is_file() or p == "index.html":
        # The page itself is never cached, so it always points at the current assets
        return _index_html(), 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}
    resp = send_from_directory(PUBLIC, p)
    if request.args.get("v"):
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"  # versioned: safe to keep
    return resp


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5055)), debug=True)
