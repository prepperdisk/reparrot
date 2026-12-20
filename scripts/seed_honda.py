"""Seed Honda models/years from NHTSA vPIC and attach Honda's owner's manuals (direct PDFs).

Usage:
  python scripts/seed_honda.py   # database from config.toml or DATABASE_URL [--from 2000] [--to 2027] [--only ...]

Sources
  * Models & model years: NHTSA vPIC (vpic.nhtsa.dot.gov) GetModelsForMakeYear
  * Manuals: the public calls Honda's own "Owner's Manuals" page (mygarage.honda.com, a Salesforce
    site) makes, no login: FindProductController.getProductChooserData lists every year/model/trim
    with Honda's model code; OwnManualsApiController.getManualByModelIdAuto returns that model-year's
    manuals (all body styles), mostly direct PDFs on content.services.honda.com. Newer models also
    list an "Interactive Owner's Manual" web page, stored as a manufacturer-site link.
"""
import json
import re
import sys
import urllib.parse

from _vehicle_seed import Brand, get_json, parse_args, run, session

BRAND = Brand(slug="honda", name="Honda", website="https://www.honda.com", nhtsa_make="honda",
              source="honda.com")
SITE = "https://mygarage.honda.com"
PAGE = "/s/owners-manuals"
DIVISION = {"divisionId": "A", "division": "Honda"}  # Honda autos (Acura is a separate division)

_aura_ctx: dict | None = None
_trims: dict[tuple[int, str], str] = {}        # (year, Honda model name) -> one model code for that year
_assigned: dict[tuple[str, int], list[str]] = {}  # (NHTSA model, year) -> Honda model names


def _context() -> dict:
    """The Salesforce app version changes when Honda deploys, so read it from the live page each run."""
    global _aura_ctx
    if _aura_ctx is None:
        html = urllib.parse.unquote(session.get(SITE + PAGE, timeout=60).text)
        fwuid = re.search(r'"fwuid":"([^"]+)"', html).group(1)
        app = re.search(r'"APPLICATION@markup://siteforce:communityApp":"([^"]+)"', html).group(1)
        _aura_ctx = {"mode": "PROD", "fwuid": fwuid, "app": "siteforce:communityApp",
                     "loaded": {"APPLICATION@markup://siteforce:communityApp": app},
                     "dn": [], "globals": {}, "uad": True}
    return _aura_ctx


def apex(classname: str, method: str, params: dict):
    msg = {"actions": [{"id": "1;a", "descriptor": "aura://ApexActionController/ACTION$execute",
                        "callingDescriptor": "UNKNOWN",
                        "params": {"namespace": "", "classname": classname, "method": method, "params": params,
                                   "cacheable": False, "isContinuation": False}}]}
    body = get_json(f"{SITE}/s/sfsites/aura?r=1&aura.ApexAction.execute=1", method="POST",
                    data={"message": json.dumps(msg), "aura.context": json.dumps(_context()),
                          "aura.pageURI": PAGE, "aura.token": "null"})
    if not body:
        return None
    action = body["actions"][0]
    return action["returnValue"]["returnValue"] if action.get("state") == "SUCCESS" else None


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def prepare(nhtsa_years: dict[str, set[int]]) -> None:
    """Load Honda's year/model/trim list and match each Honda model name to an NHTSA model.
    Honda splits some models by body ("Civic Sedan", "Civic Coupe"); NHTSA has one "Civic". Each Honda
    name goes to the NHTSA model whose words it starts with (longest match wins)."""
    rows = apex("FindProductController", "getProductChooserData", {"division": "Honda"})
    if not rows:
        raise SystemExit("Couldn't load Honda's model list from mygarage.honda.com")
    honda_names: dict[int, set[str]] = {}
    for r in rows:
        year, name = int(r["Tier1__c"]), r["Tier2__c"].strip()
        code = (r.get("Product_Model__r") or {}).get("Product_Model_ID__c")
        if code:
            _trims.setdefault((year, name), code)
            honda_names.setdefault(year, set()).add(name)
    unmatched = set()
    for year, names in honda_names.items():
        nhtsa_here = [m for m, ys in nhtsa_years.items() if year in ys]
        for hn in names:
            hw = _words(hn)
            best = max((m for m in nhtsa_here if hw[:len(_words(m))] == _words(m)),
                       key=lambda m: len(_words(m)), default=None)
            if best:
                _assigned.setdefault((best, year), []).append(hn)
            elif year in {y for ys in nhtsa_years.values() for y in ys}:
                unmatched.add(hn)
    if unmatched:
        print(f"  Honda names with no NHTSA model (skipped): {', '.join(sorted(unmatched))}", file=sys.stderr)


def doc_type(title: str) -> str:
    t = title.lower()
    if "navigation" in t:
        return "navigation_manual"
    if "warranty" in t:
        return "warranty"
    if "quick" in t or "owner's guide" in t or "owners guide" in t:
        return "quick_start"
    if "owner" in t:
        return "owners_manual"
    return "other"


def fetch_honda_docs(model: str, year: int) -> tuple[list[dict], bool]:
    docs: dict[str, dict] = {}
    complete = True
    for hn in _assigned.get((model, year), []):
        res = apex("OwnManualsApiController", "getManualByModelIdAuto", {**DIVISION, "modelId": _trims[(year, hn)]})
        if res is None:
            print(f"  ! failed {hn} {year}", file=sys.stderr)
            complete = False
            continue
        for it in res.get("manualsList") or []:
            url, title = (it.get("url") or "").strip(), re.sub(r"\s+", " ", it.get("title") or "").strip()
            if not url.startswith("http") or str(it.get("year")) != str(year):
                continue
            is_pdf = url.lower().endswith(".pdf")
            code = re.search(r"/OM/(?:AH/)?([A-Z0-9]+)/", url, re.I)
            docs.setdefault(url, {
                "type": doc_type(title), "title": title or f"{year} Honda {model} manual", "url": url,
                "external_id": code.group(1) if code else None, "language": "en",
                "link_kind": "direct" if is_pdf else "portal", "file_format": "PDF" if is_pdf else "HTML"})
    return list(docs.values()), complete


if __name__ == "__main__":
    run(BRAND, fetch_honda_docs, parse_args(__doc__), prepare=prepare)
