"""Finds personal details in plain text.

Three layers:
1. Labelled fields ("TFN: 123 456 782", "Date of birth" in one table cell and
   the date in the next). Most reliable for fact finds and statements.
2. Patterns for things that look the same everywhere (street addresses,
   PO boxes, emails, AU and UK phone numbers, UK postcodes, NI numbers, IBANs,
   TFN/Medicare/ABN with checksums).
3. Presidio + spaCy name recognition for people mentioned in prose.

Everything runs locally. Nothing here touches the network.
"""
import re
from dataclasses import dataclass

from spacy.lang.en.stop_words import STOP_WORDS

from .allowlist import INSTITUTIONS, NOT_NAMES, STATES
import unicodedata

from .names import AMBIGUOUS_WORDS, KNOWN_FIRST

TYPES = {
    "PERSON": "Name",
    "DOB": "Date of birth",
    "ADDRESS": "Address",
    "EMPLOYER": "Employer",
    "TFN": "Tax file number",
    "NINO": "National Insurance number",
    "LICENCE": "Driver's licence",
    "PASSPORT": "Passport",
    "MEDICARE": "Medicare number",
    "ACCOUNT": "Account / member number",
    "REGO": "Vehicle registration",
    "DATE": "Personal date",
    "CARD": "Card number",
    "EMAIL": "Email",
    "PHONE": "Phone",
    "WEB": "Web address",
}


CUSTOM = "CUSTOM:"


def type_label(typ: str) -> str:
    """Display name for a type, including ones the user adds in Settings."""
    return typ[len(CUSTOM):] if typ.startswith(CUSTOM) else TYPES.get(typ, typ)


def type_order(typ: str) -> int:
    keys = list(TYPES)
    return keys.index(typ) if typ in keys else len(keys)


@dataclass
class Finding:
    type: str
    text: str
    source: str  # "label", "pattern", "names"
    context: str = ""


_STATE = r"(?:WA|NSW|VIC|QLD|SA|TAS|NT|ACT|Western Australia|New South Wales|Victoria|Queensland|South Australia|Tasmania|Northern Territory)"
_STREET_TYPES = (
    r"Street|St|Road|Rd|Drive|Dr|Avenue|Ave|Av|Court|Ct|Place|Pl|Crescent|Cres|Cr|Way|Lane|Ln|"
    r"Parade|Pde|Close|Cl|Terrace|Tce|Boulevard|Blvd|Bvd|Highway|Hwy|Circuit|Cct|Grove|Gr|Gve|"
    r"Loop|Rise|View|Vista|Retreat|Mews|Square|Sq|Esplanade|Esp|Promenade|Prom|Gardens|Gdns|"
    r"Heights|Hts|Ridge|Track|Trail|Walk|Link|Bend|Chase|Glade|Green|Outlook|Mall|Quays?|"
    r"Cove|Pass|Entrance|Approach|App|Elbow|Gate|Park|Point|Pt|Vale|Brace|Meander|Pathway|Path|"
    r"Turn|Nook|Haven|Reach|Rest|Ramble|Wynd|Row|Strand|Circle|Cir|Dale|Fairway|Glen|Hill|"
    r"Hollow|Junction|Key|Knoll|Landing|Lookout|Manor|Mead|Plaza|Quadrant|Ramp|Run|Spur|"
    r"Concourse|Corso|Domain|Downs|Edge|Estate|Fork|Gully|Harbour|Island|Lynne|Pocket|Ponds|"
    r"Retreat|Ridgeway|Tarn|Wharf|Woods|Cottages|Villas|Croft|Drove|Yard|Fold"
)
# (?!\d) stops a town swallowing the start of a UK postcode ("RG" of "RG1 8DN").
_SUBURB = r"[A-Z][A-Za-z'\-]+(?:[ \t][A-Z][A-Za-z'\-]+){0,2}(?!\d)"
_UKPC = r"[A-Z]{1,2}\d[A-Z\d]?[ \t]*\d[ABD-HJLNP-UW-Z]{2}"
_PCODE = rf"(?:\d{{4}}|{_UKPC})"

