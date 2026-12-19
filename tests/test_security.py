"""Nothing leaves the computer, and nothing readable is left behind. All made up."""
import ast
import json
import logging
import re
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from docx import Document

from deid.engine import Engine, file_text
from deid.vault import Vault, WrongPassword

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ("Ashworth", "Fiona", "JT 12 34 56 C", "RG1 8DN", "Rose Cottage", "ABC/123456",
           "7700 900123", "fiona.ashworth@example.com")

# Everything the app itself imports. Anything new has to be added here on purpose.
ALLOWED_IMPORTS = {
    "cryptography", "docx", "lxml", "numpy", "PIL", "presidio_analyzer", "pypdfium2",
    "onnxruntime", "cv2", "rapidocr_onnxruntime", "spacy", "webview", "clr", "System", "deid",
    "make_fixtures",  # only for the built-in selftest
}
NETWORK_MODULES = {
    "socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx", "aiohttp", "ftplib",
    "smtplib", "poplib", "imaplib", "telnetlib", "xmlrpc", "socketserver", "websocket",
    "websockets", "boto3", "tldextract",
}


def client_doc(path: Path) -> Path:
    doc = Document()
    doc.core_properties.author = "Fiona Ashworth"
    doc.core_properties.title = "Ashworth fact find"
    doc.add_paragraph("Client Name: Mrs Fiona Ashworth")
    doc.add_paragraph("Rose Cottage\nChurch Lane\nReading\nRG1 8DN")
    doc.add_paragraph("National Insurance Number: JT 12 34 56 C")
    doc.add_paragraph("SIPP Reference: ABC/123456")
    doc.add_paragraph("Mobile +44 7700 900123, email fiona.ashworth@example.com")
    doc.add_paragraph("Your adviser is Dana Whitlock, Northgate Advisory.")
    doc.save(path)
    return path


@pytest.fixture
def no_network(monkeypatch):
    """Any attempt to look up a host or open a connection is recorded and refused."""
    attempts = []

    def refuse(name):
        def _refuse(*a, **k):
            attempts.append((name, a[1:] if name.startswith("socket.") else a))
            raise OSError(f"network blocked by test: {name}")
        return _refuse

    for attr in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, attr, refuse(f"socket.{attr}"))
    for attr in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "create_connection"):
        monkeypatch.setattr(socket, attr, refuse(attr))
    return attempts


def test_the_network_block_really_blocks(no_network):
    with pytest.raises(OSError):
        socket.create_connection(("example.com", 443), timeout=1)
    with pytest.raises(OSError):
        socket.socket().connect(("127.0.0.1", 9))
    assert len(no_network) == 2


