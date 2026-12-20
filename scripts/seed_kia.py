"""Seed Kia models/years from NHTSA vPIC and attach Kia's owner's manuals from ownersmanual.kia.com.

Usage:
  python scripts/seed_kia.py   # database from config.toml or DATABASE_URL [--from 2000] [--to 2027] [--only ...]

Manuals come from the public API behind Kia's U.S. owner's manual site; see scripts/_hmg_manuals.py.
Older years are direct PDFs; some newer ones are only published as web pages (stored as links).
"""
from _hmg_manuals import fetch_for, prepare_for
from _vehicle_seed import Brand, parse_args, run

BRAND = Brand(slug="kia", name="Kia", website="https://www.kia.com/us", nhtsa_make="kia", source="kia.com")
ALIASES = {"cerato": "Forte", "k9": "K900"}  # export names on the manual site -> U.S. names
_assigned: dict = {}

if __name__ == "__main__":
    run(BRAND, fetch_for("kia", "Kia", _assigned), parse_args(__doc__),
        prepare=prepare_for("kia", "Kia", ALIASES, _assigned))
