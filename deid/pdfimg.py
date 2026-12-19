"""PDFs, scans and photos.

These come out as a de-identified Word document holding the text, page by
page. Pages with no text layer, and pictures inside pages (a licence pasted
into a PDF), are read with OCR.
"""
import hashlib
import re

from PIL import Image

from . import ocr

PDF_EXT = {".pdf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

_cache: dict = {}


class NeedsPassword(Exception):
    pass


class ReaderUnavailable(Exception):
    """The picture reader (OCR) didn't start, and the file has no typed text."""


def _ocr(img):
    """OCR one picture. Returns (text, error): a reader that won't start on
    this PC is reported, not raised, so typed PDF pages still come through."""
    try:
        return ocr.image_text(img), None
    except Exception as e:  # noqa: BLE001
        return "", e


def _key(path):
    st = path.stat()
    return hashlib.sha256(f"{path}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()


# Characters Word's XML can't hold (NUL, form feed, other control codes, lone
# surrogates). Some PDFs carry them in their text layer.
_BAD_XML = re.compile("[\x00-\x08\x0b\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


def clean_text(text: str) -> str:
    return _BAD_XML.sub("", text.replace("\x0c", "\n").replace("\x0b", "\n"))


def read_pages(path, progress=None) -> list[dict]:
    """[{"page": n, "text": str, "ocr": bool}] for a PDF or image file."""
    k = _key(path)
    if k in _cache:
        return _cache[k]
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        img = Image.open(path)
        img.load()
        try:
            text = ocr.image_text(img)
        except Exception as e:
            raise ReaderUnavailable("the picture reader didn't start") from e
        pages = [{"page": 1, "text": clean_text(text), "ocr": True}]
    else:
        pages = _read_pdf(path, progress)
    _cache[k] = pages
    return pages


def _read_pdf(path, progress):
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower() or "security" in str(e).lower():
            raise NeedsPassword(path.name) from e
        raise
    pages = []
    ocr_error = None
    try:
        n = len(pdf)
        for i in range(n):
            if progress:
                progress(f"Reading page {i + 1} of {n}")
            page = pdf[i]
            text = page.get_textpage().get_text_range().replace("\r\n", "\n").replace("\r", "\n")
            used_ocr = False
            unread = False
            if len(text.strip()) < 30:
                img = page.render(scale=2.5).to_pil()
                got, err = _ocr(img)
                if err is None:
                    text, used_ocr = got, True
                else:
                    ocr_error, unread = err, True
            else:
                # Pictures inside a text page (e.g. a scanned licence).
                extra = []
                for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=3):
                    try:
                        l, b, r, t = obj.get_pos()
                        if (r - l) < 60 or (t - b) < 30:
                            continue
                        im = obj.get_bitmap(render=True).to_pil()
                    except Exception:
                        continue
                    txt, err = _ocr(im)
                    if err is not None:
                        ocr_error, unread = err, True
                    elif txt.strip():
                        extra.append(txt)
                if extra:
                    text += "\n\n[Text read from pictures on this page]\n" + "\n".join(extra)
                    used_ocr = True
            pages.append({"page": i + 1, "text": clean_text(text), "ocr": used_ocr, "unread": unread})
            page.close()
    finally:
        pdf.close()
    if ocr_error is not None and not any(p["text"].strip() for p in pages):
        raise ReaderUnavailable("this PDF is scanned, and the picture reader didn't start") from ocr_error
    return pages


def write_docx(dst, title: str, pages: list[dict], source_kind: str):
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.core_properties.author = ""
    doc.core_properties.last_modified_by = ""
    doc.core_properties.title = title
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    doc.add_heading(title, level=1)
    note = doc.add_paragraph()
    note.add_run(f"De-identified text from a {source_kind}. Layout is not kept.").italic = True
    multi = len(pages) > 1
    for p in pages:
        if multi:
            doc.add_heading(f"Page {p['page']}", level=2)
        for line in p["text"].split("\n"):
            doc.add_paragraph(clean_text(line))
    doc.save(str(dst))
