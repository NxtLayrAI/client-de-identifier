"""The desktop window. HTML front end (index.html), Python behind it.

pywebview uses Edge WebView2 on Windows (built into Windows 10/11), so the
app is a normal window with no browser, server or internet connection.
"""
import faulthandler
import json
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import webview
from webview.dom import DOMEventHandler

from .. import folders
from ..engine import DEID_EXT, Engine
from ..vault import DamagedKey, Vault, WrongPassword

HERE = Path(__file__).resolve().parent
APP_NAME = "Client De-identifier"
log = logging.getLogger("deid.ui")
RESTORED_KEY = ("Your client keys file was missing or damaged, so the app opened its automatic copy instead. "
                "The copy is from just before your last run, so the newest client may be missing. "
                "If a file from your last run won't restore, de-identify the original again, or contact NxtLayr.")
DAMAGED_KEY = ("Your client keys file is damaged and can't be opened, and the automatic copy didn't open either. "
               "Nothing has been deleted. Put your backup key file back, or contact NxtLayr for help.")


def _docs() -> Path:
    return Path.home() / "Documents"


class Api:
    """Methods the page can call. Everything else is private (leading _):
    pywebview exposes public attributes to the page and walks into them,
    which on Windows recursed through the native window and stalled startup."""

    def __init__(self):
        # DEID_VAULT: a throwaway key file for testing.
        self._vault = Vault(Path(os.environ["DEID_VAULT"]) if os.environ.get("DEID_VAULT") else None)
        self._engine = None
        self._window = None
        self._busy = False

    # ---- helpers -------------------------------------------------------------

    def _push(self, event, data):
        if self._window:
            self._window.evaluate_js(f"window.onEvent({json.dumps(event)}, {json.dumps(data)})")

    def _progress(self, msg, frac=None):
        self._push("progress", {"msg": msg, "frac": frac})

    def _run(self, fn, done_event):
        if self._busy:
            return {"error": "Already working on something. Please wait."}
        self._busy = True

        def work():
            try:
                self._push(done_event, {"ok": True, "result": fn()})
            except Exception as e:
                # Log where it failed, not the message: messages can hold file
                # names or document text.
                log.error("%s failed: %s\n%s", done_event, type(e).__name__,
                          "".join(traceback.format_tb(e.__traceback__)))
                self._push(done_event, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            finally:
                self._busy = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def _out_dir(self, key, default_name):
        d = self._vault.settings.get(key) or str(_docs() / default_name)
        Path(d).mkdir(parents=True, exist_ok=True)
        return d

    # ---- password ------------------------------------------------------------

    def status(self):
        return {"exists": self._vault.exists(), "unlocked": self._vault.unlocked,
                "vault_path": str(self._vault.path)}

    def create_vault(self, password):
        if len(password or "") < 8:
            return {"error": "Use at least 8 characters."}
        self._vault.create(password)
        self._engine = Engine(self._vault)
        return {"ok": True}

    def unlock(self, password):
        try:
            self._vault.unlock(password)
        except WrongPassword:
            return {"error": "That isn't the password for your client keys. Check Caps Lock and try again. "
                             "Passwords can't be recovered; if it's lost, contact NxtLayr."}
        except DamagedKey:
            return {"error": DAMAGED_KEY}
        except Exception as e:
            log.error("unlock failed: %s", type(e).__name__)
            return {"error": DAMAGED_KEY}
        self._engine = Engine(self._vault)
        # Warm up the name model in the background so the first scan is quicker.
        threading.Thread(target=lambda: self._engine._detector().analyzer, daemon=True).start()
        if self._vault.restored_from_copy:
            return {"ok": True, "notice": RESTORED_KEY}
        return {"ok": True}

    def change_password(self, old, new):
        try:
            Vault(self._vault.path).unlock(old)
        except (WrongPassword, DamagedKey):
            return {"error": "Current password is wrong."}
        if len(new or "") < 8:
            return {"error": "Use at least 8 characters."}
        self._vault.change_password(new)
        return {"ok": True}

    # ---- choosing files ------------------------------------------------------

    def pick_files(self, kind):
        if kind == "reid":
            types = ("Documents (*.docx;*.xlsx;*.xlsm;*.csv;*.md;*.txt;*.pptx)", "All files (*.*)")
        else:
            types = ("Client documents (*.docx;*.xlsx;*.xlsm;*.pptx;*.csv;*.pdf;*.jpg;*.jpeg;*.png;*.tif;*.tiff)", "All files (*.*)")
        res = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=types)
        return list(res or [])

    def pick_folder(self):
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return list(res or [])

    def describe(self, paths):
        out = []
        for p in map(Path, paths):
            if p.is_dir():
                n = sum(1 for f in p.rglob("*") if f.is_file() and f.suffix.lower() in DEID_EXT)
                out.append({"path": str(p), "name": p.name, "folder": True, "count": n})
            elif p.exists():
                out.append({"path": str(p), "name": p.name, "folder": False, "count": 1})
        return out

    # ---- de-identify ---------------------------------------------------------

    def scan(self, paths, new_client=False):
        return self._run(lambda: self._engine.scan(paths, self._progress, bool(new_client)), "scan_done")

    def add_detail(self, job_id, typ, real):
        try:
            return {"rows": self._engine.add_detail(job_id, typ, real)}
        except Exception as e:
            return {"error": f"Couldn't add that ({type(e).__name__})."}

    def _claude_dir(self):
        return (self._vault.settings.get("claude_dir") or "").strip()

    def apply(self, job_id, decisions):
        out = self._out_dir("output_dir", "De-identified")
        return self._run(lambda: self._engine.apply(job_id, decisions, out, self._progress), "apply_done")

    # ---- re-identify ---------------------------------------------------------

    def preview_reid(self, paths):
        return self._engine.preview_reid(paths)

    def reidentify(self, paths, choices):
        """choices: {path: client id}, each confirmed by the adviser on screen."""
        d = self._vault.settings.get("reid_output_dir") or str(_docs() / "Re-identified")
        err = folders.blocked(d, self._claude_dir(), "Finished documents")
        if err:
            return {"error": err}
        out = self._out_dir("reid_output_dir", "Re-identified")
        return self._run(lambda: self._engine.reidentify(paths, out, progress=self._progress, choices=choices),
                         "reid_done")

    def backup_status(self):
        s = self._vault.settings
        changed, backed = s.get("key_changed_at", 0), s.get("backup_at", 0)
        needed = bool(self._vault.cases) and changed > backed
        # The sidebar shows "needed" all the time; the full prompt at most once a day.
        today = time.strftime("%Y-%m-%d")
        return {"needed": needed, "prompt": needed and s.get("backup_prompted_on") != today,
                "last": backed or None}

    def backup_prompted(self):
        """The full backup prompt has been shown; don't show it again today."""
        self._vault.settings["backup_prompted_on"] = time.strftime("%Y-%m-%d")
        self._vault.save()
        return {"ok": True}

    # ---- clients & settings --------------------------------------------------

    def clients(self):
        return self._engine.client_list()

    def client_key(self, case_id):
        c = self._vault.get(case_id)
        return {"label": c.label, "rows": c.summary_rows(), "sources": c.sources} if c else None

    def remove_client(self, case_id):
        c = self._vault.get(case_id)
        if c:
            self._vault.cases.remove(c)
            self._vault.settings["key_changed_at"] = time.time()
            self._vault.save()
        return {"ok": True}

    def get_settings(self):
        s = self._vault.settings
        return {"allow": "\n".join(s.get("allow", [])),
                "output_dir": s.get("output_dir") or str(_docs() / "De-identified"),
                "reid_output_dir": s.get("reid_output_dir") or str(_docs() / "Re-identified"),
                "claude_dir": s.get("claude_dir", ""),
                "custom_fields": s.get("custom_fields", []),
                "custom_terms": s.get("custom_terms", []),
                "vault_path": str(self._vault.path)}

    def save_settings(self, data):
        s = self._vault.settings
        claude = (data.get("claude_dir") or "").strip()
        reid = data.get("reid_output_dir", "").strip()
        # Nothing is saved if real details would land where Claude can read them.
        err = folders.blocked(reid or str(_docs() / "Re-identified"), claude, "Finished documents")
        if not err and folders.inside(self._vault.path, claude):
            err = (f"Your key file is stored inside that folder ({self._vault.path}), so it can't be "
                   "Claude's working folder. Choose a folder that doesn't hold the key file.")
        if err:
            return {"error": err}
        s["claude_dir"] = claude
        s["allow"] = [l.strip() for l in data.get("allow", "").splitlines() if l.strip()]
        s["output_dir"] = data.get("output_dir", "").strip()
        s["reid_output_dir"] = reid
        s["custom_fields"] = [
            {"name": f["name"].strip(), "labels": [l.strip() for l in f.get("labels", []) if l.strip()]}
            for f in data.get("custom_fields", []) if f.get("name", "").strip() and any(l.strip() for l in f.get("labels", []))]
        s["custom_terms"] = [
            {"text": t["text"].strip(), "name": (t.get("name") or "").strip()}
            for t in data.get("custom_terms", []) if t.get("text", "").strip()]
        self._vault.save()
        return {"ok": True}

    def backup_key(self):
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if not res:
            return {"cancelled": True}
        err = folders.blocked(res[0], self._claude_dir(), "A copy of the key file")
        if err:
            return {"error": err}
        dest = self._vault.backup_to(Path(res[0]))
        self._vault.settings["backup_at"] = time.time()
        self._vault.save()
        # Copy again so the backup includes the "backed up" note itself.
        self._vault.backup_to(dest)
        return {"ok": True, "path": str(dest), "warning": folders.sync_warning(res[0], "This backup"),
                "note": "It opens with the password you use today, even if you change the password later."}

    def self_check(self):
        """Settings > Check PDF & photo reading."""
        from .. import selfcheck
        from ..vault import app_dir
        try:
            res = selfcheck.run()
        except Exception as e:
            log.exception("self-check crashed")
            res = {"ok": False, "summary": f"The check itself failed: {type(e).__name__}: {e}", "steps": [], "info": ""}
        res["log_dir"] = str(app_dir())
        return res

    def open_path(self, path):
        p = str(path)
        if not os.path.isdir(p):  # folders only: opening a file could run a program
            return {"ok": False}
        if sys.platform == "win32":
            os.startfile(p)  # noqa: S606 - opens Explorer on the user's own folder
        elif sys.platform == "darwin":
            subprocess.run(["open", p], check=False)
        else:
            subprocess.run(["xdg-open", p], check=False)
        return {"ok": True}


