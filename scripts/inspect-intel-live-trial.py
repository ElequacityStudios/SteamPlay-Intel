#!/usr/bin/env python3
"""Report only trial markers and recent Steam crash termination categories."""
import datetime
import json
import re
from pathlib import Path
from collections import Counter

home = Path.home()
log = home / "Library/Application Support/SteamPlay-Intel/live-trial/trial.log"
if log.is_file():
    data = log.read_text(errors="replace")
    for marker, count in sorted(Counter(re.findall(r"INTEL_LIVE_[A-Z_]+", data)).items()):
        print(marker, count)
    for flags in sorted(set(re.findall(r"INTEL_LIVE_CODESIGN_FLAGS=(0x[0-9a-fA-F]+)", data))):
        print("INTEL_LIVE_CODESIGN_FLAGS", flags)
    cutoff = log.stat().st_mtime - 180
else:
    print("No trial log")
    cutoff = datetime.datetime.now().timestamp() - 1800

reports = home / "Library/Logs/DiagnosticReports"
for p in sorted(reports.glob("*.ips"), key=lambda p:p.stat().st_mtime, reverse=True):
    if p.stat().st_mtime < cutoff:
        break
    if not p.name.lower().startswith(("steam_osx", "steam helper", "steamwebhelper", "steam-")):
        continue
    try:
        raw = p.read_text(errors="replace")
        try:
            d = json.loads(raw)
        except json.JSONDecodeError:
            d = json.loads(raw.split("\n",1)[1])
        term = d.get("termination", {})
        exc = d.get("exception", {})
        namespace = str(term.get("namespace", "UNKNOWN"))
        code = term.get("code", "UNKNOWN")
        kind = str(exc.get("type", "UNKNOWN"))
        if not re.fullmatch(r"[A-Za-z0-9_ -]{1,60}", namespace): namespace = "UNKNOWN"
        if not re.fullmatch(r"[A-Za-z0-9_ -]{1,60}", kind): kind = "UNKNOWN"
        if not isinstance(code, int): code = "UNKNOWN"
        print("INTEL_TRIAL_CRASH_CATEGORY", namespace, code, kind)
    except (OSError, ValueError, IndexError, TypeError):
        print("INTEL_TRIAL_CRASH_REPORT_UNPARSED")