def test_full_job_makes_no_network_attempt(tmp_path, no_network):
    """Open the key file, scan, de-identify, then put the real names back."""
    src = client_doc(tmp_path / "Ashworth fact find.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    out = next(Path(res["out_dir"]).rglob("*.docx"))
    back = eng.reidentify([out], tmp_path / "back")
    assert res["files"] and back["files"]
    assert no_network == []


def test_scanned_images_make_no_network_attempt(tmp_path, no_network):
    """Reading a photo of a document is the step most likely to fetch a model."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(img).text((20, 60), "Mrs Fiona Ashworth", fill="black",
                             font=ImageFont.load_default(size=40))
    src = tmp_path / "id.png"
    img.save(src)
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    Engine(v).scan([src])
    assert no_network == []


def _modules_in(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


SOURCES = sorted((ROOT / "deid").rglob("*.py")) + [ROOT / "packaging" / "launch.py"]


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_no_network_library_is_imported(path):
    assert not _modules_in(path) & NETWORK_MODULES


def test_only_known_libraries_are_imported():
    used = set().union(*(_modules_in(p) for p in SOURCES))
    assert not (used - set(sys.stdlib_module_names) - ALLOWED_IMPORTS)


def test_no_web_address_in_the_code():
    # XML namespaces are labels inside Word files, never contacted.
    allowed = re.compile(r"https?://(schemas\.|www\.w3\.org|purl\.org|ns\.)")
    for path in SOURCES:
        for url in re.findall(r"https?://[^\s\"')]+", path.read_text(encoding="utf-8")):
            assert allowed.match(url), f"{path.name}: {url}"


def test_the_window_cannot_reach_out():
    html = (ROOT / "deid" / "ui" / "index.html").read_text(encoding="utf-8")
    for needle in ("fetch(", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon",
                   "@import", "<iframe", "<script src", "<link", "window.open", "url("):
        assert needle not in html, needle
    assert "default-src 'none'" in html and "connect-src 'none'" in html
    assert not re.findall(r"(?:src|href|action)\s*=\s*[\"']?(?:https?:)?//", html)


AUDIT = """
import json, sys
seen = []
NET = {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
       "socket.sendto", "socket.sendmsg", "urllib.Request", "http.client.connect",
       "ftplib.connect", "smtplib.connect"}
sys.addaudithook(lambda ev, args: seen.append(ev) if ev in NET else None)
from pathlib import Path
from make_fixtures import build
from deid.engine import Engine
from deid.vault import Vault
tmp = Path(sys.argv[1])
v = Vault(tmp / "k.vault"); v.create("pw"); e = Engine(v)
r = e.scan([build(tmp / "in")])
a = e.apply(r["job_id"], {"rows": r["rows"]}, tmp / "out")
e.reidentify(list(Path(a["out_dir"]).rglob("*.docx")), tmp / "back")
print(json.dumps({"files": len(a["files"]), "seen": seen}))
"""


def test_fresh_computer_full_job_is_silent(tmp_path):
    """New process, empty home folder, every Python network event watched from line one.

    Also catches the OCR library's device ID and usage-event queue, which sit in
    native code where Python's own checks cannot see them.
    """
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home), LOCALAPPDATA=str(home),
               PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / "tests")]))
    run = subprocess.run([sys.executable, "-c", AUDIT, str(tmp_path)], env=env, cwd=tmp_path,
                         capture_output=True, text=True, timeout=600)
    assert run.returncode == 0, run.stderr[-2000:]
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["files"] and result["seen"] == []
    assert [p.name for p in home.rglob("*")] == []


def test_ocr_reporting_is_switched_off_before_the_engine_starts():
    src = (ROOT / "deid" / "ocr.py").read_text(encoding="utf-8")
    assert src.index("disable_telemetry_events()") < src.index("RapidOCR(")
    assert 'os.environ["ORT_DISABLE_TELEMETRY"] = "1"' in (ROOT / "deid" / "__init__.py").read_text()


def test_window_starts_no_local_server():
    src = (ROOT / "deid" / "ui" / "app.py").read_text(encoding="utf-8")
    assert '(HERE / "index.html").as_uri()' in src


# ---- The key file


def test_key_file_is_unreadable_and_needs_the_password(tmp_path):
    path = tmp_path / "k.vault"
    v = Vault(path)
    v.create("right-password")
    eng = Engine(v)
    src = client_doc(tmp_path / "a.docx")
    review = eng.scan([src])
    eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")

    written = [p for p in tmp_path.glob("k.vault*") if p.is_file()]
    assert written
    for p in written:  # the key file and its backup
        raw = p.read_bytes()
        for secret in SECRETS + ("right-password",):
            assert secret.encode() not in raw, (p.name, secret)

    with pytest.raises(WrongPassword):
        Vault(path).unlock("wrong-password")
    Vault(path).unlock("right-password")


# ---- What is left behind


def test_copies_hold_no_client_detail_anywhere(tmp_path):
    """Every part of the Word file is checked, file properties included."""
    import zipfile
    src = client_doc(tmp_path / "Ashworth fact find.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    outs = [p for p in Path(res["out_dir"]).rglob("*") if p.is_file()]
    assert outs
    for out in outs:
        assert "Ashworth" not in out.name and "Fiona" not in out.name, out.name
        if out.suffix == ".docx":
            with zipfile.ZipFile(out) as z:
                for part in z.namelist():
                    body = z.read(part).decode("utf-8", "ignore")
                    for secret in SECRETS:
                        assert secret not in body, (part, secret)


def test_nothing_about_the_client_reaches_the_log(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    src = client_doc(tmp_path / "Ashworth fact find.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    for secret in SECRETS:
        assert secret not in caplog.text, secret


def test_no_working_copies_left_in_temp(tmp_path, monkeypatch):
    import tempfile
    scratch = tmp_path / "temp"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    src = client_doc(tmp_path / "a.docx")
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    assert [p.name for p in scratch.rglob("*")] == []


def test_client_who_shares_the_advisers_first_name(tmp_path):
    """Client Dana Ashworth must still go, while the adviser Dana Whitlock stays."""
    doc = Document()
    doc.add_paragraph("Client Name: Mr Dana Ashworth")
    doc.add_paragraph("Dear Mr Ashworth, your adviser is Dana Whitlock.")
    src = tmp_path / "b.docx"
    doc.save(src)
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")
    text = file_text(next(Path(res["out_dir"]).rglob("*.docx")))
    assert "Ashworth" not in text
    assert "Dana Whitlock" in text


def test_own_key_folder_and_installer_id():
    """Another firm's copy on the same PC must never open or replace this one."""
    from deid.vault import app_dir
    assert app_dir().name == "NxtLayr De-identifier"
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "6B0E5C2D-3E4A-4C1B-9B57-2D7F1C1E8A41" not in iss
    assert "DefaultDirName={localappdata}\\Programs\\NxtLayr AI Client De-identifier" in iss


def test_typed_pdf_survives_broken_picture_reader(tmp_path, monkeypatch):
    """If OCR can't start (blocked DLL), typed PDFs still come out; scans and photos say why."""
    from PIL import Image
    from deid import ocr, pdfimg
    from make_fixtures import scanned_letter_pdf, statement_pdf

    def boom(*a, **k):
        raise ImportError("DLL load failed while importing onnxruntime_pybind11_state")
    monkeypatch.setattr(ocr, "image_text", boom)

    typed = tmp_path / "typed.pdf"
    statement_pdf(typed)
    pages = pdfimg.read_pages(typed)
    assert any(pg["text"].strip() for pg in pages)

    scan = tmp_path / "scan.pdf"
    scanned_letter_pdf(scan)
    with pytest.raises(pdfimg.ReaderUnavailable):
        pdfimg.read_pages(scan)

    photo = tmp_path / "photo.png"
    Image.new("RGB", (50, 50), "white").save(photo)
    with pytest.raises(pdfimg.ReaderUnavailable):
        pdfimg.read_pages(photo)


# ---- pictures, letter case, hidden Word details, folders -------------------------------

def _job(tmp_path, src):
    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    eng = Engine(v)
    review = eng.scan([src])
    return eng, eng.apply(review["job_id"], {"rows": review["rows"]}, tmp_path / "out")


def _fact_find(tmp_path):
    from make_fixtures import fact_find
    src = tmp_path / "in" / "fact find.docx"
    src.parent.mkdir()
    fact_find(src)
    return src


def test_picture_that_cannot_be_read_is_flagged(tmp_path, monkeypatch):
    from deid import office
    src = _fact_find(tmp_path)
    monkeypatch.setattr(office, "_ocr_lines", lambda raw: None)
    _, res = _job(tmp_path, src)
    f = res["files"][0]
    assert f["status"] == "check"
    assert any("couldn't be read" in w for w in f["warnings"])


def test_name_left_in_a_picture_is_caught(tmp_path, monkeypatch):
    from deid import ocr
    from make_fixtures import CLIENT
    src = _fact_find(tmp_path)
    monkeypatch.setattr(ocr, "redact_image", lambda img, replacer, lines: (img, 0))
    _, res = _job(tmp_path, src)
    f = res["files"][0]
    assert f["status"] == "check"
    assert any(CLIENT["last"].lower() in str(x).lower() for x in f["leftovers"])


def test_lower_case_names_are_replaced_and_put_back(tmp_path):
    from deid.case import lower_ok
    assert lower_ok("Ashworth", "Kendrall")
    assert not lower_ok("Black", "Kendrall") and not lower_ok("Will", "Kendrall")

    src = tmp_path / "notes.docx"
    doc = Document()
    doc.add_paragraph("Client Name: Mrs Fiona Ashworth")
    doc.add_paragraph("file note: spoke to fiona ashworth, she will call back. ASHWORTH to confirm.")
    doc.save(src)
    eng, res = _job(tmp_path, src)
    out = next(Path(res["out_dir"]).rglob("*.docx"))
    text = file_text(out)
    assert "ashworth" not in text.lower() and "fiona" not in text.lower()
    assert "she will call back" in text
    assert res["files"][0]["status"] == "ok"

    eng.reidentify([out], tmp_path / "back")
    restored = file_text(next((tmp_path / "back").rglob("*.docx")))
    assert "spoke to fiona ashworth" in restored and "ASHWORTH to confirm" in restored


def test_hidden_word_details_are_blanked(tmp_path):
    import io
    import zipfile
    src = tmp_path / "advice.docx"
    doc = Document()
    doc.core_properties.author = "Margaret Oyelaran"
    doc.core_properties.last_modified_by = "Margaret Oyelaran"
    doc.add_paragraph("Client Name: Mrs Fiona Ashworth")
    doc.save(src)
    # Add what Word itself would: company, manager, a custom property and a tracked change.
    buf = io.BytesIO()
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            body = zin.read(info.filename)
            if info.filename == "docProps/app.xml":
                body = body.replace(b"</Properties>", b"<Company>Oyelaran Planning Pty Ltd</Company>"
                                                      b"<Manager>Declan Vossberg</Manager></Properties>")
            if info.filename == "word/document.xml":
                body = body.replace(b"</w:p>", b'<w:ins w:id="1" w:author="Margaret Oyelaran" w:initials="MO" '
                                               b'w:date="2026-01-05T10:00:00Z"><w:r><w:t> added</w:t></w:r></w:ins></w:p>', 1)
            zout.writestr(info, body)
        zout.writestr("docProps/custom.xml", (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" '
            'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
            '<property fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}" pid="2" name="Client">'
            '<vt:lpwstr>Tobias Renshawe</vt:lpwstr></property></Properties>'))
    src.write_bytes(buf.getvalue())

    _, res = _job(tmp_path, src)
    out = next(Path(res["out_dir"]).rglob("*.docx"))
    with zipfile.ZipFile(out) as z:
        everything = "\n".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist())
    for hidden in ("Oyelaran", "Vossberg", "Renshawe", 'initials="MO"'):
        assert hidden not in everything, hidden
    assert Document(out).paragraphs  # still opens