STREET_RE = re.compile(
    rf"\b(?:(?:Unit|Apt|Apartment|Lot|Suite|Flat)\s*\d+[A-Za-z]?\s*[,/]?\s*)?"
    rf"\d{{1,5}}[A-Za-z]?(?:[ \t]*[/\-][ \t]*\d{{1,5}}[A-Za-z]?)?[ \t]+"
    rf"(?:(?:[A-Z][A-Za-z'\-]+|of|the|de|la)[ \t]){{1,4}}(?i:{_STREET_TYPES})\b\.?"
    rf"(?:,?[ \t]+{_SUBURB})?(?:,[ \t]+{_SUBURB}(?=,?[ \t]+{_UKPC}))?(?:,?[ \t]+{_STATE})?(?:,?[ \t]+{_PCODE})?"
)
POBOX_RE = re.compile(
    rf"\b(?:PO|P\.O\.|Post Office|Locked)[ \t]*(?:Box|Bag)[ \t]*\d+"
    rf"(?:,?[ \t]+{_SUBURB})?(?:,?[ \t]+{_STATE})?(?:,?[ \t]+{_PCODE})?",
    re.I,
)
SUBURB_STATE_PC_RE = re.compile(rf"\b{_SUBURB},?[ \t]+{_STATE}[ \t]+\d{{4}}\b")
NEXT_LINE_SUBURB_RE = re.compile(
    rf"[ \t,]*\n[ \t]*(?P<v>{_SUBURB}(?:,?[ \t]+{_STATE})?(?:,?[ \t]+{_PCODE})?)[ \t]*(?=\n|$)")
# "Rose Cottage, Church Lane, Reading, RG1 8DN": no street number to anchor on.
UK_TOWN_PC_RE = re.compile(rf"\b{_SUBURB}(?:,[ \t]*{_SUBURB}){{0,3}},?[ \t]+{_UKPC}\b")
UK_PC_RE = re.compile(rf"\b{_UKPC}\b")
UK_PC_LINE_RE = re.compile(rf"^[ \t]*{_UKPC}[ \t,.]*$", re.M)
_ADDR_LINE_RE = re.compile(rf"{_SUBURB}(?:,[ \t]*{_SUBURB})*")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"(?<![\d])(?:\+?61[\s\-]?|0)(?:4\d{2}[\s\-]?\d{3}[\s\-]?\d{3}|"
    r"\(?0?[2378]\)?[\s\-]?\d{4}[\s\-]?\d{4})(?![\d])"
)
UK_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?44[\s\-]?(?:\(0\)[\s\-]?)?|\(?0)"
    r"(?:7\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{3}|[123]\d{1,4}\)?[\s\-]?\d{3,4}[\s\-]?\d{3,4})(?!\d)"
)
NINO_RE = re.compile(
    r"\b(?!BG|GB|NK|KN|TN|NT|ZZ)[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z][ \-]?\d{2}[ \-]?\d{2}[ \-]?\d{2}[ \-]?[A-D]\b")
_UK_LICENCE = r"[A-Z9]{5}[ ]?\d{6}[ ]?[A-Z9]{2}\d[ ]?[A-Z0-9]{2}(?:[ ]?\d{2})?"
UK_LICENCE_RE = re.compile(rf"\b{_UK_LICENCE}\b")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?\b")
_DATE = (
    r"(?:\d{1,2}[/.\-]\d{1,2}[/.\-](?:19|20)\d{2}"
    r"|\d{1,2}(?:st|nd|rd|th)?\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+(?:19|20)\d{2}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+(?:19|20)\d{2}"
    r"|(?:19|20)\d{2}-\d{2}-\d{2})"
)

