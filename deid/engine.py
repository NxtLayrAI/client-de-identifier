"""The two jobs the app does.

De-identify (scan, then apply):
  1. scan()  reads every file, finds personal details, and proposes pseudonyms.
  2. The adviser reviews the list, unticks false alarms, adds anything missed.
  3. apply() saves the key to the vault first, then writes clean copies, then
     re-reads every clean copy to check no real detail is left.

Re-identify: reidentify() works out which client a Claude-written document is
about from the pseudonyms in it, and swaps the real details back in.
"""
import copy
import logging
import random
import re
import secrets
import time
import uuid
import zipfile
from pathlib import Path

from docx.opc.exceptions import PackageNotFoundError
from lxml.etree import XMLSyntaxError

from . import office, pdfimg, tabular
from .allowlist import FIRM, INSTITUTIONS
from .case import TAG, Case, role_label
from .names import AMBIGUOUS_WORDS, NEVER_STAND_IN
from .case import lower_ok
from .detect import Detector, clean_person, type_label, type_order
from .replacer import bounded, is_numberish

log = logging.getLogger("deid.engine")

READER_HINT = ("The PDF and photo reader didn't start on this PC. Open Settings and click "
               "\"Check PDF & photo reading\" to see which part is blocked.")


def _is_reader_fault(e: BaseException) -> bool:
    """A missing or blocked DLL/module, not a problem with the file itself."""
    while e is not None:
        if isinstance(e, (ImportError, pdfimg.ReaderUnavailable)) or "DLL" in str(e):
            return True
        e = e.__cause__ or e.__context__
    return False


def log_failure(stage: str, rel, e: BaseException):
    """Write a failed file to app.log: the file type, error type and code
    locations. Not the file name or message, which can hold client details;
    import/DLL errors are kept in full because they only name program parts."""
    import traceback
    chain, cur = [], e
    while cur is not None and len(chain) < 5:
        detail = str(cur) if _is_reader_fault(cur) and not cur.__cause__ else ""
        chain.append(f"{type(cur).__name__}{': ' + detail if detail else ''}\n"
                     + "".join(traceback.format_tb(cur.__traceback__)))
        cur = cur.__cause__ or cur.__context__
    log.error("%s failed on a %s file:\n%s", stage, Path(str(rel)).suffix.lower() or "(no ext)",
              "\ncaused by ".join(chain))


DAMAGED_FILE = ("The file looks damaged, or isn't a real Word or Excel file. "
                "Open it in Word or Excel, save it again, then run it again.")


def failure_text(e: BaseException) -> str:
    """What the results screen shows for a failed file."""
    msg = f"{type(e).__name__}: {e}"
    if _is_reader_fault(e):
        return f"{READER_HINT} ({msg})"
    cur = e
    while cur is not None:
        if isinstance(cur, (zipfile.BadZipFile, PackageNotFoundError, XMLSyntaxError)):
            return DAMAGED_FILE
        cur = cur.__cause__ or cur.__context__
    return msg

DOCX_EXT = {".docx", ".docm"}
XLSX_EXT = {".xlsx", ".xlsm"}
CSV_EXT = {".csv"}
PPTX_EXT = {".pptx"}
DEID_EXT = DOCX_EXT | XLSX_EXT | PPTX_EXT | CSV_EXT | pdfimg.PDF_EXT | pdfimg.IMAGE_EXT
REID_EXT = DOCX_EXT | XLSX_EXT | CSV_EXT | {".pptx", ".md", ".txt"}
# System files that live in folders but aren't documents. "Icon\r" holds a
# Mac folder's custom icon; __MACOSX appears when a Mac zip is unzipped on Windows.
SKIP_NAMES = {"thumbs.db", "ehthumbs.db", "desktop.ini", ".ds_store", "icon\r", "icon"}
SKIP_DIRS = {"__macosx"}
_WEB_RE = re.compile(r"(?<![@\w.\-])(?:https?://)?(?:[a-z0-9\-]+\.)+(?:com|net|org|id|biz|info|co|au|uk)"
                     r"(?:\.[a-z]{2})?(?![\w@])(?:/[^\s<>\"']*)?", re.I)

