#!/usr/bin/env python3
"""Seed public-domain guides: generator safety (CPSC, Ready.gov/FEMA, CDC, OSHA) and U.S. military manuals.

Everything here is a U.S. Government work, so it is public domain and Prepper Disks may store copies.
Military manuals from 1950 on are only included if they carry "Approved for public release; distribution
is unlimited" (Distribution Statement A); the 1940s War Department manuals predate that system and are
published by GPO on govinfo.gov. Check any new entry the same way before adding it.

Sources are ones that allow scripted downloads (govinfo.gov, cpsc.gov, ready.gov, the UNT web archive of
armypubs.army.mil, archive.org), so disks can fetch them. CDC and OSHA block scripted downloads, so their
guides are listed as web links (link_kind "portal"), which disks show but don't try to store.

The guides hang off two catalog "manufacturers", U.S. Government and U.S. Military, as models without
model years. Re-running replaces each listed model's resources, so this list is the source of truth.

Usage: .venv/bin/python scripts/seed_public_guides.py [--check]
"""
from __future__ import annotations

import argparse
import os
import sys

import psycopg
import requests
from psycopg.types.json import Jsonb

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "api"))
import _config  # noqa: E402
from _storage import USER_AGENT  # noqa: E402
from build_snapshot import build_after_data_change  # noqa: E402

GOVINFO = "https://www.govinfo.gov/content/pkg/{0}/pdf/{0}.pdf"
UNT = "https://webarchive.library.unt.edu/web/{0}id_/http://armypubs.army.mil/{1}"


def gi(pkg: str) -> str:
    return GOVINFO.format(pkg)


# (manufacturer slug, name, website) -> models: (slug, name, category slug, [docs])
# doc: (type, title, url, source, external_id, link_kind, file_format)
CATALOG = {
    ("us-government", "U.S. Government", "https://www.ready.gov/power-outages"): [
        ("generator-safety", "Generator Safety", "generators", [
            ("other", "Portable Generator Hazards (CPSC Safety Alert)",
             "https://www.cpsc.gov/s3fs-public/5123_SafetyAlert_PortableGenerators_102021.pdf",
             "cpsc.gov", "CPSC 5123", "direct", "PDF"),
            ("other", "Be Prepared for a Power Outage (Ready.gov / FEMA)",
             "https://www.ready.gov/sites/default/files/2024-03/ready.gov_power-outage_hazard-info-sheet.pdf",
             "ready.gov", "FEMA V-1008", "direct", "PDF"),
            ("other", "Power Outage Toolkit, incl. generator planning (Ready Business / FEMA)",
             "https://www.ready.gov/sites/default/files/2020-04/ready_business_power-outage-toolkit.pdf",
             "ready.gov", None, "direct", "PDF"),
            ("other", "Generator Safety Fact Sheet (CDC)",
             "https://www.cdc.gov/carbon-monoxide/factsheets/generator-safety-fact-sheet.html",
             "cdc.gov", None, "portal", "HTML"),
            ("other", "Using Portable Generators Safely (OSHA)",
             "https://www.osha.gov/sites/default/files/publications/OSHA3286.pdf",
             "osha.gov", "OSHA 3286", "portal", "PDF"),
        ]),
    ],
    ("us-military", "U.S. Military", None): [
        ("generator-power-manuals", "Generator & Field Power Manuals", "generators", [
            ("service_manual", "TM 5-685: Operation, Maintenance and Repair of Auxiliary Generators (1996)",
             UNT.format("20130214054547", "eng/DR_pubs/dr_a/pdf/tm5_685.pdf"),
             "armypubs.army.mil (UNT web archive)", "TM 5-685", "direct", "PDF"),
            ("service_manual", "FM 5-424: Theater of Operations Electrical Systems (1997)",
             UNT.format("20130213212857", "doctrine/DR_pubs/dr_a/pdf/fm5_424.pdf"),
             "armypubs.army.mil (UNT web archive)", "FM 5-424", "direct", "PDF"),
            ("service_manual", "FM 3-34.480: Engineer Prime Power Operations",
             "https://archive.org/download/MManuals/Fm3-34-480EngineerPrimePowerOperations.pdf",
             "archive.org", "FM 3-34.480", "direct", "PDF"),
            ("service_manual", "Preventive Maintenance of Electric Motors and Generators (War Dept., 1945)",
             gi("GOVPUB-W-685ba7146cfa047cf913f5227d0e86dd"), "govinfo.gov", None, "direct", "PDF"),
        ]),
        ("tqg-30kw-mep-805b", "Tactical Quiet Generator 30 kW (MEP-805B / MEP-815B)", "generators", [
            ("service_manual", "TM 9-6115-671-14: Operator and Maintenance Manual (2000)",
             gi("GOVPUB-D101-PURL-LPS37164"), "govinfo.gov", "TM 9-6115-671-14", "direct", "PDF"),
        ]),
        ("tqg-60kw-mep-806b", "Tactical Quiet Generator 60 kW (MEP-806B / MEP-816B)", "generators", [
            ("parts_catalog", "TM 9-6115-672-24P: Repair Parts and Special Tools List (2000)",
             gi("GOVPUB-D101-PURL-LPS37178"), "govinfo.gov", "TM 9-6115-672-24P", "direct", "PDF"),
            ("service_manual", "TM 9-2815-260-24: John Deere 6068TF151 6.8 L Diesel Engine Maintenance (2000)",
             gi("GOVPUB-D101-PURL-LPS37163"), "govinfo.gov", "TM 9-2815-260-24", "direct", "PDF"),
        ]),
        ("generator-10kw-mep-003a", "Diesel Generator 10 kW (MEP-003A)", "generators", [
            ("service_manual", "TM 5-6115-585-34: Field and Depot Maintenance Manual",
             gi("GOVPUB-D101-PURL-LPS36903"), "govinfo.gov", "TM 5-6115-585-34", "direct", "PDF"),
        ]),
        ("vehicle-maintenance-manuals", "Vehicle & Engine Maintenance Manuals", "automobiles", [
            ("service_manual", "TM 9-2810: Motor Vehicle Inspections and Preventive Maintenance Services (1945)",
             gi("GOVPUB-W-08a9c5ff062693d01213a93b789ed974"), "govinfo.gov", "TM 9-2810", "direct", "PDF"),
            ("service_manual", "TM 10-580: Automotive Electricity (1941)",
             gi("GOVPUB-W-f4c669ada8e9a7de286bbc594c3aa140"), "govinfo.gov", "TM 10-580", "direct", "PDF"),
            ("service_manual", "TM 10-565: Automotive Brakes (1941)",
             gi("GOVPUB-W-7fbf61b3a0e1c09c02c1653080fe9247"), "govinfo.gov", "TM 10-565", "direct", "PDF"),
            ("service_manual", "TM 10-585: Automotive Power Transmission Units (1941)",
             gi("GOVPUB-W-6dfc6e0375832e323235f7e009fd2f76"), "govinfo.gov", "TM 10-585", "direct", "PDF"),
            ("service_manual", "TM 10-540: Automotive Lubrication (1940)",
             gi("GOVPUB-W-3663d99beb58443b770ebf3dac82b8f1"), "govinfo.gov", "TM 10-540", "direct", "PDF"),
            ("service_manual", "Diesel Engine Maintenance Training Manual (U.S. Navy, 1946)",
             gi("GOVPUB-N17-fa4fdd9fae314e30d26306029ee9ae21"), "govinfo.gov", None, "direct", "PDF"),
        ]),
    ],
}


