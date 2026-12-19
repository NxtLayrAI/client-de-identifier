"""The encrypted key store.

Holds every client's real-to-pseudonym key plus settings. It lives in the
user's app-data folder, never next to the de-identified files, and is
encrypted with a password (scrypt + Fernet/AES). Without the password the
real details can't be put back, so the app tells the user to write it down.
"""
import base64
import json
import os
import shutil
import sys
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .case import Case

MAGIC = b"DEIDVAULT1"
BACKUP_NAME = "Deidentify key backup.vault"


def app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    # Its own folder, so it never shares a key file with another firm's copy on the same PC.
    d = base / "NxtLayr De-identifier"
    d.mkdir(parents=True, exist_ok=True)
    return d


class WrongPassword(Exception):
    pass


class DamagedKey(Exception):
    """The key file isn't readable and the automatic copy didn't open either."""


def _key(password: str, salt: bytes) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=2**15, r=8, p=1)
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))


class Vault:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else app_dir() / "keys.vault"
        self._fernet = None
        self._salt = None
        self.restored_from_copy = False
        self.cases: list[Case] = []
        self.settings = {"allow": [], "output_dir": "", "reid_output_dir": "",
                         "custom_fields": [], "custom_terms": []}

    @property
    def _bak(self) -> Path:
        return self.path.with_suffix(".vault.bak")

    @property
    def _manual(self) -> Path:
        """A backup copied into the app folder without renaming it."""
        return self.path.parent / BACKUP_NAME

    def exists(self) -> bool:
        # The automatic copy counts: if only it is left, the keys can still be opened.
        return self.path.exists() or self._bak.exists() or self._manual.exists()

    def create(self, password: str):
        if self.exists():
            raise FileExistsError(self.path)
        self._salt = os.urandom(16)
        self._fernet = Fernet(_key(password, self._salt))
        self.save()

    @staticmethod
    def _open(path: Path, password: str):
        """(salt, fernet, data). WrongPassword covers a cut-short file too: the
        two can't be told apart, so unlock() then tries the automatic copy."""
        raw = path.read_bytes()
        if not raw.startswith(MAGIC) or len(raw) < len(MAGIC) + 16 + 40:
            raise DamagedKey()
        salt, token = raw[len(MAGIC):len(MAGIC) + 16], raw[len(MAGIC) + 16:]
        f = Fernet(_key(password, salt))
        try:
            plain = f.decrypt(token)
        except InvalidToken:
            raise WrongPassword() from None
        try:
            data = json.loads(plain)
        except ValueError:
            raise DamagedKey() from None
        return salt, f, data

    def unlock(self, password: str):
        try:
            salt, f, data = self._open(self.path, password)
        except (WrongPassword, DamagedKey, OSError) as first:
            # Missing, damaged, or won't open: fall back to the copy made at the last save.
            # The adviser's own backup is only used when nothing else is there:
            # it may be older than the key file, so it never replaces one.
            src = self._bak if self.path.exists() or self._bak.exists() else self._manual
            try:
                salt, f, data = self._open(src, password)
            except WrongPassword:
                # The copy is readable but this password doesn't open it.
                raise WrongPassword() from None
            except (DamagedKey, OSError):
                if isinstance(first, WrongPassword):
                    raise first from None
                raise DamagedKey() from None
            if self.path.exists():
                # Keep the file that wouldn't open, in case it's ever needed.
                os.replace(self.path, self.path.with_suffix(".vault.damaged"))
            shutil.copy2(src, self.path)
            self.restored_from_copy = True
        self._salt, self._fernet = salt, f
        self.cases = [Case(c) for c in data.get("cases", [])]
        self.settings.update(data.get("settings", {}))

    def change_password(self, new_password: str):
        self._salt = os.urandom(16)
        self._fernet = Fernet(_key(new_password, self._salt))
        self.save()
        # The backup would otherwise still open with the old password.
        shutil.copy2(self.path, self.path.with_suffix(".vault.bak"))

    @property
    def unlocked(self) -> bool:
        return self._fernet is not None

    def save(self):
        if not self.unlocked:
            raise RuntimeError("Vault is locked")
        payload = json.dumps({"version": 1, "cases": [c.to_dict() for c in self.cases],
                              "settings": self.settings}).encode("utf-8")
        blob = MAGIC + self._salt + self._fernet.encrypt(payload)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "wb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())  # on disk before it replaces the key file
        if self.path.exists():
            shutil.copy2(self.path, self.path.with_suffix(".vault.bak"))
        os.replace(tmp, self.path)

    def backup_to(self, dest: Path) -> Path:
        dest = Path(dest)
        if dest.is_dir():
            dest = dest / BACKUP_NAME
        shutil.copy2(self.path, dest)
        return dest

    # ---- cases -------------------------------------------------------------

    def get(self, case_id):
        return next((c for c in self.cases if c.id == case_id), None)

    def used_pseudonyms(self) -> set:
        return {p for c in self.cases for p in c.all_pseudos()}

    def find_case_for_people(self, real_tokens: set):
        """An existing client whose surnames overlap these names, if any."""
        best, score = None, 0
        for c in self.cases:
            surnames = {t for t, v in c.tokens.items() if v["role"] == "last"}
            firsts = {t for t, v in c.tokens.items() if v["role"] != "last"}
            s = 3 * len(surnames & real_tokens) + len(firsts & real_tokens)
            if surnames & real_tokens and s > score:
                best, score = c, s
        return best

    def guess_case_for_text(self, text: str):
        """Which client a Claude-written document is about, by pseudonyms it uses."""
        import re
        scores = []
        for c in self.cases:
            s = 0
            for p in c.pseudo_surnames():
                s += 3 * len(re.findall(rf"\b{re.escape(p)}\b", text))
            for p in c.all_pseudos():
                s += len(re.findall(rf"\b{re.escape(p)}\b", text))
            if c.tokens and not s:
                # "[TFN 1]" is in every client's copy; without one of this
                # client's stand-in names it says nothing about whose file it is.
                continue
            for it in c.items:
                if it["type"] != "DOB" and it["pseudo"] in text:
                    s += 2
            if s:
                scores.append((s, c))
        scores.sort(key=lambda x: -x[0])
        return scores
