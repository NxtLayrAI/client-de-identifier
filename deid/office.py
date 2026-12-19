"""Word (.docx) and Excel (.xlsx) files, worked on at the XML level so formatting is kept.

Covers body text, tables, headers/footers, footnotes, text boxes, comments,
tracked changes, charts, embedded spreadsheets, file properties, picture
alt text, hyperlinks (mailto:), and pictures pasted into the document.

Excel sheets get their own handling: cell values are read as Excel shows
them (shared text, dates, numbers), and a cell whose value changes becomes a
plain text cell, so numbers and the shared-text list are never corrupted.
"""
import hashlib
from datetime import datetime, timedelta
import io
import re
import zipfile

from lxml import etree
from PIL import Image

from . import ocr

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
CONTAINERS = {f"{{{W}}}p", f"{{{A}}}p", f"{{{S}}}si", f"{{{S}}}is", f"{{{S}}}text"}
TEXT_TAGS = {f"{{{W}}}t", f"{{{W}}}delText", f"{{{A}}}t", f"{{{S}}}t"}
# Tabs and line breaks inside runs: read as whitespace so "Dawson<tab>Prepared"
# doesn't run together, but never written to.
BREAKS = {f"{{{W}}}tab": "\t", f"{{{W}}}br": "\n", f"{{{W}}}cr": "\n", f"{{{A}}}br": "\n"}
_RUNS = {f"{{{W}}}r", f"{{{A}}}p"}


def _t(n) -> str:
    v = BREAKS.get(n.tag)
    return v if v is not None else (n.text or "")
ATTR_NAMES = {"descr", "title"}
# PowerPoint also keeps typed text in slide/shape names and link tooltips.
PPT_ATTR_NAMES = ATTR_NAMES | {"name", "tooltip"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff"}
UNREADABLE_IMAGE_EXT = {".emf", ".wmf", ".svg"}
OOXML_EXT = {".docx", ".xlsx", ".pptx", ".docm", ".xlsm"}

_ocr_cache: dict = {}


def _ocr_lines(data: bytes):
    h = hashlib.sha256(data).hexdigest()
    if h not in _ocr_cache:
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
            if min(img.size) < 60:
                _ocr_cache[h] = []
            else:
                _ocr_cache[h] = ocr.read_lines(img)
        except Exception:
            _ocr_cache[h] = None
    return _ocr_cache[h]


def _is_xml(name: str) -> bool:
    return name.endswith(".xml") or name.endswith(".rels")


def _groups(root):
    """Yield (container_or_None, [text nodes]) in document order."""
    # Keyed by the element itself, not id(): lxml makes short-lived proxy
    # objects, so id() values get reused and paragraphs would merge.
    groups = {}
    for el in root.iter(*TEXT_TAGS, *BREAKS):
        if el.tag in BREAKS and el.getparent() is not None and el.getparent().tag not in _RUNS:
            continue  # tab stop definitions in paragraph settings
        c = el.getparent()
        while c is not None and c.tag not in CONTAINERS:
            c = c.getparent()
        groups.setdefault(c if c is not None else el, []).append(el)
    yield from groups.values()


def _loose_text_nodes(root):
    """Text outside paragraphs: chart values, file properties, field codes."""
    for el in root.iter():
        if not isinstance(el.tag, str) or el.tag in TEXT_TAGS:
            continue
        if el.text and el.text.strip() and len(el) == 0:
            yield el


def _attr_nodes(root, names=ATTR_NAMES):
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        for k in el.attrib:
            local = k.split("}")[-1]
            if local in names:
                yield el, k
        if el.tag.endswith("}Relationship") and el.get("TargetMode") == "External":
            yield el, "Target"


def _apply(nodes, spans):
    texts = [_t(n) for n in nodes]
    starts, pos = [], 0
    for t in texts:
        starts.append(pos)
        pos += len(t)
    total = pos

    def locate(off, is_end):
        for i in range(len(texts)):
            st, en = starts[i], starts[i] + len(texts[i])
            if (not is_end and st <= off < en) or (is_end and st < off <= en):
                return i
        return len(texts) - 1

    cur = list(texts)
    for s, e, new in reversed(spans):
        if s >= total:
            continue
        si, ei = locate(s, False), locate(e, True)
        if si == ei:
            st = starts[si]
            cur[si] = cur[si][: s - st] + new + cur[si][e - st:]
        else:
            cur[si] = cur[si][: s - starts[si]] + new
            for k in range(si + 1, ei):
                cur[k] = ""
            cur[ei] = cur[ei][e - starts[ei]:]
    for n, t, old in zip(nodes, cur, texts):
        if n.tag in BREAKS:
            continue
        if t != old:
            n.text = t
            if n.tag == f"{{{W}}}t":
                n.set(f"{{{XML_NS}}}space", "preserve")


def _parse(data: bytes):
    parser = etree.XMLParser(remove_blank_text=False, resolve_entities=False, huge_tree=True)
    return etree.fromstring(data, parser)


# ---- Excel -----------------------------------------------------------------

def _s(local):
    return f"{{{S}}}{local}"


_SHEET_PART = re.compile(r"^xl/worksheets/[^/]+\.xml$")
_HEADFOOT = {_s(x) for x in ("oddHeader", "oddFooter", "evenHeader", "evenFooter", "firstHeader", "firstFooter")}
_FORMULA_TAGS = {_s(x) for x in ("f", "definedName", "formula", "formula1", "formula2",
                                 "calculatedColumnFormula", "totalsRowFormula")}
# (element, attribute) pairs in a workbook that hold text a person typed.
_XL_ATTRS = {("sheet", "name"), ("tableColumn", "name"), ("s", "v"), ("hyperlink", "display"),
             ("hyperlink", "tooltip"), ("dataValidation", "prompt"), ("dataValidation", "promptTitle"),
             ("dataValidation", "error"), ("dataValidation", "errorTitle")}
_DATE_IDS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))


