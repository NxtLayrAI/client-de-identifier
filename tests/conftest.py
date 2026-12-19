import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# The free app ships with no firm built in: each firm adds its own details in
# Settings. The tests use a made-up firm, added here as if typed in Settings.
from deid import allowlist  # noqa: E402

TEST_FIRM = [
    "Northgate Advisory Pty Ltd", "Northgate Advisory", "Dana Whitlock", "NGA Planning",
    "PO Box 4410, Ridgeway SA 5199", "PO Box 4410, Ridgeway, SA 5199", "AFSL 000123",
]
allowlist.FIRM[:] = TEST_FIRM
