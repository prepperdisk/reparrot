"""Seed Ford and Lincoln models/years from NHTSA vPIC, each year linking to the brand's official
owner's manual page.

Usage:
  python scripts/seed_ford.py [--make ford|lincoln]   # default both; [--from 2000] [--to 2027] [--only ...]

ford.com, lincoln.com and Ford's document server (fordservicecontent.com) refuse automated requests
(HTTP 403 from their bot protection, even for robots.txt), so Reparrot does not collect PDFs from them.
Owners pick the year and model on the brand's Owner Manuals page (no VIN needed) and can download the
PDF there. Each model-year gets that link (not storable on a Prepper Disk, which prompts for an upload).
"""
from _vehicle_seed import Brand, parse_args, run

BRANDS = {
    "ford": (Brand(slug="ford", name="Ford", website="https://www.ford.com", nhtsa_make="ford",
                   source="ford.com"), "https://www.ford.com/support/owner-manuals/"),
    "lincoln": (Brand(slug="lincoln", name="Lincoln", website="https://www.lincoln.com", nhtsa_make="lincoln",
                      source="lincoln.com"), "https://www.lincoln.com/support/owner-manuals/"),
}
# Ford's year/model pickers start at model year 2014 (older manuals are only sold in print)
FIRST_ONLINE_YEAR = 2014


def docs_for(name: str, url: str):
    def fetch(model: str, year: int) -> tuple[list[dict], bool]:
        if year < FIRST_ONLINE_YEAR:
            return [], True
        return [{"type": "owners_manual",
                 "title": f"{year} {name} {model} Owner's Manual (on {name}'s site; choose year and model)",
                 "url": url, "link_kind": "portal", "file_format": "HTML", "language": "en"}], True
    return fetch


if __name__ == "__main__":
    args = parse_args(__doc__, lambda ap: ap.add_argument(
        "--make", action="append", choices=sorted(BRANDS), help="Only this brand (repeatable; default both)"))
    for make in args.make or ["ford", "lincoln"]:
        brand, url = BRANDS[make]
        run(brand, docs_for(brand.name, url), args)
