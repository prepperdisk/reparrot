"""Seed Chevrolet and GMC models/years from NHTSA vPIC and attach GM's owner documents (direct PDFs).

Usage:
  python scripts/seed_gm.py                    # both brands [--make chevrolet] [--from 2000] [--to 2027] [--only ...]

Sources
  * Models & model years: NHTSA vPIC (vpic.nhtsa.dot.gov) GetModelsForMakeYear
  * Documents: the public search index behind the "Manuals & Guides" pages on chevrolet.com and gmc.com
    (contentdelivery.ext.gm.com, no login). Each PDF is tagged with years, brands and model codes
    (SILVERADO, SIERRA_HD, YUKON, ...) and a document kind (owner's manual, "Getting to Know Your" quick
    reference, infotainment, warranty). One query per brand and year, sent one at a time.
"""
import re
import sys
import time
import urllib.parse

from _vehicle_seed import Brand, get_json, parse_args, run

BRANDS = {
    "chevrolet": Brand(slug="chevrolet", name="Chevrolet", website="https://www.chevrolet.com",
                       nhtsa_make="chevrolet", source="gm.com"),
    "gmc": Brand(slug="gmc", name="GMC", website="https://www.gmc.com", nhtsa_make="gmc", source="gm.com"),
}
SOLR = "https://contentdelivery.ext.gm.com/bypass/gma-search-api/searchapi/solr/gma-public/select"
FILTERS = ["channel:*MANUALS*", "source:aem", "file_type:application/pdf", "locale:en_US"]
KINDS = [  # GM document kind -> our type; first match wins (an infotainment PDF may also carry the owner's tag)
    ("INFOTAINMENT_MANUALS_BROWSE", "navigation_manual"),
    ("WARRANTY_MANUALS_BROWSE", "warranty"),
    ("QUICK_REFERENCE_MANUALS_BROWSE", "quick_start"),
    ("OWNERS_MANUALS_BROWSE", "owners_manual"),
]
GM_BRANDS = {"BUICK", "CADILLAC", "CHEVROLET", "GMC", "HUMMER", "PONTIAC", "OLDSMOBILE", "SATURN", "BRIGHTDROP"}

# NHTSA names that don't follow GM's model codes
MODEL_CODES = {"S-10 Pickup": "S10", "S-10 Blazer": "BLAZER", "Astro Van": "ASTRO", "Geo Prizm": "PRIZM",
               "Caprice Police Vehicle": "CAPRICE", "Captiva Sport": "CAPTIVA"}
TAG_ALIASES = {"GMC_HUMMER": "HUMMER", "GMC_SUBURBAN": "SUBURBAN"}

_docs_by_year: dict[int, list[dict]] = {}
_assigned: dict[tuple[str, int], list[dict]] = {}


def token(name: str) -> str:
    """NHTSA model name -> GM's model code style: "Yukon XL" -> "YUKON_XL"."""
    if name in MODEL_CODES:
        return MODEL_CODES[name]
    return re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")


def fetch_year(make: str, year: int) -> list[dict] | None:
    params = {"q": "*:*", "fq": FILTERS + [f"category_key:{year}", f"category_key:{make.upper()}"],
              "fl": "path,title_ordered,category_key", "rows": 1000, "wt": "json"}
    body = get_json(SOLR + "?" + urllib.parse.urlencode(params, doseq=True))
    return None if body is None else body["response"]["docs"]


def _models_for(doc_tags: set[str], models: dict[str, str]) -> set[str]:
    """Which of this year's NHTSA models (token -> name) a document belongs to.
    Exact code first (SIERRA -> Sierra); a more specific code goes to its base model unless that code is a
    model of its own (SILVERADO_HD -> Silverado, but EQUINOX_EV -> Equinox EV when NHTSA lists it)."""
    out = set()
    for t in (TAG_ALIASES.get(t, t) for t in doc_tags):
        if t in models:
            out.add(models[t])
            continue
        base = max((m for m in models if t.startswith(m + "_")), key=len, default=None)
        if base:
            out.add(models[base])
            continue
        # A broader code than NHTSA's names: BOLT -> Bolt EV and Bolt EUV, HUMMER -> Hummer EV Pickup/SUV
        out.update(models[m] for m in models if m.startswith(t + "_"))
    return out


def prepare_for(brand: Brand):
    def prepare(nhtsa_years: dict[str, set[int]]) -> None:
        _docs_by_year.clear()
        _assigned.clear()
        years = sorted({y for ys in nhtsa_years.values() for y in ys})
        for i, year in enumerate(years):
            docs = fetch_year(brand.nhtsa_make, year)
            if docs is None:
                raise SystemExit(f"GM's manual index didn't answer for {brand.name} {year}; try again later")
            _docs_by_year[year] = docs
            time.sleep(1)  # be gentle: one request a second
        unplaced = 0
        for year, docs in _docs_by_year.items():
            models = {token(m): m for m, ys in nhtsa_years.items() if year in ys}
            for d in docs:
                tags = {str(k).upper() for k in d.get("category_key") or []}
                if len(tags & GM_BRANDS) > 2:   # GM-wide inserts (e.g. California warranty for every brand)
                    continue
                kind = next((ours for gm, ours in KINDS if gm in tags), None)
                url = (d.get("path") or "").strip()
                if not kind or not url.lower().endswith(".pdf"):
                    continue
                hits = _models_for(tags, models)
                # Medium-duty (Low Cab Forward) papers are tagged with the pickups too; keep them off those pages.
                if any("LOW_CAB_FORWARD" in t for t in tags):
                    hits = {m for m in hits if "low cab" in m.lower()}
                if not hits:
                    unplaced += 1
                title = d["title_ordered"][0] if isinstance(d.get("title_ordered"), list) else d.get("title_ordered")
                part = re.search(r"_(\d{8}[A-Z]?)_", url)
                for m in hits:
                    _assigned.setdefault((m, year), []).append({
                        "type": kind, "title": re.sub(r"\s+", " ", title or f"{year} {brand.name} {m} manual").strip(),
                        "url": url, "external_id": part.group(1) if part else None, "language": "en",
                        "link_kind": "direct", "file_format": "PDF"})
        print(f"  GM index: {sum(map(len, _docs_by_year.values()))} {brand.name} documents across {len(years)} "
              f"years; {unplaced} not matched to an NHTSA model", file=sys.stderr)
    return prepare


def fetch_gm_docs(model: str, year: int) -> tuple[list[dict], bool]:
    found = _assigned.get((model, year), [])
    if not found:
        # GM often files a variant under its base model ("Yukon XL" papers are tagged YUKON and titled
        # "Yukon/Yukon XL/Denali"), so a model with nothing of its own gets its base model's documents.
        t = token(model)
        base = max((m for (m, y) in _assigned if y == year and t.startswith(token(m) + "_")),
                   key=lambda m: len(token(m)), default=None)
        found = _assigned.get((base, year), []) if base else []
    seen, out = set(), []
    for d in found:
        if d["url"] not in seen:
            seen.add(d["url"])
            out.append(d)
    return out, year in _docs_by_year


if __name__ == "__main__":
    args = parse_args(__doc__, lambda ap: ap.add_argument(
        "--make", action="append", choices=sorted(BRANDS), help="Only this brand (repeatable; default both)"))
    for make in args.make or ["chevrolet", "gmc"]:
        run(BRANDS[make], fetch_gm_docs, args, prepare=prepare_for(BRANDS[make]))
