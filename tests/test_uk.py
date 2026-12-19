"""UK details for clients moving pensions to Australia. All made up."""
from pathlib import Path

import pytest
from docx import Document

from deid.allowlist import FIRM, INSTITUTIONS
from deid.detect import Detector, address_state


@pytest.fixture(scope="module")
def det():
    return Detector(allow=FIRM + INSTITUTIONS)


def found(det, text, typ):
    return [f.text for f in det.find(text) if f.type == typ]


@pytest.mark.parametrize("text,value", [
    ("National Insurance Number: JT 12 34 56 C", "JT 12 34 56 C"),
    ("NI No: QQ123456C", "QQ123456C"),
    ("NINO jt123456c", "jt123456c"),
    ("His number is JT 12 34 56 C on file.", "JT 12 34 56 C"),
])
def test_ni_numbers(det, text, value):
    assert value in found(det, text, "NINO")


def test_ni_lookalikes_left_alone(det):
    assert not found(det, "Reference GB 12 34 56 A and form AB 12 34 5", "NINO")


@pytest.mark.parametrize("text", [
    "12 Church Lane, Reading RG1 8DN",
    "12 Church Lane, Reading, Berkshire, RG1 8DN",
    "Flat 2, 14 Queen's Road, London SW1A 1AA",
    "Rose Cottage, Church Lane, Reading, RG1 8DN",
])
def test_one_line_addresses_lose_the_postcode(det, text):
    got = found(det, text, "ADDRESS")
    assert any(text.split(",")[0] in g and g.endswith(text[-3:]) for g in got), got


def test_address_block_over_several_lines(det):
    text = "Client Details\nRose Cottage\nChurch Lane\nReading\nBerkshire\nRG1 8DN\nThanks"
    got = found(det, text, "ADDRESS")
    for line in ("Rose Cottage", "Church Lane", "Reading", "Berkshire", "RG1 8DN"):
        assert line in got, got
    assert "Client Details" not in got
    assert "Thanks" not in got


def test_postcode_alone(det):
    assert "EH1 1YZ" in found(det, "Postcode: EH1 1YZ", "ADDRESS")


def test_street_block_with_postcode_on_next_line(det):
    got = found(det, "12 Church Lane\nReading RG1 8DN\n", "ADDRESS")
    assert any("Reading RG1 8DN" in g for g in got), got


@pytest.mark.parametrize("phone", [
    "+44 7700 900123", "07700 900123", "(0118) 496 0000", "020 7946 0000",
    "+44 (0)20 7946 0000", "0118 496 0000",
])
def test_uk_phones(det, phone):
    assert phone in found(det, f"Call {phone} today", "PHONE")


def test_australian_details_still_found(det):
    assert "0412 987 654" in found(det, "Mobile 0412 987 654", "PHONE")
    assert any("47 Wattle Grove Crescent" in a
               for a in found(det, "47 Wattle Grove Crescent, Eaton WA 6232", "ADDRESS"))
    assert "123 456 782" in found(det, "TFN: 123 456 782", "TFN")


def test_not_a_uk_phone(det):
    assert not found(det, "ABN 44 123 456 789", "PHONE")


@pytest.mark.parametrize("text,value", [
    ("Sort Code: 20-45-77", "20-45-77"),
    ("SIPP Reference: ABC/123456", "ABC/123456"),
    ("Pension Number: 884123", "884123"),
    ("Scheme Reference Number S2841293", "S2841293"),
    ("PSTR: 12345678AB", "12345678AB"),
    ("UTR 1234567890", "1234567890"),
    ("QROPS Reference: QROPS123456", "QROPS123456"),
    ("NHS Number 943 476 5919", "943 476 5919"),
    ("Paid to GB82 WEST 1234 5698 7654 32 last week", "GB82 WEST 1234 5698 7654 32"),
])
def test_uk_account_references(det, text, value):
    assert value in found(det, text, "ACCOUNT")


def test_uk_passport_and_licence(det):
    assert "123456789" in found(det, "Passport Number: 123456789", "PASSPORT")
    assert "MORGA657054SM9IJ" in found(det, "Driving Licence No: MORGA657054SM9IJ", "LICENCE")
    assert "MORGA 657054 SM9 IJ" in found(det, "Licence MORGA 657054 SM9 IJ", "LICENCE")


def test_stand_in_keeps_uk_or_state():
    assert address_state("12 Church Lane, Reading RG1 8DN") == "UK"
    assert address_state("47 Wattle Grove Crescent, Eaton WA 6232") == "WA"


def test_uk_client_file_round_trip(tmp_path):
    from deid.engine import Engine, file_text
    from deid.vault import Vault
    doc = Document()
    doc.add_paragraph("Client Name: Mrs Fiona Ashworth")
    doc.add_paragraph("Rose Cottage\nChurch Lane\nReading\nRG1 8DN")
    doc.add_paragraph("National Insurance Number: JT 12 34 56 C")
    doc.add_paragraph("SIPP Reference: ABC/123456")
    doc.add_paragraph("Mobile +44 7700 900123. Your adviser is Dana Whitlock, Northgate Advisory.")
    src = tmp_path / "uk.docx"
    doc.save(src)
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    assert res["files"]
    out = next(Path(res["out_dir"]).rglob("*.docx"))
    text = file_text(out)
    for gone in ("Ashworth", "JT 12 34 56 C", "JT123456C", "RG1 8DN", "Rose Cottage",
                 "ABC/123456", "7700 900123"):
        assert gone not in text, gone
    assert "Dana Whitlock" in text
    assert "Northgate Advisory" in text


@pytest.mark.parametrize("name", ["Tom", "Ian", "Lia", "Ben", "Eli", "Art"])
def test_short_names_inside_kept_words_still_go(det, name):
    # They sit inside "Customs", "Australian", "Allianz", "Bendigo": not the same thing.
    assert not det.allowed(name, "PERSON")


@pytest.mark.parametrize("text", [
    "12 Macquarie Street, Sydney NSW 2000",
    "9 Zurich Road, Perth, Western Australia 6000",
    "12 Church Lane, Reading, England RG1 8DN",
    "3 Phoenix Way, Cardiff, Wales CF10 1AA",
])
def test_addresses_named_after_kept_words_still_go(det, text):
    assert found(det, text, "ADDRESS"), text


def test_firm_details_are_still_kept(det):
    text = "Dana Whitlock, Northgate Advisory, PO Box 4410, Ridgeway SA 5199. AFSL 000123."
    assert not [f for f in det.find(text) if f.type in ("PERSON", "ADDRESS", "ACCOUNT", "EMPLOYER")]


@pytest.mark.parametrize("text,typ,value", [
    ("Medicare Number: 2123 45670 1", "MEDICARE", "2123 45670 1"),
    ("TFN No: 123 456 782", "TFN", "123 456 782"),
])
def test_label_then_number_then_colon(det, text, typ, value):
    assert value in found(det, text, typ)
