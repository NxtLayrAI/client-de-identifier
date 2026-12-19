# Client De-identifier (free from NxtLayr AI)

A Windows desktop app for accounting and advice firms. It swaps client details out of documents before they go to an AI tool, then puts the details back into what the AI writes. It runs entirely on the computer it's installed on and never connects to the internet.

It is only an aid. It does not make any use of AI secure or compliant, and the firm stays responsible for checking every copy before it leaves the computer.

**Flow:** client folder → *Remove client details* → upload the copy to the AI tool → *Put client details back* → finished work.

## What it removes

| Detail | Becomes | Kept |
|---|---|---|
| Client, family and third-party names | Realistic stand-in names (same gender where guessable), consistent across all files and runs | — |
| Date of birth | A label with the age (`14/03/1972` → `[Date of birth 1] (age 54)`) | Age |
| Australian addresses (street, PO box, suburb + postcode) | `[Address 1], WA` | State |
| UK addresses (street, house name, town, county, postcode) | `[Address 1], UK` | That it's in the UK |
| Employer | `[Employer 1]` | Job title |
| TFN, driver's licence, passport, Medicare, BSB/account, member/policy/CRN numbers | `[TFN 1]`, `[Licence 1]`, … | — |
| National Insurance number | `[NI number 1]` | — |
| UK passport and driving licence numbers | `[Passport 1]`, `[Licence 1]` | — |
| Sort code, IBAN, SIPP, pension, scheme, QROPS, PSTR, UTR and NHS references | `[Account 1]` | — |
| Email, phone (Australian and UK) | `[Email 1]`, `[Phone 1]` | — |

**Users can add more themselves** (Settings → *Always remove these*), saved in the key file and used from the next run:
- *Specific words*: exact text such as a family trust, business or pet name, with what it is (`Black Family Trust` → `[Trust 1]`). Any capitalisation matches.
- *New kinds of detail*: a name plus the labels it follows (`Super member number` after `Member No` → `[Super member number 1]`).

Never removed: the firm's own details entered under Settings → *Always keep these* (name, advisers, staff, address, licence or company number), plus common funds, banks, platforms, UK pension bodies and Centrelink (`deid/allowlist.py`). The app ships with no firm details; each firm adds its own on first run.

## File types

- **Word (.docx):** edited in place with formatting kept. Covers body, tables, headers and footers, text boxes, comments, tracked changes, charts, embedded spreadsheets, file properties, alt text and mailto links. Pictures pasted into the document are OCR'd, and any line holding a detail is painted over with its stand-in.
- **Excel (.xlsx .xlsm) and CSV:** edited cell by cell with formatting, formulas and sheets kept. Sheet names, comments, headers/footers and file properties are covered. A number or date that holds a detail (TFN, date of birth) becomes a text cell showing its stand-in. Google Sheets: File > Download > Microsoft Excel (.xlsx) first. Known limits: a phone number stored as a number loses its leading 0, so it may not be matched; restored dates come back as text.
- **PDF, scans, photos (.pdf .jpg .png .tif):** text is extracted, with OCR for scanned pages and for pictures inside pages, and saved as a de-identified .docx. Layout isn't kept.
- **PowerPoint (.pptx):** slides, speaker notes, comments and file properties are edited in place.
- **Skipped with a message:** .doc, .xls, .ppt, .gsheet, .msg/.eml, .heic.
- **Put details back:** .docx, .xlsx/.xlsm, .csv, .md, .txt, .pptx.

## Safety design

- The **review step** shows everything found before anything is written. Unsure finds are tagged *Check* with surrounding text. Names that double as ordinary words (Will, Grant, Mark) are left unticked.
- The **key** (real ↔ stand-in) is saved **before** any copies are written. It's encrypted with the user's password (scrypt + Fernet) at `%APPDATA%\NxtLayr De-identifier\keys.vault`, never in the output folder. A `.vault.bak` of the previous version is kept.
- **Leak check:** every written file is re-read and searched for each real value. Anything left is shown in amber with the value.
- File and folder names are de-identified too. Word's author and last-modified-by fields are cleared, and the preview thumbnail is blanked.

## Known limits (tell users)

- Name detection is very good but not perfect, especially in OCR'd photos and unusual names. The review step and leak check are there for this; skimming the copy before uploading is still worthwhile.
- Middle names on licences can be read as a surname. They're still replaced, just labelled oddly.
- Nicknames are only linked when one starts with the other (Greg/Gregory). Bob/Robert are treated as two people.
- The AI tool must keep the stand-ins as written for details to go back in. `[Address 1], WA` should stay exactly that.
- A client who shares a name with someone on the firm's keep list needs a full name somewhere in the file. Once the client's full name appears, "Dear <first name>" and "Mr <surname>" go too. If only the short form appears, it stays, because it looks like the adviser. Add the name under *Always remove these* for that job.
- A town on its own line, with no street or postcode near it and no "Address" label, is not recognised as an address.
- The leak check looks for details the app found. It can't see one it never found, which is why the review step and a skim of the copy matter.
- A town that doubles as an ordinary word can be swapped where it starts a sentence ("Reading the report" became "[Address 3] the report" when the client lives in Reading). Nothing leaks, and it goes back correctly, but the AI sees an odd sentence.
- PDF output is text only. If a redacted PDF that looks like the original is needed that's a future addition.

## Development

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q tests          # uses made-up clients
.venv/bin/python -m deid                     # open the app
.venv/bin/python -m deid selftest            # full round trip on fake data
DEID_VAULT=/tmp/test.vault .venv/bin/python -m deid   # app with a throwaway key file
```

Layout: `deid/detect.py` (finding details), `case.py` (the key and stand-ins), `replacer.py` (matching), `office.py` (Word XML), `pdfimg.py` + `ocr.py` (PDFs and images), `vault.py` (encryption), `engine.py` (scan → apply, re-identify), `ui/` (window).

OCR uses RapidOCR with the English PP-OCRv4 recogniser (`deid/models/en_PP-OCRv4_rec_mobile.onnx`, from RapidAI/RapidOCR on ModelScope). The bundled default model is Chinese/English and drops the spaces between English words.

**Nothing leaves the computer.** The app imports no network library and contains no web address (`tests/test_security.py` enforces both). The window loads from a local file with no server behind it, and a content rule blocks it from reaching anything outside itself. The OCR library's usage reporting is switched off before it loads (`deid/__init__.py`, `deid/ocr.py`). WebView2, the Windows component that draws the window, is part of Windows and keeps its own Microsoft updates; the app doesn't control those, and it sends no document content through them.

## Windows build

`.github/workflows/windows.yml` runs on GitHub's Windows machines. It runs the tests, builds the app with PyInstaller, runs the **built .exe** on the fake client and checks nothing leaks, then makes `ClientDeidentifier-Setup-x.y.z.exe` (Inno Setup, per-user install, no admin needed). Each build on main is published as the latest release. Get it free at www.nxtlayrai.com/tools/de-identifier.

The installer isn't code-signed, so Windows SmartScreen will say "Windows protected your PC". Click **More info → Run anyway**. Signing needs a code-signing certificate (~US$200–400/yr) if we want that warning gone.

**Never commit client documents.** Tests use only the made-up clients in `tests/`.