def _is_date_format(code: str) -> bool:
    code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code or "").lower()
    return "d" in code or "y" in code


def _book(z):
    """What's needed to show cells as Excel does: shared text, date styles, date base.
    None when the package isn't an Excel workbook."""
    names = {i.filename.lower(): i.filename for i in z.infolist()}
    if "xl/workbook.xml" not in names:
        return None

    def root_of(low):
        if low not in names:
            return None
        try:
            return _parse(z.read(names[low]))
        except etree.XMLSyntaxError:
            return None

    shared = []
    r = root_of("xl/sharedstrings.xml")
    if r is not None:
        for si in r.iter(_s("si")):
            shared.append("".join(t.text or "" for t in si.iter(_s("t")) if t.getparent().tag != _s("rPh")))
    dates = set()
    r = root_of("xl/styles.xml")
    if r is not None:
        custom = {nf.get("numFmtId"): nf.get("formatCode") for nf in r.iter(_s("numFmt"))}
        xfs = r.find(_s("cellXfs"))
        for i, xf in enumerate(xfs if xfs is not None else []):
            fid = xf.get("numFmtId", "0")
            if (fid.isdigit() and int(fid) in _DATE_IDS) or (fid in custom and _is_date_format(custom[fid])):
                dates.add(i)
    r = root_of("xl/workbook.xml")
    pr = r.find(_s("workbookPr")) if r is not None else None
    d1904 = pr is not None and pr.get("date1904") in ("1", "true")
    used = set()
    for low in names:
        if _SHEET_PART.match(low):
            sr = root_of(low)
            for c in (sr.iter(_s("c")) if sr is not None else []):
                v = c.find(_s("v"))
                if c.get("t") == "s" and v is not None and (v.text or "").strip().isdigit():
                    used.add(int(v.text))
    return {"shared": shared, "dates": dates, "d1904": d1904, "used": used}


def _serial_date(v: str, d1904: bool):
    try:
        f = float(v)
    except ValueError:
        return None
    if not 1 <= f < 2958466:
        return None
    base = datetime(1904, 1, 1) if d1904 else datetime(1899, 12, 30)
    return (base + timedelta(days=int(f))).strftime("%d/%m/%Y")


