"""Build the synthetic appetite guide and the synthetic broker emails.

    python -m data.generate            # everything
    python -m data.generate guide      # guide PDF only
    python -m data.generate cases      # emails only

The generated files are committed, so running the product does not need this script. It needs
LibreOffice (to calculate spreadsheet formulas the way Excel would store them) and
requirements-dev.txt.

Every document carries a "synthetic" footer. Names, addresses, insurers and figures are invented.
"""
from __future__ import annotations

import io
import random
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).parent
CASES = ROOT / "cases"
MAILBOX = "submissions@tarnfield.example"
FOOTER = "Synthetic document for a product demonstration. All names and figures are invented."

INK = colors.HexColor("#1f2933")
MUTED = colors.HexColor("#5b6770")
RULE = colors.HexColor("#b8c0c6")
SHADE = colors.HexColor("#eef1f3")

BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=9.6, leading=13, textColor=INK)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=8, leading=10.5, textColor=MUTED)
LABEL = ParagraphStyle("label", parent=BODY, fontSize=8.6, leading=11.5, textColor=MUTED)
H1 = ParagraphStyle("h1", parent=BODY, fontName="Helvetica-Bold", fontSize=15, leading=19)
H2 = ParagraphStyle("h2", parent=BODY, fontName="Helvetica-Bold", fontSize=10.6, leading=14, spaceBefore=10, spaceAfter=4)


class NumberedCanvas(pdfcanvas.Canvas):
    """Adds 'page x of y' and the synthetic notice to every page."""

    footer_text = FOOTER

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages = []

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            width, _ = self._pagesize
            self.setFont("Helvetica", 7.4)
            self.setFillColor(MUTED)
            self.drawString(0.8 * inch, 0.45 * inch, self.footer_text)
            self.drawRightString(width - 0.8 * inch, 0.45 * inch, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


def _build_pdf(story, title: str, pagesize=letter) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=pagesize, title=title, author="Synthetic demo data", invariant=1,
        leftMargin=0.8 * inch, rightMargin=0.8 * inch, topMargin=0.75 * inch, bottomMargin=0.8 * inch,
    )
    doc.build(story, canvasmaker=NumberedCanvas)
    return buf.getvalue()


def _p(text, style=BODY):
    text = str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return Paragraph(text, style)


# ------------------------------------------------------------------ guide


def build_guide() -> Path:
    src = yaml.safe_load((ROOT / "guide" / "guide_source.yaml").read_text())
    story = [
        _p("Tarnfield Commercial Insurance", SMALL),
        _p(src["title"], ParagraphStyle("gt", parent=H1, fontSize=19, leading=24)),
        _p(f"Version {src['version']}, effective {src['effective']:%B %-d, %Y}", BODY),
        Spacer(1, 8),
        Table([[_p(src["notice"], ParagraphStyle("n", parent=BODY, fontName="Helvetica-Bold"))]],
              colWidths=[6.9 * inch],
              style=TableStyle([("BOX", (0, 0), (-1, -1), 0.8, colors.HexColor("#a15c07")),
                                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#fdf5e6")),
                                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                                ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)])),
        Spacer(1, 6),
    ]
    clause_head = ParagraphStyle("ch", parent=BODY, fontName="Helvetica-Bold", fontSize=10.2, leading=13.5, spaceBefore=9)
    outcome_style = {
        "Accepted": colors.HexColor("#1b6b45"), "Refer": colors.HexColor("#8a5200"),
        "Not accepted": colors.HexColor("#a3262a"), "Procedure": MUTED,
    }
    for sec in src["sections"]:
        head = _p(f"Section {sec['number']}: {sec['title']}", ParagraphStyle("sh", parent=H1, fontSize=13.5, leading=18, spaceBefore=16, spaceAfter=2))
        block = [head]
        if sec.get("intro"):
            block.append(_p(sec["intro"], ParagraphStyle("si", parent=BODY, fontName="Helvetica-Oblique", spaceBefore=3)))
        for i, c in enumerate(sec["clauses"]):
            o = ParagraphStyle("o", parent=SMALL, textColor=outcome_style[c["outcome"]], fontName="Helvetica-Bold")
            parts = [_p(f"{c['id']}  {c['title']}", clause_head), _p(f"Outcome: {c['outcome']}", o), _p(c["text"], BODY)]
            if i == 0:
                story.append(KeepTogether(block + parts))
            else:
                story.append(KeepTogether(parts))
    NumberedCanvas.footer_text = f"SYNTHETIC appetite guide v{src['version']} for a product demonstration. Not underwriting advice."
    try:
        data = _build_pdf(story, f"{src['title']} v{src['version']} (synthetic)")
    finally:
        NumberedCanvas.footer_text = FOOTER
    out = ROOT / "guide" / f"appetite-guide-v{src['version']}.pdf"
    out.write_bytes(data)
    return out


