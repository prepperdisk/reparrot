"""Owner's manuals from the Hyundai Motor Group manual portals: ownersmanual.hyundai.com and ownersmanual.kia.com.

Both sites run the same app on a public JSON API (their robots.txt allows everything), used here the way the
site's own model picker uses it, for the U.S. (country B28, en_US):

  GET /api/v2/<site>/models?countryCode=B28&langCode=en_US        model names on the U.S. site
  GET /api/v3/<site>/model?modelName=<name>&countryCode=..         its model years and project codes
  GET /api/v2/<site>/model/owners-manuals?projectCode=..&year=..   that year's manuals

A year's owner's manual comes in one of three forms:
  * pdfManual: a direct PDF (".../full_pdf/<code>/<year>/en_US").
  * an older "T" viewer (webhelpType "T"): a PDF in <manual base>/manual/<file>.pdf. The file name is only
    in the viewer's script, so that script is read once per model-year.
  * web pages only (newer Kia models): stored as a publisher-site link, which disks can't keep.
Quick reference guides are kept when they come as a PDF.
"""
from __future__ import annotations

import re
import sys
import time
import urllib.parse

from _vehicle_seed import get_json, session

COUNTRY, LANG = "B28", "en_US"
SITES = {"kia": ("https://ownersmanual.kia.com", "kia"), "hyundai": ("https://ownersmanual.hyundai.com", "hmc")}
PAUSE_S = 0.4  # be gentle: one request at a time with a short pause


def _get(url: str):
    time.sleep(PAUSE_S)
    return get_json(url, attempts=4)


def catalog(site: str) -> dict[tuple[str, int], list[str]]:
    """(site model name, year) -> project codes, as the U.S. site's model picker lists them."""
    host, sid = SITES[site]
    models = _get(f"{host}/api/v2/{sid}/models?countryCode={COUNTRY}&langCode={LANG}&year=") or {}
    names = sorted({m["langModelName"] for group in models.values() for m in group})
    out: dict[tuple[str, int], list[str]] = {}
    for name in names:
        d = _get(f"{host}/api/v3/{sid}/model?modelName={urllib.parse.quote(name)}"
                 f"&countryCode={COUNTRY}&langCode={LANG}") or {}
        for y, entries in (d.get("yearModels") or {}).items():
            codes = list(dict.fromkeys(e["projCode"] for e in entries))
            out[(name, int(y))] = codes
    return out


def _t_viewer_pdf(base: str) -> str | None:
    """The PDF behind an older "T" viewer page: its script names the file."""
    try:
        time.sleep(PAUSE_S)
        html = session.get(f"{base}/index.html", timeout=60).text
        js = re.search(r'src="\./(static/js/main\.[0-9a-f]+\.js)"', html)
        if not js:
            return None
        time.sleep(PAUSE_S)
        name = re.search(r'"filename":"([^"]+\.pdf)"', session.get(f"{base}/{js.group(1)}", timeout=120).text)
        return f"{base}/manual/{urllib.parse.quote(name.group(1))}" if name else None
    except Exception:  # noqa: BLE001
        return None


def manuals(site: str, code: str, year: int, label: str) -> tuple[list[dict], bool]:
    """Documents for one project code and year. label is e.g. "2019 Kia Niro"."""
    host, sid = SITES[site]
    d = _get(f"{host}/api/v2/{sid}/model/owners-manuals?projectCode={code}&year={year}"
             f"&langCode={LANG}&countryCode={COUNTRY}")
    if d is None:
        return [], False
    if not isinstance(d, dict) or "omManual" not in d:  # "manual doesn't exist"
        return [], True
    docs = []
    om = d.get("omManual") or {}
    if om.get("pdfManual"):
        docs.append({"type": "owners_manual", "title": f"{label} Owner's Manual", "url": om["pdfManual"],
                     "external_id": om.get("pdfDocId"), "file_format": "PDF"})
    elif om.get("webhelpManual"):
        base = om["webhelpManual"].rsplit("/", 1)[0]
        pdf = _t_viewer_pdf(base) if om.get("webhelpType") == "T" else None
        if pdf:
            docs.append({"type": "owners_manual", "title": f"{label} Owner's Manual", "url": pdf,
                         "external_id": om.get("webhelpDocId"), "file_format": "PDF"})
        else:
            docs.append({"type": "owners_manual", "title": f"{label} Owner's Manual (online)",
                         "url": om["webhelpManual"], "link_kind": "portal", "file_format": "HTML",
                         "external_id": om.get("webhelpDocId")})
    qg = d.get("quickGuide") or {}
    if qg.get("pdfManual"):
        docs.append({"type": "quick_start", "title": f"{label} Quick Reference Guide", "url": qg["pdfManual"],
                     "external_id": qg.get("pdfDocId"), "file_format": "PDF"})
    return docs, True


# ---- Matching the sites' model names to NHTSA's ----
SUFFIXES = re.compile(r"\s*(\(p\)hev|plug-?in hybrid|plugin hybrid|hybrid|hev|phev|electric|ev|fuel cell|n)$", re.I)


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def match(site_name: str, nhtsa_names: set[str], aliases: dict[str, str]) -> str | None:
    """Site model name -> NHTSA model name: alias, exact, then without a powertrain suffix."""
    by_norm = {norm(n): n for n in nhtsa_names}
    name = aliases.get(norm(site_name), site_name)
    for _ in range(3):
        if norm(name) in by_norm:
            return by_norm[norm(name)]
        stripped = SUFFIXES.sub("", name).strip()
        if stripped == name:
            break
        name = stripped
    return None


def prepare_for(site: str, make_label: str, aliases: dict[str, str], assigned: dict):
    """A run() prepare hook: map the site's catalog onto NHTSA models and years."""
    def prepare(nhtsa_years: dict[str, set[int]]) -> None:
        cat = catalog(site)
        assigned.clear()
        unmatched = set()
        for (name, year), codes in cat.items():
            nm = match(name, set(nhtsa_years), aliases)
            if not nm:
                unmatched.add(name)
                continue
            # Titles use the U.S. name where the site shows an export name (Cerato -> Forte)
            shown = nm if norm(name) in aliases else name
            assigned.setdefault((nm, year), []).extend((shown, c) for c in codes)
        print(f"  {make_label}: {len(cat)} model-years on the U.S. manual site; "
              f"{len(assigned)} NHTSA model-years matched", file=sys.stderr)
        if unmatched:
            print(f"  {make_label}: no NHTSA match for {sorted(unmatched)}", file=sys.stderr)
    return prepare


def fetch_for(site: str, make_label: str, assigned: dict):
    def fetch(model: str, year: int) -> tuple[list[dict], bool]:
        docs, ok, seen = [], True, set()
        for site_name, code in assigned.get((model, year), []):
            label = f"{year} {make_label} {site_name if norm(site_name) != norm(model) else model}"
            got, good = manuals(site, code, year, label)
            ok &= good
            for d in got:
                if d["url"] not in seen:
                    seen.add(d["url"])
                    docs.append(d)
        return docs, ok
    return fetch
