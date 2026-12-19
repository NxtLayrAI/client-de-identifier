import faulthandler
import logging
import os
import sys

from deid.vault import app_dir

# A windowed .exe has no console. Logging goes to %APPDATA%\NxtLayr De-identifier\app.log
# and records only what happened and where it failed, never file names or
# document text. Ordinary output (which can include client details when run
# from the command line) is discarded.
_log = open(app_dir() / "app.log", "a", buffering=1, encoding="utf-8")  # noqa: SIM115
if getattr(sys, "frozen", False) or sys.stdout is None:
    sys.stdout = open(os.devnull, "w")  # noqa: SIM115
    sys.stderr = open(os.devnull, "w")  # noqa: SIM115
logging.basicConfig(stream=_log, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
faulthandler.enable(_log)  # crash stacks: code locations only
logging.info("---- start, mode=%s", sys.argv[1] if len(sys.argv) > 1 else "window")

from deid.__main__ import main  # noqa: E402

sys.exit(main())
