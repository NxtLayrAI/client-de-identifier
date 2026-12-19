"""Check PDF & photo reading: tries each part on its own, using made-up test
content only, and says in plain words which one doesn't start.

On a locked-down work PC the usual causes are app control blocking one of the
bundled program files (pdfium.dll, onnxruntime.dll, cv2.pyd), or the
Microsoft Visual C++ runtime being missing.
"""
import io
import logging
import platform
import sys
import traceback

log = logging.getLogger("deid.selfcheck")

BLOCKED = ("Windows or your IT security software may be blocking one of the app's program files, "
           "or the Microsoft Visual C++ runtime is missing. Send the details below to NxtLayr.")


def _step(name, what, fn):
    try:
        note = fn() or ""
        log.info("self-check %s: ok %s", name, note)
        return {"name": name, "what": what, "ok": True, "note": note}
    except BaseException as e:  # noqa: BLE001 - report everything, including SystemExit from native code
        detail = f"{type(e).__name__}: {e}"
        log.error("self-check %s failed: %s\n%s", name, detail, "".join(traceback.format_tb(e.__traceback__)))
        return {"name": name, "what": what, "ok": False, "detail": detail}


def _pdf_reader():
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(200, 200)
    buf = io.BytesIO()
    pdf.save(buf)
    pdf.close()
    again = pdfium.PdfDocument(buf.getvalue())
    n = len(again)
    again.close()
    return f"pdfium {getattr(pdfium, 'PDFIUM_INFO', '')}".strip() if n == 1 else "opened"


def _runtime():
    import onnxruntime
    return f"onnxruntime {onnxruntime.__version__}"


def _cv2():
    import cv2
    return f"OpenCV {cv2.__version__}"


def _ocr():
    from PIL import Image, ImageDraw
    from . import ocr
    img = Image.new("RGB", (360, 80), "white")
    ImageDraw.Draw(img).text((20, 30), "TEST 123", fill="black")
    ocr.engine()
    ocr.image_text(img)
    return "picture reader loaded"


def run() -> dict:
    steps = [
        _step("pdf", "Reading PDFs (pdfium)", _pdf_reader),
        _step("runtime", "Picture reader engine (onnxruntime)", _runtime),
        _step("cv2", "Picture tools (OpenCV)", _cv2),
        _step("ocr", "Reading text from photos and scans", _ocr),
    ]
    pdf_ok = steps[0]["ok"]
    ocr_ok = all(s["ok"] for s in steps[1:])
    if pdf_ok and ocr_ok:
        summary = "Everything works. PDFs, scans and photos can be read on this PC."
    elif pdf_ok:
        summary = ("PDFs with typed text will work. Scans and photos won't, because the picture reader "
                   "didn't start. " + BLOCKED)
    elif ocr_ok:
        summary = "Photos will work, but PDFs won't, because the PDF reader didn't start. " + BLOCKED
    else:
        summary = "Neither PDFs nor photos can be read on this PC right now. " + BLOCKED
    info = f"{platform.platform()} | Python {sys.version.split()[0]} | {platform.machine()}"
    log.info("self-check summary: pdf=%s ocr=%s %s", pdf_ok, ocr_ok, info)
    return {"ok": pdf_ok and ocr_ok, "summary": summary, "steps": steps, "info": info}
