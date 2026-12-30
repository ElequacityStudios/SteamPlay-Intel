#!/usr/bin/env python3
"""Check stable GitHub releases and stage verified app updates.

An update is explicit: the app supplies its path and PID, this helper
downloads and validates the DMG, and a detached shell swaps app bundles
only after the old application exits. No GitHub token or developer tools.
"""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

REPO="ElequacityStudios/SteamPlay-Intel"
API="https://api.github.com/repos/"+REPO+"/releases/latest"
BUNDLE_ID="org.elequacity.steamplay-intel"
SUP=Path.home()/"Library/Application Support/SteamPlay-Intel"

def version_tuple(value):
    m=re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)",value)
    return tuple(map(int,m.groups())) if m else None

def fetch_release():
    # Use macOS curl's system trust store instead of the standalone
    # interpreter's potentially unconfigured CA bundle.
    with tempfile.TemporaryDirectory(prefix="intel-release-check-") as td:
        body=Path(td)/"release.json"
        status=subprocess.check_output(["/usr/bin/curl","--silent","--show-error",
            "--proto","=https","--connect-timeout","8","--max-time","20",
            "-H","User-Agent: SteamPlay-Intel-Updater",
            "-H","Accept: application/vnd.github+json",
            "--output",str(body),"--write-out","%{http_code}",API],text=True).strip()
        if status=="404": return None
        if status!="200": raise RuntimeError("GitHub release check returned HTTP "+status)
        return json.loads(body.read_text())

def latest(current):
    current_tuple=version_tuple(current)
    if current_tuple is None: raise RuntimeError("Unknown installed app version.")
    release=fetch_release()
    if release is None: return None
    v=version_tuple(release.get("tag_name",""))
    if release.get("draft") or release.get("prerelease") or v is None or v<=current_tuple: return None
    version=".".join(map(str,v))
    name="SteamPlay-Intel-"+version+"-intel.dmg"
    for asset in release.get("assets",[]):
        digest=asset.get("digest") or ""
        url=asset.get("browser_download_url","")
        if (asset.get("name")==name and re.fullmatch(r"sha256:[0-9a-f]{64}",digest)
            and url.startswith("https://github.com/"+REPO+"/releases/download/") and url.endswith("/"+name)):
            return {"version":version,"sha256":digest[7:],"url":url}
    return None

def stopped():
    for name in ("steam_osx","steam"):
        if subprocess.run(["/usr/bin/pgrep","-x",name],stdout=subprocess.DEVNULL).returncode==0:
            raise RuntimeError("Quit Steam and all games before updating.")

def metadata(app):
    with (app/"Contents/Info.plist").open("rb") as f: return plistlib.load(f)

def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return h.hexdigest()

SWAP=r'''#!/bin/bash
set -u
app="$1"
work="$2"
pid="$3"
old="$work/previous-app"
new="$work/new.app"
# Never terminate the running application ourselves.
for ((i=0;i<60;i++)); do
    if ! kill -0 "$pid" 2>/dev/null; then break; fi
    sleep 1
done
if kill -0 "$pid" 2>/dev/null; then
    echo "Update cancelled: original app is still running."
    exit 1
fi
if /usr/bin/pgrep -x steam_osx >/dev/null || /usr/bin/pgrep -x steam >/dev/null; then
    echo "Update cancelled: Steam started."
    /usr/bin/open -n "$app"
    exit 1
fi
if ! /bin/mv "$app" "$old"; then
    echo "Could not move original app; no replacement made."
    /usr/bin/open -n "$app"
    exit 1
fi
if ! /bin/mv "$new" "$app"; then
    /bin/mv "$old" "$app"
    /usr/bin/open -n "$app"
    exit 1
fi
if ! /usr/bin/open -n "$app" --args --apply-release-update; then
    /bin/mv "$app" "$new"
    /bin/mv "$old" "$app"
    /usr/bin/open -n "$app"
    exit 1
fi
echo "App replaced; integration update delegated to the new app."
# Keep the old bundle outside LaunchServices app discovery.
backup="$HOME/Library/Application Support/SteamPlay-Intel/app-update-backups"
mkdir -p "$backup"
if /bin/mv "$old" "$backup/$(basename "$work")-previous"; then
    /bin/rm -f "$work/swap.sh"
    rmdir "$work" 2>/dev/null || true
fi
'''

