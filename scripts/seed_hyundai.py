"""Seed Hyundai models/years from NHTSA vPIC and attach Hyundai's owner's manuals (direct PDFs)
from ownersmanual.hyundai.com.

Usage:
  python scripts/seed_hyundai.py   # database from config.toml or DATABASE_URL [--from 2000] [--to 2027] [--only ...]

Manuals come from the public API behind Hyundai's U.S. owner's manual site; see scripts/_hmg_manuals.py.
"""
from _hmg_manuals import fetch_for, prepare_for
from _vehicle_seed import Brand, parse_args, run

BRAND = Brand(slug="hyundai", name="Hyundai", website="https://www.hyundaiusa.com", nhtsa_make="hyundai",
              source="hyundai.com")
# Fleet-only vehicles on the site with no consumer use: map them to nothing
ALIASES = {"ioniq 5 robotaxi": "-", "xcient fuel cell": "-"}
_assigned: dict = {}

if __name__ == "__main__":
    run(BRAND, fetch_for("hyundai", "Hyundai", _assigned), parse_args(__doc__),
        prepare=prepare_for("hyundai", "Hyundai", ALIASES, _assigned))
