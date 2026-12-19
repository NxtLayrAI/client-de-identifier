"""CI check on the packaged .exe's output: every file written, nothing real left."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from deid.engine import file_text  # noqa: E402
from make_fixtures import CLIENT  # noqa: E402

rep = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
files = rep["files"]
assert len(files) == 5, files
assert all(f["status"] == "ok" for f in files), files
text = "\n".join(file_text(p) for p in Path(rep["out_dir"]).rglob("*.docx"))
for v in (CLIENT["last"], CLIENT["first1"], CLIENT["tfn"], CLIENT["licence"], CLIENT["email"], CLIENT["street"]):
    assert v.lower() not in text.lower(), f"leak: {v}"
assert "Process Technician" in text and "Centrelink" in text
print("BUILD CHECK PASSED")
