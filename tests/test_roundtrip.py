import re
import sys
from pathlib import Path

import pytest
from docx import Document

from deid.engine import Engine, file_text
from deid.replacer import Replacer
from deid.vault import Vault, WrongPassword
from make_fixtures import ADDRESS, CLIENT, build

REAL = [CLIENT["last"], CLIENT["first1"], CLIENT["first2"], "Jasmine", "Okafor",
        CLIENT["tfn"], CLIENT["licence"], CLIENT["medicare"], CLIENT["email"], CLIENT["mobile"],
        CLIENT["acct"], CLIENT["member"], CLIENT["street"], CLIENT["dob1"], CLIENT["dob2"],
        CLIENT["employer"], "204 567 891"]
KEEP = ["14 July 2026", "Process Technician", "Bookkeeper", "Centrelink", "AustralianSuper",
        "Dana Whitlock", "Northgate Advisory", "PO Box 4410, Ridgeway SA 5199", "AFSL 000123",
        "$412,580.22", "Commonwealth Bank"]


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rt")
    folder = build(tmp / "in")
    v = Vault(tmp / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([folder])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp / "out")
    out = Path(res["out_dir"])
    texts = {p.name: file_text(p) for p in out.rglob("*.docx")}
    return {"tmp": tmp, "vault": v, "eng": eng, "review": review, "res": res, "out": out,
            "texts": texts, "folder": folder}


def test_all_files_written(run):
    assert len(run["res"]["files"]) == 5
    assert all(f["status"] == "ok" for f in run["res"]["files"]), run["res"]["files"]
    assert any(".doc" in s["rel"] for s in run["res"]["skipped"])


@pytest.mark.parametrize("value", REAL)
def test_no_real_details_left(run, value):
    for name, t in run["texts"].items():
        digits = re.sub(r"\D", "", value)
        if len(digits) >= 5:
            assert digits not in re.sub(r"\D", "", t.replace("2026", "")), (name, value)
        else:
            assert value.lower() not in t.lower(), (name, value)
        assert value.split()[0] not in name


def test_kept_what_advice_needs(run):
    allt = "\n".join(run["texts"].values())
    for k in KEEP:
        assert k in allt, k
    assert re.search(r"\[Address \d+\], WA", allt)
    assert "[Employer 1]" in allt
    # Dates of birth: a label and the age, nothing of the date itself.
    assert re.search(r"\[Date of birth 1\] \(age \d+\)", allt)
    assert re.search(r"\[Date of birth 2\] \(age \d+\)", allt)


def test_key_saved_and_encrypted(run):
    raw = run["vault"].path.read_bytes()
    assert CLIENT["last"].encode() not in raw
    v2 = Vault(run["vault"].path)
    with pytest.raises(WrongPassword):
        v2.unlock("nope")
    v2.unlock("pw")
    assert v2.cases and CLIENT["last"] in v2.cases[0].tokens


def test_rerun_reuses_same_pseudonyms(run):
    eng = run["eng"]
    case = run["vault"].cases[0]
    review = eng.scan([run["folder"]])
    rows = {r["real"]: r["pseudo"] for r in review["rows"] if r["kind"] == "token"}
    assert rows[CLIENT["last"]] == case.tokens[CLIENT["last"]]["pseudo"]
    assert review["existing_client"]


