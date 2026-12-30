#!/usr/bin/env python3
"""Update only the already-installed session UI payload; no re-signing or rebuild."""
import importlib.util
import json
from pathlib import Path
import tempfile
import shutil
import os

spec = importlib.util.spec_from_file_location("native", Path(__file__).with_name("install-intel-native.py"))
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)
native.stopped()
if not native.MANIFEST.is_file():
    raise SystemExit("Managed installation not found.")
info = json.loads(native.MANIFEST.read_text())
entries = [x for x in info if Path(x["path"]) == native.UI]
if len(entries) != 1:
    raise SystemExit("Expected one managed UI record.")
record = entries[0]
original = native.STATE / "steamui.original"
patched = native.STATE / "steamui.patched"
session = native.STATE / "ui-session.txt"
policy = native.STATE / "ui-policy-version"
if native.sha(original) != record["original"] or native.sha(patched) != record["patched"]:
    raise SystemExit("UI state checksum mismatch; nothing changed.")
if session.read_text().splitlines() != [record["original"], record["patched"]]:
    raise SystemExit("UI session checksum mismatch; nothing changed.")
if native.sha(native.UI) not in (record["original"], record["patched"]):
    raise SystemExit("Steam UI changed externally; nothing changed.")
if native.sha(native.BACKUP / record["backup"]) != record["original"]:
    raise SystemExit("Original backup mismatch; nothing changed.")
# Preserve both the previous transaction and the original on-disk asset.
history = native.SUP / "ui-policy-backups"
history.mkdir(exist_ok=True)
backup = Path(tempfile.mkdtemp(prefix="previous.", dir=history))
for path in (patched, session, policy, native.MANIFEST):
    if path.is_file():
        shutil.copy2(path, backup / path.name)
native.stopped()
if native.sha(native.UI) == record["patched"]:
    native.atomic_copy(original, native.UI)
base = native.ui_repair_bytes()
if base is None:
    raise SystemExit("Expected original UI on disk.")
new = native.library_ui_bytes(base)
with tempfile.TemporaryDirectory(prefix=".ui-policy.", dir=native.STATE) as td:
    stage = Path(td)
    payload = stage / "steamui.patched"
    payload.write_bytes(new)
    shutil.copymode(patched, payload)
    record["patched"] = native.sha(payload)
    hashes = stage / "ui-session.txt"
    hashes.write_text(record["original"] + "\n" + record["patched"] + "\n")
    version = stage / "ui-policy-version"
    version.write_text("3\n")
    try:
        native.stopped()
        native.atomic_copy(payload, patched)
        native.atomic_copy(hashes, session)
        native.save_manifest(info)
        native.atomic_copy(version, policy)
    except Exception:
        for path in (patched, session, policy, native.MANIFEST):
            if (backup / path.name).is_file():
                native.atomic_copy(backup / path.name, path)
        raise
print("INTEL_LIBRARY_UI_HOTFIX_OK",record["patched"])
print("Original Steam asset remains on disk until the next Steam launch.")
