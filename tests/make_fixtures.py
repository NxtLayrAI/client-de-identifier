"""Builds a fake client folder for tests. Every person and number is made up."""
import io
import sys
from pathlib import Path

from docx import Document
from docx.shared import Inches
from PIL import Image, ImageDraw, ImageFont

CLIENT = {
    "first1": "Gregory", "nick1": "Greg", "first2": "Linda", "last": "Dunstan",
    "dob1": "05/09/1961", "dob2": "21 November 1964",
    "street": "47 Wattle Grove Crescent", "suburb": "Eaton", "state": "WA", "pc": "6232",
    "employer": "Alcoa", "job": "Process Technician",
    "tfn": "123 456 782", "licence": "7654321", "medicare": "2123 45670 1",
    "email": "greg.dunstan@example.com", "mobile": "0412 987 654",
    "bsb": "066-123", "acct": "1044 5566", "member": "88412345",
    "child": "Jasmine Dunstan", "accountant": "Peter Okafor",
}
ADDRESS = f"{CLIENT['street']}, {CLIENT['suburb']} {CLIENT['state']} {CLIENT['pc']}"


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def licence_image(w=900, h=560) -> Image.Image:
    img = Image.new("RGB", (w, h), (235, 242, 250))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 90], fill=(20, 60, 120))
    d.text((30, 25), "WESTERN AUSTRALIA  DRIVER'S LICENCE", fill="white", font=_font(36))
    y = 130
    for line in ["DUNSTAN", "GREGORY JOHN", ADDRESS.upper(),
                 f"Licence No {CLIENT['licence']}", f"Date of Birth {CLIENT['dob1']}"]:
        d.text((40, y), line, fill="black", font=_font(34))
        y += 70
    return img


def fact_find(path: Path):
    doc = Document()
    doc.core_properties.author = "Greg Dunstan"
    doc.core_properties.title = "Dunstan fact find"
    sec = doc.sections[0]
    sec.header.paragraphs[0].text = f"Fact Find – {CLIENT['first1']} & {CLIENT['first2']} {CLIENT['last']}"
    sec.footer.paragraphs[0].text = "Northgate Advisory | PO Box 4410, Ridgeway SA 5199 | AFSL 000123"
    doc.add_heading("Client Fact Find", 0)
    rows = [
        ("Client 1 Name", f"Mr {CLIENT['first1']} {CLIENT['last']}"),
        ("Date of Birth", CLIENT["dob1"]),
        ("Residential Address", ADDRESS),
        ("Employer", CLIENT["employer"]),
        ("Occupation", CLIENT["job"]),
        ("TFN", CLIENT["tfn"]),
        ("Driver's Licence No", CLIENT["licence"]),
        ("Medicare Number", CLIENT["medicare"]),
        ("Email", CLIENT["email"]),
        ("Mobile", CLIENT["mobile"]),
        ("Client 2 Name", f"Mrs {CLIENT['first2']} {CLIENT['last']}"),
        ("Date of Birth", CLIENT["dob2"]),
        ("Employer", "Self-employed"),
        ("Occupation", "Bookkeeper"),
    ]
    t = doc.add_table(rows=0, cols=2)
    for k, v in rows:
        cells = t.add_row().cells
        cells[0].text, cells[1].text = k, v
    doc.add_heading("Banking", 1)
    doc.add_paragraph(f"Joint account: Commonwealth Bank, BSB {CLIENT['bsb']}, Account Number {CLIENT['acct']}.")
    doc.add_paragraph(f"AustralianSuper member number: {CLIENT['member']}")
    # Name split across formatting runs, the way Word often stores it.
    p = doc.add_paragraph("Notes: ")
    p.add_run("Gre").bold = True
    p.add_run("gory said their daughter ")
    p.add_run(CLIENT["child"])
    p.add_run(f" lives with them. Their accountant is {CLIENT['accountant']}.")
    doc.add_paragraph("ID sighted:")
    buf = io.BytesIO()
    licence_image().save(buf, "PNG")
    buf.seek(0)
    doc.add_picture(buf, width=Inches(4))
    doc.save(path)


def soa_draft(path: Path):
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = f"Statement of Advice – {CLIENT['last']}"
    doc.add_heading("Statement of Advice", 0)
    doc.add_paragraph("Date: 14 July 2026")
    doc.add_paragraph(f"Prepared for: {CLIENT['first1']} and {CLIENT['first2']} {CLIENT['last']}")
    doc.add_paragraph(ADDRESS)
    doc.add_paragraph(
        f"Dear {CLIENT['nick1']} and {CLIENT['first2']},\n"
        f"{CLIENT['first1']} works at {CLIENT['employer']} as a {CLIENT['job']} and plans to retire in 2028. "
        f"{CLIENT['first2']} was born on {CLIENT['dob2']} and is eligible for the Age Pension through Centrelink "
        f"in future. {CLIENT['last'].upper()} FAMILY superannuation is held with AustralianSuper."
    )
    doc.add_paragraph("We will address your goals in 2026 and review again in 2027.")
    doc.add_paragraph("Dana Whitlock, Director / Financial Adviser, Northgate Advisory")
    doc.save(path)


def statement_pdf(path: Path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    for line in ["AustralianSuper - Member Statement 2025/26",
                 f"Member: Mr {CLIENT['first1']} {CLIENT['last']}",
                 f"Member number: {CLIENT['member']}",
                 f"Postal address: {ADDRESS}",
                 f"Date of birth: {CLIENT['dob1']}",
                 "Balance at 30 June 2026: $412,580.22",
                 "Investment option: Balanced"]:
        c.drawString(60, y, line)
        y -= 22
    c.showPage()
    c.save()


def scanned_letter_pdf(path: Path):
    img = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(img)
    y = 150
    for line in ["Services Australia", "", f"Mr {CLIENT['first1']} {CLIENT['last']}",
                 CLIENT["street"], f"{CLIENT['suburb']} {CLIENT['state']} {CLIENT['pc']}", "",
                 "Customer Reference Number: 204 567 891A", "",
                 "Your Commonwealth Seniors Health Card application has been received."]:
        d.text((120, y), line, fill="black", font=_font(34))
        y += 60
    img.save(path, "PDF", resolution=150)


def build(root: Path) -> Path:
    folder = root / "Dunstan, Greg & Linda"
    (folder / "ID").mkdir(parents=True, exist_ok=True)
    fact_find(folder / "Dunstan Fact Find.docx")
    soa_draft(folder / "Dunstan 20260714 Statement of Advice.docx")
    statement_pdf(folder / "AustralianSuper statement - Greg.pdf")
    scanned_letter_pdf(folder / "Centrelink letter.pdf")
    licence_image().save(folder / "ID" / "Greg licence photo.jpg", "JPEG", quality=90)
    (folder / "old notes.doc").write_bytes(b"legacy")
    return folder


if __name__ == "__main__":
    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures")))