def prepare(current,app,pid,wanted):
    stopped()
    app=Path(app)
    if app.is_symlink() or app.suffix!=".app" or not app.is_dir():
        raise RuntimeError("Open the installed app, not an alias.")
    app=app.resolve()
    if not os.access(app.parent,os.W_OK) or str(app).startswith("/Volumes/"):
        raise RuntimeError("Copy the app to a writable Applications folder before updating.")
    old=metadata(app)
    if old.get("CFBundleIdentifier")!=BUNDLE_ID or old.get("CFBundleShortVersionString")!=current:
        raise RuntimeError("Unexpected application identity.")
    if not pid.isascii() or not pid.isdigit() or int(pid)<=1: raise RuntimeError("Invalid app PID.")
    release=latest(current)
    if not release or release["version"]!=wanted:
        raise RuntimeError("The release changed or is no longer available. Check for updates again.")
    SUP.mkdir(parents=True,exist_ok=True)
    work=Path(tempfile.mkdtemp(prefix=".steamplay-intel-update-",dir=app.parent))
    handed_off=False
    try:
        with tempfile.TemporaryDirectory(prefix="app-update-",dir=SUP) as td:
            root=Path(td)
            dmg=root/"update.dmg"
            mount=root/"mount"
            mount.mkdir()
            print("Downloading SteamPlay-Intel "+release["version"],flush=True)
            subprocess.run(["/usr/bin/curl","--fail","--location","--proto","=https",
                "--proto-redir","=https","--connect-timeout","20","--max-time","1800",
                "--silent","--show-error","--output",str(dmg),release["url"]],check=True)
            if digest(dmg)!=release["sha256"]: raise RuntimeError("Release DMG checksum mismatch.")
            subprocess.run(["/usr/bin/hdiutil","verify",str(dmg)],check=True)
            subprocess.run(["/usr/bin/hdiutil","attach","-readonly","-nobrowse","-mountpoint",str(mount),str(dmg)],check=True)
            try:
                source=mount/"SteamPlay-Intel.app"
                candidate=metadata(source)
                if (candidate.get("CFBundleIdentifier")!=BUNDLE_ID or
                    candidate.get("CFBundleShortVersionString")!=release["version"] or
                    candidate.get("CFBundleExecutable")!="SteamPlay-Intel" or
                    not (source/"Contents/Resources/runtime-payload.json").is_file() or
                    not (source/"Contents/Resources/runtime-payload/python/bin/python3").is_file()):
                    raise RuntimeError("Release app identity or runtime payload does not match.")
                subprocess.run(["/usr/bin/codesign","--verify","--strict",str(source)],check=True)
                subprocess.run(["/usr/bin/ditto",str(source),str(work/"new.app")],check=True)
                subprocess.run(["/usr/bin/codesign","--verify","--strict",str(work/"new.app")],check=True)
            finally:
                subprocess.run(["/usr/bin/hdiutil","detach",str(mount)],check=True)
        stopped()
        script=work/"swap.sh"
        script.write_text(SWAP)
        script.chmod(0o700)
        with (SUP/"app-update.log").open("a") as log:
            subprocess.Popen(["/bin/bash",str(script),str(app),str(work),pid],
                stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
        handed_off=True
        print("INTEL_APP_UPDATE_READY",flush=True)
    finally:
        if not handed_off: shutil.rmtree(work)

def main():
    if len(sys.argv)==3 and sys.argv[1]=="check":
        result=latest(sys.argv[2])
        print(json.dumps({"version":result["version"]} if result else {}))
    elif len(sys.argv)==6 and sys.argv[1]=="prepare":
        prepare(*sys.argv[2:])
    else:
        raise RuntimeError("Expected check or prepare.")
if __name__=="__main__":
    try: main()
    except Exception as exc:
        print("SteamPlay-Intel updater:",exc,file=sys.stderr)
        sys.exit(1)
