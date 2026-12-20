"""Draws the design document's diagrams into docs/diagrams/*.svg.

Run by docs/build.py. To change a diagram, edit its function below and rebuild; the SVGs are
generated files (they render on GitHub and in the PDF).
"""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent / "diagrams"
FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

# (fill, stroke): one colour per kind of thing, used consistently in every diagram
KINDS = {
    "core":     ("#e2f0ea", "#1f6f5c"),  # Reparrot web service (online mode)
    "device":   ("#e4edf8", "#2b5f9e"),  # Prepper Disk (device mode)
    "data":     ("#f5ecd9", "#7a5a12"),  # databases
    "infra":    ("#efeaf7", "#5b3f99"),  # infrastructure, scripts, automation
    "ext":      ("#f3f3f1", "#6b7075"),  # outside parties
    "decision": ("#fff8e6", "#a07a10"),  # flowchart questions
    "bad":      ("#fbeaea", "#a33a3a"),  # failure outcomes
}
INK, MUTED, LINE = "#1b1d1f", "#4a5056", "#5a6066"


class Svg:
    def __init__(self, w: int, h: int, title: str):
        self.w, self.h, self.title, self.parts = w, h, title, []

    def text(self, x, y, s, size=12, weight=400, anchor="start", fill=INK, mono=False, halo=False):
        style = f' font-family="{MONO}"' if mono else ""
        h = ' stroke="#ffffff" stroke-width="5" stroke-linejoin="round" paint-order="stroke"' if halo else ""
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
                          f'text-anchor="{anchor}" fill="{fill}"{style}{h}>{escape(s)}</text>')

    def box(self, x, y, w, h, title, lines=(), kind="core", dashed=False, size=14):
        fill, stroke = KINDS[kind]
        dash = ' stroke-dasharray="6 4"' if dashed else ""
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{fill}" '
                          f'stroke="{stroke}" stroke-width="1.6"{dash}/>')
        lh = 16.5
        block = size + 4 + lh * len(lines)
        ty = y + (h - block) / 2 + size - 1
        self.text(x + w / 2, ty, title, size=size, weight=650, anchor="middle")
        for i, line in enumerate(lines):
            mono = line.startswith("`")
            self.text(x + w / 2, ty + 5 + lh * (i + 1), line.strip("`"), size=11.5, anchor="middle",
                      fill=MUTED, mono=mono)

    def group(self, x, y, w, h, label, kind="ext"):
        _, stroke = KINDS[kind]
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="none" '
                          f'stroke="{stroke}" stroke-width="1.2" stroke-dasharray="3 4"/>')
        self.text(x + 12, y + 19, label, size=12, weight=650, fill=stroke)

    def arrow(self, pts, label=None, at=None, dashed=False, both=False, anchor="middle", color=LINE,
              mono=False):
        d = " ".join(f"{'M' if i == 0 else 'L'}{x},{y}" for i, (x, y) in enumerate(pts))
        dash = ' stroke-dasharray="6 5"' if dashed else ""
        start = ' marker-start="url(#tail)"' if both else ""
        self.parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.6"{dash}'
                          f'{start} marker-end="url(#head)"/>')
        if label:
            for i, part in enumerate(label.split("\n")):
                self.text(at[0], at[1] + i * 15, part, size=11.5, anchor=anchor, fill=INK, halo=True, mono=mono)

    def line(self, pts, dashed=True, color="#9aa0a5"):
        d = " ".join(f"{'M' if i == 0 else 'L'}{x},{y}" for i, (x, y) in enumerate(pts))
        dash = ' stroke-dasharray="4 5"' if dashed else ""
        self.parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.2"{dash}/>')

    def note(self, x, y, w, h, lines, size=11.5):
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#fffdf6" '
                          f'stroke="#d9cfae" stroke-width="1"/>')
        for i, line in enumerate(lines):
            self.text(x + 10, y + 17 + i * 15.5, line.strip("`"), size=size, fill=INK, mono=line.startswith("`"))

    def legend(self, y, items, x=20):
        for kind, label in items:
            if kind == "planned":
                self.parts.append(f'<path d="M{x},{y - 4} L{x + 26},{y - 4}" stroke="{LINE}" stroke-width="1.6" '
                                  f'stroke-dasharray="6 5"/>')
                self.text(x + 32, y, label, size=11.5, fill=MUTED)
                x += 40 + len(label) * 6.4
                continue
            fill, stroke = KINDS[kind]
            self.parts.append(f'<rect x="{x}" y="{y - 11}" width="14" height="14" rx="3" fill="{fill}" '
                              f'stroke="{stroke}" stroke-width="1.4"/>')
            self.text(x + 20, y, label, size=11.5, fill=MUTED)
            x += 34 + len(label) * 6.4

    def save(self, name):
        OUT.mkdir(exist_ok=True)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
               f'viewBox="0 0 {self.w} {self.h}" font-family="{FONT}" role="img">\n'
               f'<title>{escape(self.title)}</title>\n'
               '<defs>'
               f'<marker id="head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
               f'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{LINE}"/></marker>'
               f'<marker id="tail" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="7" markerHeight="7" '
               f'orient="auto"><path d="M10,0 L0,5 L10,10 z" fill="{LINE}"/></marker>'
               '</defs>\n'
               f'<rect width="{self.w}" height="{self.h}" fill="#ffffff"/>\n'
               + "\n".join(self.parts) + "\n</svg>\n")
        (OUT / f"{name}.svg").write_text(svg)