def test_reidentify_claude_output(run, tmp_path):
    case = run["vault"].cases[0]
    sur = case.tokens[CLIENT["last"]]["pseudo"]
    f1 = case.tokens[CLIENT["first1"]]["pseudo"]
    f2 = case.tokens[CLIENT["first2"]]["pseudo"]
    addr = next(i["pseudo"] for i in case.items if i["real"] == ADDRESS)
    doc = Document()
    doc.add_paragraph(f"Statement of Advice for {f1} and {f2} {sur}")
    p = doc.add_paragraph("Dear ")
    p.add_run(f1[:2]).bold = True  # split across runs, as Word does
    p.add_run(f1[2:] + f",\nYou live at {addr}. {f2.upper()} {sur.upper()} is the beneficiary.")
    doc.add_paragraph("Dana Whitlock, Northgate Advisory. Date 14 July 2026.")
    src = tmp_path / f"{sur} SOA draft.docx"
    doc.save(src)
    md = tmp_path / "notes.md"
    md.write_text(f"# {f1} {sur}\nTFN on file: {next(i['pseudo'] for i in case.items if i['type'] == 'TFN')}\n")

    res = run["eng"].reidentify([src, md], tmp_path / "back")
    assert all(f["status"] == "ok" for f in res["files"]), res
    outs = [Path(f["out"]) for f in res["files"]]
    docx_out = next(p for p in outs if p.suffix == ".docx")
    assert CLIENT["last"] in docx_out.name
    t = file_text(docx_out)
    assert f"{CLIENT['first1']} and {CLIENT['first2']} {CLIENT['last']}" in t
    assert f"Dear {CLIENT['first1']}" in t
    assert ADDRESS in t
    assert f"{CLIENT['first2'].upper()} {CLIENT['last'].upper()}" in t
    assert "Dana Whitlock, Northgate Advisory" in t and "14 July 2026" in t
    m = next(p for p in outs if p.suffix == ".md").read_text()
    assert CLIENT["tfn"] in m and CLIENT["last"] in m


def test_replacer_numbers_and_protect():
    r = Replacer({"123 456 782": "[TFN 1]", "Whitlock": "Barrett", "Black": "Hale"},
                 protect=["Whitlock Wealth"])
    assert r.sub("TFN 123456782 and 123-456-782") == "TFN [TFN 1] and [TFN 1]"
    assert r.sub("Licence No123 456 782") == "Licence No[TFN 1]"
    assert r.sub("Whitlock Wealth advises Ms Whitlock") == "Whitlock Wealth advises Ms Barrett"
    assert r.sub("Blackwood and Black's") == "Blackwood and Hale's"
    assert r.sub("1123 456 7820") == "1123 456 7820"


def test_custom_terms_and_fields(tmp_path):
    folder = tmp_path / "Client"
    folder.mkdir()
    doc = Document()
    doc.add_paragraph("Client Name: Mr Harold Pemberly")
    doc.add_paragraph("Pet: Biscuit")
    doc.add_paragraph("Shares are held by the PEMBERLY FAMILY TRUST, see also Pemberly Family Trust deed.")
    doc.add_paragraph("Hobby: croquet. Advice from Northgate Advisory.")
    doc.save(folder / "notes.docx")

    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    v.settings["custom_fields"] = [{"name": "Pet name", "labels": ["Pet", "Dog"]}]
    v.settings["custom_terms"] = [{"text": "Pemberly Family Trust", "name": "Trust"}]
    eng = Engine(v)
    review = eng.scan([folder])
    labels = {r["type_label"] for r in review["rows"]}
    assert {"Pet name", "Trust"} <= labels, labels
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    out = next(Path(res["out_dir"]).rglob("*.docx"))
    t = file_text(out)
    assert "Biscuit" not in t and "family trust" not in t.lower(), t
    assert "[Pet name 1]" in t and "[Trust 1]" in t
    assert "croquet" in t and "Northgate Advisory" in t

    back = eng.reidentify([out], tmp_path / "back")
    t2 = file_text(Path(back["files"][0]["out"]))
    assert "Pet: Biscuit" in t2 and "Pemberly Family Trust deed" in t2
    assert "[Trust" not in t2


def test_leftover_check_sees_names_inside_stand_ins(tmp_path):
    """A real 'Ian' must be flagged even when a stand-in is 'Julian'."""
    from deid.case import Case
    c = Case()
    c.tokens = {"Ian": {"pseudo": "Julian", "role": "first"}, "Rest": {"pseudo": "Hale", "role": "last"}}
    doc = Document()
    doc.add_paragraph("Julian Hale met Ian today.")
    p = tmp_path / "x.docx"
    doc.save(p)
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    assert Engine(v)._leftovers(p, c, protect=["REST Super"]) == ["Ian"]


