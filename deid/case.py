"""A client's key: real details and the pseudonyms that stand in for them.

Names are mapped word by word, so "Shayne Black", "Mr Black", "SHAYNE" and
"Black's" all come out consistently and a couple sharing a surname keeps
sharing one. Every real word has its own stand-in, so a first name and the
name someone is known by ("Gregory" and "Greg") each come back as written.
"""
import random
import re
import time
import uuid

from . import names
from .detect import CUSTOM, address_state, dob_pseudonym, type_label
from .replacer import Replacer

TAG = {
    "ADDRESS": "Address", "EMPLOYER": "Employer", "TFN": "TFN", "NINO": "NI number", "LICENCE": "Licence",
    "PASSPORT": "Passport", "MEDICARE": "Medicare", "ACCOUNT": "Account", "CARD": "Card",
    "EMAIL": "Email", "PHONE": "Phone", "ABN": "ABN", "WEB": "Website",
}


ROLE_LABEL = {"first": "First name", "middle": "Middle name", "known": "Known as", "last": "Surname"}


def role_label(role: str) -> str:
    return ROLE_LABEL.get(role, "First name")


def everyday_word(word: str) -> bool:
    """True when the lower-case form is an ordinary word ("will", "grant", "black")."""
    from spacy.lang.en.stop_words import STOP_WORDS
    w = word.lower()
    return w in names.AMBIGUOUS_WORDS or w in names.EVERYDAY_SURNAMES or w in STOP_WORDS


def lower_ok(real: str, pseudo: str) -> bool:
    """Whether the all-lower-case form is swapped too ("smith" as well as "Smith").
    Both words must be safe, so putting details back can't turn an ordinary
    lower-case word into a client's name."""
    return (len(real) >= 3 and real.isalpha() and real.lower() != real
            and not everyday_word(real) and not everyday_word(pseudo))


def name_variants(real: str, pseudo: str):
    yield real, pseudo
    if real.upper() != real:
        yield real.upper(), pseudo.upper()
    if lower_ok(real, pseudo):
        yield real.lower(), pseudo.lower()


def _plural(word: str) -> str:
    """The family as a group: "the Pascoes", "the Joneses"."""
    return word + ("es" if word.lower().endswith(("s", "x", "z", "ch", "sh")) else "s")


def _other_apostrophe(word: str) -> str:
    """O'Brien typed with a curly apostrophe, or the other way round."""
    return word.replace("’", "'") if "’" in word else word.replace("'", "’")


