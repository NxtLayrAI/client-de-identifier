"""Command line, for testing and the Windows build check.

  python -m deid deidentify <files/folders> --out DIR [--vault FILE]
  python -m deid reidentify <files/folders> --out DIR [--vault FILE]
  python -m deid selftest

With no command, opens the app window.
Password comes from DEID_PASSWORD, or is asked for.
"""
import argparse
import getpass
import json
import os
import sys
import tempfile
from pathlib import Path


def _vault(path):
    from .vault import Vault
    v = Vault(Path(path) if path else None)
    pw = os.environ.get("DEID_PASSWORD") or getpass.getpass("Key password: ")
    if v.exists():
        v.unlock(pw)
    else:
        v.create(pw)
    return v


def _progress(msg, frac=None):
    print(f"  {msg}", file=sys.stderr)


def _report(a, res):
    text = json.dumps(res, indent=2)
    print(text)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")


def cmd_deidentify(a):
    from .engine import Engine
    eng = Engine(_vault(a.vault))
    review = eng.scan(a.paths, _progress)
    for r in review["rows"]:
        print(f"  {r['type_label']:<24} {r['real']!r:<45} -> {r['pseudo']}")
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, a.out, _progress)
    _report(a, res)
    return 0 if all(f["status"] == "ok" for f in res["files"]) else 2


def cmd_reidentify(a):
    from .engine import Engine
    eng = Engine(_vault(a.vault))
    res = eng.reidentify(a.paths, a.out, progress=_progress)
    _report(a, res)
    return 0 if all(f["status"] == "ok" for f in res["files"]) else 2


def cmd_selftest(a):
    """Round trip on a made-up client: proves the packaged app's models load."""
    from .engine import Engine
    from .vault import Vault
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
    from make_fixtures import CLIENT, build
    tmp = Path(tempfile.mkdtemp(prefix="deid-selftest-"))
    folder = build(tmp / "in")
    v = Vault(tmp / "test.vault")
    v.create("selftest")
    eng = Engine(v)
    review = eng.scan([folder], _progress)
    res = eng.apply(review["job_id"], {"rows": review["rows"]}, tmp / "out", _progress)
    bad = [f for f in res["files"] if f["status"] != "ok"]
    from .engine import file_text
    out_text = "\n".join(file_text(p) for p in Path(res["out_dir"]).rglob("*.docx"))
    leaks = [v for v in (CLIENT["last"], CLIENT["tfn"], CLIENT["licence"], CLIENT["email"]) if v in out_text]
    print(json.dumps({"files": res["files"], "leaks": leaks, "out": res["out_dir"]}, indent=2))
    ok = not bad and not leaks and len(res["files"]) == 5
    print("SELFTEST", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


def cmd_readercheck(a):
    """Same as Settings > Check PDF & photo reading."""
    from . import selfcheck
    res = selfcheck.run()
    text = json.dumps(res, indent=2)
    print(text)
    if a.report:
        Path(a.report).write_text(text, encoding="utf-8")
    return 0 if res["ok"] else 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        from .ui.app import run
        return run()
    p = argparse.ArgumentParser(prog="deid")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("deidentify", "reidentify"):
        s = sub.add_parser(name)
        s.add_argument("paths", nargs="+")
        s.add_argument("--out", required=True)
        s.add_argument("--vault")
        s.add_argument("--report", help="also write the result as JSON here")
    sub.add_parser("selftest")
    rc = sub.add_parser("readercheck")
    rc.add_argument("--report")
    a = p.parse_args(argv)
    return {"deidentify": cmd_deidentify, "reidentify": cmd_reidentify, "selftest": cmd_selftest,
            "readercheck": cmd_readercheck}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