def test_real_details_cannot_be_saved_where_claude_can_see(tmp_path):
    from deid import folders
    claude = tmp_path / "Claude Work"
    (claude / "sub").mkdir(parents=True)
    assert folders.inside(claude / "sub", claude) and folders.inside(claude, claude)
    assert folders.inside(str(claude).upper(), claude)
    assert not folders.inside(tmp_path / "Claude Work 2", claude)
    assert not folders.inside(tmp_path, claude) and not folders.inside(claude, "")
    assert folders.blocked(claude / "sub", claude, "Finished documents")
    assert folders.blocked(tmp_path / "Finished", claude, "Finished documents") is None
    assert folders.synced(tmp_path / "OneDrive - Firm" / "x") == "OneDrive"
    assert folders.synced(tmp_path / "Finished") is None


def test_settings_refuse_a_finished_folder_inside_claudes(tmp_path, monkeypatch):
    pytest.importorskip("webview")
    from deid.ui import app
    monkeypatch.setenv("DEID_VAULT", str(tmp_path / "keys" / "k.vault"))
    (tmp_path / "keys").mkdir()
    api = app.Api()
    api._vault.create("pw")
    claude = tmp_path / "Claude Work"
    claude.mkdir()
    base = {"allow": "", "output_dir": str(claude / "in"), "custom_fields": [], "custom_terms": []}

    bad = api.save_settings({**base, "claude_dir": str(claude), "reid_output_dir": str(claude / "done")})
    assert "error" in bad and api._vault.settings.get("claude_dir", "") == ""

    key_inside = api.save_settings({**base, "claude_dir": str(tmp_path), "reid_output_dir": "/somewhere/else"})
    assert "error" in key_inside

    good = api.save_settings({**base, "claude_dir": str(claude), "reid_output_dir": str(tmp_path / "Finished")})
    assert good.get("ok") and api._vault.settings["claude_dir"] == str(claude)

    # Someone edits the setting later: putting details back is still refused.
    api._vault.settings["reid_output_dir"] = str(claude / "done")
    assert "error" in api.reidentify([], {})
    assert not (claude / "done").exists()