def check_links() -> int:
    bad = 0
    with requests.Session() as s:
        s.headers["User-Agent"] = USER_AGENT  # what disks send when they fetch a copy
        for models in CATALOG.values():
            for _, _, _, docs in models:
                for d in docs:
                    if d[5] != "direct":
                        continue
                    try:
                        with s.get(d[2], stream=True, timeout=60) as r:
                            ok = r.status_code == 200 and r.raw.read(5) == b"%PDF-"
                    except requests.RequestException:
                        ok = False
                    print(f"  {'ok ' if ok else 'BAD'} {d[1]}")
                    bad += not ok
    return bad


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="also check every direct link returns a PDF")
    args = ap.parse_args()
    n_models = n_res = 0
    with psycopg.connect(_config.load().database_url) as conn, conn.cursor() as cur:
        cur.execute("SELECT slug, id FROM category")
        cats = dict(cur.fetchall())
        for (mslug, mname, site), models in CATALOG.items():
            cur.execute("""INSERT INTO manufacturer (slug, name, website, external_ids) VALUES (%s, %s, %s, %s)
                           ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name, website = EXCLUDED.website
                           RETURNING id""", (mslug, mname, site, Jsonb({"public_domain": True})))
            mfr_id = cur.fetchone()[0]
            for slug, name, cat, docs in models:
                cur.execute("""INSERT INTO product_model (manufacturer_id, category_id, slug, name)
                               VALUES (%s, %s, %s, %s)
                               ON CONFLICT (manufacturer_id, slug) DO UPDATE
                                 SET name = EXCLUDED.name, category_id = EXCLUDED.category_id
                               RETURNING id""", (mfr_id, cats[cat], slug, name))
                model_id = cur.fetchone()[0]
                n_models += 1
                cur.execute("DELETE FROM resource WHERE model_id = %s", (model_id,))
                for rtype, title, url, source, ext, kind, fmt in docs:
                    cur.execute("""INSERT INTO resource (model_id, type, link_kind, title, url, language,
                                                         is_official, source, external_id, file_format)
                                   VALUES (%s, %s, %s, %s, %s, 'en', %s, %s, %s, %s)""",
                                (model_id, rtype, kind, title, url, source != "archive.org", source, ext, fmt))
                    n_res += 1
    print(f"Public guides: {n_models} models, {n_res} documents")
    if args.check and check_links():
        sys.exit("Some links failed")
    build_after_data_change()  # so Prepper Disks pick up the change


if __name__ == "__main__":
    main()
