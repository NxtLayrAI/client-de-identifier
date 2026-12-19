"""Clients whose surname is also a kept company or place name. All made up."""
from pathlib import Path

import pytest
from docx import Document

from deid.allowlist import FIRM, INSTITUTIONS
from deid.detect import Detector
from deid.engine import Engine, file_text
from deid.vault import Vault


@pytest.fixture(scope="module")
def det():
    return Detector(allow=FIRM + INSTITUTIONS)


def people(det, text):
    return {w for f in det.find(text) if f.type == "PERSON" for w in f.text.split()}


@pytest.mark.parametrize("text,surname", [
    ("Client Name: Mrs Fiona Mercer", "Mercer"),
    ("Dear Mr Mercer, thanks for your time.", "Mercer"),
    ("Client Name: Mr John Macquarie", "Macquarie"),
    ("Fiona Bell called on Tuesday.", "Bell"),
    ("We met Mrs Bell at the office.", "Bell"),
    ("Surname: Mercer", "Mercer"),
    ("Last Name: Phoenix", "Phoenix"),
    ("Client Name\nMercer", "Mercer"),
    ("Spoke with Siobhan Zurich about the transfer.", "Zurich"),
    ("Dr Wales signed the form.", "Wales"),
])
def test_client_surnames_are_found(det, text, surname):
    assert surname in people(det, text)


@pytest.mark.parametrize("text,kept", [
    ("Your Mercer Super balance is steady.", "Mercer"),
    ("Fund Name: Mercer", "Mercer"),
    ("Provider Name: Macquarie", "Macquarie"),
    ("Insurer: Zurich", "Zurich"),
    ("We recommend the Macquarie Wrap platform.", "Macquarie"),
    ("Held with Macquarie Bank and AJ Bell.", "Bell"),
    ("Prepared for Standard Life", "Standard"),
    ("Your Phoenix pension moves to Australia.", "Phoenix"),
])
def test_companies_are_still_kept(det, text, kept):
    assert kept not in people(det, text)


@pytest.mark.parametrize("text", [
    "Dear Ms Whitlock, thanks.",
    "Your adviser is Dana Whitlock, Northgate Advisory.",
    "Prepared by NGA Planning",
])
def test_the_firm_is_still_kept(det, text):
    assert not people(det, text) & {"Whitlock", "Dana", "NGA", "Planning"}


def test_adding_a_word_in_settings_wins():
    det = Detector(allow=FIRM + INSTITUTIONS + ["Mercer"])
    assert "Mercer" not in people(det, "Dear Mr Mercer, thanks.")


def _run(tmp_path, lines):
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    src = tmp_path / "a.docx"
    doc.save(src)
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    out = next(Path(res["out_dir"]).rglob("*.docx"))
    return eng, out, res


def test_surname_goes_everywhere_and_comes_back(tmp_path):
    lines = ["Client Name: Mrs Fiona Mercer", "Dear Mr Mercer, thanks for your time.",
             "Held with Macquarie Bank. Your adviser is Dana Whitlock."]
    eng, out, res = _run(tmp_path, lines)
    text = file_text(out)
    assert "Mercer" not in text and "Fiona" not in text
    assert "Macquarie Bank" in text and "Dana Whitlock" in text
    back = eng.reidentify([out], tmp_path / "back")
    restored = file_text(next((tmp_path / "back").rglob("*.docx")))
    assert back["files"] and "Mrs Fiona Mercer" in restored and "Mr Mercer" in restored


def test_no_client_of_that_name_leaves_the_company_alone(tmp_path):
    _, out, _ = _run(tmp_path, ["Client Name: Mrs Fiona Ashworth", "Your Mercer Super balance is steady."])
    text = file_text(out)
    assert "Mercer Super" in text and "Ashworth" not in text


def test_written_file_is_clean_when_a_kept_phrase_holds_the_surname(tmp_path):
    _, _, res = _run(tmp_path, ["Client Name: Mr John Macquarie", "Held with Macquarie Bank."])
    assert res["files"][0]["status"] == "ok", res["files"][0]


def test_surname_left_in_a_file_is_flagged(tmp_path):
    from deid.case import Case
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    case = Case()
    case.tokens["Mercer"] = {"pseudo": "Ashby", "type": "PERSON"}
    doc = Document()
    doc.add_paragraph("Dear Mr Mercer, thanks.")
    out = tmp_path / "left.docx"
    doc.save(out)
    assert eng._leftovers(out, case, eng.allow_list()) == ["Mercer"]