# ---- Excel save path, web links on put-back, Open folder ------------------
import io
import zipfile

from deid import office
from deid.replacer import Replacer

M = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
X15AC = "http://schemas.microsoft.com/office/spreadsheetml/2010/11/ac"
PKG_R = "http://schemas.openxmlformats.org/package/2006/relationships"


def _zip(parts):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, s in parts.items():
            z.writestr(n, s)
    return buf.getvalue()


def _read(data, name):
    return zipfile.ZipFile(io.BytesIO(data)).read(name).decode()


def test_excel_save_folder_is_stripped():
    wb = (f'<workbook xmlns="{M}" xmlns:mc="{MC}" xmlns:x15ac="{X15AC}" mc:Ignorable="x15ac">'
          '<fileSharing userName="Dana Whitlock"/>'
          f'<mc:AlternateContent><mc:Choice Requires="x15"><x15ac:absPath url="C:\\Clients\\Smith\\"/></mc:Choice>'
          '</mc:AlternateContent><sheets/></workbook>')
    out = office.process_ooxml(_zip({"xl/workbook.xml": wb}), Replacer({}), strip_meta=True)
    xml = _read(out, "xl/workbook.xml")
    assert "Smith" not in xml and "absPath" not in xml
    assert "Dana Whitlock" not in xml