def _num_text(v: str) -> str:
    try:
        f = float(v)
    except ValueError:
        return v
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return v


def _shown(c, book):
    """A number cell's value as Excel shows it: a date, or the number."""
    v = c.find(_s("v"))
    if v is None or not (v.text or "").strip():
        return None
    s = c.get("s", "0")
    if s.isdigit() and int(s) in book["dates"]:
        d = _serial_date(v.text, book["d1904"])
        if d:
            return d
    return _num_text(v.text.strip())


def _cell_text(c, book) -> str:
    t = c.get("t", "n")
    if t == "inlineStr":
        is_ = c.find(_s("is"))
        return "".join(x.text or "" for x in is_.iter(_s("t"))) if is_ is not None else ""
    v = c.find(_s("v"))
    if t == "s":
        try:
            return book["shared"][int(v.text)]
        except (AttributeError, TypeError, ValueError, IndexError):
            return ""
    if t == "n":
        return _shown(c, book) or ""
    if t in ("str", "d"):
        return v.text or "" if v is not None else ""
    return ""  # TRUE/FALSE and errors hold no client details


def _col(ref: str):
    m = re.match(r"[A-Za-z]+", ref or "")
    return m.group(0).upper() if m else None


def _sheet_text(root, book) -> str:
    from .tabular import rows_text
    rows = []
    for row in root.iter(_s("row")):
        rows.append([(_col(c.get("r")), _cell_text(c, book)) for c in row.iter(_s("c"))])
    out = [rows_text(rows)]
    for el in root.iter(*_HEADFOOT, *_FORMULA_TAGS):
        out.append(el.text or "")
    for el, k in _xl_attr_nodes(root):
        out.append(el.get(k) or "")
    return "\n".join(t for t in out if t)


def _xl_attr_nodes(root):
    for el in root.iter():
        if not isinstance(el.tag, str) or not el.tag.startswith(f"{{{S}}}"):
            continue
        local = el.tag.split("}")[-1]
        for k in el.attrib:
            if (local, k) in _XL_ATTRS:
                yield el, k


def _clean_sheet(name: str) -> str:
    """Excel sheet names: no []:*?/\\ and at most 31 characters."""
    return re.sub(r"[\[\]:*?/\\]", "", name)[:31].strip("'") or "Sheet"


_FORMULA_TOKENS = re.compile(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'!|(?<![\w.\'"])([A-Za-z_À-￿][\w.]*)!')


def _sub_formula(f: str, replacer) -> str:
    """Change text in quotes and sheet names; leave cell references and functions alone."""
    def one(m):
        tok = m.group(0)
        if tok.startswith('"'):
            inner = tok[1:-1].replace('""', '"')
            return '"' + replacer.sub(inner).replace('"', '""') + '"'
        if tok.startswith("'"):
            inner = tok[1:-2].replace("''", "'")
            new = replacer.sub(inner)
            return tok if new == inner else "'" + _clean_sheet(new).replace("'", "''") + "'!"
        name = m.group(1)
        new = replacer.sub(name)
        return tok if new == name else "'" + _clean_sheet(new).replace("'", "''") + "'!"
    return _FORMULA_TOKENS.sub(one, f)


def _process_sheet(root, replacer, book) -> int:
    """Cells, formulas, headers/footers. Shared-text cells point at a list fixed elsewhere."""
    changed = 0
    for c in root.iter(_s("c")):
        t = c.get("t", "n")
        v, f = c.find(_s("v")), c.find(_s("f"))
        if t == "n" and v is not None:
            shown = _shown(c, book)
            new = replacer.sub(shown) if shown else shown
            if new != shown:
                changed += 1
                if f is not None:  # keep the formula; its result becomes text
                    c.set("t", "str")
                    v.text = new
                else:
                    c.set("t", "inlineStr")
                    is_ = etree.Element(_s("is"))
                    tt = etree.SubElement(is_, _s("t"))
                    tt.text = new
                    if new != new.strip():
                        tt.set(f"{{{XML_NS}}}space", "preserve")
                    c.replace(v, is_)
        elif t in ("str", "d") and v is not None and v.text:
            new = replacer.sub(v.text)
            if new != v.text:
                v.text = new
                changed += 1
    for el in root.iter(*_HEADFOOT):
        if el.text:
            new = replacer.sub(el.text)
            if new != el.text:
                el.text = new
                changed += 1
    return changed


