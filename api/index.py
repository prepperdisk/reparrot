"""Reparrot API. Runs locally (python api/index.py) and on Vercel's Python runtime (exports `app`)."""
import os
import re
from pathlib import Path

import psycopg
from flask import Flask, abort, jsonify, request, send_from_directory
from psycopg.rows import dict_row

PUBLIC = Path(__file__).resolve().parent.parent / "public"
DSN = os.environ.get("DATABASE_URL", "postgresql://localhost/reparrot")

app = Flask(__name__, static_folder=None)


def q(sql: str, params=(), one=False):
    with psycopg.connect(DSN, row_factory=dict_row) as conn:
        rows = conn.execute(sql, params).fetchall()
    return (rows[0] if rows else None) if one else rows


@app.get("/api/categories")
def categories():
    rows = q("""
        SELECT c.id, c.parent_id, c.slug, c.name,
               (SELECT count(*) FROM product_model pm
                 WHERE pm.category_id = c.id
                    OR pm.category_id IN (SELECT id FROM category k WHERE k.parent_id = c.id)) AS model_count
        FROM category c ORDER BY c.sort_order, c.name""")
    by_id = {r["id"]: {**r, "children": []} for r in rows}
    roots = []
    for r in by_id.values():
        (by_id[r["parent_id"]]["children"] if r["parent_id"] else roots).append(r)
    return jsonify(roots)


@app.get("/api/categories/<slug>")
def category(slug):
    cat = q("SELECT id, slug, name, parent_id FROM category WHERE slug = %s", (slug,), one=True)
    if not cat:
        abort(404)
    parent = q("SELECT slug, name FROM category WHERE id = %s", (cat["parent_id"],), one=True) \
        if cat["parent_id"] else None
    children = q("""SELECT c.slug, c.name, count(pm.id) AS model_count FROM category c
                    LEFT JOIN product_model pm ON pm.category_id = c.id
                    WHERE c.parent_id = %s GROUP BY c.id ORDER BY c.sort_order""", (cat["id"],))
    models = q("""SELECT * FROM model_search
                  WHERE category_slug = %s
                     OR category_slug IN (SELECT slug FROM category WHERE parent_id = %s)
                  ORDER BY manufacturer_name, model_name""", (slug, cat["id"]))
    return jsonify({**cat, "parent": parent, "children": children, "models": models})


@app.get("/api/manufacturers")
def manufacturers():
    return jsonify(q("""SELECT m.slug, m.name, count(pm.id) AS model_count FROM manufacturer m
                        LEFT JOIN product_model pm ON pm.manufacturer_id = m.id
                        GROUP BY m.id ORDER BY m.name"""))


@app.get("/api/manufacturers/<slug>")
def manufacturer(slug):
    m = q("SELECT slug, name, website FROM manufacturer WHERE slug = %s", (slug,), one=True)
    if not m:
        abort(404)
    m["models"] = q("SELECT * FROM model_search WHERE manufacturer_slug = %s "
                    "ORDER BY category_name, model_name", (slug,))
    return jsonify(m)


@app.get("/api/models/<mfr>/<model>")
def model(mfr, model):
    m = q("SELECT * FROM model_search WHERE manufacturer_slug = %s AND model_slug = %s",
          (mfr, model), one=True)
    if not m:
        abort(404)
    res_cols = "id, type, link_kind, title, url, is_official, source, language, external_id, file_format"
    m["resources"] = q(f"SELECT {res_cols} FROM resource WHERE model_id = %s ORDER BY type, title",
                       (m["model_id"],))
    variants = q("SELECT id, year, variant, attributes FROM product_variant WHERE model_id = %s "
                 "ORDER BY year DESC NULLS LAST, variant", (m["model_id"],))
    res = q(f"""SELECT variant_id, {res_cols} FROM resource
                WHERE variant_id = ANY(%s) ORDER BY type, title DESC""", ([v["id"] for v in variants],))
    for v in variants:
        v["resources"] = [r for r in res if r["variant_id"] == v["id"]]
    m["variants"] = variants
    return jsonify(m)


@app.get("/api/search")
def search():
    raw = (request.args.get("q") or "").strip().lower()
    if not raw:
        return jsonify({"query": raw, "year": None, "results": []})
    # Pull a model year out of the query: "2018 camry" -> year=2018, text="camry"
    year = None
    if mt := re.search(r"\b(19[5-9]\d|20\d\d)\b", raw):
        year = int(mt.group(1))
        raw = (raw[:mt.start()] + raw[mt.end():]).strip()
    text = re.sub(r"\s+", " ", raw)
    if not text:
        return jsonify({"query": raw, "year": year, "results": []})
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
    return jsonify({"query": text, "year": year, "results": rows})


# Static frontend (Vercel serves /public itself; this is for local dev)
@app.get("/")
@app.get("/<path:p>")
def static_files(p="index.html"):
    if p.startswith("api/"):
        abort(404)
    if not (PUBLIC / p).is_file():
        p = "index.html"
    return send_from_directory(PUBLIC, p)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5055)), debug=True)
