"""A new client who shares a surname with an earlier one, and nicknames the
app can't guess (Johno, Nick). All made up."""
import re
from pathlib import Path

from docx import Document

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


def test_different_client_with_same_surname_gets_own_key(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "a" / "SoA.docx", "Statement of Advice for Gregory Pemberton and Linda Pemberton.")
    first = eng.scan([tmp_path / "a"])
    eng.apply(first["job_id"], {"rows": first["rows"]}, tmp_path / "out1")
    old = {r["real"]: r["pseudo"] for r in first["rows"]}

    _doc(tmp_path / "b" / "Notes.docx", "Meeting with Harold Pemberton about his pension.")
    second = eng.scan([tmp_path / "b"])
    assert second["existing_client"]  # same surname, so it guesses the old client

    again = eng.scan([tmp_path / "b"], new_client=True)
    assert not again["existing_client"] and again["new_client"]
    rows = {r["real"]: r for r in again["rows"]}
    assert set(rows) == {"Harold", "Pemberton"}  # nothing carried over from the old client
    assert rows["Pemberton"]["pseudo"] != old["Pemberton"]
    res = eng.apply(again["job_id"], {"rows": again["rows"]}, tmp_path / "out2")

    assert len(v.cases) == 2
    new_case = next(c for c in v.cases if "Harold" in c.tokens)
    assert "Gregory" not in new_case.tokens and "Linda" not in new_case.tokens
    old_case = next(c for c in v.cases if "Gregory" in c.tokens)
    assert "Harold" not in old_case.tokens
    assert old_case.tokens["Pemberton"]["pseudo"] == old["Pemberton"]  # old key untouched
    out = file_text(next(Path(res["out_dir"]).rglob("*.docx")))
    assert "Pemberton" not in out and "Harold" not in out


def test_known_as_nickname_is_swapped_and_comes_back(tmp_path):
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "in" / "Notes.docx",
         "File note for John Fitzwilliam and Nicola Fitzwilliam.",
         "Johno called on Tuesday. Nick will send the bank statements.")
    review = eng.scan([tmp_path / "in"])
    added = eng.add_detail(review["job_id"], "KNOWN", "Johno, Nick")
    by = {r["real"]: r for r in added}
    assert set(by) == {"Johno", "Nick"}
    # Johno is new; Nick was already caught by the scan, so it's flagged as such
    assert by["Johno"]["type_label"] == "Known as" and by["Johno"]["files"]
    assert not by["Johno"]["already"] and by["Nick"]["already"]
    taken = {r["pseudo"] for r in review["rows"]}
    assert by["Johno"]["pseudo"] not in taken
    added = [r for r in added if not r["already"]]

    res = eng.apply(review["job_id"], {"rows": review["rows"] + added}, tmp_path / "out")
    out_file = next(Path(res["out_dir"]).rglob("*.docx"))
    out = file_text(out_file)
    for real in ("Johno", "Nick", "John", "Nicola", "Fitzwilliam"):
        assert not re.search(rf"\b{real}\b", out), real

    back = eng.reidentify([out_file], tmp_path / "back")
    t = file_text(Path(back["files"][0]["out"]))
    assert "Johno called on Tuesday. Nick will send" in t
    assert "John Fitzwilliam and Nicola Fitzwilliam" in t


def test_two_clients_never_share_a_stand_in(tmp_path):
    """Two files scanned before either is saved could both get "Hawthorne"."""
    v, eng = _engine(tmp_path)
    _doc(tmp_path / "a" / "A.docx", "Advice for Peter Genrich.")
    _doc(tmp_path / "b" / "B.docx", "Advice for Mary Berridge.")
    ra = eng.scan([tmp_path / "a"])
    rb = eng.scan([tmp_path / "b"])
    sur_a = next(r for r in ra["rows"] if r["real"] == "Genrich")["pseudo"]
    for r in rb["rows"]:
        if r["real"] == "Berridge":
            r["pseudo"] = sur_a  # the clash
    eng.apply(ra["job_id"], {"rows": ra["rows"]}, tmp_path / "out_a")
    res = eng.apply(rb["job_id"], {"rows": rb["rows"]}, tmp_path / "out_b")

    a = next(c for c in v.cases if "Genrich" in c.tokens)
    b = next(c for c in v.cases if "Berridge" in c.tokens)
    assert a.tokens["Genrich"]["pseudo"] == sur_a
    assert b.tokens["Berridge"]["pseudo"] != sur_a
    assert not set(a.all_pseudos()) & set(b.all_pseudos())

    out_file = next(Path(res["out_dir"]).rglob("*.docx"))
    assert sur_a not in file_text(out_file)
    back = eng.reidentify([out_file], tmp_path / "back")
    assert "Mary Berridge" in file_text(Path(back["files"][0]["out"]))