# label regex -> (type, value regex)
_SEP_LOOSE = r"(?i:[ \t]*(?:No\.?|Number)?[ \t]*[:#\-–]?[ \t]*(?:\n[ \t]*)?)"
# Form-style labels only ("Address:" or a table cell): avoids prose like "address your goals".
_SEP_FORM = r"(?:[ \t]*[:\-–][ \t]*(?:\n[ \t]*)?|[ \t]*\n[ \t]*)"
LABELS = [
    (r"\b(?:TFN|Tax\s*File\s*(?:No\.?|Number)?)", "TFN", r"\d{3}[ \-]?\d{3}[ \-]?\d{2,3}"),
    (r"\b(?:National\s*Insurance(?:\s*(?:No\.?|Number))?|NI\s*(?:No\.?|Number)|NINO)",
     "NINO", r"[A-Z]{2}[ \-]?\d{2}[ \-]?\d{2}[ \-]?\d{2}[ \-]?[A-D]"),
    (r"\b(?:Driver'?s?\s*Licen[cs]e|Driving\s*Licen[cs]e|Licen[cs]e\s*(?:No\.?|Number|#)|DL\s*(?:No\.?|Number))",
     "LICENCE", rf"{_UK_LICENCE}|[A-Z]{{0,3}}\d[A-Z0-9]{{3,11}}"),
    (r"\bPassport", "PASSPORT", r"[A-Z]{1,2}\d{6,8}|\d{9}"),
    (r"\bMedicare(?:\s*Card)?", "MEDICARE", r"\d{4}[ \-]?\d{5}[ \-]?\d(?:[ \t]*[/\-]?[ \t]*\d)?"),
    (r"\bBSB", "ACCOUNT", r"\d{3}[ \-]?\d{3}"),
    (r"\bSort\s*Code", "ACCOUNT", r"\d{2}[ \-]?\d{2}[ \-]?\d{2}"),
    (r"\b(?:(?:Plan|Scheme|Pension|SIPP|QROPS|HMRC|PAYE)\s*(?:Member\s*)?"
     r"(?:Ref(?:erence)?(?:\s*(?:No\.?|Number))?|No\.?|Number|ID|#)"
     r"|PSTR|UTR|Unique\s*Tax(?:payer)?\s*Reference|NHS\s*(?:No\.?|Number))",
     "ACCOUNT", r"(?=[A-Z/\-]*\d)[A-Z0-9/\-]{3,24}(?:[ ]\d[A-Z0-9/\-]*){0,3}"),
    (r"\b(?:(?:Account|Acc(?:t)?\.?|A/C|Member|Membership|Policy|Client|Customer|Investor|Reference|Ref|"
     r"Holder|Card|USI|SRN|HIN)(?:\s+(?:Reference|Ref|Account|Member|Policy|Client))?\s*(?:No\.?|Number|ID|#)"
     r"|CRN|HIN|SRN|USI)",
     "ACCOUNT", r"[A-Z]{0,4}[\-/]?\d[A-Z0-9 \-/]{3,20}\d[A-Z]?"),
    # "Customer reference ZX-77-1201", "Policy ref LP/4455/88": no "number" after it.
    (r"\b(?:Policy|Customer|Client|Member|Membership|Investor|Account)\s+Ref(?:erence)?\b\.?",
     "ACCOUNT", r"[A-Z]{0,4}[\-/]?\d[A-Z0-9 \-/]{3,20}\d[A-Z]?"),
    (r"\bDVA(?:\s+(?:File|Card|Reference|Ref|Client))?", "ACCOUNT", r"[A-Z]{1,4}[ ]?\d{4,8}[A-Z]?"),
    # A family trust's or self-managed fund's ABN points straight at the client.
    (r"\b(?:ABN|ACN|Australian\s+(?:Business|Company)\s+Number)", "ACCOUNT", r"\d{2,3}(?:[ ]?\d{3}){2,3}(?!\d)"),
    # "Account 1234 5678" under a BSB or sort code, with no "number" after it.
    (r"\b(?:Account|Acc(?:t)?\.?|A/C)", "ACCOUNT", r"\d(?:[ \-]?\d){5,17}"),
    (r"\b(?:Rego|(?:Vehicle|Car)\s*Reg(?:o|istration)?|Registration|Number\s*Plate)",
     "REGO", r"(?=[A-Z0-9 \-]{0,8}\d)(?=[A-Z0-9 \-]{0,8}[A-Z])[A-Z0-9]{1,4}[ \-]?[A-Z0-9]{2,4}(?![A-Z0-9])"),
    (r"\b(?:Married(?:\s+on)?|Date\s*of\s*Marriage|Wedding(?:\s*(?:Date|Anniversary))?|Anniversary"
     r"|Date\s*of\s*Death|Died(?:\s+on)?|Passed\s+away(?:\s+on)?)", "DATE", _DATE),
    (r"\b(?:Card\s*Number|Credit\s*Card)", "CARD", r"\d{4}[ \-]?\d{4}[ \-]?\d{4}[ \-]?\d{1,4}"),
    (r"\b(?:Date\s*of\s*Birth|D\.?O\.?B\.?|Birth\s*date|Born(?:\s+on)?)", "DOB",
     _DATE + r"|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2}(?!\d)"),
    (r"\b(?:Current\s+|Previous\s+)?Employer(?:'s)?(?:\s*Name)?", "EMPLOYER_FORM", r"[A-Z0-9][^\n,;:()]{1,60}"),
    (r"\b(?:Employed\s*(?:by|at|with)|Works?\s*(?:for|at)|Working\s*(?:for|at))",
     "EMPLOYER", r"[A-Z0-9][^\n,;:()]{1,60}"),
    (r"\b(?:(?:Residential|Postal|Home|Street|Mailing|Current|Previous|Property)\s+)?Address",
     "ADDRESS", r"[^\n@]{6,120}"),
    (r"\b(?:(?:(?:Client|Partner|Spouse|Full|First|Given|Last|Family|Preferred|Maiden|Child(?:ren)?|"
     r"Dependant|Beneficiary|Executor|Attorney|Accountant|Solicitor)\s*\d?\s*)?Names?\b"
     r"|(?:Client|Applicant|Member|Investor)\s*[12]\b|Partner|Spouse|(?:Life\s+)?Insured(?:\s+person)?"
     r"|Surname|Prepared\s+for)",
     "PERSON", r"(?:(?:Mr|Mrs|Ms|Miss|Dr)\.?\s+)?[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’\-]+(?:[ \t]+(?:&|and)?[ \t]*"
     r"(?:(?:van|von|de|der|den|du|la|le|di|da|del|della|ter|ten)[ \t]+){0,2}[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’\-]+){0,4}"),
]
_ADDR_END = re.compile(rf"^.*?\b(?:{_STATE}\.?,?[ \t]+\d{{4}}|{_UKPC})(?![A-Za-z0-9])")
_ADDR_NEXT = re.compile(r"\.\s+[A-Z][A-Za-z]*(?:\s[A-Za-z]+){0,2}\s*[:#]?\s*\d")