def test_put_back_leaves_web_links_alone():
    rels = (f'<Relationships xmlns="{PKG_R}">'
            '<Relationship Id="rId1" Type="hyperlink" Target="https://example.com/Zarkov" TargetMode="External"/>'
            '</Relationships>')
    data = _zip({"word/_rels/document.xml.rels": rels})
    out = office.process_ooxml(data, Replacer({"Zarkov": "Smith"}), restore=True)
    assert "https://example.com/Zarkov" in _read(out, "word/_rels/document.xml.rels")


def test_open_folder_refuses_files(tmp_path):
    from deid.ui.app import Api
    f = tmp_path / "a.txt"
    f.write_text("x")
    assert Api.open_path(None, str(f)) == {"ok": False}


# ---- stand-in names never use the firm's own people ----

def test_stand_ins_never_use_firm_names(tmp_path):
    import random
    from deid import names
    from deid.case import Case
    from deid.engine import Engine
    from deid.vault import Vault

    for pool in (names.MALE_FIRST, names.FEMALE_FIRST, names.NEUTRAL_FIRST, names.SURNAMES):
        assert not names.NEVER_STAND_IN & set(pool)

    v = Vault(tmp_path / "k.vault")
    v.create("pw")
    v.settings["allow"] = ["Jane Wellington"]  # a staff member added in Settings
    blocked = Engine(v).blocked_stand_ins()
    assert {"Dana", "Whitlock", "Jane", "Wellington"} <= blocked

    for seed in range(300):
        c = Case()
        c.add_person("Peter Okafor", set(blocked), random.Random(seed))
        picked = {t["pseudo"] for t in c.tokens.values()}
        assert not picked & blocked, (seed, picked)
