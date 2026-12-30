#!/usr/bin/env python3
"""Compare the C runtime transform with the already verified disk UI trial."""
import json
from pathlib import Path
import subprocess
import sys
backup = Path.home() / "Library/Application Support/SteamPlay-Intel/ui-visibility-trial"
records = json.loads((backup / "manifest.json").read_text())
items = [x for x in records if Path(x["path"]).name == "chunk~5ad53110ba.js"]
if len(items) != 1:
    raise SystemExit("Previous audited UI asset not found.")
item = items[0]
result = subprocess.check_output([sys.argv[1], str(backup / item["backup"])], text=True).strip()
if result != item["patched_sha"]:
    raise SystemExit("Runtime transform differs from verified UI trial.")
print("INTEL_RUNTIME_UI_FIXTURE_OK")