def _trim_address(v: str) -> str:
    """A labelled address stops at its postcode, or before the next field on
    the same line ("... QLD 4556. Mobile 0412 ...")."""
    m = _ADDR_END.match(v)
    if m:
        return m.group(0)
    m = _ADDR_NEXT.search(v)
    return v[:m.start()] if m else v


_CASE_SENSITIVE_VALUE = {"PERSON", "EMPLOYER", "EMPLOYER_FORM", "ADDRESS"}
LABEL_RES = [
    (re.compile(r"(?i:" + lab + r")"
                + (_SEP_FORM if typ in ("PERSON", "ADDRESS", "EMPLOYER_FORM") else _SEP_LOOSE)
                + rf"(?P<v>{val})", 0 if typ in _CASE_SENSITIVE_VALUE else re.I),
     "EMPLOYER" if typ == "EMPLOYER_FORM" else typ)
    for lab, typ, val in LABELS
]
_EMPLOYER_CUT = re.compile(r"\s+(?:as|since|for|in|where|from|until|on|doing|with|and|full|part)\b.*$|\..*$")

# Names with accents (Siobhán, Björn), curly apostrophes (O’Brien) and small
# joining words (van der Berg) are all one name to the adviser.
_UP = "A-ZÀ-ÖØ-Þ"
_LO = "a-zà-öø-ÿ"
PARTICLES = {"van", "von", "de", "der", "den", "du", "la", "le", "di", "da", "del", "della", "ter", "ten"}
_PARTICLE = r"(?:(?:" + "|".join(sorted(PARTICLES, key=len, reverse=True)) + r")[ \t]+){0,2}"
_SURNAME = rf"{_PARTICLE}(?:Mc|Mac|O['’])?[{_UP}][{_LO}'’\-]"
FIRST_LAST_RE = re.compile(rf"(?<![\w@.])([{_UP}][{_LO}]{{1,}})((?:[ \t]+{_SURNAME}{{1,}}){{1,2}})(?![\w@])")

TITLES_RE = re.compile(r"^(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof)\.?\s+", re.I)
TITLED_NAME_RE = re.compile(
    rf"(?<![\w@.])(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof)\.?[ \t]+{_SURNAME}+"
    rf"(?:[ \t]+{_SURNAME}+)?(?![\w@])")
# A field that holds a person. "Fund Name: Mercer" is not one, so a bare "Name" only
# counts when it starts the line.
_PERSON_FIELD = re.compile(
    r"(?i)(?:(?:^|\s)(?:(?:client|partner|spouse|full|first|given|last|family|preferred|maiden|"
    r"child(?:ren)?|dependant|beneficiary|executor|attorney|accountant|solicitor)\s*\d?\s*names?"
    r"|surname|(?:client|applicant|member|investor)\s*[12]|partner|spouse|insured(?:\s+person)?"
    r"|prepared\s+for)|^\s*names?)[ \t]*[:\-–]?$")
_EMPLOYER_STOP = {"self", "self-employed", "self employed", "retired", "n/a", "na", "nil",
                  "none", "unemployed", "home duties", "not applicable", "tbc", "yes", "no"}


def clean_person(text: str) -> str:
    t = TITLES_RE.sub("", text.strip().split("\n")[0])
    t = t.strip(" ,.;:-")
    toks = [re.sub(r"['’]s$", "", x) for x in t.split()]
    # "Pieter van der Berg": the small words stay in the document as they are.
    toks = toks[:1] + [x for x in toks[1:] if x not in PARTICLES]
    # "Linda Dunstan Date" (table cells run together) -> "Linda Dunstan"
    while toks and toks[-1].strip(".,") in NOT_NAMES:
        toks.pop()
    while toks and toks[0].strip(".,") in NOT_NAMES:
        toks.pop(0)
    return " ".join(toks)


_NAME_PREFIX = re.compile(r"^(?:Mc|Mac|De|Di|Da|La|Le|Van|Von|St|O['’])[A-Z]")


def _plain(word: str) -> str:
    """Lower-case with accents removed, for looking a first name up."""
    return "".join(c for c in unicodedata.normalize("NFKD", word.lower()) if not unicodedata.combining(c))


