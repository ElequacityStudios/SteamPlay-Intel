#!/usr/bin/env python3
"""Read-only launch and SteamUI audit. No raw account data or environment dumps."""
import datetime
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import time

home = Path.home()
steam = home / "Library/Application Support/Steam"
sup = home / "Library/Application Support/SteamPlay-Intel"
state = sup / "native-install"
assets = steam / "Steam.AppBundle/Steam/Contents/MacOS/steamui"
tool = steam / "compatibilitytools.d/steamplay-intel-proton"
appid = sys.argv[1] if len(sys.argv)>1 else "70"
if not appid.isdigit(): raise SystemExit("Expected numeric Steam app ID.")
prefix = steam / "steamapps/compatdata" / appid
def read_tail(p, cap=512*1024):
    if not p.is_file(): return ""
    with p.open("rb") as f:
        f.seek(max(0,p.stat().st_size-cap))
        return f.read().decode(errors="replace")
def stamp(p):
    return datetime.datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds") if p.is_file() else "missing"

print("LAUNCH_AUDIT_APPID", appid)
runner = tool / "run"
if runner.is_file():
    data = ((tool / "run.py") if (tool / "run.py").is_file() else runner).read_text(errors="replace")
    print("RUNNER_SHA256", hashlib.sha256(runner.read_bytes()).hexdigest())
    print("RUNNER_KERNEL_LOCKS", "fcntl.flock" in data)
    print("RUNNER_INSTALLER_PROGRESS", 'self.kind == "progress"' in data)
    print("RUNNER_STEAMWORKS", 'self.mark("SHIM_LAUNCH")' in data or "INTEL_BRIDGE_SHIM_LAUNCH" in data)
    print("RUNNER_INVOCATION_TRACE", "steamplay-intel-invocations.log" in data)
log = prefix / "steamplay-intel-run.log"
print("RUNNER_LOG_TIME", stamp(log))
for line in read_tail(log).splitlines():
    if re.fullmatch(r"INTEL_BRIDGE_[A-Z_]+(?:=\d+| [A-Za-z0-9_./-]+)?", line):
        print("RUNNER_EVENT", line)
    elif re.search(r"steam_client_init failed|unable to load native steamclient|authentication interface|err:module:import_dll|unhandled page fault",line,re.I):
        print("RUNNER_ERROR", "steam-init" if "steam_client_init" in line else "native-client" if "native steamclient" in line else "authentication" if "authentication" in line else "module-load" if "import_dll" in line else "page-fault")
trace = prefix / "steamplay-intel-invocations.log"
for line in read_tail(trace,8192).splitlines()[-8:]:
    if re.fullmatch(r"\d+ verb=(?:run|waitforexitandrun) pid=\d+", line): print("RUNNER_INVOCATION",line)
lock = prefix / ".steamplay-intel-launch/pid"
if lock.is_file():
    pid = lock.read_text().strip()
    if pid.isdigit():
        p = subprocess.run(["/bin/ps","-p",pid,"-o","comm="],capture_output=True,text=True)
        print("RUNNER_LOCK_PID",pid,"live" if p.returncode==0 and p.stdout.strip() else "dead")
    else: print("RUNNER_LOCK_INVALID")
else: print("RUNNER_LOCK_ABSENT")
# Filter process tracking messages to requested app; only emit event categories.
patterns = {"already-running":r"already running", "launch":r"launch|starting",
            "added":r"adding process|added process|process added",
            "removed":r"remov(?:ing|ed) process|process removed",
            "exited":r"exited|terminated|exit code", "running":r"running",
            "failed":r"failed|error", "compat":r"compatibility|compat tool"}
for name in ("gameprocess_log.txt","console_log.txt","compat_log.txt"):
    path=steam/"logs"/name
    print("STEAM_TRACKING_LOG",name,stamp(path))
    lines=read_tail(path).splitlines()
    matched=[]
    for line in lines:
        if not re.search(r"\b(?:app(?:id|ID|Id)?[ =:]+|AppID\s*)"+appid+r"\b",line,re.I):
            continue
        kinds=[k for k,p in patterns.items() if re.search(p,line,re.I)]
        if not kinds: continue
        timestamp=re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d",line)
        pid=re.search(r"\b(?:pid|process)\s*[=: ]\s*(\d{2,8})\b",line,re.I)
        matched.append((timestamp.group(0) if timestamp else "",",".join(kinds),pid.group(1) if pid else ""))
    for event in matched[-20:]: print("STEAM_TRACKING_EVENT",name,*event)
# Inspect the actual asset(s), not a guessed minified symbol. Print counts only.
anchor=b"get is_invalid_os_type(){return this.most_available_per_client_data.is_invalid_os_type}"
for p in (state/"steamui.original", state/"steamui.patched"):
    if p.is_file():
        raw=p.read_bytes()
        print("UI_STAGED_ASSET",p.name,"getter",raw.count(anchor),"policy",raw.count(b"this.local_per_client_data?.strCompatToolName"),"upstream",raw.count(b"get is_invalid_os_type(){return false}"))
for p in sorted(assets.rglob("*.js")):
    if p.is_symlink() or p.stat().st_size>32*1024*1024: continue
    raw=p.read_bytes()
    if b"is_invalid_os_type" in raw or b"#GameList_Entry_Invalid_OSType2" in raw:
        print("UI_ASSET",p.name,"getter",raw.count(anchor),"references",raw.count(b"is_invalid_os_type"),"warning",raw.count(b"#GameList_Entry_Invalid_OSType2"))

# Retain the actual diagnostic reason (the earlier audit only printed a
# small set of categories and missed other errors).
print("RUNNER_ERROR_DETAILS_BEGIN")
raw=read_tail(log,256*1024)
lines=raw.splitlines()
matches=[line for line in lines if re.search(r"\berr:|wine:|error|failed|cannot|could not|invalid|dyld|assert|exception|not found|SteamClient",line,re.I)]
# Keep the latest useful lines; don't emit an environment dump or log
# lines containing account/session credentials. Replace local home path.
for line in (matches[-45:] if matches else lines[-25:]):
    if re.search(r"token|password|authorization|cookie|sessionid|accountid|steamid|ticket",line,re.I): continue
    line=line.replace(str(home),"~")
    print(line[:700])
print("RUNNER_ERROR_DETAILS_END")
