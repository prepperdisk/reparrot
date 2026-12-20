"""Seed Volkswagen models/years from NHTSA vPIC, each year linking to VW's official owner's manual site.

Usage:
  python scripts/seed_vw.py   # database from config.toml or DATABASE_URL [--from 2000] [--to 2027] [--only ...]

Volkswagen of America publishes manuals for model year 2012 and newer only by VIN (vw.com's Owner's
Manuals page), so there are no PDF links to collect. Each model-year gets a manufacturer-site link
instead (not storable on a Prepper Disk, which prompts the owner to upload their copy).
"""
from _vehicle_seed import Brand, parse_args, run

BRAND = Brand(slug="volkswagen", name="Volkswagen", website="https://www.vw.com", nhtsa_make="volkswagen",
              source="vw.com")
MANUALS = "https://www.vw.com/en/owners-and-services/about-my-vehicle/owners-manuals.html"
FIRST_ONLINE_YEAR = 2012  # earliest model year on VW's manual site (Routan not included)


def fetch_vw_docs(model: str, year: int) -> tuple[list[dict], bool]:
    if year < FIRST_ONLINE_YEAR or model.lower() == "routan":
        return [], True
    return [{"type": "owners_manual", "title": f"{year} Volkswagen {model} Owner's Manual (on VW's site; enter your VIN)",
             "url": MANUALS, "link_kind": "portal", "file_format": "HTML", "language": "en"}], True


if __name__ == "__main__":
    run(BRAND, fetch_vw_docs, parse_args(__doc__))
