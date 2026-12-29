#!/usr/bin/env python3
"""Minimal, reversible SteamUI visibility experiment. No backend spoofing."""
import argparse
import hashlib
import gzip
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
    # Some client builds relocate their web assets within the app bundle.
    for bundle in (STEAM / "Steam.AppBundle/Steam/Contents", Path("/Applications/Steam.app/Contents")):
        if bundle.is_dir():
            paths.extend(p for p in bundle.rglob("steamui") if p.is_dir())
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
        # December Intel client: the audit found a new minifier layout.
        # Pin the entire asset to the audited SHA-256 before applying exact
        # literal replacements. If Steam updates it, require a new audit.
        if sha(raw) == "507db07fded9662e992e7329aa06e4a1ae1a8d2f7c2b4ac98c5ee01831460e43":
            app_old = b"gt()&&o.push({title:A(" + b"\x60#AppProperties_CompatibilityPage\x60),route:Z.AppProperties.Compatibility()"
            app_new = app_old.replace(b"gt()", b"true", 1)
            settings_old = b"Compatibility:{visible:t&&gt(),title:A(" + b"\x60#Settings_Page_Compatibility\x60)"
            settings_new = settings_old.replace(b"gt()", b"true", 1)
            section_old = b"function wAr(e){return gt()?(0,Y.jsxs)(Ja,{label:A(" + b"\x60#Settings_SteamPlay_SteamPlay\x60)"
            section_new = section_old.replace(b"gt()", b"true", 1)
            a, b, c = raw.count(app_old), raw.count(settings_old), raw.count(section_old)
            if (a, b, c) != (2, 1, 1):
                raise SystemExit("Audited SteamUI asset has unexpected gate counts; no files changed.")
            new = raw.replace(app_old, app_new).replace(settings_old, settings_new).replace(section_old, section_new)
        else:
            new, a = APP.subn(b"true", raw)
            new, b = SETTINGS.subn(rb"\g<1>true", new)
            new, c = SECTION.subn(rb"\g<1>true", new)
        if a or b or c:
            print("UI_CANDIDATE", str(rel), "app", a, "settings", b, "section", c)
            totals = [x + y for x, y in zip(totals, (a, b, c))]
            changes.append((path, raw, new))
    print("UI_ROOT_MATCH_COUNTS", *totals)
    return changes, totals

def audit_root(root):
    print("UI_AUDIT_ROOT", str(root))
    count = compressed = 0
    markers = (
        b"#AppProperties_CompatibilityPage",
        b"#AppProperties_CompatilibityForceTool",
        b"#AppProperties_Compat_SelectTool",
        b"Compatibility:{visible:",
        b"#Settings_SteamPlay_SteamPlay",
        b"compat_show_all_tools",
    )
    total = {m: 0 for m in markers}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            continue
        rel = path.relative_to(root)
        if any(part in ("localization", "libraries") for part in rel.parts):
            continue
        if not (path.name.endswith(".js") or path.name.endswith(".js.gz")):
            continue
        if path.stat().st_size > 64 * 1024 * 1024:
            continue
        count += 1
        raw = path.read_bytes()
        if raw.startswith(b"\x1f\x8b"):
            compressed += 1
            try:
                with gzip.open(path, "rb") as f:
                    raw = f.read(64 * 1024 * 1024 + 1)
            except OSError:
                continue
        if len(raw) > 64 * 1024 * 1024:
            continue
        hits = {m: raw.count(m) for m in markers}
        if not any(hits.values()):
            continue
        print("UI_ASSET", str(rel), "bytes", len(raw),
              "sha256", sha(raw), "gzip", path.name.endswith(".gz"))
        for marker, n in hits.items():
            total[marker] += n
            if not n:
                continue
            print("UI_MARKER", marker.decode(), "count", n)
            # Tiny bounded excerpts around public UI labels only, not whole files.
            # These reveal the platform predicate even when minified names change.
            for match in list(re.finditer(re.escape(marker), raw))[:3]:
                start = max(0, match.start() - 112)
                end = min(len(raw), match.end() + 80)
                snippet = raw[start:end].decode("utf-8", errors="replace")
                print("UI_GATE_CONTEXT", json.dumps(snippet, ensure_ascii=True))
    print("UI_ASSET_COUNTS", count, "gzip", compressed)
    print("UI_MARKER_TOTALS", json.dumps({m.decode(): v for m, v in total.items()}))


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
        if operation == "audit":
            audit_root(root)
        changes, totals = analyze(root)
        if totals[0] == 2 and totals[1] == 1 and totals[2] <= 1:
            candidates.append((root, changes))
    if operation == "audit":
        print("INTEL_UI_AUDIT_COMPLETE", "matching_roots", len(candidates))
        return
    if len(candidates) != 1:
        raise SystemExit("Expected exactly one SteamUI root with two app gates and one settings gate. No files changed.")
    root, changes = candidates[0]
    print("UI_VISIBILITY_ANCHORS_OK", len(changes))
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
