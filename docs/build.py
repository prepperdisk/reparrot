"""Builds the design document: diagrams (docs/diagrams/*.svg) and docs/Reparrot-Design.pdf.

  python docs/build.py              rebuild everything
  python docs/build.py --if-stale   rebuild only if the sources changed since the last build (CI)
  python docs/build.py --check      exit 1 if the PDF is out of date; build nothing

Needs the `markdown` package (requirements-dev.txt) and Google Chrome or Chromium
(found automatically, or set CHROME=/path/to/chrome).
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DOCS = Path(__file__).resolve().parent
SOURCE = DOCS / "design.md"
PDF = DOCS / "Reparrot-Design.pdf"
STAMP = DOCS / "Reparrot-Design.pdf.sha256"  # fingerprint of the sources the PDF was built from
INPUTS = [SOURCE, DOCS / "diagrams.py", Path(__file__).resolve()]

CSS = """
@page { size: Letter; margin: 0.7in 0.7in 0.75in;
  @bottom-left { content: "Reparrot — System Design"; font: 8.5pt -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; color: #8a9096; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages); font: 8.5pt -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; color: #8a9096; }
}
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font: 10.2pt/1.5 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; color: #1b1d1f; margin: 0; }
h1 { font-size: 26pt; line-height: 1.15; margin: 0 0 4pt; color: #1f6f5c; letter-spacing: -0.01em; }
h1 + p { font-size: 12pt; margin: 0 0 4pt; }
h1 + p + p { color: #646a70; font-size: 9pt; border-bottom: 2px solid #1f6f5c; padding-bottom: 10pt; margin-bottom: 14pt; }
h2 { font-size: 14.5pt; color: #1f6f5c; margin: 20pt 0 6pt; padding-top: 4pt; border-top: 1px solid #e3e1da;
     break-after: avoid; }
h3 { font-size: 11.5pt; margin: 14pt 0 4pt; break-after: avoid; }
p, li { orphans: 3; widows: 3; }
p { margin: 0 0 7pt; }
ul, ol { margin: 0 0 8pt; padding-left: 18pt; }
li { margin: 2pt 0; }
li > ul, li > ol { margin: 2pt 0; }
code { font: 8.8pt ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; background: #f3f3f1;
       padding: 0.5pt 3pt; border-radius: 3px; }
table { border-collapse: collapse; width: 100%; margin: 4pt 0 12pt; font-size: 9pt; break-inside: auto; }
tr { break-inside: avoid; }
th { text-align: left; background: #e2f0ea; color: #164f42; font-weight: 650; }
th, td { border: 1px solid #e3e1da; padding: 4pt 6pt; vertical-align: top; }
td code { font-size: 8.2pt; }
figure { margin: 8pt 0 14pt; break-inside: avoid; text-align: center; }
figure img { width: 100%; height: auto; border: 1px solid #e3e1da; border-radius: 6px; }
figcaption { font-size: 8.5pt; color: #646a70; margin-top: 4pt; }
nav.toc { border: 1px solid #e3e1da; border-radius: 6px; padding: 8pt 14pt; margin: 6pt 0 10pt; background: #fbfaf7; }
nav.toc b { display: block; font-size: 9.5pt; margin-bottom: 3pt; color: #646a70; }
nav.toc ol { columns: 2; margin: 0; padding-left: 16pt; font-size: 9.5pt; }
nav.toc li { margin: 1pt 0; }
a { color: #1f6f5c; text-decoration: none; }
"""


def fingerprint() -> str:
    h = hashlib.sha256()
    for p in INPUTS:
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def is_stale() -> bool:
    return not PDF.exists() or not STAMP.exists() or STAMP.read_text().strip() != fingerprint()


def find_chrome() -> str:
    candidates = [os.environ.get("CHROME"),
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium",
                  shutil.which("google-chrome"), shutil.which("google-chrome-stable"),
                  shutil.which("chromium"), shutil.which("chromium-browser")]
    for c in candidates:
        if c and Path(c).exists():
            return c
    sys.exit("Chrome/Chromium not found; set CHROME=/path/to/chrome")


def to_html(md_text: str) -> str:
    import markdown

    body = markdown.markdown(md_text, extensions=["tables", "fenced_code", "sane_lists"])
    # Images on their own line become captioned figures, with absolute paths for the browser
    def figure(m):
        alt, src = m.group(1), m.group(2)
        return (f'<figure><img src="{(DOCS / src).as_uri()}" alt="{alt}">'
                f"<figcaption>{alt}</figcaption></figure>")
    body = re.sub(r'<p><img alt="([^"]*)" src="([^"]+)" ?/?></p>', figure, body)
    # Table of contents from the numbered section headings, placed before section 1
    titles = [re.sub(r"^\d+\.\s*", "", t) for t in re.findall(r"<h2>(.*?)</h2>", body)]
    toc = '<nav class="toc"><b>Contents</b><ol>' + "".join(f"<li>{t}</li>" for t in titles) + "</ol></nav>"
    body = body.replace("<h2>", toc + "<h2>", 1)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f"<title>Reparrot — System Design</title><style>{CSS}</style></head><body>{body}</body></html>")


def build() -> None:
    sys.path.insert(0, str(DOCS))
    import diagrams

    diagrams.build_all()
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "design.html"
        page.write_text(to_html(SOURCE.read_text()))
        out = Path(tmp) / "design.pdf"
        cmd = [find_chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer",
               "--allow-file-access-from-files", f"--user-data-dir={tmp}/profile",
               f"--print-to-pdf={out}", page.as_uri()]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        if not out.exists() or out.stat().st_size < 10_000:
            sys.exit("Chrome did not produce a PDF")
        shutil.move(out, PDF)
    STAMP.write_text(fingerprint() + "\n")
    print(f"Wrote {PDF.relative_to(DOCS.parent)} ({PDF.stat().st_size / 1024:.0f} KB) and "
          f"{len(list((DOCS / 'diagrams').glob('*.svg')))} diagrams")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--if-stale", action="store_true", help="rebuild only if sources changed")
    g.add_argument("--check", action="store_true", help="exit 1 if the PDF is out of date")
    args = ap.parse_args()
    if args.check:
        stale = is_stale()
        print("Design PDF is out of date: run python docs/build.py" if stale else "Design PDF is up to date")
        sys.exit(1 if stale else 0)
    if args.if_stale and not is_stale():
        print("Design PDF is up to date; nothing to do")
        sys.exit(0)
    build()
