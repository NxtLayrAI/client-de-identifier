"""One-pass find-and-replace for a set of known values.

Values are matched as whole words. Number-like values (TFNs, account numbers,
phone numbers) also match with different spacing or dashes. Protected terms
(the firm, product names) map to themselves, so a client surname can't eat
into "Northgate Advisory".
"""
import re

_WORD = r"A-Za-z0-9À-ÖØ-öø-ÿ"


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def is_numberish(s: str) -> bool:
    d = _digits(s)
    return len(d) >= 5 and len(d) >= 0.6 * len(re.sub(r"\s", "", s))


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip())


def bounded(body: str, value: str) -> str:
    """Whole-word match. IDs only need to not touch other digits, because OCR
    and forms glue them to labels ("Licence No7654321")."""
    left = r"(?<![0-9])" if value[:1].isdigit() else rf"(?<![{_WORD}])"
    right = r"(?![0-9])" if value[-1:].isdigit() else rf"(?![{_WORD}])"
    return left + body + right


def _fragment(value: str, ci: bool) -> str:
    value = value.strip()
    if is_numberish(value):
        # Every non-space character in order, with optional spaces/dashes/dots
        # between them, so "123 456 782" also matches "123456782" and "123-456-782".
        chars = [c for c in value if not c.isspace() and c not in "-."]
        body = r"[\s\-.]?".join(re.escape(c) for c in chars)
    else:
        body = r"[ \u00a0]+".join(re.escape(p) for p in value.split())
    if ci:
        body = f"(?i:{body})"
    return bounded(body, value)


class Replacer:
    """mapping: real -> replacement. ci_keys: keys matched case-insensitively."""

    def __init__(self, mapping: dict, protect=(), ci_keys=()):
        self.exact = {}
        self.ci = {}
        self.num = {}
        self.num_exact = {}  # a number as written, so two written forms keep their own stand-ins
        ci_keys = set(ci_keys)
        entries = [(k, v, k in ci_keys) for k, v in mapping.items() if k and k.strip()]
        entries += [(p, None, True) for p in protect if p and p.strip()]
        frags = []
        seen = set()
        for key, val, ci in sorted(entries, key=lambda e: -len(e[0])):
            if is_numberish(key):
                self.num_exact.setdefault(_norm_text(key).lower(), val)
                self.num.setdefault(_digits(key) + "|" + re.sub(r"[\d\s\-.]", "", key).lower(), val)
            elif ci:
                self.ci.setdefault(_norm_text(key).lower(), val)
            else:
                self.exact.setdefault(_norm_text(key), val)
            frag = _fragment(key, ci)
            if frag not in seen:
                seen.add(frag)
                frags.append(frag)
        self.pattern = re.compile("|".join(frags)) if frags else None

    def _lookup(self, matched: str):
        """Returns the replacement, or None when the match is a protected term."""
        if is_numberish(matched):
            if _norm_text(matched).lower() in self.num_exact:
                return self.num_exact[_norm_text(matched).lower()]
            key = _digits(matched) + "|" + re.sub(r"[\d\s\-.]", "", matched).lower()
            if key in self.num:
                return self.num[key]
        t = _norm_text(matched)
        if t in self.exact:
            return self.exact[t]
        if t.lower() in self.ci:
            return self.ci[t.lower()]
        return None

    def spans(self, text: str):
        """[(start, end, replacement)] for every change in text."""
        if not self.pattern or not text:
            return []
        out = []
        for m in self.pattern.finditer(text):
            new = self._lookup(m.group(0))
            if new is not None and new != m.group(0):
                out.append((m.start(), m.end(), new))
        return out

    def sub(self, text: str) -> str:
        spans = self.spans(text)
        for s, e, new in reversed(spans):
            text = text[:s] + new + text[e:]
        return text

    def count(self, text: str) -> int:
        return len(self.spans(text))