def architecture():
    s = Svg(1110, 660, "Reparrot system architecture")
    s.box(20, 70, 160, 70, "Visitor's browser", ["reparrot.com"], "ext")
    s.box(230, 62, 150, 86, "Cloudflare", ["proxy for reparrot.com", "rate limits", "adds origin header"], "infra")
    s.box(440, 40, 300, 150, "Reparrot web service",
          ['Render · mode = "online"', "gunicorn → Flask (api/index.py)", "UI: public/ (HTML, CSS, JS)",
           "`/api/*   /api/sync/*"], "core")
    s.box(520, 250, 220, 80, "PostgreSQL 17 (Render)", ["catalog tables", "sync_snapshot"], "data")
    s.box(230, 250, 150, 80, "GitHub Actions", ["nightly, 08:17 UTC", "`POST /api/sync/build"], "infra", size=13)
    s.group(840, 40, 240, 170, "Content hosts (linked, not copied)")
    s.box(855, 70, 210, 58, "Publisher PDFs", ["Toyota, Honda, GM (direct PDFs)"], "ext")
    s.box(855, 140, 210, 58, "YouTube", ["Creative Commons how-to videos"], "ext")
    s.box(850, 250, 230, 90, "Data sources",
          ["NHTSA vPIC (models, years)", "Toyota, Honda, GM manual APIs", "CC video spreadsheet (CSV)"], "ext")
    s.box(850, 385, 230, 90, "Admin scripts", ["`seed_toyota|honda|gm|audi.py", "`import_videos.py", "`build_snapshot.py"], "infra")
    s.box(230, 480, 510, 140, 'Prepper Disk  ·  mode = "device"',
          ["Same Flask app and UI", "Local PostgreSQL: a copy of the catalog",
           "ManualStore: data/manuals/<ab>/<sha256>.pdf",
           "/files/<id>: serve the stored PDF, or fetch it, keep it, serve it",
           "device_sync.py: register, check for updates, apply"], "device")
    s.box(20, 515, 160, 70, "Disk owner's browser", ["local Wi-Fi / LAN"], "ext", size=13)

    s.arrow([(105, 70), (105, 22), (960, 22), (960, 40)], "opens manual PDFs and videos directly at the source",
            at=(520, 16))
    s.arrow([(180, 105), (230, 105)], "HTTPS", at=(205, 97))
    s.arrow([(380, 105), (440, 105)])
    s.arrow([(630, 190), (630, 250)], "SQL", at=(640, 224), anchor="start", both=True)
    s.arrow([(380, 290), (410, 290), (410, 150), (440, 150)])
    s.arrow([(965, 340), (965, 385)], "fetch", at=(975, 367), anchor="start")
    s.arrow([(850, 430), (680, 430), (680, 330)], "upsert, then\nrebuild snapshot", at=(765, 416))
    s.arrow([(470, 480), (470, 190)], "register once, then\ncatalog sync with\na device token", at=(480, 372),
            anchor="start")
    s.arrow([(740, 550), (1095, 550), (1095, 100), (1080, 100)],
            "downloads a manual the first\ntime it's opened, then keeps it", at=(918, 535))
    s.arrow([(180, 550), (230, 550)])
    s.legend(650, [("core", "Web (online mode)"), ("device", "Prepper Disk (device mode)"), ("data", "Database"),
                   ("infra", "Infrastructure & scripts"), ("ext", "Outside parties")])
    s.save("architecture")