NOT_SUPPORTED_HINT = {
    ".doc": "Old Word format. Open it in Word and Save As .docx, then run it again.",
    ".ppt": "Old PowerPoint format. Open it in PowerPoint and Save As .pptx, then run it again.",
    ".xls": "Old Excel format. Open it in Excel and Save As .xlsx, then run it again.",
    ".gsheet": "Google Sheets shortcut. In Google Sheets choose File > Download > "
               "Microsoft Excel (.xlsx), then run that file.",
    ".msg": "Outlook emails aren't supported. Save the email as PDF first.",
    ".eml": "Emails aren't supported. Save the email as PDF first.",
    ".heic": "iPhone photo format. Save it as JPG or PDF first.",
}


def collect(paths, allowed_ext):
    """[(file, relative_path)] for files and folders, plus [(file, reason)] skipped."""
    files, skipped = [], []
    for p in map(Path, paths):
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                inside = f.relative_to(p).parts[:-1]
                if any(d.startswith(".") or d.lower() in SKIP_DIRS for d in inside):
                    continue
                if f.is_file():
                    _take(f, f.relative_to(p.parent), allowed_ext, files, skipped)
        elif p.is_file():
            _take(p, Path(p.name), allowed_ext, files, skipped)
    return files, skipped


def _unique(dst: Path, written: set) -> Path:
    """dst, or "name (2).ext" if this run already wrote a file there, so two
    files with the same name from different folders never overwrite each other."""
    out, n = dst, 2
    while str(out).lower() in written or out.exists():
        out = dst.with_name(f"{dst.stem} ({n}){dst.suffix}")
        n += 1
    written.add(str(out).lower())
    return out


def _take(f, rel, allowed_ext, files, skipped):
    if f.name.lower() in SKIP_NAMES or f.name.startswith("~$") or f.name.startswith("."):
        return
    ext = f.suffix.lower()
    if ext in allowed_ext:
        files.append((f, rel))
    else:
        skipped.append((str(rel), NOT_SUPPORTED_HINT.get(ext, f"{ext or 'This file type'} isn't supported.")))


def file_text(path: Path, notes=None, progress=None) -> str:
    ext = path.suffix.lower()
    if ext in DOCX_EXT or ext in XLSX_EXT or ext == ".pptx":
        return office.ooxml_text(path.read_bytes(), with_images=True, notes=notes)
    if ext in CSV_EXT:
        return tabular.csv_text(path.read_bytes())
    if ext in (".md", ".txt"):
        return path.read_text(encoding="utf-8", errors="replace")
    pages = pdfimg.read_pages(path, progress)
    return "\n\n".join(p["text"] for p in pages)