def _wordy(tok: str) -> bool:
    """An ordinary word, acronym or form label rather than a name."""
    t = tok.strip(".,")
    if t in NOT_NAMES or len(t) < 2:
        return True
    if _plain(t) in KNOWN_FIRST:
        return False
    if t.lower() in STOP_WORDS:
        return True
    if t.isupper() and len(t) <= 4:          # TPD, SMSF, CSHC
        return True
    # "DawsonPrepared", "MyNorth": words run together, not McDonald
    return bool(re.search(r"[a-z][A-Z]", t)) and not _NAME_PREFIX.match(t)


def _ok_person(text: str, trusted: bool = False) -> bool:
    """trusted: came from a "Name:" field or had a title, so allow names that
    are also ordinary words, as long as it isn't all ordinary words."""
    toks = [t for t in text.split() if t not in ("&", "and")]
    if not toks or len(toks) > 4:
        return False
    if any(ch.isdigit() or ch in "()/@:" for ch in text):
        return False
    if not all(t[0].isupper() for t in toks):
        return False
    wordy = sum(_wordy(t) for t in toks)
    if trusted:
        return wordy < len(toks)
    return wordy == 0 or (len(toks) >= 3 and wordy == 1 and not _wordy(toks[0]) and not _wordy(toks[-1]))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _word_runs(s: str) -> set[str]:
    """Every run of whole words, with spacing and punctuation ignored."""
    words = re.findall(r"[a-z0-9]+", s.lower())
    runs = ("".join(words[i:j]) for i in range(len(words)) for j in range(i + 1, len(words) + 1))
    return {r for r in runs if len(r) >= 3}