# -------------------------------------------------------------- documents


def application_pdf(doc: dict) -> bytes:
    story = [_p(doc["heading"], SMALL), _p("Commercial insurance application", H1), Spacer(1, 4)]
    for sec in doc["sections"]:
        story.append(_p(sec["title"], H2))
        if doc.get("layout") == "stacked":
            for label, value in sec["rows"]:
                story += [_p(label, LABEL), _p(value, ParagraphStyle("v", parent=BODY, spaceAfter=6, leftIndent=0))]
        else:
            t = Table([[_p(a, LABEL), _p(b)] for a, b in sec["rows"]], colWidths=[2.1 * inch, 4.8 * inch])
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.5, RULE), ("BACKGROUND", (0, 0), (0, -1), SHADE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
            story.append(t)
    story += [Spacer(1, 16), _p("The applicant confirms the information above is complete to the best of their knowledge.", SMALL)]
    return _build_pdf(story, "Commercial insurance application (synthetic)")


def claims_pdf(doc: dict) -> bytes:
    money = lambda v: f"${v:,.0f}"
    story = [
        _p(doc["insurer"], SMALL), _p("Claims history report", H1), Spacer(1, 6),
        Table([[_p("Insured", LABEL), _p(doc["insured"])], [_p("Report issued", LABEL), _p(doc["issued"])],
               [_p("Period covered", LABEL), _p(f"{doc['period'][0]} to {doc['period'][1]}")]],
              colWidths=[1.6 * inch, 5.3 * inch],
              style=TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE), ("VALIGN", (0, 0), (-1, -1), "TOP")])),
        Spacer(1, 12),
    ]
    if doc["claims"]:
        right = ParagraphStyle("r", parent=BODY, alignment=TA_RIGHT, fontSize=8.8)
        cell = ParagraphStyle("c", parent=BODY, fontSize=8.8, leading=11)
        head = ParagraphStyle("hd", parent=cell, fontName="Helvetica-Bold")
        rows = [[_p(h, head) for h in ("Date of loss", "Line", "Description", "Status", "Paid", "Reserve", "Total")]]
        for date, line, desc, status, paid, reserve in doc["claims"]:
            rows.append([_p(date, cell), _p(line, cell), _p(desc, cell), _p(status, cell), _p(money(paid), right), _p(money(reserve), right), _p(money(paid + reserve), right)])
        t = Table(rows, colWidths=[0.85 * inch, 0.95 * inch, 2.35 * inch, 0.65 * inch, 0.7 * inch, 0.7 * inch, 0.75 * inch], repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, RULE), ("BACKGROUND", (0, 0), (-1, 0), SHADE), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        total = sum(c[4] + c[5] for c in doc["claims"])
        n = len(doc["claims"])
        story += [t, Spacer(1, 8), _p(f"Number of claims: {n}. Total incurred: {money(total)}.")]
    else:
        story.append(_p("No claims reported in the period covered."))
    story += [Spacer(1, 18), _p("This report reflects claims known to the insurer on the date it was issued.", SMALL)]
    return _build_pdf(story, "Claims history report (synthetic)")