def test_reidentify_needs_confirmed_client(run, tmp_path):
    """The app proposes a client but writes nothing for a file without a confirmed one."""
    eng = run["eng"]
    soa = next(run["out"].rglob("*Statement of Advice.docx"))
    plan = eng.preview_reid([soa])
    f = plan["files"][0]
    assert f["best"] == run["vault"].cases[0].id
    assert plan["clients"][0]["real"] == CLIENT["last"]
    res = eng.reidentify([soa], tmp_path / "back", choices={})
    assert res["files"][0]["status"] == "error"
    assert not (tmp_path / "back").exists() or not any((tmp_path / "back").rglob("*.docx"))
    res = eng.reidentify([soa], tmp_path / "back", choices={str(soa): f["best"]})
    assert res["files"][0]["status"] == "ok"


def test_system_files_ignored(tmp_path):
    """Mac and Windows housekeeping files are skipped without a message."""
    from deid.engine import collect
    d = tmp_path / "Client"
    (d / "__MACOSX").mkdir(parents=True)
    (d / ".hidden").mkdir()
    names = ["Icon", "Thumbs.db", "desktop.ini", ".DS_Store", "~$notes.docx"]
    if sys.platform != "win32":
        names.append("Icon\r")  # Windows doesn't allow this name
    for name in names:
        (d / name).write_bytes(b"x")
    (d / "__MACOSX" / "notes.docx").write_bytes(b"x")
    (d / ".hidden" / "notes.docx").write_bytes(b"x")
    (d / "notes.docx").write_bytes(b"x")
    (d / "old.doc").write_bytes(b"x")
    files, skipped = collect([d], {".docx"})
    assert [r.name for _, r in files] == ["notes.docx"]
    assert [Path(s[0]).name for s in skipped] == ["old.doc"]


def test_pdf_text_with_control_characters(tmp_path):
    # Some PDFs carry NUL, form feeds and other control codes in their text.
    from docx import Document

    from deid import pdfimg

    out = tmp_path / "out.docx"
    text = pdfimg.clean_text("Quote\x00 for\x02 Andrews\x0cPage two\ud800 $1,000")
    pdfimg.write_docx(out, "t", [{"page": 1, "text": text, "ocr": False}], "PDF")
    body = "\n".join(p.text for p in Document(out).paragraphs)
    assert "Quote for Andrews" in body and "Page two $1,000" in body


def _couple_soa(path):
    # Laid out like a typical SoA: two clients with different surnames, a
    # nickname, an address over two lines in capitals.
    doc = Document()
    doc.add_paragraph("Statement of Advice")
    doc.add_paragraph("Prepared for Thomas James Coleman and Amber Anne Andrews")
    t = doc.add_table(rows=3, cols=2)
    for r, (a, b) in enumerate([("Client 1", "Thomas James Coleman"), ("Client 2", "Amber Anne Andrews"),
                                ("Address", "17 WATTLE GROVE PASS")]):
        t.cell(r, 0).text, t.cell(r, 1).text = a, b
    doc.add_paragraph("DALYELLUP WA 6230")
    doc.add_paragraph("Dear Tom and Amber,")
    doc.add_paragraph("Tom, your Life Cover sum insured is $560,000. Amber earns $85,000 as an accountant.")
    doc.add_paragraph("Dana Whitlock, Northgate Advisory, PO Box 4410, Ridgeway SA 5199")
    doc.save(path)


