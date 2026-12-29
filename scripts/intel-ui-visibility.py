#!/usr/bin/env python3
"""Minimal, reversible SteamUI visibility experiment. No backend spoofing."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

STEAM = Path.home() / "Library/Application Support/Steam"
BACKUP = Path.home() / "Library/Application Support/SteamPlay-Intel/ui-visibility-trial"
IDENT = rb"[A-Za-z0-9_$]+"
APP = re.compile(rb"\(0," + IDENT + rb"\.CI\)\(\)(?=&&" + IDENT
                 + rb"\.push\(\{title:\(0," + IDENT + rb'\.we\)\("#AppProperties_CompatibilityPage"\))')
SETTINGS = re.compile(rb"(Compatibility:\{visible:" + IDENT
                      + rb"&&)\(0," + IDENT + rb"\.CI\)\(\)(?=&&|,title:)")
SECTION = re.compile(rb"(function ue\(e\)\{return)\(0,T\.CI\)\(\)(?=\?)")

def sha(data):
    return hashlib.sha256(data).hexdigest()

def stopped():
    for process in ("steam_osx", "steam"):
        if subprocess.run(["/usr/bin/pgrep", "-x", process],
                          stdout=subprocess.DEVNULL).returncode == 0:
            raise SystemExit("Quit Steam completely first.")

def roots():
    paths = [STEAM / "Steam.AppBundle/Steam/Contents/MacOS/steamui",
             STEAM / "Steam.AppBundle/Steam/Contents/Resources/steamui",
             STEAM / "steamui",
             Path("/Applications/Steam.app/Contents/MacOS/steamui"),
             Path("/Applications/Steam.app/Contents/Resources/steamui")]
    result = []
    for path in paths:
        if path.is_dir() and path.resolve() not in result:
            result.append(path.resolve())
    if not result:
        raise SystemExit("Could not locate SteamUI. No files changed.")
    return result

def analyze(root):
    changes = []
    totals = [0, 0, 0]
    for path in sorted(root.rglob("*.js")):
        if path.is_symlink() or not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            continue
        rel = path.relative_to(root)
        if any(part in ("localization", "libraries") for part in rel.parts):
            continue
        if path.stat().st_size > 64 * 1024 * 1024:
            continue
        raw = path.read_bytes()
        new, a = APP.subn(b"true", raw)
        new, b = SETTINGS.subn(rb"\g<1>true", new)
        new, c = SECTION.subn(rb"\g<1>true", new)
        if a or b or c:
            print("UI_CANDIDATE", str(rel), "app", a, "settings", b, "section", c)
            totals = [x + y for x, y in zip(totals, (a, b, c))]
            changes.append((path, raw, new))
    print("UI_ROOT_MATCH_COUNTS", *totals)
    return changes, totals

def atomic_write(path, data):
    mode = stat.S_IMODE(path.stat().st_mode)
    fd, name = tempfile.mkstemp(prefix=".steamplay-intel.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("audit", "apply", "restore"))
    operation = parser.parse_args().operation
    manifest = BACKUP / "manifest.json"
    if operation == "restore":
        stopped()
        if not manifest.is_file():
            raise SystemExit("No recorded UI patch to restore.")
        info = json.loads(manifest.read_text())
        # If Steam updated a file, do not overwrite its newer contents.
        for item in info:
            target = Path(item["path"])
            original = (BACKUP / item["backup"]).read_bytes()
            if sha(original) != item["original_sha"]:
                raise SystemExit("Backup verification failed.")
            if target.is_symlink() or not target.is_file():
                print("UI_RESTORE_SKIPPED_MISSING", target.name)
                continue
            current = sha(target.read_bytes())
            if current == item["patched_sha"]:
                atomic_write(target, original)
                print("UI_RESTORED", target.name)
            elif current == item["original_sha"]:
                print("UI_ALREADY_ORIGINAL", target.name)
            else:
                print("UI_RESTORE_SKIPPED_UPDATED", target.name)
        print("UI_RESTORE_COMPLETE; backups retained locally")
        return

    candidates = []
    for root in roots():
        changes, totals = analyze(root)
        if totals[0] == 2 and totals[1] == 1 and totals[2] <= 1:
            candidates.append((root, changes))
    if len(candidates) != 1:
        raise SystemExit("Expected exactly one SteamUI root with two app gates and one settings gate. No files changed.")
    root, changes = candidates[0]
    print("UI_VISIBILITY_ANCHORS_OK", len(changes))
    if operation == "audit":
        return
    stopped()
    if BACKUP.exists():
        raise SystemExit("Existing backup present. Restore first; retain the backup for recovery.")
    BACKUP.mkdir(parents=True, mode=0o700)
    info = []
    for i, (path, raw, new) in enumerate(changes):
        backup = f"{i}.original"
        (BACKUP / backup).write_bytes(raw)
        info.append({"path": str(path), "backup": backup, "original_sha": sha(raw),
                     "patched_sha": sha(new)})
    manifest.write_text(json.dumps(info, indent=2))
    stopped()
    try:
        for path, raw, new in changes:
            if path.read_bytes() != raw:
                raise RuntimeError("Steam changed a file during preparation.")
            atomic_write(path, new)
    except Exception:
        for path, raw, new in changes:
            if path.is_file() and sha(path.read_bytes()) == sha(new):
                atomic_write(path, raw)
        raise
    print("INTEL_UI_VISIBILITY_PATCH_OK")
    print("Restart Steam and check the Compatibility tabs. Backend not enabled by this test.")

if __name__ == "__main__":
    main()