class Engine:
    def __init__(self, vault, detector=None):
        self.vault = vault
        self.detector = detector
        self.jobs = {}

    def allow_list(self):
        return FIRM + INSTITUTIONS + list(self.vault.settings.get("allow", []))

    def blocked_stand_ins(self) -> set:
        """Words that must never be picked as a stand-in name.

        Every word of the firm's names and the user's allow list (staff names
        added in Settings, for example), so putting real details back never
        rewrites the adviser's own name or the firm's name.
        """
        words = {w for phrase in self.allow_list() for w in re.findall(r"[A-Za-z][A-Za-z'-]+", phrase)}
        return {w.title() for w in words} | NEVER_STAND_IN

    def _detector(self):
        allow = self.allow_list()
        if self.detector is None:
            self.detector = Detector(allow)
        else:
            self.detector.allow = allow
        s = self.vault.settings
        self.detector.set_custom(s.get("custom_fields", []), s.get("custom_terms", []))
        return self.detector

    # ---- de-identify -------------------------------------------------------

    def scan(self, paths, progress=lambda msg, frac=None: None, new_client=False):
        """new_client: the adviser said these documents are for someone new,
        even though a surname matches a client done before."""
        files, skipped = collect(paths, DEID_EXT)
        det = self._detector()
        found = {}  # (type, real) -> finding info
        file_infos = []
        texts = {}
        for i, (f, rel) in enumerate(files):
            progress(f"Reading {rel}", i / max(1, len(files)))
            notes = []
            try:
                frac = i / max(1, len(files))
                text = file_text(f, notes, lambda m, rel=rel, frac=frac: progress(f"{rel}: {m}", frac))
            except pdfimg.NeedsPassword:
                file_infos.append({"rel": str(rel), "error": "This PDF is password-protected. Remove the password and run it again."})
                continue
            except Exception as e:
                log_failure("scan", rel, e)
                file_infos.append({"rel": str(rel), "error": f"Couldn't read this file. {failure_text(e)}"})
                continue
            # Folder and file names often carry the client's name too.
            text = "\n".join(rel.with_suffix("").parts) + "\n" + text
            progress(f"Looking for personal details in {rel}", (i + 0.5) / max(1, len(files)))
            for fd in det.find(text):
                key = (fd.type, fd.text)
                info = found.setdefault(key, {"type": fd.type, "real": fd.text, "sources": set(),
                                              "files": set(), "context": fd.context})
                info["sources"].add(fd.source)
                info["files"].add(str(rel))
            if _PLACEHOLDER_RE.search(text):
                notes.append("This looks like a copy that already had the details taken out "
                             "(it contains stand-ins such as [TFN 1]). To get the real details back, "
                             "use “Put details back” instead.")
            file_infos.append({"rel": str(rel), "notes": notes, "chars": len(text)})
            texts[str(rel)] = text

        found = _one_row_per_address(_merge(found), texts)
        # A licence number caught by its label is not also a tax file number.
        licences = {re.sub(r"\D", "", v["real"]) for v in found.values() if v["type"] == "LICENCE"}
        found = {k: v for k, v in found.items()
                 if not (v["type"] == "TFN" and re.sub(r"\D", "", v["real"]) in licences)}
        # Full names first, so "Gregory" is known before "Greg" turns up alone.
        people = sorted((v["real"] for v in found.values() if v["type"] == "PERSON"),
                        key=lambda p: -len(p.split()))
        tokens = {t for p in people for t in p.split() if t not in ("&", "and")}
        # "www.edgeworthfamily.com.au": a web address built on the client's name.
        keys = [t.lower() for t in tokens if len(t) >= 4 and t.lower() not in AMBIGUOUS_WORDS]
        for rel, text in texts.items():
            for m in _WEB_RE.finditer(text):
                url = m.group(0).rstrip(".,;:)")
                if any(k in url.lower() for k in keys):
                    info = found.setdefault(("WEB", url), {"type": "WEB", "real": url, "sources": {"pattern"},
                                                           "files": set(), "context": url})
                    info["files"].add(rel)
        existing = None if new_client else self.vault.find_case_for_people(tokens)
        client_note = ""
        if existing:
            given = tokens - {t for t, v in existing.tokens.items() if v["role"] == "last"}
            if given and not given & set(existing.tokens):
                client_note = (f"None of the first names here are saved for {existing.label}. "
                               "If this is a different family with the same surname, press "
                               "“No, this is a different client”.")
        case = copy.deepcopy(existing) if existing else Case()
        rng = random.Random(secrets.randbits(128))
        used = self.vault.used_pseudonyms() | tokens | self.blocked_stand_ins()

        rows = []
        seen_as = {}
        for p in people:
            case.add_person(p, used, rng)
            for t in p.split():
                seen_as.setdefault(t, set()).add(p)
        for real, v in case.tokens.items():
            if real not in tokens and existing:
                continue
            info = next((f for f in found.values() if f["type"] == "PERSON" and real in f["real"].split()), None)
            # "Amber" on its own may be a colour; "Amber Andrews" is a person.
            in_full_name = any(len(x.split()) > 1 for x in seen_as.get(real, []))
            ambiguous = real.lower() in AMBIGUOUS_WORDS and not in_full_name and \
                not (info and "label" in info["sources"])
            rows.append({
                "id": "tok:" + real, "kind": "token", "type": "PERSON",
                "type_label": role_label(v["role"]),
                "real": real, "pseudo": v["pseudo"], "include": not ambiguous,
                "note": "Also an everyday word. Tick it if it's a person here." if ambiguous else "",
                "seen_as": sorted(seen_as.get(real, []))[:4],
                "files": sorted(info["files"]) if info else [],
                "sure": bool(info and ("label" in info["sources"] or len(seen_as.get(real, [])) > 1
                                       or any(len(s.split()) > 1 for s in seen_as.get(real, [])))),
                "context": info["context"] if info else "",
            })
        for (typ, real), v in sorted(found.items(), key=lambda kv: (type_order(kv[0][0]), kv[0][0], kv[0][1])):
            if typ == "PERSON":
                continue
            pseudo = case.add_item(typ, real)
            rows.append({
                "id": f"item:{typ}:{real}", "kind": "item", "type": typ,
                "type_label": type_label(typ), "real": real, "pseudo": pseudo,
                "include": True, "files": sorted(v["files"]),
                "sure": bool({"label", "always"} & v["sources"]) or typ in ("EMAIL", "PHONE", "TFN", "NINO", "MEDICARE"),
                "context": v["context"],
            })

        job_id = uuid.uuid4().hex[:10]
        self.jobs[job_id] = {"files": files, "case": case, "existing": bool(existing),
                             "skipped": skipped, "file_infos": file_infos, "paths": [str(p) for p in paths],
                             "texts": texts}
        progress("Done", 1.0)
        return {
            "job_id": job_id,
            "client": case.label or "New client",
            "existing_client": bool(existing),
            "new_client": bool(new_client),
            "client_note": client_note,
            "files": file_infos,
            "skipped": [{"rel": r, "reason": why} for r, why in skipped],
            "rows": rows,
        }

    def add_detail(self, job_id, typ, real):
        """Something the adviser adds on the review screen. Returns its rows,
        stand-ins included, so they can be checked and changed before saving."""
        job = self.jobs[job_id]
        case: Case = job["case"]
        real = (real or "").strip()
        if not real:
            return []
        def where(value):
            rx = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, value.split())) + r"(?!\w)", re.I)
            return sorted(rel for rel, t in job.get("texts", {}).items() if rx.search(t))

        if typ == "PERSON":
            before = dict(case.tokens)
            used = self.vault.used_pseudonyms() | set(case.tokens) | self.blocked_stand_ins()
            case.add_person(clean_person(real), used, random.Random(secrets.randbits(128)))
            words = [t.title() if t.isupper() and len(t) > 1 else t for t in clean_person(real).split()]
            return [{
                "id": "tok:" + t, "kind": "token", "type": "PERSON",
                "type_label": role_label(case.tokens[t]["role"]),
                "real": t, "pseudo": case.tokens[t]["pseudo"], "include": True, "note": "",
                "seen_as": [real], "files": where(t), "sure": True, "context": "", "added": True,
                "already": t in before,
            } for t in words if t in case.tokens]
        if typ == "KNOWN":
            # Nicknames like Nick, Tom or Johno, one or several at once.
            before = dict(case.tokens)
            used = self.vault.used_pseudonyms() | set(case.tokens) | self.blocked_stand_ins()
            rng = random.Random(secrets.randbits(128))
            words = [w for w in re.split(r"[\s,;/]+", clean_person(real)) if w and w not in ("&", "and")]
            words = [w.title() if w.isupper() and len(w) > 1 else w for w in words]
            for w in words:
                case.add_known(w, used, rng)
            return [{
                "id": "tok:" + t, "kind": "token", "type": "PERSON",
                "type_label": role_label(case.tokens[t]["role"]),
                "real": t, "pseudo": case.tokens[t]["pseudo"], "include": True, "note": "",
                "seen_as": [], "files": where(t), "sure": True, "context": "", "added": True,
                "already": t in before,
            } for t in words if t in case.tokens]
        pseudo = case.add_item(typ, real)
        return [{"id": f"item:{typ}:{real}", "kind": "item", "type": typ, "type_label": type_label(typ),
                 "real": real, "pseudo": pseudo, "include": True, "files": where(real), "sure": True,
                 "context": "", "added": True}]

    def apply(self, job_id, decisions, output_dir, progress=lambda msg, frac=None: None):
        job = self.jobs.pop(job_id)
        proposed: Case = job["case"]
        base = self._base_case(proposed)
        keep = {d["id"]: d for d in decisions.get("rows", [])}
        rng = random.Random(secrets.randbits(128))
        used = self.vault.used_pseudonyms() | self.blocked_stand_ins()

        for real, v in proposed.tokens.items():
            d = keep.get("tok:" + real, {"include": True})
            if not d.get("include", True):
                base.tokens.pop(real, None)
                continue
            pseudo = (d.get("pseudo") or v["pseudo"]).strip()
            base.tokens[real] = {"pseudo": pseudo, "role": v["role"]}
        # Two clients must never share a stand-in, or they can't be told apart
        # coming back. A clash can slip in if two files were scanned before
        # either was saved, or a stand-in was typed by hand.
        taken = {p for c in self.vault.cases if c is not base for p in c.all_pseudos()} \
            | self.blocked_stand_ins()
        for real, v in base.tokens.items():
            if v["pseudo"] in taken:
                pick = base._pick_known if v["role"] == "known" else \
                    (lambda t, u, r, role=v["role"]: base._pick(t, role, u, r))
                v["pseudo"] = pick(real, taken | set(base.tokens), rng)
                taken.add(v["pseudo"])
        for full, pseudo in proposed.full_names.items():
            if all(t in base.tokens for t in full.split()):
                base._note_full_name(full.split(), [base.tokens[t]["pseudo"] for t in full.split()])
        for it in proposed.items:
            d = keep.get(f"item:{it['type']}:{it['real']}", {"include": True})
            existing = next((x for x in base.items if x["type"] == it["type"] and x["real"] == it["real"]), None)
            if not d.get("include", True):
                if existing:
                    base.items.remove(existing)
                continue
            pseudo = (d.get("pseudo") or it["pseudo"]).strip()
            if existing:
                existing["pseudo"] = pseudo
            else:
                base.items.append({"type": it["type"], "real": it["real"], "pseudo": pseudo})
        for add in decisions.get("added", []):
            typ, real = add.get("type"), (add.get("real") or "").strip()
            if not real:
                continue
            if typ == "PERSON":
                base.add_person(clean_person(real), used | set(base.tokens), rng)
            elif typ == "KNOWN":
                for w in re.split(r"[\s,;/]+", clean_person(real)):
                    if w and w not in ("&", "and"):
                        base.add_known(w, used | set(base.tokens), rng)
            else:
                base.add_item(typ, real)
        # A new client is named after its surname stand-in as finally saved,
        # which may differ from the one first suggested (clash, or retyped).
        if not base.label or base not in self.vault.cases:
            base.label = next((v["pseudo"] for v in base.tokens.values() if v["role"] == "last"),
                              base.label or f"Client {len(self.vault.cases) + 1}")
        base.updated = time.time()
        base.sources = sorted(set(base.sources) | set(job["paths"]))

        # Key first: if writing files fails half way, the details can still go back.
        # Nothing found and nothing added: don't save an empty client.
        if base not in self.vault.cases and (base.tokens or base.items):
            self.vault.cases.append(base)
        if not base.tokens and not base.items:
            no_names = ("No names or personal details were found, so this copy is the same as the original. "
                        "Don't treat it as de-identified.")
        elif not base.tokens:
            no_names = ("No client names were found, so no names were changed in this copy. "
                        "Read it before you share it.")
        else:
            no_names = ""
        self.vault.settings["key_changed_at"] = time.time()
        try:
            self.vault.save()
        except PermissionError:
            raise RuntimeError("The key file couldn't be saved, so nothing was written. Another program "
                               "(a backup or virus scan) may be using it. Wait a moment and try again.") from None

        protect = self.allow_list()
        fwd = base.forward(protect)
        out_root = Path(output_dir) / office.safe_filename(f"{base.label} - de-identified")
        out_root.mkdir(parents=True, exist_ok=True)
        results = []
        written = set()
        files = job["files"]
        for i, (f, rel) in enumerate(files):
            progress(f"Writing {rel}", i / max(1, len(files)))
            res = {"in": str(rel)}
            try:
                out_rel = Path(*[office.safe_filename(fwd.sub(part)) for part in rel.parts])
                ext = f.suffix.lower()
                stats = {}
                if ext in DOCX_EXT or ext in XLSX_EXT or ext in PPTX_EXT:
                    dst = _unique(out_root / out_rel, written)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(office.process_ooxml(f.read_bytes(), fwd, strip_meta=True, stats=stats))
                elif ext in CSV_EXT:
                    dst = _unique(out_root / out_rel, written)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(tabular.process_csv(f.read_bytes(), fwd, stats))
                else:
                    kind = "PDF" if ext == ".pdf" else "picture"
                    dst = _unique(out_root / out_rel.with_name(f"{out_rel.stem} ({ext[1:].upper()}).docx"), written)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    pages = pdfimg.read_pages(f)
                    new_pages = []
                    for p in pages:
                        n = fwd.count(p["text"])
                        stats["replacements"] = stats.get("replacements", 0) + n
                        new_pages.append({**p, "text": fwd.sub(p["text"])})
                    pdfimg.write_docx(dst, out_rel.stem, new_pages, kind)
                    unread = [str(p["page"]) for p in pages if p.get("unread")]
                    if unread:
                        stats.setdefault("warnings", []).append(
                            f"Pictures or scanned parts on page {', '.join(unread)} couldn't be read, so their text "
                            "isn't in this copy. " + READER_HINT)
                res.update(out=str(dst.relative_to(out_root)), replacements=stats.get("replacements", 0),
                           images_changed=stats.get("images_changed", 0),
                           warnings=stats.get("warnings", []))
                if no_names:
                    res["warnings"] = [no_names] + res["warnings"]
                res["leftovers"] = self._leftovers(dst, base, protect)
                res["status"] = "check" if res["leftovers"] or res["warnings"] else "ok"
            except Exception as e:
                log_failure("apply", rel, e)
                res.update(status="error", error=failure_text(e))
            results.append(res)
        progress("Done", 1.0)
        return {"client": base.label, "case_id": base.id, "out_dir": str(out_root), "files": results,
                "skipped": [{"rel": r, "reason": why} for r, why in job["skipped"]]}

    def _base_case(self, proposed: Case) -> Case:
        live = self.vault.get(proposed.id)
        if live:
            return live
        c = Case()
        c.id = proposed.id
        c.label = proposed.label
        return c

    def _leftovers(self, path: Path, case: Case, protect):
        """Real details still present in a written file (should be none)."""
        # Pictures are read again too, so a name the first pass left in a photo shows up here.
        text = file_text(path) + "\n" + path.name
        if path.suffix.lower() in DOCX_EXT | XLSX_EXT | PPTX_EXT:
            text += "\n" + office.all_values(path.read_bytes())
        # Exact matches only: "Ian" must still be checked even though it's
        # inside the stand-in "Julian".
        # A client called Mercer is still checked, unless the word is inside a kept
        # phrase such as "Macquarie Bank" or the adviser's own name.
        prot = {p.lower() for p in protect} - self._detector().surname_like
        for p in sorted((p for p in protect if " " in p), key=len, reverse=True):
            text = re.sub(re.escape(p), " ", text, flags=re.I)
        pseudo_words = {w for p in case.all_pseudos() for w in p.split()}
        hits = set()
        for real in case.tokens:
            if len(real) < 3 or real.lower() in prot or real in pseudo_words:
                continue
            # Lower-case too ("smith"), unless that would just be an everyday word ("will").
            any_case = lower_ok(real, case.tokens[real]["pseudo"])
            if re.search(rf"(?<![A-Za-z]){re.escape(real)}(?![A-Za-z])", text, re.I if any_case else 0):
                hits.add(real)
        for it in case.items:
            r = it["real"]
            if len(r) < 3 or r.lower() in prot:
                continue
            if is_numberish(r):
                chars = [c for c in r if not c.isspace() and c not in "-."]
                body = r"[\s\-.]?".join(re.escape(c) for c in chars)
            else:
                body = r"\s+".join(re.escape(p) for p in r.split())
            if re.search(bounded(body, r), text, re.I):
                hits.add(r)
        return sorted(hits)

    # ---- re-identify -------------------------------------------------------

    def real_label(self, case: Case) -> str:
        """The client's real surname, for showing the adviser who a key belongs to."""
        return next((r for r, v in case.tokens.items() if v["pseudo"] == case.label), "")

    def preview_reid(self, paths):
        """Which client each document looks like, without writing anything.
        The adviser confirms (or changes) these before details go back in."""
        files, skipped = collect(paths, REID_EXT)
        out = []
        for f, rel in files:
            row = {"path": str(f), "rel": str(rel), "guesses": [], "best": None, "unsure": True}
            try:
                ranked = self.vault.guess_case_for_text(file_text(f) + "\n" + f.stem)
            except Exception as e:
                log_failure("reid preview", rel, e)
                row["error"] = f"Couldn't read this file. {failure_text(e)}"
                out.append(row)
                continue
            row["guesses"] = [{"id": c.id, "label": c.label, "real": self.real_label(c), "score": s}
                              for s, c in ranked[:5]]
            if ranked:
                row["best"] = ranked[0][1].id
                # Unsure when a second client scores at least half as well.
                row["unsure"] = len(ranked) > 1 and ranked[1][0] >= ranked[0][0] * 0.5
            out.append(row)
        return {"files": out, "skipped": [{"rel": r, "reason": why} for r, why in skipped],
                "clients": [{"id": c.id, "label": c.label, "real": self.real_label(c)} for c in self.vault.cases]}

    def reidentify(self, paths, output_dir, case_id=None, progress=lambda msg, frac=None: None,
                   choices=None):
        """choices: {file path: client id} confirmed by the adviser. When given,
        a file without a confirmed client is skipped rather than guessed."""
        files, skipped = collect(paths, REID_EXT)
        protect = self.allow_list()
        results = []
        written = set()
        for i, (f, rel) in enumerate(files):
            progress(f"Putting details back into {rel}", i / max(1, len(files)))
            res = {"in": str(rel)}
            try:
                text = file_text(f) + "\n" + f.stem
                if choices is not None:
                    case = self.vault.get(choices.get(str(f)) or "")
                    others = []
                    if not case:
                        res.update(status="error", error="No client was confirmed for this file, so nothing was changed.")
                        results.append(res)
                        continue
                elif case_id:
                    case = self.vault.get(case_id)
                    others = []
                else:
                    ranked = self.vault.guess_case_for_text(text)
                    if not ranked:
                        res.update(status="error", error="None of the stand-in names from your saved clients are in this file, so there is nothing to put back.")
                        results.append(res)
                        continue
                    case = ranked[0][1]
                    others = [c.label for s, c in ranked[1:] if s >= ranked[0][0] * 0.5]
                rev = case.reverse(protect)
                real_label = next((r for r, v in case.tokens.items() if v["pseudo"] == case.label), case.label)
                out_root = Path(output_dir) / office.safe_filename(f"{real_label} - re-identified")
                out_rel = Path(*[office.safe_filename(rev.sub(part)) for part in rel.parts])
                dst = _unique(out_root / out_rel, written)
                dst.parent.mkdir(parents=True, exist_ok=True)
                ext = f.suffix.lower()
                stats = {}
                if ext in (".md", ".txt"):
                    raw = f.read_text(encoding="utf-8", errors="replace")
                    stats["replacements"] = rev.count(raw)
                    dst.write_text(rev.sub(raw), encoding="utf-8")
                elif ext in CSV_EXT:
                    dst.write_bytes(tabular.process_csv(f.read_bytes(), rev, stats))
                else:
                    dst.write_bytes(office.process_ooxml(f.read_bytes(), rev, strip_meta=False,
                                                         images=False, stats=stats, restore=True))
                res.update(status="ok", out=str(dst), out_dir=str(out_root),
                           client=f"{real_label} (shown as {case.label})" if real_label != case.label else case.label,
                           replacements=stats.get("replacements", 0),
                           also_matched=others)
                left = _placeholders_left(file_text(dst), case)
                if left:
                    res["warnings"] = ["Not put back: " + ", ".join(left[:6]) + ". These stand-ins were changed "
                                       "after the copy was made, or were never in this client's key. "
                                       "Type the real details in by hand."]
                if others or left:
                    res["status"] = "check"
            except Exception as e:
                log_failure("reid", rel, e)
                res.update(status="error", error=failure_text(e))
            results.append(res)
        progress("Done", 1.0)
        return {"files": results, "skipped": [{"rel": r, "reason": why} for r, why in skipped]}

    def client_list(self):
        out = []
        for c in sorted(self.vault.cases, key=lambda c: -c.updated):
            out.append({"id": c.id, "label": c.label, "updated": c.updated,
                        "people": sum(1 for v in c.tokens.values()), "items": len(c.items)})
        return out