def test_couple_nickname_and_two_line_address(tmp_path):
    (tmp_path / "in").mkdir()
    _couple_soa(tmp_path / "in" / "Coleman SoA.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([tmp_path / "in"])
    rows = {r["real"]: r for r in review["rows"]}
    # "Tom" is who Thomas is known as: its own stand-in, so each comes back as written.
    assert rows["Tom"]["pseudo"] != rows["Thomas"]["pseudo"]
    assert rows["Tom"]["type_label"] == "Known as" and rows["Thomas"]["type_label"] == "First name"
    assert rows["James"]["type_label"] == "Middle name" and rows["Coleman"]["type_label"] == "Surname"
    assert rows["Amber"]["include"] and rows["Andrews"]["include"]
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    out = file_text(next(Path(res["out_dir"]).rglob("*.docx")))
    for real in ("Thomas", "Tom", "Coleman", "Amber", "Andrews", "WATTLE", "DALYELLUP"):
        assert not re.search(rf"\b{real}\b", out, re.I), real
    for keep in ("$560,000", "Dana Whitlock", "PO Box 4410, Ridgeway SA 5199", "accountant"):
        assert keep in out, keep


def test_added_name_shows_its_stand_in(tmp_path):
    (tmp_path / "in").mkdir()
    doc = Document()
    doc.add_paragraph("Notes on the meeting with Thomas Coleman. Partner is Zephyrine Quill.")
    doc.save(tmp_path / "in" / "notes.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([tmp_path / "in"])
    added = eng.add_detail(review["job_id"], "PERSON", "Zephyrine Quill")
    assert {r["real"] for r in added} == {"Zephyrine", "Quill"}
    assert all(r["pseudo"] and r["pseudo"] not in ("Zephyrine", "Quill") for r in added)
    res = eng.apply(review["job_id"], {"rows": review["rows"] + added}, tmp_path / "out")
    out = file_text(next(Path(res["out_dir"]).rglob("*.docx")))
    assert "Zephyrine" not in out and "Quill" not in out
    assert {r["pseudo"] for r in added} <= set(out.replace(".", " ").split())


def test_added_detail_says_whether_it_was_found(tmp_path):
    (tmp_path / "in").mkdir()
    doc = Document()
    doc.add_paragraph("Meeting notes. Partner is Zephyrine Quill.")
    doc.save(tmp_path / "in" / "notes.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([tmp_path / "in"])
    found = eng.add_detail(review["job_id"], "PERSON", "Zephyrine Quill")
    assert all(len(r["files"]) == 1 and r["files"][0].endswith("notes.docx") for r in found)
    missing = eng.add_detail(review["job_id"], "PERSON", "Ottoline Brack")
    assert all(r["files"] == [] for r in missing)


def test_full_name_first_name_and_known_as_each_come_back(tmp_path):
    """Signed in the full legal name, "Chris" in the body: all three must survive."""
    (tmp_path / "in").mkdir()
    doc = Document()
    doc.add_paragraph("Statement of Advice prepared for Christopher John Gulotta and Maria Rossi")
    doc.add_paragraph("Dear Chris and Maria,")
    doc.add_paragraph("Christopher, your super balance is $310,000. Mr Gulotta and Ms Rossi own the home.")
    doc.add_paragraph("Signed: Christopher John Gulotta")
    doc.save(tmp_path / "in" / "SoA.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([tmp_path / "in"])
    rows = {r["real"]: r for r in review["rows"]}
    pseudos = [rows[k]["pseudo"] for k in ("Christopher", "Chris", "John", "Gulotta", "Maria", "Rossi")]
    assert len(set(pseudos)) == len(pseudos), pseudos
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    out_file = next(Path(res["out_dir"]).rglob("*.docx"))
    out = file_text(out_file)
    for real in ("Christopher", "Chris", "John", "Gulotta", "Maria", "Rossi"):
        assert not re.search(rf"\b{real}\b", out), real
    case = v.cases[0]
    srows = case.summary_rows()
    signed = {r["real"] for r in srows if r["type"] == "Signatory name"}
    assert "Christopher John Gulotta" in signed
    assert {"First name", "Middle name", "Known as", "Surname"} <= {r["type"] for r in srows}

    back = eng.reidentify([out_file], tmp_path / "back")
    t = file_text(Path(back["files"][0]["out"]))
    assert "Christopher John Gulotta and Maria Rossi" in t
    assert "Dear Chris and Maria," in t
    assert "Christopher, your super" in t and "Mr Gulotta and Ms Rossi" in t
    assert "Signed: Christopher John Gulotta" in t


def test_old_key_with_shared_stand_in_is_split():
    from deid.case import Case
    import random
    c = Case({"tokens": {"Gregory": {"pseudo": "Matthew", "role": "first"},
                         "Greg": {"pseudo": "Matthew", "role": "first"},
                         "Dunstan": {"pseudo": "Harlow", "role": "last"}}})
    c.add_person("Gregory Dunstan", set(), random.Random(1))
    assert c.tokens["Gregory"]["pseudo"] == "Matthew"
    assert c.tokens["Greg"]["pseudo"] != "Matthew" and c.tokens["Greg"]["role"] == "known"
    assert c.reverse_map()[c.tokens["Greg"]["pseudo"]] == "Greg"


def test_date_of_birth_becomes_label_and_age():
    import datetime
    from deid.case import Case
    from deid.detect import dob_pseudonym
    today = datetime.date(2026, 11, 17)
    assert dob_pseudonym("05/09/1961", 1, today) == "[Date of birth 1] (age 65)"
    assert dob_pseudonym("21 November 1964", 2, today) == "[Date of birth 2] (age 61)"
    assert dob_pseudonym("1968-12-01", 1, today) == "[Date of birth 1] (age 57)"
    assert dob_pseudonym("not a date", 1, today) == "[Date of birth 1]"
    c = Case()
    p = c.add_item("DOB", "05/09/1961")
    assert p.startswith("[Date of birth 1] (age ")
    r = c.reverse()
    assert r.sub(f"Born {p}.") == "Born 05/09/1961."
    assert r.sub("Born [Date of birth 1] (age 70).") == "Born 05/09/1961 (age 70)."


def _tiny_pptx(path, lines):
    """A one-slide PowerPoint file, built by hand (no PowerPoint library needed)."""
    import zipfile
    A = "http://schemas.openxmlformats.org/drawingml/2006/main"
    P = "http://schemas.openxmlformats.org/presentationml/2006/main"
    paras = "".join(f'<a:p><a:r><a:t>{t[:3]}</a:t></a:r><a:r><a:t>{t[3:]}</a:t></a:r></a:p>' for t in lines)
    slide = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld xmlns:a="{A}" xmlns:p="{P}">'
             f'<p:cSld><p:spTree><p:sp><p:txBody><a:bodyPr/>{paras}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/ppt/slides/slide1.xml" '
          'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/></Types>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("ppt/slides/slide1.xml", slide)


def _pptx_text(path):
    import zipfile
    raw = zipfile.ZipFile(path).read("ppt/slides/slide1.xml").decode()
    return ["".join(re.findall(r"<a:t>([^<]*)</a:t>", para)) for para in re.findall(r"<a:p>.*?</a:p>", raw)]


def test_powerpoint_from_claude_comes_back(run, tmp_path):
    case = run["vault"].cases[0]
    sur = case.tokens[CLIENT["last"]]["pseudo"]
    f1 = case.tokens[CLIENT["first1"]]["pseudo"]
    src = tmp_path / f"{sur} deck.pptx"
    _tiny_pptx(src, [f"Strategy for {f1} {sur}", f"{sur.upper()} family. Prepared by Dana Whitlock."])
    res = run["eng"].reidentify([src], tmp_path / "back")
    assert res["files"][0]["status"] == "ok", res
    out = Path(res["files"][0]["out"])
    assert out.suffix == ".pptx" and CLIENT["last"] in out.name
    texts = _pptx_text(out)
    assert f"Strategy for {CLIENT['first1']} {CLIENT['last']}" in texts
    assert f"{CLIENT['last'].upper()} family. Prepared by Dana Whitlock." in texts


# ---- Excel and CSV ---------------------------------------------------------

def _tiny_xlsx(path):
    """A one-sheet Excel file, built by hand: a client list with a heading row."""
    import zipfile
    from datetime import date
    M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    dob = (date(1961, 9, 5) - date(1899, 12, 30)).days
    strings = ["Client name", "Date of birth", "TFN", f"{CLIENT['first1']} {CLIENT['last']}", "Flag"]
    sst = "".join(f"<si><t>{s}</t></si>" for s in strings)
    sheet = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{M}"><sheetData>'
             '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c>'
             '<c r="D1" t="s"><v>4</v></c></row>'
             f'<row r="2"><c r="A2" t="s"><v>3</v></c><c r="B2" s="1"><v>{dob}</v></c>'
             '<c r="C2"><v>123456782</v></c>'
             f'<c r="D2"><f>IF(A2="{CLIENT["first1"]} {CLIENT["last"]}",1,0)</f><v>1</v></c></row>'
             '</sheetData></worksheet>')
    wb = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="{M}" xmlns:r="{R}">'
          f'<sheets><sheet name="{CLIENT["last"]}" sheetId="1" r:id="rId1"/></sheets>'
          f'<definedNames><definedName name="List">{CLIENT["last"]}!$A$1:$D$2</definedName></definedNames>'
          '</workbook>')
    styles = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="{M}">'
              '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14" applyNumberFormat="1"/></cellXfs></styleSheet>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            '</Relationships>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                 '</Relationships>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
          '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
          '</Types>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        z.writestr("xl/styles.xml", styles)
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{M}" count="5" uniqueCount="5">{sst}</sst>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)


def _xlsx_parts(path):
    import zipfile
    from xml.etree import ElementTree as ET
    z = zipfile.ZipFile(path)
    parts = {n: z.read(n).decode() for n in z.namelist() if n.endswith(".xml")}
    for raw in parts.values():
        ET.fromstring(raw)  # every part still parses
    return parts


@pytest.mark.parametrize("kind", ["xlsx", "csv"])
def test_spreadsheet_round_trip(tmp_path, kind):
    (tmp_path / "in").mkdir()
    name = f"{CLIENT['first1']} {CLIENT['last']}"
    src = tmp_path / "in" / f"{CLIENT['last']} clients.{kind}"
    if kind == "xlsx":
        _tiny_xlsx(src)
    else:
        src.write_text(f"Client name,Date of birth,TFN,Email\n{name},05/09/1961,123 456 782,{CLIENT['email']}\n",
                       encoding="utf-8")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([tmp_path / "in"])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    outs = list(Path(res["out_dir"]).rglob(f"*.{kind}"))
    assert len(outs) == 1 and CLIENT["last"] not in outs[0].name
    out = outs[0]
    text = file_text(out)
    raw = "\n".join(_xlsx_parts(out).values()) if kind == "xlsx" else out.read_text(encoding="utf-8")
    for real in (CLIENT["first1"], CLIENT["last"], "123456782", "123 456 782", "05/09/1961"):
        assert real not in text, real
        assert real not in raw, real
    for keep in ("Client name", "Date of birth", "TFN"):
        assert keep in text, keep
    if kind == "xlsx":
        parts = _xlsx_parts(out)
        sheet = parts["xl/worksheets/sheet1.xml"]
        # Shared-text cells still point at the same entries; the list keeps its five strings.
        assert re.findall(r'<c r="A[12]" t="s"><v>(\d+)</v>', sheet) == ["0", "3"]
        assert parts["xl/sharedStrings.xml"].count("<si>") == 5
        assert "<f>" in sheet and 'name="' in parts["xl/workbook.xml"]
    else:
        assert out.read_text(encoding="utf-8").splitlines()[0] == "Client name,Date of birth,TFN,Email"

    back = eng.reidentify([out], tmp_path / "back")
    assert back["files"][0]["status"] == "ok", back
    restored = file_text(Path(back["files"][0]["out"]))
    assert name in restored
    assert re.sub(r"\D", "", CLIENT["tfn"]) in re.sub(r"\D", "", restored)