# ---- reading ---------------------------------------------------------------

def ooxml_text(data: bytes, with_images=True, notes=None) -> str:
    """All text in an OOXML package, one paragraph per line."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        book = _book(z)
        for info in z.infolist():
            name = info.filename
            low = name.lower()
            ext = "." + low.rsplit(".", 1)[-1] if "." in low else ""
            raw = z.read(name)
            if _is_xml(low):
                try:
                    root = _parse(raw)
                except etree.XMLSyntaxError:
                    continue
                if book is not None and _SHEET_PART.match(low):
                    out.append(_sheet_text(root, book))
                    for el, k in _attr_nodes(root):
                        out.append(el.get(k) or "")
                    continue
                if book is not None and low == "xl/sharedstrings.xml":
                    # Text that cells use is read with its cell; only list what no cell points at.
                    out.extend(t for i, t in enumerate(book["shared"]) if i not in book["used"])
                    continue
                for nodes in _groups(root):
                    out.append("".join(_t(n) for n in nodes))
                for el in _loose_text_nodes(root):
                    out.append(el.text)
                for el, k in _attr_nodes(root):
                    out.append(el.get(k) or "")
                if book is not None:
                    for el, k in _xl_attr_nodes(root):
                        out.append(el.get(k) or "")
            elif ext in OOXML_EXT:
                out.append(ooxml_text(raw, with_images, notes))
            elif with_images and ext in IMAGE_EXT and "/media/" in low:
                lines = _ocr_lines(raw)
                if lines:
                    out.append(ocr.lines_to_text(lines))
            elif notes is not None and ext in UNREADABLE_IMAGE_EXT and "/media/" in low:
                notes.append(f"Picture {name.rsplit('/', 1)[-1]} is a format the app can't read; check it by eye.")
            elif notes is not None and low.endswith(".bin") and "embeddings" in low:
                notes.append(f"Embedded object {name.rsplit('/', 1)[-1]} can't be checked; check it by eye.")
    return "\n".join(t for t in out if t)


# ---- rewriting -------------------------------------------------------------

def process_ooxml(data: bytes, replacer, strip_meta=False, images=True, stats=None, restore=False) -> bytes:
    """restore: putting real details back, so web links are left alone (see _process_xml)."""
    stats = stats if stats is not None else {}
    src = zipfile.ZipFile(io.BytesIO(data))
    book = _book(src)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as dst:
        for info in src.infolist():
            name = info.filename
            low = name.lower()
            ext = "." + low.rsplit(".", 1)[-1] if "." in low else ""
            raw = src.read(name)
            new = raw
            if _is_xml(low):
                new = _process_xml(raw, replacer, low if strip_meta else "", stats, low, book, restore)
            elif ext in OOXML_EXT:
                new = process_ooxml(raw, replacer, strip_meta, images, stats, restore)
            elif strip_meta and low.startswith("docprops/thumbnail"):
                new = _blank_like(raw, ext)
            elif images and ext in IMAGE_EXT and "/media/" in low:
                lines = _ocr_lines(raw)
                if lines is None:
                    _warn(stats, f"Picture {name.rsplit('/', 1)[-1]} couldn't be read, so it is unchanged. "
                                 "Check it by eye before uploading.")
                if lines:
                    try:
                        img = Image.open(io.BytesIO(raw))
                        red, n = ocr.redact_image(img, replacer, lines)
                        if n:
                            new = ocr.to_bytes(red, img.format or ext[1:])
                            stats["images_changed"] = stats.get("images_changed", 0) + 1
                    except Exception:
                        _warn(stats, f"Picture {name.rsplit('/', 1)[-1]} couldn't be edited, so it is unchanged. "
                                     "Check it by eye before uploading.")
            elif images and ext in UNREADABLE_IMAGE_EXT and "/media/" in low:
                _warn(stats, f"Picture {name.rsplit('/', 1)[-1]} is a format the app can't read, so it is "
                             "unchanged. Check it by eye before uploading.")
            elif images and low.endswith(".bin") and "embeddings" in low:
                _warn(stats, f"Embedded object {name.rsplit('/', 1)[-1]} can't be checked, so it is unchanged. "
                             "Check it by eye before uploading.")
            if strip_meta and new is raw and ext in IMAGE_EXT:
                new = _drop_photo_details(raw, ext)
            zi = zipfile.ZipInfo(name, date_time=info.date_time)
            zi.compress_type = info.compress_type
            zi.external_attr = info.external_attr
            dst.writestr(zi, new)
    return buf.getvalue()


def _warn(stats, msg):
    w = stats.setdefault("warnings", [])
    if msg not in w:
        w.append(msg)


# Hidden details Word keeps about who wrote and edited a document.
_CORE_BLANK = {"creator", "lastModifiedBy"}
_APP_BLANK = {"Company", "Manager", "HyperlinkBase"}
_CUSTOM_TEXT = {"lpwstr", "lpstr", "bstr"}
_PERSON_ATTRS = {"author": "Author", "initials": "", "userId": "", "providerId": "None"}


def _strip_hidden(root, part: str) -> int:
    """part: lower-case name of the file inside the document."""
    n = 0
    if part.startswith("docprops/"):
        blank = (_CORE_BLANK if part.endswith("core.xml") else _APP_BLANK if part.endswith("app.xml")
                 else _CUSTOM_TEXT if part.endswith("custom.xml") else ())
        for el in root.iter():
            if isinstance(el.tag, str) and el.tag.split("}")[-1] in blank and el.text:
                el.text = ""
                n += 1
    elif part == "xl/workbook.xml":
        # The folder Excel last saved to (often named after the client) and who set sharing.
        for el in list(root.iter()):
            if not isinstance(el.tag, str):
                continue
            local = el.tag.split("}")[-1]
            if local == "absPath":
                alt = el.getparent()
                alt = alt.getparent() if alt is not None and alt.tag.endswith("}Choice") else None
                gone = alt if alt is not None and alt.tag.endswith("}AlternateContent") else el
                gone.getparent().remove(gone)
                n += 1
            elif local == "fileSharing" and el.get("userName") not in (None, "Author"):
                el.set("userName", "Author")
                n += 1
    elif part.startswith("xl/persons/"):
        for el in root.iter():
            for k, new in (("displayName", "Author"), ("userId", ""), ("providerId", "None")):
                if isinstance(el.tag, str) and el.get(k) not in (None, new):
                    el.set(k, new)
                    n += 1
    elif part.startswith("xl/comments") and part.endswith(".xml"):
        for el in root.iter(_s("author")):
            if el.text and el.text != "Author":
                el.text = "Author"
                n += 1
    elif part.startswith("ppt/") and part.endswith(".xml"):
        # Who wrote the comments on the slides.
        for el in root.iter():
            if isinstance(el.tag, str) and el.tag.split("}")[-1] in ("cmAuthor", "author"):
                for k, new in (("name", "Author"), ("initials", "A"), ("userId", ""), ("providerId", "None")):
                    if el.get(k) not in (None, new):
                        el.set(k, new)
                        n += 1
    elif part.startswith("word/") and part.endswith(".xml"):
        # Comment and tracked-change authors, and the "people" list behind them.
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            for k in list(el.attrib):
                new = _PERSON_ATTRS.get(k.split("}")[-1])
                if new is not None and k.startswith("{") and el.get(k) != new:
                    el.set(k, new)
                    n += 1
    return n


def _process_xml(raw: bytes, replacer, part: str, stats, low: str = "", book=None, restore=False) -> bytes:
    """part: the file's lower-case name when hidden details should be blanked, else "".
    low: the file's lower-case name. book: workbook details when this is an Excel file."""
    try:
        root = _parse(raw)
    except etree.XMLSyntaxError:
        _warn(stats, f"Part {low or 'of the file'} couldn't be read, so it is unchanged. "
                     "Check the file by eye before uploading.")
        return raw
    changed = 0
    for nodes in _groups(root):
        text = "".join(_t(n) for n in nodes)
        spans = [sp for sp in replacer.spans(text) if not re.search(r"[\t\n]", text[sp[0]:sp[1]])]
        if spans:
            _apply(nodes, spans)
            changed += len(spans)
    sheet = book is not None and _SHEET_PART.match(low)
    if sheet:
        changed += _process_sheet(root, replacer, book)
    for el in list(_loose_text_nodes(root)):
        if sheet and el.tag not in _FORMULA_TAGS:
            continue  # cell values were handled above; <v> may be a shared-text index
        if book is not None and el.tag in _FORMULA_TAGS:
            new = _sub_formula(el.text, replacer)
        else:
            new = replacer.sub(el.text)
        if new != el.text:
            el.text = new
            changed += 1
    for el, k in list(_attr_nodes(root, PPT_ATTR_NAMES if low.startswith("ppt/") else ATTR_NAMES)):
        v = el.get(k) or ""
        if restore and k == "Target" and not v.lower().startswith("mailto:"):
            # A real detail put into a web link could be sent out when Word opens the file.
            if replacer.count(v):
                _warn(stats, "A web link holds a stand-in, so it was left as is. Check the links by eye.")
            continue
        new = replacer.sub(v)
        if new != v:
            el.set(k, new)
            changed += 1
    if book is not None:
        for el, k in list(_xl_attr_nodes(root)):
            v = el.get(k) or ""
            new = replacer.sub(v)
            if el.tag == _s("sheet") and new != v:
                new = _clean_sheet(new)
            if new != v:
                el.set(k, new)
                changed += 1
    if part:
        changed += _strip_hidden(root, part)
    stats["replacements"] = stats.get("replacements", 0) + changed
    if not changed:
        return raw
    decl = raw.lstrip()[:100]
    standalone = b'standalone="yes"' in decl
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=standalone or None)