class Case:
    def __init__(self, data=None):
        data = data or {}
        self.id = data.get("id") or uuid.uuid4().hex[:12]
        self.label = data.get("label", "")
        self.created = data.get("created", time.time())
        self.updated = data.get("updated", self.created)
        self.sources = data.get("sources", [])
        # real token -> {"pseudo": str, "role": "first"|"last"}
        self.tokens = data.get("tokens", {})
        # list of {"type", "real", "pseudo"}
        self.items = data.get("items", [])
        # real full name as signed -> its stand-in ("Gregory John Dunstan")
        self.full_names = data.get("full_names", {})

    def to_dict(self):
        return {"id": self.id, "label": self.label, "created": self.created,
                "updated": self.updated, "sources": self.sources,
                "tokens": self.tokens, "items": self.items, "full_names": self.full_names}

    # ---- building the key -------------------------------------------------

    def add_person(self, full: str, used_pseudos: set, rng: random.Random):
        """Map each word of a real name. Returns the pseudonymised full name."""
        toks = [t for t in re.split(r"\s+", full.strip()) if t and t not in ("&", "and")]
        # Store names in normal case; capitals ("DUNSTAN" on a licence) are
        # covered by the upper-case variant of the same entry.
        toks = [t.title() if t.isupper() and len(t) > 1 else t for t in toks]
        if not toks:
            return full
        self._unshare(used_pseudos, rng)
        if len(toks) > 1:
            roles = ["first"] + ["middle"] * (len(toks) - 2) + ["last"]
        else:
            roles = [self.tokens[toks[0]]["role"] if toks[0] in self.tokens else "first"]
        out = []
        for i, (tok, role) in enumerate(zip(toks, roles)):
            if tok not in self.tokens:
                if role == "first":
                    role = self._first_or_known(tok)
                if role == "known":
                    pseudo = self._pick_known(tok, used_pseudos, rng)
                else:
                    pseudo = self._pick(tok, role, used_pseudos, rng)
                self.tokens[tok] = {"pseudo": pseudo, "role": role}
            roles[i] = self.tokens[tok]["role"]
            out.append(self.tokens[tok]["pseudo"])
        if len(toks) > 1 and roles[0] != "known":
            self._note_full_name(toks, out)
        if not self.label:
            last = [t for t, r in zip(toks, roles) if r == "last"]
            if last:
                self.label = self.tokens[last[0]]["pseudo"]
        return " ".join(out)

    def add_known(self, tok: str, used_pseudos: set, rng: random.Random) -> str:
        """A name someone goes by that isn't a short form the app knows
        ("Johno", "Nick"). Gets its own stand-in so it comes back as written."""
        tok = tok.strip()
        if tok in self.tokens:
            return self.tokens[tok]["pseudo"]
        pseudo = self._pick_known(tok, used_pseudos, rng)
        self.tokens[tok] = {"pseudo": pseudo, "role": "known"}
        return pseudo

    def _full_name_of(self, nick):
        """The real first name a nickname belongs to ("Gregory" for "Greg"), or None."""
        return next((k for k, v in self.tokens.items() if v["role"] == "first" and k != nick
                     and len(k) > len(nick) and names.same_first_name(nick, k)), None)

    def _first_or_known(self, tok):
        """"Greg" after "Gregory" is a known-as name. "Gregory" after "Greg"
        is the first name, and "Greg" becomes the known-as one."""
        if self._full_name_of(tok):
            return "known"
        for k, v in self.tokens.items():
            if v["role"] == "first" and len(k) < len(tok) and names.same_first_name(k, tok):
                v["role"] = "known"
        return "first"

    def _unshare(self, used, rng):
        """Keys made before 17 Nov 2026 gave "Greg" and "Gregory" one stand-in,
        so only "Gregory" could come back. Give the shorter one its own."""
        by_pseudo = {}
        for k, v in self.tokens.items():
            if v["role"] != "last":
                by_pseudo.setdefault(v["pseudo"], []).append(k)
        for group in by_pseudo.values():
            for k in sorted(group, key=len)[:-1]:
                self.tokens[k]["role"] = "known"
                self.tokens[k]["pseudo"] = self._pick_known(k, used, rng)

    def _pick_known(self, real_tok, used, rng):
        """A known-as stand-in that is a short form of the first name's
        stand-in where one exists ("Matt" for "Matthew"), so documents read naturally."""
        base = self._full_name_of(real_tok)
        mine = {v["pseudo"] for v in self.tokens.values()}
        if base:
            fp = self.tokens[base]["pseudo"].lower()
            nicks = [n for n, f in names.NICKNAMES.items() if f == fp]
            nicks += [n for n, fs in names._NICK_ALT.items() if fp in fs and n not in nicks]
            nicks = [n.title() for n in nicks]
            nicks = [n for n in nicks if n not in used and n not in mine and n.lower() != real_tok.lower()
                     and not everyday_word(n)]
            if nicks:
                pick = rng.choice(sorted(nicks))
                used.add(pick)
                return pick
        return self._pick(real_tok, "first", used, rng)

    def _note_full_name(self, toks, pseudos):
        """Keep the longest form of each person's name as their signatory name."""
        real = " ".join(toks)
        for known in list(self.full_names):
            k = known.split()
            if k[0] == toks[0] and k[-1] == toks[-1]:
                if len(k) >= len(toks):
                    return
                del self.full_names[known]
        self.full_names[real] = " ".join(pseudos)

    def _pick(self, real_tok, role, used, rng):
        if role == "last":
            pool = names.SURNAMES
        else:
            pool = names.pool_for(names.guess_gender(real_tok))
        mine = {v["pseudo"] for v in self.tokens.values()}
        choices = [p for p in pool if p not in used and p not in mine
                   and p.lower() != real_tok.lower() and p[0] != real_tok[:1]]
        if role == "first":
            # Prefer stand-ins that have a short form, for a known-as name later.
            nicked = set(names.NICKNAMES.values()) | {f for fs in names._NICK_ALT.values() for f in fs}
            choices = [p for p in choices if p.lower() in nicked] or choices
        if not choices and role == "last":
            # Every listed surname is in use. Two clients must never share a
            # surname stand-in, so use a made-up one, then a numbered one.
            free = lambda p: p not in used and p not in mine and p.lower() != real_tok.lower()
            choices = [p for p in pool if free(p)] or [p for p in names.SPARE_SURNAMES if free(p)]
            n = 2
            while not choices:
                choices = [f"{p}{n}" for p in pool[:20] if free(f"{p}{n}")]
                n += 1
        if not choices:
            choices = [p for p in pool if p not in mine] or pool
        pick = rng.choice(choices)
        used.add(pick)
        return pick

    def add_item(self, typ: str, real: str):
        real = real.strip()
        for it in self.items:
            if it["type"] == typ and it["real"] == real:
                return it["pseudo"]
        if typ == "DOB":
            pseudo = dob_pseudonym(real, 1 + sum(1 for it in self.items if it["type"] == "DOB"))
        else:
            n = 1 + sum(1 for it in self.items if it["type"] == typ)
            tag = typ[len(CUSTOM):] if typ.startswith(CUSTOM) else TAG.get(typ, typ.title())
            pseudo = f"[{tag} {n}]"
            if typ == "ADDRESS":
                st = address_state(real)
                if st:
                    pseudo = f"{pseudo}, {st}"
        self.items.append({"type": typ, "real": real, "pseudo": pseudo})
        return pseudo

    # ---- using the key ----------------------------------------------------

    def forward_map(self):
        m, ci = {}, set()
        for it in self.items:
            m[it["real"]] = it["pseudo"]
            if it["type"] in ("EMAIL", "EMPLOYER", "ADDRESS", "WEB") or it["type"].startswith(CUSTOM):
                ci.add(it["real"])
        for real, v in self.tokens.items():
            for r, p in name_variants(real, v["pseudo"]):
                m.setdefault(r, p)
        for real, v in self.tokens.items():
            for r, p in name_variants(real, v["pseudo"]):
                m.setdefault(_other_apostrophe(r), p)
            if v["role"] == "last":
                for r, p in name_variants(_plural(real), _plural(v["pseudo"])):
                    m.setdefault(r, p)
        return m, ci

    def reverse_map(self):
        m = {}
        for it in self.items:
            m.setdefault(it["pseudo"], it["real"])
            if it["type"] == "DOB":
                # Claude may drop or update the age; the label alone still comes back.
                tag = re.match(r"\[Date of birth \d+\]", it["pseudo"])
                if tag:
                    m.setdefault(tag.group(0), it["real"])
        # Each word has its own stand-in. Old keys may still share one between
        # "Greg" and "Gregory"; then the longer name comes back.
        for real, v in sorted(self.tokens.items(), key=lambda kv: -len(kv[0])):
            for r, p in name_variants(real, v["pseudo"]):
                m.setdefault(p, r)
        for real, v in self.tokens.items():
            if v["role"] == "last":
                for r, p in name_variants(_plural(real), _plural(v["pseudo"])):
                    m.setdefault(p, r)
        for k, real in self._loose_placeholders():
            m.setdefault(k, real)
        for k, real in self._initial_forms():
            m.setdefault(k, real)
        return m

    def _loose_placeholders(self):
        """Spellings of "[TFN 1]" an AI may hand back: "[tfn 1]", "[TFN1]",
        "[ TFN 1 ]", "\\[TFN 1\\]", or an address without its state."""
        for it in self.items:
            tag = re.match(r"\[([^\[\]]+?) (\d+)\]", it["pseudo"])
            if not tag:
                continue
            name, n = tag.groups()
            for k in (it["pseudo"], tag.group(0), f"[{name}{n}]", f"[ {name} {n} ]", f"\\[{name} {n}\\]"):
                yield k, it["real"]

    def _initial_forms(self):
        """"J. Farrow" written by an AI for the stand-in "James Farrow". Only when
        the initial can't be anyone else: no other stand-in and no real first
        name in this client starts with it (a real "M. Tavistock" in the source
        becomes "M. Farrow" in the copy, and must not be read as a stand-in)."""
        given = [(r, v["pseudo"]) for r, v in self.tokens.items() if v["role"] != "last"]
        real_initials = {r[:1].upper() for r, _ in given}
        counts = {}
        for _, p in given:
            counts[p[:1].upper()] = counts.get(p[:1].upper(), 0) + 1
        firsts = [(r, p) for r, p in given if self.tokens[r]["role"] == "first"
                  and p[:1].isalpha() and counts[p[:1].upper()] == 1
                  and p[:1].upper() not in real_initials]
        for sr, v in self.tokens.items():
            if v["role"] != "last":
                continue
            sp = v["pseudo"]
            for r, p in firsts:
                yield f"{p[0]}. {sp}", f"{r[0]}. {sr}"
                if p[0].upper() not in ("A", "I"):
                    yield f"{p[0]} {sp}", f"{r[0]} {sr}"
                for r2, p2 in firsts:
                    if r2 != r:
                        yield f"{p[0]}{p2[0]} {sp}", f"{r[0]}{r2[0]} {sr}"

    def forward(self, protect=()):
        m, ci = self.forward_map()
        return Replacer(m, protect=protect, ci_keys=ci)

    def reverse(self, protect=()):
        return Replacer(self.reverse_map(), protect=protect,
                        ci_keys={k for k, _ in self._loose_placeholders()})

    def placeholder_tags(self):
        """Every label a placeholder of this client can start with ("TFN", "Address")."""
        tags = set(TAG.values()) | {"Date of birth"}
        for it in self.items:
            tag = re.match(r"\[([^\[\]]+?) \d+\]", it["pseudo"])
            if tag:
                tags.add(tag.group(1))
        return tags

    def pseudo_surnames(self):
        return [v["pseudo"] for v in self.tokens.values() if v["role"] == "last"]

    def all_pseudos(self):
        return [v["pseudo"] for v in self.tokens.values()]

    def summary_rows(self):
        rows = [{"type": "Signatory name", "real": r, "pseudo": p} for r, p in self.full_names.items()]
        order = {"first": 0, "middle": 1, "known": 2, "last": 3}
        for real, v in sorted(self.tokens.items(), key=lambda kv: order.get(kv[1]["role"], 0)):
            rows.append({"type": role_label(v["role"]), "real": real, "pseudo": v["pseudo"]})
        for it in self.items:
            rows.append({"type": type_label(it["type"]), "real": it["real"],
                         "pseudo": it["pseudo"]})
        return rows
