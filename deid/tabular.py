"""Spreadsheet helpers shared by Excel (.xlsx) and CSV files.

The scan needs cell text laid out so labels sit next to their values, the way
a Word table reads: every cell on its own line, row by row ("Date of birth"
then "05/09/1961"). Lists with a heading row ("Name | DOB | TFN" across the
top) also get each value paired with its column heading, so a date under
"Date of birth" is found as one.
"""
import csv
import io
import re

_NUMBERISH = re.compile(r"^[\d\s.,/\-:$%()+]*$")


def rows_text(rows) -> str:
    """rows: [[(column, text)]] in sheet order. Returns scan text."""
    rows = [[(col, t.strip()) for col, t in r if t and t.strip()] for r in rows]
    rows = [r for r in rows if r]
    out = [t for r in rows for _, t in r]
    header = next((r for r in rows if sum(1 for _, t in r if not _NUMBERISH.match(t)) >= 2), None)
    if header is not None:
        heads = {col: t for col, t in header if col is not None}
        for r in rows[rows.index(header) + 1:]:
            for col, t in r:
                h = heads.get(col)
                if h:
                    out.append(f"{h}\n{t}")
    return "\n".join(out)


# ---- CSV -------------------------------------------------------------------

def _decode(raw: bytes):
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252"


def _dialect(text: str):
    try:
        return csv.Sniffer().sniff(text[:20000], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _rows(text: str, dialect):
    return list(csv.reader(io.StringIO(text, newline=""), dialect))


def csv_text(data: bytes) -> str:
    text, _ = _decode(data)
    rows = _rows(text, _dialect(text))
    return rows_text([[(i, c) for i, c in enumerate(r)] for r in rows])


def process_csv(data: bytes, replacer, stats=None) -> bytes:
    """Each cell changed on its own, so commas and columns stay where they were."""
    stats = stats if stats is not None else {}
    text, enc = _decode(data)
    dialect = _dialect(text)
    changed = 0
    rows = []
    for r in _rows(text, dialect):
        new = []
        for c in r:
            n = replacer.count(c)
            if n:
                changed += n
                c = replacer.sub(c)
            new.append(c)
        rows.append(new)
    stats["replacements"] = stats.get("replacements", 0) + changed
    if not changed:
        return data
    buf = io.StringIO(newline="")
    w = csv.writer(buf, delimiter=dialect.delimiter, quotechar=dialect.quotechar or '"',
                   lineterminator="\r\n" if "\r\n" in text else "\n", quoting=csv.QUOTE_MINIMAL)
    w.writerows(rows)
    out = buf.getvalue()
    if not text.endswith(("\n", "\r")):
        out = out.rstrip("\r\n")
    return out.encode(enc, errors="replace")