_PLACEHOLDER_RE = re.compile(r"\[(?:%s|Date of birth) \d+\]" % "|".join(re.escape(t) for t in TAG.values()))


_BARE_TAGS = {"TFN", "NI number", "Medicare", "ABN", "Date of birth"}


def _placeholders_left(text: str, case: Case) -> list:
    """Stand-ins such as "[TFN 2]" or a bare "TFN 1" still in a restored file."""
    tags = "|".join(re.escape(t) for t in sorted(case.placeholder_tags(), key=len, reverse=True))
    hits = [re.sub(r"\s+", " ", m.group(0)) for m in
            re.finditer(rf"\\?[\[(]\s*(?:{tags})\s*\d+\s*\\?[\])]", text, re.I)]
    for it in case.items:
        tag = re.match(r"\[([^\[\]]+? \d+)\]", it["pseudo"])
        # "Address 1" or "Phone 1" are ordinary form labels, so only the
        # labels nobody writes by accident are looked for without brackets.
        if tag and tag.group(1).rsplit(" ", 1)[0] in _BARE_TAGS:
            hits += re.findall(rf"(?<![\w\[(]){re.escape(tag.group(1))}(?![\w\])])", text)
    return list(dict.fromkeys(hits))


def _one_row_per_address(found: dict, texts: dict) -> dict:
    """An address is often caught whole and again in pieces (its postcode, or
    the part after the house number). A piece that only ever appears inside
    the whole address isn't a separate row; one that also stands alone stays."""
    addrs = sorted((v["real"] for v in found.values() if v["type"] == "ADDRESS"), key=len, reverse=True)
    drop = set()
    for i, short in enumerate(addrs):
        longer = [a for a in addrs[:i] if a not in drop and len(a) > len(short) and short.lower() in a.lower()]
        if not longer:
            continue
        flex = lambda s: re.compile(r"\s+".join(re.escape(w) for w in s.split()), re.I)
        alone = False
        for text in texts.values():
            for a in longer:
                text = flex(a).sub(" \x00 ", text)
            if flex(short).search(text):
                alone = True
                break
        if not alone:
            drop.add(short)
    return {k: v for k, v in found.items() if not (v["type"] == "ADDRESS" and v["real"] in drop)}


def _merge(found: dict) -> dict:
    """Drop name hits that are really part of an address or employer, and
    collapse the same person written with/without a title. Partial addresses
    (a suburb line on its own) are kept: in letters they often sit on a
    separate line from the street."""
    non_person = [v["real"] for v in found.values() if v["type"] != "PERSON"]
    out = {}
    for key, v in found.items():
        typ, real = key
        if typ == "PERSON":
            if any(real == np or real in np for np in non_person):
                continue
            real = clean_person(real)
            if not real:
                continue
            key = (typ, real)
        if key in out:
            out[key]["sources"] |= v["sources"]
            out[key]["files"] |= v["files"]
        else:
            out[key] = {**v, "real": real, "sources": set(v["sources"]), "files": set(v["files"])}
    return out