def manual_open():
    s = Svg(1090, 640, "Opening a manual in each mode")
    s.group(20, 20, 300, 600, "Online (reparrot.com)", "core")
    s.group(340, 20, 730, 600, 'Prepper Disk (mode = "device")', "device")

    s.box(45, 70, 250, 60, "Click a manual", ["link = the publisher's PDF URL"], "core")
    s.box(45, 180, 250, 60, "Browser loads the PDF", ["straight from the publisher"], "ext")
    s.arrow([(170, 130), (170, 180)])
    s.note(45, 280, 250, 64, ["Reparrot never proxies or stores", "the file in online mode. Works", "with Vercel or Render alike."])

    s.box(375, 70, 260, 60, "Click a manual", ["`link = /files/<id>"], "device")
    s.box(375, 165, 260, 52, "Is it a direct PDF link?", [], "decision", size=13)
    s.box(375, 255, 260, 52, "Already stored on the disk?", [], "decision", size=13)
    s.box(375, 345, 260, 52, "fetch_missing on?", [], "decision", size=13)
    s.box(375, 435, 260, 72, "Download from the publisher",
          ["checks %PDF- header and size limit", "atomic write; one download per URL"], "device", size=13)
    s.box(375, 545, 260, 56, "Error page", ["offline or bad file: nothing kept"], "bad", size=13)

    s.box(705, 165, 340, 52, "Redirect to the publisher's page", ["portal/search links: needs internet"], "ext", size=13)
    s.box(705, 255, 340, 52, "Serve the PDF from the disk", ["works offline · supports page ranges"], "device", size=13)
    s.box(705, 345, 340, 52, '"Not stored on this disk" page (404)', ["strictly offline disk"], "bad", size=13)
    s.box(705, 443, 340, 56, "Saved, then served", ["next time it's served from the disk"], "device", size=13)

    s.arrow([(505, 130), (505, 165)])
    s.arrow([(505, 217), (505, 255)], "yes", at=(515, 241), anchor="start")
    s.arrow([(505, 307), (505, 345)], "no", at=(515, 331), anchor="start")
    s.arrow([(505, 397), (505, 435)], "yes", at=(515, 421), anchor="start")
    s.arrow([(505, 507), (505, 545)], "failed", at=(515, 531), anchor="start")
    s.arrow([(635, 191), (705, 191)], "no", at=(670, 184))
    s.arrow([(635, 281), (705, 281)], "yes", at=(670, 274))
    s.arrow([(635, 371), (705, 371)], "no", at=(670, 364))
    s.arrow([(635, 471), (705, 471)], "ok", at=(670, 464))
    s.save("manual-open")


def sync_sequence():
    s = Svg(1060, 930, "Catalog sync: building snapshots, registering a disk, updating it")
    cols = {"trig": 130, "web": 420, "db": 680, "disk": 930}
    heads = [("trig", "Scripts / GitHub Actions", "infra"), ("web", "Reparrot web (online)", "core"),
             ("db", "PostgreSQL (web)", "data"), ("disk", "Prepper Disk (device)", "device")]
    for key, label, kind in heads:
        s.box(cols[key] - 110, 20, 220, 46, label, [], kind, size=13)
        s.line([(cols[key], 66), (cols[key], 910)])

    def band(y, label):
        s.parts.append(f'<rect x="12" y="{y - 15}" width="1036" height="22" rx="4" fill="#f6f5f1"/>')
        s.text(22, y, label, size=12, weight=650, fill=MUTED)

    def msg(y, a, b, label, dashed=False, mono=False):
        x1, x2 = cols[a], cols[b]
        pad = 6 if x2 > x1 else -6
        s.arrow([(x1, y), (x2 - pad, y)], label, at=((x1 + x2) / 2, y - 7), dashed=dashed, mono=mono)

    band(95, "1. Building a snapshot")
    msg(130, "trig", "web", "POST /api/sync/build  (nightly, bearer token)", mono=True)
    s.note(30, 145, 200, 40, ["seed/import scripts call the", "same builder directly"])
    msg(215, "web", "db", "read the catalog tables")
    s.note(440, 230, 400, 56, ["Serialize to gzipped JSON (byte-for-byte deterministic).",
                               "Same sha256 as the latest snapshot → nothing new.",
                               "Otherwise sign it (if a key is set)."])
    msg(315, "web", "db", "INSERT sync_snapshot, keep the newest 14")

    band(360, "2. Registering a disk  (first run; only when DEVICE_IMAGE_KEYS is set)")
    s.note(735, 375, 315, 40, ["first boot: make an ed25519 key pair;", "read board serial + shared image key"])
    msg(450, "disk", "web", "GET /api/devices/challenge", mono=True)
    msg(478, "web", "disk", "server-signed nonce, valid 10 min", dashed=True)
    msg(515, "disk", "web", "POST /api/devices/register  {public_key, serial, nonce,", mono=True)
    s.text(675, 530, "proof = HMAC(image key), signature = device key}", size=11.5, anchor="middle", mono=True,
           halo=True)
    s.note(440, 545, 270, 56, ["check nonce, image key, signature;",
                               "limit new devices per network/day",
                               "and overall per hour"])
    msg(625, "web", "db", "INSERT device (token stored hashed)")
    msg(655, "web", "disk", "{device_id, token}  (kept on the disk, mode 600)", dashed=True)

    band(700, "3. Updating a disk  (at boot and daily)")
    msg(735, "disk", "web", "GET /api/sync/manifest  Bearer token, If-None-Match", mono=True)
    msg(763, "web", "db", "token valid? not revoked? within quota?")
    msg(791, "web", "disk", "304 up to date  ·  200 manifest  ·  401 → register again  ·  429 later",
        dashed=True)
    msg(828, "disk", "web", "GET /api/sync/snapshot/<version>.json.gz  (Bearer token)", mono=True)
    msg(856, "web", "disk", "gzipped JSON, ~105 KB", dashed=True)
    s.note(735, 866, 315, 56, ["check schema, signature (if required), sha256", "→ one transaction: replace catalog,",
                               "record version. Stored PDFs untouched."])
    s.save("sync-sequence")


