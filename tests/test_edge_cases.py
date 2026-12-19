"""Edge cases found in the November test passes: names written in less usual
ways, numbers with thin labels, notes with no names, same-name files, and
running out of stand-in surnames. All made up."""
import random
import re
from pathlib import Path

import pytest
from docx import Document

from deid import names
from deid.case import Case
from deid.engine import Engine, file_text
from deid.vault import Vault


def _doc(path, *lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    d = Document()
    for line in lines:
        d.add_paragraph(line)
    d.save(path)


def _engine(tmp_path):
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    return v, Engine(v)


def _round_trip(tmp_path, lines):
    """De-identify one document and put it back. Returns (copy text, restored text)."""
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", *lines)
    r = eng.scan([tmp_path / "in"])
    res = eng.apply(r["job_id"], {"rows": r["rows"]}, tmp_path / "out")
    outs = sorted(Path(res["out_dir"]).rglob("*.docx"))
    copy = "\n".join(file_text(p) for p in outs)
    back = eng.reidentify(outs, tmp_path / "back")
    restored = "\n".join(file_text(Path(f["out"])) for f in back["files"])
    return copy, restored


def _gone(copy, *secrets):
    return [s for s in secrets if re.search(rf"(?<!\w){re.escape(s)}(?!\w)", copy)]


@pytest.mark.parametrize("lines, secrets", [
    (["Client: Sean O’Brien", "Sean O’Brien called about his super."], ["O’Brien", "Sean"]),
    (["Meeting with Pieter van der Berg about his pension."], ["Pieter", "Berg"]),
    (["Client: Linda Pascoe", "The Pascoes want to downsize."], ["Pascoe", "Pascoes"]),
    (["Client: Siobhán Kowalczyk", "Her husband Björn Kowalczyk attended."], ["Siobhán", "Björn", "Kowalczyk"]),
    (["Client: Linda Pascoe", "Her daughter April Pascoe will inherit."], ["April Pascoe"]),
    (["Pascoe, June Elizabeth", "Client: Linda Pascoe"], ["Pascoe", "Elizabeth"]),
])
def test_names_written_unusually_are_replaced_and_restored(tmp_path, lines, secrets):
    copy, restored = _round_trip(tmp_path, lines)
    assert not _gone(copy, *secrets)
    assert all(line in restored for line in lines)


@pytest.mark.parametrize("line, secrets", [
    ("BSB 063-123 Account 1234 5678", ["1234 5678", "063-123"]),
    ("Sort code 20-00-00, account 12345678.", ["12345678"]),
    ("Policy no. AV-9988776 with the insurer.", ["AV-9988776"]),
    ("Client ID HWM-00123", ["HWM-00123"]),
    ("Her car, rego 123 ABC, is paid off.", ["123 ABC"]),
    ("Car rego 123 ABC.", ["123 ABC"]),
    ("Married 03/04/1975 in a small ceremony.", ["03/04/1975"]),
])
def test_numbers_and_dates_with_thin_labels(tmp_path, line, secrets):
    lines = ["Client: Linda Pascoe", line]
    copy, restored = _round_trip(tmp_path, lines)
    assert not _gone(copy, *secrets)
    assert all(l in restored for l in lines)


def test_ordinary_sentences_are_not_taken_for_account_numbers(tmp_path):
    line = "Account balance 120,000 at 30 June 2025. Registration is due. Account 2024 review."
    copy, _ = _round_trip(tmp_path, ["Client: Linda Pascoe", line])
    assert line in copy


def test_nothing_found_warns_and_saves_no_client(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", "Review meeting held. Balance is fine.")
    r = eng.scan([tmp_path / "in"])
    res = eng.apply(r["job_id"], {"rows": r["rows"]}, tmp_path / "out")
    f = res["files"][0]
    assert f["status"] == "check" and "same as the original" in f["warnings"][0]
    assert v.cases == []


def test_no_names_found_warns(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", "Call 0412 345 678 about the review.")
    r = eng.scan([tmp_path / "in"])
    assert not any(row["kind"] == "token" for row in r["rows"])
    res = eng.apply(r["job_id"], {"rows": r["rows"]}, tmp_path / "out")
    f = res["files"][0]
    assert f["status"] == "check" and "No client names were found" in f["warnings"][0]


def test_same_name_files_from_two_folders_do_not_overwrite(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "x" / "Notes.docx", "Client: Linda Pascoe", "First file about super.")
    _doc(tmp_path / "y" / "Notes.docx", "Client: Linda Pascoe", "Second file about pension.")
    r = eng.scan([tmp_path / "x" / "Notes.docx", tmp_path / "y" / "Notes.docx"])
    res = eng.apply(r["job_id"], {"rows": r["rows"]}, tmp_path / "out")
    outs = sorted(Path(res["out_dir"]).rglob("*.docx"))
    assert len(outs) == 2
    assert {"First" in file_text(p) for p in outs} == {True, False}

    _doc(tmp_path / "p" / "Draft.docx", file_text(outs[0]))
    _doc(tmp_path / "q" / "Draft.docx", file_text(outs[1]))
    back = eng.reidentify([tmp_path / "p" / "Draft.docx", tmp_path / "q" / "Draft.docx"], tmp_path / "back")
    restored = [Path(f["out"]) for f in back["files"]]
    assert len(set(restored)) == 2 and all(p.exists() for p in restored)
    text = "\n".join(file_text(p) for p in restored)
    assert "First file" in text and "Second file" in text and text.count("Linda Pascoe") == 2


def test_client_label_follows_the_surname_actually_saved(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "g" / "G.docx", "Client: Mark Genrich", "Notes.")
    _doc(tmp_path / "h" / "B.docx", "Client: Paul Berridge", "Notes.")
    r1, r2 = eng.scan([tmp_path / "g"]), eng.scan([tmp_path / "h"])
    for r in (r1, r2):
        for row in r["rows"]:
            if row["type_label"] == "Surname":
                row["pseudo"] = "Hawthorne"
    eng.apply(r1["job_id"], {"rows": r1["rows"]}, tmp_path / "out")
    second = eng.apply(r2["job_id"], {"rows": r2["rows"]}, tmp_path / "out")
    labels = [c.label for c in v.cases]
    assert len(set(labels)) == 2
    for c in v.cases:
        assert c.label in [t["pseudo"] for t in c.tokens.values() if t["role"] == "last"]
    assert Path(second["out_dir"]).name == f"{v.cases[1].label} - de-identified"


def test_surname_stand_ins_never_repeat_when_the_list_runs_out():
    used, seen = set(names.SURNAMES), set()
    for i in range(len(names.SPARE_SURNAMES) + 50):
        pick = Case()._pick("Zzz", "last", used, random.Random(i))
        assert pick not in seen
        seen.add(pick)


# --- November "minor but confusing" list ---

def test_damaged_word_file_gets_a_plain_message(tmp_path):
    v, eng = _engine(tmp_path)
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "Broken.docx").write_bytes(b"this is not a Word file")
    review = eng.scan([tmp_path / "in"])
    err = next(f["error"] for f in review["files"] if f.get("error"))
    assert "looks damaged" in err
    assert "BadZipFile" not in err and "Error" not in err


def _vault_with_a_client(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Note.docx", "File note for Walter Edgeworth.")
    review = eng.scan([tmp_path / "in"])
    eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    v.save()  # the automatic copy is one save behind
    assert v.path.with_suffix(".vault.bak").exists()
    return v.path


def test_damaged_key_file_opens_from_the_automatic_copy(tmp_path):
    from deid.vault import WrongPassword
    path = _vault_with_a_client(tmp_path)
    path.write_bytes(b"scrambled")
    with pytest.raises(WrongPassword):  # a wrong password is still just a wrong password
        Vault(path).unlock("nope")
    v = Vault(path)
    v.unlock("pw")
    assert v.restored_from_copy and any("Edgeworth" in c.tokens for c in v.cases)
    assert path.with_suffix(".vault.damaged").read_bytes() == b"scrambled"
    Vault(path).unlock("pw")  # the main file is good again


def test_cut_short_key_file_opens_from_the_automatic_copy(tmp_path):
    path = _vault_with_a_client(tmp_path)
    path.write_bytes(path.read_bytes()[:-30])
    v = Vault(path)
    v.unlock("pw")
    assert any("Edgeworth" in c.tokens for c in v.cases)


def test_damaged_key_file_with_no_copy_explains_itself(tmp_path):
    from deid.ui.app import Api
    from deid.vault import DamagedKey
    path = _vault_with_a_client(tmp_path)
    path.write_bytes(b"scrambled")
    path.with_suffix(".vault.bak").unlink()
    with pytest.raises(DamagedKey):
        Vault(path).unlock("pw")
    api = Api.__new__(Api)
    api._vault = Vault(path)
    res = api.unlock("pw")
    assert "damaged" in res["error"] and "backup" in res["error"]


def test_missing_key_file_with_a_copy_is_not_first_run(tmp_path):
    path = _vault_with_a_client(tmp_path)
    path.unlink()
    v = Vault(path)
    assert v.exists()  # so the screen asks for the password, not a new one
    with pytest.raises(FileExistsError):
        v.create("another")
    v.unlock("pw")
    assert path.exists() and any("Edgeworth" in c.tokens for c in v.cases)
    from deid.ui.app import Api
    path.unlink()
    api = Api.__new__(Api)
    api._vault = Vault(path)
    assert "automatic copy" in api.unlock("pw")["notice"]


def test_number_written_two_ways_comes_back_each_way(tmp_path):
    v, eng = _engine(tmp_path)
    lines = ("Client: Walter Edgeworth", "TFN: 123 456 782.", "Tax file number 123456782 as lodged.")
    _doc(tmp_path / "in" / "Note.docx", *lines)
    review = eng.scan([tmp_path / "in"])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    out_file = next(Path(res["out_dir"]).rglob("*.docx"))
    out = file_text(out_file)
    assert "[TFN 1]" in out and "[TFN 2]" in out and "782" not in out
    back = file_text(Path(eng.reidentify([out_file], tmp_path / "back")["files"][0]["out"]))
    assert "TFN: 123 456 782." in back and "Tax file number 123456782 as lodged." in back


def test_one_address_is_one_row(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Note.docx", "Client: Walter Edgeworth",
         "Home: 22 Acacia Road, Guildford, Surrey GU1 3XY.")
    review = eng.scan([tmp_path / "in"])
    addr = [r["real"] for r in review["rows"] if r["type"] == "ADDRESS"]
    assert addr == ["22 Acacia Road, Guildford, Surrey GU1 3XY"]
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    out_file = next(Path(res["out_dir"]).rglob("*.docx"))
    assert "Acacia" not in file_text(out_file) and "GU1" not in file_text(out_file)
    back = file_text(Path(eng.reidentify([out_file], tmp_path / "back")["files"][0]["out"]))
    assert "22 Acacia Road, Guildford, Surrey GU1 3XY" in back


def test_part_of_an_address_on_its_own_line_keeps_its_row(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Note.docx", "Client: Walter Edgeworth",
         "Home: 22 Acacia Road, Guildford, Surrey GU1 3XY.", "Postcode on the form: GU1 3XY")
    review = eng.scan([tmp_path / "in"])
    addr = {r["real"] for r in review["rows"] if r["type"] == "ADDRESS"}
    assert "GU1 3XY" in addr
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    assert "GU1" not in file_text(next(Path(res["out_dir"]).rglob("*.docx")))


def test_replaced_sort_code_is_not_reported_as_left_over(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Note.docx", "Client: Walter Edgeworth", "Sort code 20-00-00 account 12345678.")
    review = eng.scan([tmp_path / "in"])
    assert any(r["real"] == "20-00-00" for r in review["rows"])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    f = res["files"][0]
    assert f["status"] == "ok" and not f["leftovers"]


# ---- second November round ---------------------------------------------------

def _deid(eng, folder, out, **kw):
    r = eng.scan([folder], **kw)
    res = eng.apply(r["job_id"], {"rows": r["rows"]}, out)
    return r, res, sorted(p for p in Path(res["out_dir"]).rglob("*") if p.is_file())


_FULL = ["Client: Marcus Tavistock", "Lives at 12 Wattle Street, Kenmore QLD 4069 and wants to retire.",
         "TFN 123 456 782", "Website www.tavistockfamily.com.au", "ABN 51 824 753 556",
         "DVA file number QX123456", "DOB 4/3/61", "Policy number 12345678", "Driver licence 876543217"]


def test_more_kinds_of_detail_are_found(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", *_FULL)
    r, res, outs = _deid(eng, tmp_path / "in", tmp_path / "out")
    found = {(x["type"], x["real"]) for x in r["rows"]}
    assert {("WEB", "www.tavistockfamily.com.au"), ("DOB", "4/3/61"), ("ACCOUNT", "51 824 753 556"),
            ("ACCOUNT", "QX123456"), ("ACCOUNT", "12345678")} <= found
    # The address stops at the postcode, so the rest of the sentence stays readable.
    assert ("ADDRESS", "12 Wattle Street, Kenmore QLD 4069") in found
    copy = file_text(outs[0])
    assert "and wants to retire." in copy
    assert not _gone(copy, "Tavistock", "tavistockfamily", "QX123456", "12345678", "876543217", "4/3/61")


def test_licence_number_is_not_also_listed_as_a_tfn(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", "Client: Marcus Tavistock", "Driver licence 876543217")
    rows = eng.scan([tmp_path / "in"])["rows"]
    assert [x["type"] for x in rows if x["real"] == "876543217"] == ["LICENCE"]


def test_running_the_same_folder_twice_keeps_both_copies(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", *_FULL)
    _deid(eng, tmp_path / "in", tmp_path / "out")
    _, _, outs = _deid(eng, tmp_path / "in", tmp_path / "out")
    assert len(outs) == 2


def test_copy_put_through_again_says_so(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", *_FULL)
    r, _, outs = _deid(eng, tmp_path / "in", tmp_path / "out")
    assert not r["files"][0]["notes"]
    again = eng.scan([outs[0].parent])
    assert "already had the details taken out" in again["files"][0]["notes"][0]


def test_file_with_only_shared_stand_ins_is_not_given_to_a_client(tmp_path):
    """"[TFN 1]" is in every client's copy, so on its own it names nobody."""
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "a" / "Notes.docx", "Client: Marcus Tavistock", "TFN 123 456 782")
    _doc(tmp_path / "b" / "Notes.docx", "Client: Linda Pascoe", "TFN 876 543 210")
    _deid(eng, tmp_path / "a", tmp_path / "out")
    _deid(eng, tmp_path / "b", tmp_path / "out")
    _doc(tmp_path / "c" / "Reply.docx", "The TFN is [TFN 1].")
    f = eng.reidentify([tmp_path / "c" / "Reply.docx"], tmp_path / "back")["files"][0]
    assert f["status"] == "error" and "nothing to put back" in f["error"]
    assert not list((tmp_path / "back").rglob("*.docx"))


def _reply(tmp_path, eng, v, *lines):
    """Put details back into a made-up reply. lines may use {first} and {sur}."""
    _doc(tmp_path / "in" / "Notes.docx", *_FULL)
    _deid(eng, tmp_path / "in", tmp_path / "out")
    case = v.cases[0]
    names_ = {"first": case.tokens["Marcus"]["pseudo"], "sur": case.tokens["Tavistock"]["pseudo"]}
    _doc(tmp_path / "reply" / "Reply.docx", *[line.format(**names_) for line in lines])
    f = eng.reidentify([tmp_path / "reply" / "Reply.docx"], tmp_path / "back")["files"][0]
    return f, file_text(Path(f["out"]))


def test_stand_ins_typed_slightly_differently_still_come_back(tmp_path):
    v, eng = _engine(tmp_path)
    f, text = _reply(tmp_path, eng, v, "{first} {sur} review", "TFN [TFN1], again [ TFN 1 ], again [tfn 1].")
    assert "TFN 123 456 782, again 123 456 782, again 123 456 782." in text
    assert f["status"] == "ok" and not f.get("warnings")


def test_initial_and_surname_comes_back(tmp_path):
    v, eng = _engine(tmp_path)
    f, text = _reply(tmp_path, eng, v, "{first} {sur} review", "Dear {first[0]}. {sur},")
    assert "Dear M. Tavistock," in text


def test_stand_in_that_cannot_be_put_back_is_named(tmp_path):
    v, eng = _engine(tmp_path)
    f, text = _reply(tmp_path, eng, v, "{first} {sur} review", "Second fund [TFN 9] and TFN 1.", "Address 1: [Address 1]")
    assert f["status"] == "check"
    assert "[TFN 9]" in f["warnings"][0] and "TFN 1" in f["warnings"][0]
    # "Address 1" is an ordinary form label, not a stand-in that was missed.
    assert "Address 1" not in f["warnings"][0]


def test_same_surname_different_first_names_is_pointed_out(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", "Client: Marcus Tavistock", "Marcus Tavistock wants to retire.")
    _deid(eng, tmp_path / "in", tmp_path / "out")
    _doc(tmp_path / "same" / "N.docx", "Client: Marcus Tavistock", "Marcus Tavistock rang.")
    assert not eng.scan([tmp_path / "same"]).get("client_note")
    _doc(tmp_path / "other" / "N.docx", "Client: Gordon Tavistock", "Gordon Tavistock wants a pension.")
    assert "different family" in eng.scan([tmp_path / "other"])["client_note"]


def test_own_backup_in_the_app_folder_opens_when_the_key_file_is_gone(tmp_path):
    from deid.vault import BACKUP_NAME, WrongPassword
    v = Vault(_vault_with_a_client(tmp_path))
    v.unlock("pw")
    v.backup_to(v.path.parent)
    for p in (v.path, v.path.with_suffix(".vault.bak")):
        p.unlink(missing_ok=True)
    again = Vault(v.path)
    assert again.exists()
    again.unlock("pw")
    assert len(again.cases) == len(v.cases) and again.restored_from_copy and v.path.exists()
    # With a key file present, an old backup never takes its place.
    other = Vault(tmp_path / "o" / "k.vault")
    other.path.parent.mkdir()
    other.create("old")
    (v.path.parent / BACKUP_NAME).write_bytes(other.path.read_bytes())
    before = v.path.read_bytes()
    with pytest.raises(WrongPassword):
        Vault(v.path).unlock("old")
    assert v.path.read_bytes() == before


def _deck(path):
    """A PowerPoint file with a slide, a table, speaker notes, a comment and
    author details, built by hand."""
    import zipfile
    A = "http://schemas.openxmlformats.org/drawingml/2006/main"
    P = "http://schemas.openxmlformats.org/presentationml/2006/main"
    ns, head = f'xmlns:a="{A}" xmlns:p="{P}"', '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'

    def para(*runs):
        return "<a:p>" + "".join(f'<a:r><a:rPr b="{i % 2}"/><a:t>{r}</a:t></a:r>' for i, r in enumerate(runs)) + "</a:p>"
    parts = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
                               'package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>',
        "ppt/slides/slide1.xml":
            f'{head}<p:sld {ns}><p:cSld name="Marcus Tavistock cover"><p:spTree><p:sp><p:nvSpPr>'
            '<p:cNvPr id="2" name="Title 1" descr="Photo of Irene Tavistock"/></p:nvSpPr><p:txBody><a:bodyPr/>'
            + para("Retirement plan for Mar", "cus Tavi", "stock") + para("and Irene Tavistock, TFN 123 456 782")
            + '</p:txBody></p:sp><p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr><a:tc><a:txBody><a:bodyPr/>'
            + para("Address") + '</a:txBody></a:tc><a:tc><a:txBody><a:bodyPr/>' + para("12 Wattle Street, ", "Kenmore QLD 4069")
            + '</a:txBody></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame></p:spTree></p:cSld></p:sld>',
        "ppt/notesSlides/notesSlide1.xml":
            f'{head}<p:notes {ns}><p:cSld><p:spTree><p:sp><p:txBody><a:bodyPr/>'
            + para("Remind Marcus about his DOB 04/03/1961 paperwork. Mobile 0412 345 678.")
            + '</p:txBody></p:sp></p:spTree></p:cSld></p:notes>',
        "ppt/comments/comment1.xml":
            f'{head}<p:cmLst {ns}><p:cm authorId="0" idx="1"><p:text>Check Irene Tavistock super balance</p:text></p:cm></p:cmLst>',
        "ppt/commentAuthors.xml":
            f'{head}<p:cmAuthorLst {ns}><p:cmAuthor id="0" name="Marcus Tavistock" initials="MT" lastIdx="1" clrIdx="0"/></p:cmAuthorLst>',
        "docProps/core.xml":
            f'{head}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Tavistock retirement plan</dc:title>'
            '<dc:creator>Marcus Tavistock</dc:creator><cp:lastModifiedBy>Irene Tavistock</cp:lastModifiedBy></cp:coreProperties>',
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)


def _part_text(path, part):
    import zipfile
    return "".join(re.findall(r">([^<>]+)<", zipfile.ZipFile(path).read(part).decode()))


def test_powerpoint_is_de_identified_everywhere_and_comes_back(tmp_path):
    from deid import office
    v, eng = _engine(tmp_path)
    _deck(tmp_path / "in" / "Tavistock plan.pptx")
    r, res, outs = _deid(eng, tmp_path / "in", tmp_path / "out")
    assert not r["skipped"] and res["files"][0]["status"] == "ok" and not res["files"][0]["leftovers"]
    assert outs[0].suffix == ".pptx" and "Tavistock" not in outs[0].name
    everything = office.all_values(outs[0].read_bytes())  # slides, notes, comments, names, properties
    for secret in ("Marcus", "Tavistock", "Irene", "Wattle", "123 456 782", "0412 345 678", "04/03/1961", '"MT"'):
        assert secret not in everything
    f = eng.reidentify(outs, tmp_path / "back")["files"][0]
    assert f["status"] == "ok" and not f.get("warnings")
    back = Path(f["out"])
    assert "Retirement plan for Marcus Tavistock" in _part_text(back, "ppt/slides/slide1.xml")
    assert "and Irene Tavistock, TFN 123 456 782" in _part_text(back, "ppt/slides/slide1.xml")
    assert "12 Wattle Street, Kenmore QLD 4069" in _part_text(back, "ppt/slides/slide1.xml")
    assert "Remind Marcus about his DOB 04/03/1961 paperwork. Mobile 0412 345 678." in _part_text(back, "ppt/notesSlides/notesSlide1.xml")
    assert "Check Irene Tavistock super balance" in _part_text(back, "ppt/comments/comment1.xml")


def test_old_powerpoint_format_is_skipped_with_a_hint(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx", "Client: Marcus Tavistock")
    (tmp_path / "in" / "Old deck.ppt").write_bytes(b"\xd0\xcf\x11\xe0 not a real deck")
    skipped = eng.scan([tmp_path / "in"])["skipped"]
    assert any("Save As .pptx" in str(s) for s in skipped)
