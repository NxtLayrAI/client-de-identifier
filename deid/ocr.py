"""Reading text from images (scans, phone photos, pictures pasted into Word).

Uses RapidOCR with its bundled models, so it works offline.
"""
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

_engine = None


def engine():
    global _engine
    if _engine is None:
        import onnxruntime
        from rapidocr_onnxruntime import RapidOCR
        onnxruntime.disable_telemetry_events()  # Windows builds report through ETW
        # English recogniser: the bundled default is Chinese/English and
        # drops the spaces between English words.
        rec = Path(__file__).resolve().parent / "models" / "en_PP-OCRv4_rec_mobile.onnx"
        _engine = RapidOCR(rec_model_path=str(rec)) if rec.exists() else RapidOCR()
    return _engine


def _prep(img: Image.Image) -> Image.Image:
    img = img.convert("RGB")
    # Small images OCR badly; tiny ones (icons, logos) aren't worth reading.
    w, h = img.size
    if max(w, h) < 1000:
        f = 1000 / max(w, h)
        img = img.resize((int(w * f), int(h * f)), Image.LANCZOS)
    return img


def read_lines(img: Image.Image):
    """[(box, text)] in reading order. box = (x0, y0, x1, y1) in img pixels."""
    w0 = img.size[0]
    work = _prep(img)
    scale = work.size[0] / w0
    result, _ = engine()(np.asarray(work))
    lines = []
    for pts, text, score in result or []:
        if float(score) < 0.5 or not text.strip():
            continue
        xs = [p[0] / scale for p in pts]
        ys = [p[1] / scale for p in pts]
        lines.append(((min(xs), min(ys), max(xs), max(ys)), text.strip()))
    lines.sort(key=lambda l: (round(l[0][1] / 12), l[0][0]))
    return lines


def lines_to_text(lines) -> str:
    """Join OCR boxes into rows, so a form's label and value stay on one line."""
    rows, cur, cur_y = [], [], None
    for box, text in lines:
        cy = (box[1] + box[3]) / 2
        hgt = box[3] - box[1]
        if cur and abs(cy - cur_y) > max(8, hgt * 0.6):
            rows.append("   ".join(t for _, t in sorted(cur)))
            cur = []
        cur.append((box[0], text))
        cur_y = cy if len(cur) == 1 else cur_y
    if cur:
        rows.append("   ".join(t for _, t in sorted(cur)))
    return "\n".join(rows)


def image_text(img: Image.Image) -> str:
    if min(img.size) < 40:
        return ""
    return lines_to_text(read_lines(img))


def redact_image(img: Image.Image, replacer, lines=None):
    """Paint over every text line that contains a known detail and write the
    pseudonymised line in its place. Returns (new_image, number_of_changes)."""
    lines = lines if lines is not None else read_lines(img)
    out = img.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    changed = 0
    for (x0, y0, x1, y1), text in lines:
        new = replacer.sub(text)
        if new == text:
            continue
        changed += 1
        pad = 2
        draw.rectangle([x0 - pad, y0 - pad, x1 + pad, y1 + pad], fill="white")
        size = max(8, int((y1 - y0) * 0.8))
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:
            font = ImageFont.load_default()
        draw.text((x0, y0), new, fill="black", font=font)
    return out, changed


def to_bytes(img: Image.Image, fmt: str) -> bytes:
    buf = io.BytesIO()
    fmt = {"JPG": "JPEG"}.get(fmt.upper(), fmt.upper())
    if fmt == "JPEG":
        img = img.convert("RGB")
    img.save(buf, format=fmt)
    return buf.getvalue()
