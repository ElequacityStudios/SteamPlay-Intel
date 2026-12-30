#!/usr/bin/env python3
"""Deploy the corrected runner without recompiling or reinstalling Steam."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

root=Path(__file__).resolve().parent.parent
tool=Path.home()/"Library/Application Support/Steam/compatibilitytools.d/steamplay-intel-proton"
if subprocess.run(["/usr/bin/pgrep","-x","steam_osx"],stdout=subprocess.DEVNULL).returncode==0:
    raise SystemExit("Quit Steam and any games first.")
if tool.is_symlink() or not (tool/".steamplay-intel-registration-trial").is_file():
    raise SystemExit("Managed Intel tool not found.")
source=root/"intel/tool/run"
subprocess.run(["/bin/bash","-n",str(source)],check=True)
raw=source.read_bytes()
if b'"$$" > "$lock/pid"' not in raw or b"INTEL_BRIDGE_SHIM_LAUNCH" not in raw:
    raise SystemExit("Wrong runner source.")
target=tool/"run"
if target.is_symlink() or not target.is_file(): raise SystemExit("Unexpected installed runner.")
history=Path.home()/"Library/Application Support/SteamPlay-Intel/runner-backups"
history.mkdir(parents=True,exist_ok=True)
backup=Path(tempfile.mkdtemp(prefix="pid-fix.",dir=history))/"run"
shutil.copy2(target,backup)
fd,temp=tempfile.mkstemp(prefix=".run.",dir=tool)
try:
    with os.fdopen(fd,"wb") as f: f.write(raw)
    os.chmod(temp,0o755)
    os.replace(temp,target)
finally:
    if os.path.exists(temp): os.unlink(temp)
if target.read_bytes()!=raw: raise SystemExit("Runner verification failed.")
# Only clean the known malformed lock in a prefix we own. Stop that prefix's
# Wine server first, just as Repair does, and do not touch any game data.
base=tool.parent.parent/"steamapps/compatdata"
server=tool/"runtime/bin/wineserver"
if base.is_dir():
    for entry in base.iterdir():
        if not entry.name.isdigit() or entry.is_symlink() or not (entry/".steamplay-intel").is_file(): continue
        lock=entry/".steamplay-intel-launch"
        pid=lock/"pid"
        prefix=entry/"pfx"
        if lock.is_symlink() or pid.is_symlink() or not pid.is_file() or pid.read_text().strip()!="$": continue
        if prefix.is_symlink() or not prefix.is_dir(): continue
        env={k:v for k,v in os.environ.items() if k not in ("SteamAppId","SteamGameId","STEAM_COMPAT_APP_ID","DYLD_INSERT_LIBRARIES")}
        env["WINEPREFIX"]=str(prefix)
        env["WINEARCH"]="win64"
        subprocess.run([str(server),"-k"],env=env,check=True,timeout=15)
        pid.unlink()
        lock.rmdir()
        print("CLEARED_INVALID_LOCK",entry.name)
print("RUNNER_HOTFIX_INSTALLED",hashlib.sha256(raw).hexdigest())