def _drop_photo_details(raw: bytes, ext: str) -> bytes:
    """Camera, owner and GPS details stored inside a picture."""
    try:
        img = Image.open(io.BytesIO(raw))
        if not {"exif", "xmp", "XML:com.adobe.xmp", "comment"} & set(img.info) and not getattr(img, "text", None):
            return raw
        fmt = img.format or ext[1:].upper()
        keep = Image.Exif()
        turn = img.getexif().get(0x0112)  # which way up the photo was taken
        if turn:
            keep[0x0112] = turn
        buf = io.BytesIO()
        if fmt == "JPEG":
            img.save(buf, format=fmt, quality=95, exif=keep.tobytes())
        else:
            img.save(buf, format=fmt)
        return buf.getvalue()
    except Exception:
        return raw


def all_values(data: bytes) -> str:
    """Every text and attribute value in a package, for the leak check. Wider than
    ooxml_text on purpose: it also sees places the app doesn't know hold details."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            low = info.filename.lower()
            raw = z.read(info.filename)
            if _is_xml(low):
                try:
                    root = _parse(raw)
                except etree.XMLSyntaxError:
                    out.append(raw.decode("utf-8", errors="replace"))
                    continue
                for el in root.iter():
                    if isinstance(el.tag, str):
                        # Bare numbers in attributes are sizes, colours and ids, not client details.
                        out.extend(v for v in el.attrib.values() if not v.isdigit())
                        out.extend(t for t in (el.text, el.tail) if t and t.strip())
            elif low.endswith(tuple(OOXML_EXT)):
                out.append(all_values(raw))
    return "\n".join(out)


def _blank_like(raw: bytes, ext: str) -> bytes:
    try:
        img = Image.open(io.BytesIO(raw))
        blank = Image.new("RGB", img.size, "white")
        return ocr.to_bytes(blank, img.format or ext[1:])
    except Exception:
        return raw


def safe_filename(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "file"