def _on_drop(api):
    def handler(e):
        files = e.get("dataTransfer", {}).get("files", [])
        paths = [f.get("pywebviewFullPath") for f in files if f.get("pywebviewFullPath")]
        if paths:
            api._push("dropped", api.describe(paths))
    return handler


def run():
    # If the window hasn't loaded in 45s, write every thread's stack to the log.
    try:
        faulthandler.dump_traceback_later(45, repeat=False, file=_log_stream())
    except (ValueError, OSError):
        log.warning("watchdog unavailable")
    log.info("creating window, page found=%s", (HERE / "index.html").exists())
    api = Api()
    # A file:// address, because a plain path makes pywebview start a local web server.
    window = webview.create_window(APP_NAME, (HERE / "index.html").as_uri(), js_api=api,
                                   width=1100, height=780, min_size=(860, 600))
    api._window = window
    smoke = os.environ.get("DEID_SMOKE")

    def loaded():
        log.info("page loaded")
        faulthandler.cancel_dump_traceback_later()
        try:
            window.dom.document.events.dragover += DOMEventHandler(lambda e: None, prevent_default=True)
            window.dom.document.events.drop += DOMEventHandler(_on_drop(api), prevent_default=True)
            log.info("drag and drop ready")
        except Exception:
            log.error("drag and drop setup failed: %s", sys.exc_info()[0].__name__)
        if smoke:
            threading.Thread(target=_smoke, args=(window, smoke), daemon=True).start()

    window.events.loaded += loaded
    gui = "edgechromium" if sys.platform == "win32" else None
    log.info("starting webview gui=%s", gui)
    webview.start(gui=gui, private_mode=True, debug=bool(os.environ.get("DEID_DEBUG")))
    log.info("window closed")
    return 0


def _log_stream():
    """The log file's stream (stderr is discarded in the packaged app)."""
    for h in logging.getLogger().handlers:
        if getattr(h, "stream", None):
            return h.stream
    return sys.stderr


def _smoke(window, out):
    """CI check: the page loaded, the JS bridge works and the lock screen shows."""
    import time
    time.sleep(3)
    try:
        res = window.evaluate_js(
            "JSON.stringify({lock: !document.getElementById('v-lock').hidden,"
            " title: document.getElementById('lock-title').textContent,"
            " bridge: !!(window.pywebview && window.pywebview.api)})")
        log.info("smoke result %s", res)
        Path(out).write_text(str(res), encoding="utf-8")
    except Exception as e:
        log.exception("smoke failed")
        Path(out).write_text(f"ERROR {e}", encoding="utf-8")
    window.destroy()