class Detector:
    def __init__(self, allow=(), custom_fields=(), custom_terms=()):
        self.allow = allow
        self.set_custom(custom_fields, custom_terms)
        self._analyzer = None

    def set_custom(self, fields=(), terms=()):
        """Extra things to remove, set by the adviser in Settings.
        fields: [{"name": "Super member number", "labels": ["Member No", "Member number"]}]
                -> whatever follows one of those labels.
        terms:  [{"text": "Black Family Trust", "name": "Trust"}] -> that exact text."""
        self._custom_fields = []
        for f in fields or []:
            name = (f.get("name") or "").strip()
            labels = [l.strip() for l in f.get("labels", []) if l and l.strip()]
            if not name or not labels:
                continue
            lab = "|".join(r"[ \t]+".join(map(re.escape, l.split())) for l in labels)
            rx = re.compile(rf"(?i:\b(?:{lab}))" + _SEP_LOOSE + r"(?P<v>[^\n,;\t]{1,80})")
            self._custom_fields.append((rx, CUSTOM + name))
        self._custom_terms = []
        for t in terms or []:
            text = (t.get("text") or "").strip()
            if len(text) < 2:
                continue
            name = (t.get("name") or "").strip() or "Other detail"
            body = r"[ \t]+".join(map(re.escape, text.split()))
            self._custom_terms.append((re.compile(rf"(?<![\w]){body}(?![\w])", re.I), CUSTOM + name, text))

    @property
    def allow(self):
        return self._allow

    @allow.setter
    def allow(self, terms):
        self._allow = [a for a in terms if a]
        self._allow_norm = [_norm(a) for a in self._allow if len(_norm(a)) >= 3]
        # Whole words only: "Tom" must not count as part of "Customs".
        self._allow_parts = {p for a in self._allow for p in _word_runs(a)}
        # A street can be named after a bank or a state; only the firm's own
        # details (and the user's additions) protect a whole address.
        public = {_norm(i) for i in INSTITUTIONS}
        self._allow_addr = [a for a in self._allow_norm if a not in public]
        # Single words from public names can be a client's surname (Mercer, Bell).
        # The firm's own details and the user's additions are never treated this way.
        # A public name listed twice means the user added it, so it is theirs to keep.
        norms = [_norm(a) for a in self._allow]
        own = {w for a in self._allow if _norm(a) not in public or norms.count(_norm(a)) > 1
               for w in re.findall(r"[a-z0-9]+", a.lower())}
        self.surname_like = {w for a in self._allow if _norm(a) in public
                             for w in re.findall(r"[a-z0-9]+", a.lower())} - own

    # Presidio is slow to load, so build it on first use.
    @property
    def analyzer(self):
        if self._analyzer is None:
            from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
            from presidio_analyzer.nlp_engine import NlpEngineProvider
            from presidio_analyzer.predefined_recognizers import (
                AuMedicareRecognizer, AuTfnRecognizer, SpacyRecognizer,
            )
            nlp = NlpEngineProvider(nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": "en_core_web_md"}],
            }).create_engine()
            reg = RecognizerRegistry(supported_languages=["en"])
            for r in (AuTfnRecognizer(), AuMedicareRecognizer(),
                      SpacyRecognizer(supported_entities=["PERSON"])):
                reg.add_recognizer(r)
            self._analyzer = AnalyzerEngine(registry=reg, nlp_engine=nlp, supported_languages=["en"])
        return self._analyzer

    def allowed(self, text: str, typ: str = "") -> bool:
        """True if text is (part of) the firm, an adviser, or a provider name.
        Punctuation and spacing are ignored ("PO Box 4410, Ridgeway, SA")."""
        t = _norm(text)
        if not t:
            return True
        if t in self._allow_parts:
            return True
        # An employer or address that mentions the firm is the firm's.
        if typ in ("EMPLOYER", "ADDRESS"):
            terms = self._allow_addr if typ == "ADDRESS" else self._allow_norm
            return any(len(a) >= 6 and a in t for a in terms)
        return False

    def _is_client_surname(self, val: str, src: str, before: str) -> bool:
        """A kept word used as a person's surname: Mrs Mercer, Fiona Mercer, Surname: Mercer.
        "Mercer Super", "Macquarie Wrap" and "Fund Name: Mercer" stay as companies."""
        toks = [t for t in clean_person(val).split() if t not in ("&", "and")]
        if not toks or _norm(toks[-1]) not in self.surname_like:
            return False
        if TITLES_RE.match(val.strip()):
            return True
        if len(toks) > 1:
            return any(_norm(t) not in self.surname_like and not _wordy(t) for t in toks[:-1])
        before = before.rstrip()
        return src == "label" and bool(_PERSON_FIELD.search(before[before.rfind("\n") + 1:]))

    def strip_allowed(self, text: str, keep_surnames: bool = False) -> list[str]:
        """Split a name match around allowed terms: 'Jane Palmer and Shayne Black' -> ['Shayne Black'] when Jane Palmer is the adviser."""
        parts = [text]
        for a in sorted(self._allow, key=len, reverse=True):
            if len(a) < 4 or (keep_surnames and _norm(a) in self.surname_like):
                continue
            rx = re.compile(r"\b" + re.escape(a) + r"\b", re.I)
            parts = [q for p in parts for q in rx.split(p)]
        return [p.strip(" ,.&-") for p in parts if p.strip(" ,.&-")]

    def find(self, text: str) -> list[Finding]:
        out: list[Finding] = []

        def add(typ, val, src, pos=None):
            val = val.strip().strip(",;")
            is_surname = False
            if typ == "PERSON":
                is_surname = self._is_client_surname(val, src, text[:pos or 0])
                pieces = self.strip_allowed(val, keep_surnames=is_surname)
                if pieces != [val.strip(" ,.&-")]:
                    for p in pieces:
                        add(typ, p, src, pos)
                    return
                titled = bool(TITLES_RE.match(val.strip()))
                val = clean_person(val)
                if not _ok_person(val, trusted=titled or src == "label"):
                    return
                if len(val.split()) == 1 and src == "names":
                    # A lone word from the name model: only if it's titled
                    # ("Mr Galiatsatos") or a known first name ("Greg").
                    before = text[max(0, (pos or 0) - 6):(pos or 0)]
                    if not re.search(r"(?:Mr|Mrs|Ms|Miss|Dr)\.?\s*$", before) and \
                            val.lower() not in KNOWN_FIRST:
                        return
            if typ == "EMPLOYER":
                val = _EMPLOYER_CUT.sub("", val).strip(" .")
                if val.lower() in _EMPLOYER_STOP or len(val) < 2:
                    return
            if typ == "ADDRESS":
                val = val.strip(" .")
                # "suburb" lines sit under a street or above a postcode, so they count without digits.
                if src != "suburb" and not re.search(r"\d", val) and not re.search(_STATE, val):
                    return
            # Things the adviser asked for by name are never second-guessed.
            if len(val) < 2 or (src not in ("always", "suburb") and not is_surname and self.allowed(val, typ)):
                return
            ctx = ""
            if pos is not None:
                ctx = text[max(0, pos - 40): pos + len(val) + 40].replace("\n", " ")
            out.append(Finding(typ, val, src, ctx))

        for rx, typ, canonical in self._custom_terms:
            # One entry however it's capitalised; it goes back as the user typed it.
            for m in rx.finditer(text):
                add(typ, canonical, "always", m.start())
        for rx, typ in self._custom_fields:
            for m in rx.finditer(text):
                v = re.split(r"\s{3,}", m.group("v"))[0]
                add(typ, v, "label", m.start("v"))

        for rx, typ in LABEL_RES:
            for m in rx.finditer(text):
                v = m.group("v")
                if typ == "PERSON":
                    # "Client names: Shayne & Onawe Black" -> two people
                    for part in re.split(r"\s*(?:&|\band\b)\s*", v):
                        add(typ, part, "label", m.start("v"))
                    continue
                if typ == "ACCOUNT" and len(re.sub(r"\D", "", v)) < 4:
                    continue
                if typ == "ADDRESS":
                    v = _trim_address(v)
                add(typ, v, "label", m.start("v"))

        for m in STREET_RE.finditer(text):
            add("ADDRESS", m.group(0), "pattern", m.start())
            # The suburb line under a street line: "Mount Barker 5251", "VICTOR HARBOR SA".
            # Removed even when it's the firm's suburb too: it's the client's here.
            nxt = NEXT_LINE_SUBURB_RE.match(text, m.end())
            if nxt and not self.allowed(m.group(0), "ADDRESS") and re.search(rf"{_PCODE}|{_STATE}", nxt.group("v")):
                add("ADDRESS", nxt.group("v"), "suburb", nxt.start("v"))
        for m in POBOX_RE.finditer(text):
            add("ADDRESS", m.group(0), "pattern", m.start())
        for m in SUBURB_STATE_PC_RE.finditer(text):
            add("ADDRESS", m.group(0), "pattern", m.start())
        for m in UK_TOWN_PC_RE.finditer(text):
            add("ADDRESS", m.group(0), "pattern", m.start())
        for m in UK_PC_RE.finditer(text):
            add("ADDRESS", m.group(0), "pattern", m.start())
        # A UK address block: the lines above a postcode on its own line.
        for m in UK_PC_LINE_RE.finditer(text):
            end = m.start()
            for line in reversed(text[max(0, end - 400):end].split("\n")[:-1][-4:]):
                t = line.strip(" \t,")
                toks = t.split()
                if not _ADDR_LINE_RE.fullmatch(t) or all(x.strip(",") in NOT_NAMES for x in toks):
                    break
                add("ADDRESS", t, "suburb", text.rfind(t, 0, end))
        for rx, typ in ((NINO_RE, "NINO"), (UK_LICENCE_RE, "LICENCE"), (IBAN_RE, "ACCOUNT")):
            for m in rx.finditer(text):
                add(typ, m.group(0), "pattern", m.start())
        for m in UK_PHONE_RE.finditer(text):
            d = re.sub(r"\D", "", m.group(0))
            if len(re.sub(r"^(?:44)?0?", "", d)) == 10:
                add("PHONE", m.group(0), "pattern", m.start())
        for m in EMAIL_RE.finditer(text):
            add("EMAIL", m.group(0), "pattern", m.start())
        for m in PHONE_RE.finditer(text):
            add("PHONE", m.group(0), "pattern", m.start())

        # "Amber Andrews": a first name we know followed by a surname. The name
        # model misses names that are also words (Amber, Grant, Will).
        for m in FIRST_LAST_RE.finditer(text):
            first, rest = m.group(1), m.group(2).split()
            rest = [t for t in rest if t not in PARTICLES]
            known = _plain(first) in KNOWN_FIRST
            if first in NOT_NAMES:
                # "Grace Baker and Will Banks": an everyday word, but a person
                # when it follows another name and "and".
                known = known and bool(re.search(
                    rf"[{_UP}][{_LO}]+[ \t]+(?:and|&)[ \t]+$", text[max(0, m.start() - 40):m.start()]))
            elif not known:
                # "José Peñalver": accented capitalised words are nearly always names.
                known = any(ord(c) > 127 for c in first + "".join(rest))
            if not known:
                continue
            while rest and _wordy(rest[-1]):
                rest.pop()
            if rest and not any(_wordy(t) for t in rest):
                add("PERSON", " ".join([first] + rest), "pattern", m.start())

        # "Mrs Mercer": a title means a person, whatever the word after it.
        for m in TITLED_NAME_RE.finditer(text):
            add("PERSON", m.group(0), "pattern", m.start())

        # "April Pascoe", "Pascoe, June Elizabeth": a first name that is also an
        # everyday word, next to a surname already found in this document.
        surnames = {f.text.split()[-1] for f in out if f.type == "PERSON" and len(f.text.split()) > 1}
        word = rf"[{_UP}][{_LO}]+"
        for s in sorted(x for x in surnames if len(x) > 2 and not _wordy(x)):
            for m in re.finditer(rf"(?<![\w@.])({word})[ \t]+{re.escape(s)}(?![\w@])", text):
                if m.group(1).lower() in AMBIGUOUS_WORDS and m.group(1) not in NOT_NAMES:
                    add("PERSON", f"{m.group(1)} {s}", "pattern", m.start())
            for m in re.finditer(rf"(?<![\w@.]){re.escape(s)},[ \t]*({word})(?:[ \t]+({word}))?(?![\w@])", text):
                first, mid = m.group(1), m.group(2)
                if first in NOT_NAMES or not (_plain(first) in KNOWN_FIRST or first.lower() in AMBIGUOUS_WORDS):
                    continue
                mid = mid if mid and not _wordy(mid) else None
                add("PERSON", " ".join(x for x in (first, mid, s) if x), "pattern", m.start())

        # Lone first names the name model can miss, e.g. a dependants table.
        named = {f.text for f in out if f.type == "PERSON"}
        named_toks = {t for n in named for t in n.split()}
        for m in re.finditer(rf"(?<![\w@.])([{_UP}][{_LO}]{{2,}})(?:['’]s)?(?![\w@])", text):
            w = m.group(1)
            if _plain(w) in KNOWN_FIRST and w not in named_toks and w not in NOT_NAMES:
                add("PERSON", w, "firstname", m.start(1))

        for r in self._presidio(text):
            val = text[r.start:r.end]
            if "\n" in val:
                # NER sometimes runs across table cells; keep each line separately.
                off = r.start
                for part in val.split("\n"):
                    if r.entity_type == "PERSON" and part.strip():
                        add("PERSON", part, "names", off)
                    off += len(part) + 1
                continue
            typ = {"AU_TFN": "TFN", "AU_MEDICARE": "MEDICARE", "PERSON": "PERSON"}.get(r.entity_type)
            if typ:
                add(typ, val, "names" if typ == "PERSON" else "pattern", r.start)
        return out

    def _presidio(self, text: str):
        results = []
        # spaCy handles ~1M chars; chunk on blank lines to stay well under.
        pieces = re.split(r"(\n\s*\n)", text)
        buf, buf_start, pos = "", 0, 0
        for p in pieces:
            if len(buf) + len(p) > 100_000 and buf:
                results += [_shift(r, buf_start) for r in self._analyze(buf)]
                buf_start, buf = pos, ""
            buf += p
            pos += len(p)
        if buf:
            results += [_shift(r, buf_start) for r in self._analyze(buf)]
        return results

    def _analyze(self, text):
        return self.analyzer.analyze(text=text, language="en", score_threshold=0.5,
                                     entities=["PERSON", "AU_TFN", "AU_MEDICARE"])