def schedule_table_pdf(doc: dict) -> bytes:
    cell = ParagraphStyle("c", parent=BODY, fontSize=8.4, leading=10.5)
    right = ParagraphStyle("r", parent=cell, alignment=TA_RIGHT)
    head = ParagraphStyle("hd", parent=cell, fontName="Helvetica-Bold")
    money = set(doc["money_columns"])
    rows = [[_p(h, head) for h in doc["header"]]]
    for r in doc["rows"] + [doc["total"]]:
        rows.append([_p(v, right if i in money else cell) for i, v in enumerate(r)])
    t = Table(rows, colWidths=[w * inch for w in (0.45, 2.1, 0.65, 1.25, 0.8, 1.0, 1.0, 1.0, 1.1)], repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, RULE), ("BACKGROUND", (0, 0), (-1, 0), SHADE),
                           ("BACKGROUND", (0, -1), (-1, -1), SHADE), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    story = [_p(doc["title"], H1), _p(doc["insured"]), Spacer(1, 10), t]
    return _build_pdf(story, f"{doc['title']} (synthetic)", pagesize=landscape(letter))


def scan_pdf(data: bytes) -> bytes:
    """Turn a text PDF into a skewed greyscale image with no text layer, like an office scanner."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter
    from reportlab.lib.utils import ImageReader

    page = pdfium.PdfDocument(data)[0]
    img = page.render(scale=1.7).to_pil().convert("L")
    rng = random.Random(7)
    noise = Image.frombytes("L", img.size, bytes(rng.randrange(225, 256) for _ in range(img.size[0] * img.size[1])))
    img = Image.blend(img, noise, 0.16).rotate(0.9, fillcolor=236).filter(ImageFilter.GaussianBlur(0.6))
    jpg = io.BytesIO()
    img.save(jpg, "JPEG", quality=55)
    out = io.BytesIO()
    c = pdfcanvas.Canvas(out, pagesize=letter, invariant=1)
    c.drawImage(ImageReader(io.BytesIO(jpg.getvalue())), 0, 0, *letter)
    c.showPage()
    c.save()
    return out.getvalue()


def workbook_bytes(doc: dict) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style="thin", color="C9D0D6")
    for s in doc["sheets"]:
        ws = wb.create_sheet(s["name"])
        money = set(s.get("money_columns", []))
        for r, row in enumerate(s["grid"], start=1):
            for c, value in enumerate(row, start=1):
                if value is None:
                    continue
                cell = ws.cell(row=r, column=c, value=value)
                letter_ = get_column_letter(c)
                if r == s["header_row"]:
                    cell.font = Font(bold=True)
                    cell.fill = PatternFill("solid", fgColor="E6EBEF")
                    cell.alignment = Alignment(wrap_text=True, vertical="center")
                    cell.border = Border(bottom=thin)
                elif r > s["header_row"] and letter_ in money:
                    cell.number_format = "#,##0" if s.get("plain_numbers") else "$#,##0"
                elif r < s["header_row"]:
                    cell.font = Font(bold=r == 1, size=12 if r == 1 else 10)
        widths = {}
        for row in s["grid"][s["header_row"] - 1:]:
            for c, value in enumerate(row, start=1):
                n = 12 if isinstance(value, str) and value.startswith("=") else len(str(value or ""))
                widths[c] = max(widths.get(c, 6), min(n + 3, 30))
        for c, w in widths.items():
            ws.column_dimensions[get_column_letter(c)].width = w
    raw = io.BytesIO()
    wb.save(raw)
    return _recalculate(raw.getvalue())


def _recalculate(data: bytes) -> bytes:
    """Round-trip through LibreOffice so formulas carry stored results, as a file saved by Excel does."""
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in" / "book.xlsx"
        src.parent.mkdir()
        src.write_bytes(data)
        subprocess.run(
            ["soffice", "--headless", f"-env:UserInstallation=file://{tmp}/profile", "--convert-to", "xlsx",
             "--outdir", tmp, str(src)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
        return (Path(tmp) / "book.xlsx").read_bytes()


def _encrypt(data: bytes, password: str) -> bytes:
    from msoffcrypto.format.ooxml import OOXMLFile

    out = io.BytesIO()
    OOXMLFile(io.BytesIO(data)).encrypt(password, out)
    return out.getvalue()


def document_bytes(doc: dict) -> bytes:
    if doc["kind"] == "application":
        data = application_pdf(doc)
    elif doc["kind"] == "claims":
        data = claims_pdf(doc)
    elif doc.get("pdf_table"):
        data = schedule_table_pdf(doc)
    else:
        data = workbook_bytes(doc)
    if doc.get("scan"):
        data = scan_pdf(data)
    if doc.get("password"):
        data = _encrypt(data, doc["password"])
    if doc.get("damaged"):
        data = data[: len(data) // 3] + b"\x00" * 64
    return data


# ----------------------------------------------------------------- emails


def build_email(case_id: str, part: str, sender: dict, subject: str, body: str, received: datetime,
                documents: list[dict], in_reply_to: str | None = None) -> bytes:
    msg = EmailMessage()
    msg["From"] = f"{sender['name']} <{sender['address']}>"
    msg["To"] = MAILBOX
    msg["Subject"] = subject
    msg["Date"] = format_datetime(received)
    msg["Message-ID"] = f"<{case_id}-{part}@{sender['address'].split('@')[1]}>"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    msg["Organization"] = sender["firm"]
    msg["X-Synthetic"] = "yes"
    msg.set_content(body)
    for d in documents:
        sub = "pdf" if d["file"].endswith(".pdf") else "vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        msg.add_attachment(document_bytes(d), maintype="application", subtype=sub, filename=d["file"])
    msg.set_boundary(f"=={case_id}-{part}==")
    return msg.as_bytes()


def build_cases(only: set[str] | None = None) -> list[Path]:
    dirs = {"demo": ROOT / "inbox", "held_out": ROOT / "held_out"}
    replies = ROOT / "replies"
    for d in (*dirs.values(), replies):
        d.mkdir(exist_ok=True)
    written = []
    for path in sorted(CASES.glob("*.yaml")):
        case = yaml.safe_load(path.read_text())
        if only and case["id"] not in only:
            continue
        e = case["email"]
        received = datetime.fromisoformat(e["received"])
        out = dirs[case["set"]] / f"{path.stem}.eml"
        out.write_bytes(build_email(case["id"], "submission", e["from"], e["subject"], e["body"], received, case["documents"]))
        written.append(out)
        if case.get("reply"):
            r = case["reply"]
            out = replies / f"{case['id']}.eml"
            out.write_bytes(build_email(case["id"], "reply", e["from"], r["subject"], r["body"],
                                        datetime.fromisoformat("2027-01-05T13:30:00-06:00"), r["documents"],
                                        in_reply_to=f"<{case['id']}-submission@{e['from']['address'].split('@')[1]}>"))
            written.append(out)
    return written


def main(argv: list[str]) -> None:
    what = argv[0] if argv else "all"
    if what in ("all", "guide"):
        print("wrote", build_guide().relative_to(ROOT.parent))
    if what in ("all", "cases"):
        if not shutil.which("soffice"):
            sys.exit("LibreOffice (soffice) is needed to regenerate the spreadsheets.")
        for p in build_cases(set(argv[1:]) or None):
            print("wrote", p.relative_to(ROOT.parent), f"{p.stat().st_size/1024:.0f} KB")


if __name__ == "__main__":
    main(sys.argv[1:])
