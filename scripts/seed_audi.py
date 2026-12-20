"""Seed Audi models/years from NHTSA vPIC, each year linking to Audi's official owner's manual site.

Usage:
  python scripts/seed_audi.py   # database from config.toml or DATABASE_URL [--from 2000] [--to 2027] [--only ...]

Audi publishes manuals at ownersmanual.audi.com (model year 2008 and newer), where the owner enters a
VIN or picks the model. That site uses a CAPTCHA/anti-bot challenge, so Reparrot does not collect PDFs
from it; each model-year gets a manufacturer-site link instead (not storable on a Prepper Disk).
"""
from _vehicle_seed import Brand, parse_args, run

BRAND = Brand(slug="audi", name="Audi", website="https://www.audiusa.com", nhtsa_make="audi",
              source="audi.com")
MANUALS = "https://ownersmanual.audi.com/home/"
FIRST_ONLINE_YEAR = 2008  # earliest model year on Audi's manual site


def fetch_audi_docs(model: str, year: int) -> tuple[list[dict], bool]:
    if year < FIRST_ONLINE_YEAR:
        return [], True
    return [{"type": "owners_manual", "title": f"{year} Audi {model} Owner's Manual (on Audi's site; enter your VIN)",
             "url": MANUALS, "link_kind": "portal", "file_format": "HTML", "language": "en"}], True


if __name__ == "__main__":
    run(BRAND, fetch_audi_docs, parse_args(__doc__))