def _shift(r, n):
    r.start += n
    r.end += n
    return r


_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def dob_date(date_text: str):
    """The date as (year, month, day), or None. Number dates are read
    day first, the Australian and UK way."""
    t = date_text.strip()
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-]((?:19|20)\d{2})", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    elif (m := re.fullmatch(r"((?:19|20)\d{2})-(\d{2})-(\d{2})", t)):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    elif (m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?,?\s+((?:19|20)\d{2})", t)):
        d, mo, y = int(m.group(1)), _MONTHS.get(m.group(2)[:3].lower()), int(m.group(3))
    elif (m := re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})", t)):
        mo, d, y = _MONTHS.get(m.group(1)[:3].lower()), int(m.group(2)), int(m.group(3))
    elif (m := re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2})", t)):
        # "07-06-58": a birth date can't be in the future, so 58 is 1958.
        import datetime
        d, mo, y = int(m.group(1)), int(m.group(2)), 2000 + int(m.group(3))
        if y > datetime.date.today().year:
            y -= 100
    else:
        return None
    if not mo or not 1 <= mo <= 12 or not 1 <= d <= 31:
        return None
    return y, mo, d


def age_on(date_text: str, today=None):
    """Age in whole years today, or None when the date can't be read."""
    import datetime
    born = dob_date(date_text)
    if not born:
        return None
    today = today or datetime.date.today()
    y, mo, d = born
    age = today.year - y - ((today.month, today.day) < (mo, d))
    return age if 0 <= age < 130 else None


def dob_pseudonym(date_text: str, n: int, today=None) -> str:
    """A labelled stand-in that keeps only the age: "[Date of birth 1] (age 58)"."""
    age = age_on(date_text, today)
    return f"[Date of birth {n}]" + (f" (age {age})" if age is not None else "")


def address_state(addr: str) -> str:
    if UK_PC_RE.search(addr):
        return "UK"
    found = re.findall(rf"\b({'|'.join(STATES)})\b", addr)
    if found:
        return found[-1]
    for full, abbr in (("Western Australia", "WA"), ("New South Wales", "NSW"), ("Victoria", "VIC"),
                       ("Queensland", "QLD"), ("South Australia", "SA"), ("Tasmania", "TAS"),
                       ("Northern Territory", "NT")):
        if full.lower() in addr.lower():
            return abbr
    return ""