def data_model():
    s = Svg(1060, 690, "Reparrot data model")

    def table(x, y, w, name, cols, kind="data"):
        fill, stroke = KINDS[kind]
        h = 34 + 19 * len(cols) + 8
        s.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="#ffffff" '
                       f'stroke="{stroke}" stroke-width="1.6"/>')
        s.parts.append(f'<path d="M{x},{y + 30} L{x + w},{y + 30}" stroke="{stroke}" stroke-width="1"/>')
        s.parts.append(f'<rect x="{x + 1}" y="{y + 1}" width="{w - 2}" height="29" rx="7" fill="{fill}"/>')
        s.text(x + 12, y + 20, name, size=13.5, weight=700, mono=True)
        for i, c in enumerate(cols):
            col, _, typ = c.partition(":")
            s.text(x + 12, y + 50 + 19 * i, col, size=11.5, mono=True, weight=600 if col == "id" else 400)
            s.text(x + w - 12, y + 50 + 19 * i, typ, size=11, anchor="end", fill=MUTED)
        return h

    table(20, 30, 230, "category", ["id:serial", "parent_id:→ category", "slug:text", "name:text", "sort_order:int"])
    table(20, 230, 230, "manufacturer", ["id:serial", "slug:text", "name:text", "website:text", "external_ids:jsonb"])
    table(320, 30, 260, "product_model", ["id:serial", "manufacturer_id:→ manufacturer", "category_id:→ category",
                                         "slug:text", "name:text", "external_ids:jsonb"])
    table(660, 30, 250, "product_variant", ["id:serial", "model_id:→ product_model", "year:smallint",
                                           "variant:text", "attributes:jsonb"])
    table(320, 270, 340, "resource", [
        "id:serial", "model_id:→ product_model", "variant_id:→ product_variant", "category_id:→ category",
        "type:owners_manual … video", "link_kind:direct | portal | search", "title, url:text",
        "file_format, language:text", "source, external_id:text", "is_official:bool",
        "topic, sort_order:videos", "author, license:videos", "duration_seconds:int",
        "published_on, thumbnail_url:videos", "brands:text[]", "last_checked, http_status:link check"])
    table(740, 300, 300, "sync_snapshot", ["id:serial", "version:text, unique", "sha256:of the file",
                                          "schema_version:int", "size_bytes:int", "counts:jsonb",
                                          "signature, key_id:ed25519", "created_at:timestamptz",
                                          "data:bytea (gzip)"], kind="infra")

    s.arrow([(250, 70), (282, 70), (282, 100), (250, 100)], "parent", at=(290, 89), anchor="start")
    s.arrow([(320, 133), (250, 133)])
    s.arrow([(320, 152), (300, 152), (300, 300), (250, 300)])
    s.arrow([(660, 114), (580, 114)])
    s.arrow([(440, 270), (440, 190)])
    s.arrow([(620, 270), (620, 240), (720, 240), (720, 166)])
    s.arrow([(320, 425), (8, 425), (8, 120), (20, 120)], "videos attach to a category", at=(150, 418))

    s.note(20, 450, 270, 136, ["Every resource attaches to at least one", "of model, variant or category",
                               "(CHECK num_nonnulls ≥ 1).", "Unique: (model, variant, url).",
                               "", "model_search (view): flattened", "maker + model + category text for",
                               "trigram search (pg_trgm, unaccent)."])
    s.note(740, 528, 300, 92, ["Not copied to disks. Also web-only:",
                               "device (registered disks; token and IPs",
                               "stored hashed), rate_counter (quotas).",
                               "Disk-only: sync_state (which snapshot",
                               "the local catalog came from)."])
    s.text(20, 640, "Arrows point from a reference to the row it refers to (many → one).", size=11.5, fill=MUTED)
    s.legend(668, [("data", "Catalog tables (copied to disks)"), ("infra", "Web-only (sync)")])
    s.save("data-model")


def build_all():
    architecture()
    manual_open()
    sync_sequence()
    data_model()


if __name__ == "__main__":
    build_all()
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("*.svg"))))
