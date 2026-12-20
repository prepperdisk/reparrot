"""Seed Toyota models/years from NHTSA vPIC and attach direct PDF manuals from Toyota's owners site.

Usage:
  python scripts/seed_toyota.py   # database from config.toml or DATABASE_URL [--from 2000] [--to 2027] [--only ...]

Sources
  * Models & model years: NHTSA vPIC (vpic.nhtsa.dot.gov) GetModelsForMakeYear
  * Manuals: the JSON endpoint toyota.com's own "Manuals & Warranties" page calls,
    /service/tcom/cs/manuals/downloads/{model name}/{year}, which returns direct PDF links
    hosted on assets.sipb.toyota.com (owner's manuals, quick reference, navigation, warranty).
"""
import re
import sys
import urllib.parse

from _vehicle_seed import Brand, get_json, parse_args, run

BRAND = Brand(slug="toyota", name="Toyota", website="https://www.toyota.com", nhtsa_make="toyota",
              source="toyota.com")
TOYOTA_DOCS = "https://www.toyota.com/service/tcom/cs/manuals/downloads/{model}/{year}"

# NHTSA model name -> names Toyota's manuals endpoint knows it by. Each name is also tried
# with " hv" (Toyota files hybrid-only years, e.g. 2021+ Venza, 2025+ Camry, under "<model> hv").
TOYOTA_ALIASES = {
    "Camry Solara": ["solara"],
    "Corolla Matrix": ["matrix"],
    "Prius Prime (PHEV)": ["prius prime", "prius phv"],
    "RAV4 Prime (PHEV)": ["rav4 prime", "rav4 phv"],
    "Crown": ["crown", "toyota crown"],
    "Crown Signia": ["crown signia", "toyota crown signia"],
    "Corolla": ["corolla", "corolla hatchback"],
    "Yaris": ["yaris", "yaris hatchback", "yaris liftback"],
    "Supra": ["supra", "gr supra"],
    "MR2": ["mr2", "mr2 spyder"],
    "RAV4": ["rav4", "rav4 ev"],
    "C-HR": ["c-hr", "c hr"],
}
# Data sections in Toyota's response -> our resource_type
SECTION_TYPE = {
    "ownerManuals": "owners_manual",
    "omotaOwnersManualOverTheAir": "owners_manual",
    "navigationManuals": "navigation_manual",
    "warrantyGuides": "warranty",
    "driversExcerpts": "other",
}

def toyota_names(model: str) -> list[str]:
    base = TOYOTA_ALIASES.get(model, [re.sub(r"[-\s]+", " ", model.lower()).strip()])
    out = []
    for b in base:
        out += [b, f"{b} hv"]
    return list(dict.fromkeys(out))


def fetch_toyota_docs(model: str, year: int) -> tuple[list[dict], bool]:
    """All PDF documents Toyota lists for this model/year, merged across name variants.
    Returns (docs, complete) where complete is False if any lookup failed."""
    docs: dict[str, dict] = {}
    complete = True
    for name in toyota_names(model):
        body = get_json(TOYOTA_DOCS.format(model=urllib.parse.quote(name), year=year))
        if body is None:
            print(f"  ! failed {name} {year}", file=sys.stderr)
            complete = False
        data = (body or {}).get("data") or {}
        for section, pubs in data.items():
            if not isinstance(pubs, list):
                continue
            rtype = SECTION_TYPE.get(section, "other")
            for pub in pubs:
                for d in pub.get("documents") or []:
                    link = d.get("contentLink") or ""
                    if (d.get("format") or "").upper() != "PDF" or not link.startswith("http"):
                        continue
                    title = (pub.get("pubTitle") or d.get("title") or "").strip()
                    title = re.sub(r"\s{2,}", " ", title)
                    t = rtype
                    if t == "owners_manual" and re.search(r"quick reference|quick guide", title, re.I):
                        t = "quick_start"
                    docs.setdefault(link, {
                        "type": t, "title": title or f"{year} Toyota {model} document",
                        "url": link, "external_id": pub.get("pubNumber"),
                        "language": pub.get("language") or "en",
                    })
    return list(docs.values()), complete


if __name__ == "__main__":
    run(BRAND, fetch_toyota_docs, parse_args(__doc__))
