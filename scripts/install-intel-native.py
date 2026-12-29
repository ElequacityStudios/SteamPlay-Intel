#!/usr/bin/env python3
"""Install the already-built Intel backend into normal macOS Steam.

Only the Steam bootstrapper, active client executable, and bootstrapper's
LaunchServices metadata/signature are changed. All changed files are backed
up, and global macOS security policy and Steam update settings stay intact.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import subprocess
import tempfile

HOME = Path.home()
SUP = HOME / "Library/Application Support/SteamPlay-Intel"
STATE = SUP / "native-install"
BACKUP = STATE / "backup"
MANIFEST = STATE / "manifest.json"
SOURCE = SUP / "live-trial/libsteamplay-intel-live.dylib"
LIB = STATE / "libsteamplay-intel-live.dylib"
LOG = SUP / "live-trial/trial.log"
APP = Path("/Applications/Steam.app")
STEAM = HOME / "Library/Application Support/Steam"
ACTIVE = STEAM / "Steam.AppBundle/Steam/Contents/MacOS/steam_osx"
PLIST = APP / "Contents/Info.plist"
BOOT = APP / "Contents/MacOS/steam_osx"
SEAL = APP / "Contents/_CodeSignature/CodeResources"
LSREGISTER = Path("/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister")

def run(*args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)

def sha(path):
    if not path.exists():
        return None
    if not path.is_file() or path.is_symlink():
        raise RuntimeError("Not a regular file: " + str(path))
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def stopped():
    for name in ("steam_osx", "steam"):
        if subprocess.run(["/usr/bin/pgrep", "-x", name],
                          stdout=subprocess.DEVNULL).returncode == 0:
            raise RuntimeError("Completely quit Steam before installing or restoring.")

def atomic_copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix=".steamplay-intel.", dir=dst.parent)
    os.close(fd)
    try:
        # ditto preserves the original permissions and metadata in backups.
        run("/usr/bin/ditto", src, filename)
        if sha(Path(filename)) != sha(src):
            raise RuntimeError("Replacement checksum mismatch: " + str(dst))
        os.replace(filename, dst)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)

def refresh():
    if LSREGISTER.exists():
        subprocess.run([str(LSREGISTER), "-f", str(APP)], check=False)

def save_manifest(data):
    tmp = MANIFEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, MANIFEST)

def restore():
    stopped()
    if not MANIFEST.is_file():
        print("No native installation record.")
        return
    info = json.loads(MANIFEST.read_text())
    # Validate all originals before changing any installed file.
    for item in info:
        if item["original"] is not None and sha(BACKUP / item["backup"]) != item["original"]:
            raise RuntimeError("Backup checksum mismatch; no files restored.")
    conflicts = False
    for item in reversed(info):
        target = Path(item["path"])
        current = sha(target)
        if current == item["original"]:
            continue
        if current != item["patched"]:
            print("INTEL_NATIVE_RESTORE_SKIPPED_UPDATED", target.name)
            conflicts = True
            continue
        if item["original"] is None:
            target.unlink()
        else:
            atomic_copy(BACKUP / item["backup"], target)
        print("INTEL_NATIVE_RESTORED", target.name)
    refresh()
    if conflicts:
        print("Steam has externally changed some files. Backups retained; inspect before reinstalling.")
        raise SystemExit(1)
    # Retain exact original backups, but allow a future installation.
    archived = Path(tempfile.mkdtemp(prefix=".native-restored.", dir=SUP))
    os.replace(STATE, archived / "native-install")
    print("INTEL_NATIVE_RESTORE_OK")

def install():
    stopped()
    if STATE.exists():
        raise RuntimeError("Native installation state already exists. Restore first.")
    if (SUP / "live-trial/canonical-signing-backup").exists():
        raise RuntimeError("Earlier temporary signing trial is still active; restore it first.")
    for path in (PLIST, BOOT, ACTIVE, SOURCE):
        if sha(path) is None:
            raise RuntimeError("Missing required file: " + str(path))
    for path in (BOOT, ACTIVE):
        run("/usr/bin/lipo", path, "-verify_arch", "x86_64")
    if not (STEAM / "compatibilitytools.d/steamplay-intel-proton/compatibilitytool.vdf").is_file():
        raise RuntimeError("Compatibility tool manifest is not installed.")
    with PLIST.open("rb") as f:
        metadata = plistlib.load(f)
    env = metadata.get("LSEnvironment", {})
    if not isinstance(env, dict):
        raise RuntimeError("Unexpected LSEnvironment type.")
    if env.get("DYLD_INSERT_LIBRARIES"):
        raise RuntimeError("Steam already has a dylib injection configured; not overwriting it.")
    if metadata.get("CFBundleExecutable") != "steam_osx":
        raise RuntimeError("Unexpected Steam bootstrapper executable.")
    env = dict(env)
    env.update({
        "DYLD_INSERT_LIBRARIES": str(LIB),
        "STEAMPLAY_INTEL_LIVE_TRIAL": "1",
        "STEAMPLAY_INTEL_ACTIVE_EXE": str(ACTIVE),
        "STEAMPLAY_INTEL_TRIAL_LOG": str(LOG),
        "STEAM_EXTRA_COMPAT_TOOLS_PATHS": str(STEAM / "compatibilitytools.d"),
    })
    env.pop("STEAMPLAY_INTEL_PROBE_ONLY", None)
    metadata["LSEnvironment"] = env

    SUP.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".native-stage.", dir=SUP) as td:
        tmp = Path(td)
        app = tmp / "Steam.app"
        client = tmp / "steam_osx"
        library = tmp / "libsteamplay-intel-live.dylib"
        run("/usr/bin/ditto", "--norsrc", "--noextattr", APP, app)
        run("/usr/bin/xattr", "-cr", app)
        shutil.copy2(ACTIVE, client)
        shutil.copy2(SOURCE, library)
        for file in (client, library):
            run("/usr/bin/xattr", "-c", file)
            run("/usr/bin/codesign", "-f", "-s", "-", "--options", "0", file)
            run("/usr/bin/codesign", "--verify", "--strict", file)
        staged_plist = app / "Contents/Info.plist"
        with staged_plist.open("wb") as f:
            plistlib.dump(metadata, f, sort_keys=False)
        # Seal the actual outer bootstrapper bundle on the staging copy.
        # This is NOT a recursive --deep signing operation.
        run("/usr/bin/codesign", "-f", "-s", "-", "--options", "0", app)
        run("/usr/bin/codesign", "--verify", "--strict", app)
        staged_boot = app / "Contents/MacOS/steam_osx"
        staged_seal = app / "Contents/_CodeSignature/CodeResources"
        changes = [(PLIST, staged_plist), (BOOT, staged_boot),
                   (SEAL, staged_seal), (ACTIVE, client)]
        # Never change other bootstrapper files, even if codesign alters them.
        allowed = {str(p.relative_to(APP)) for p in (PLIST, BOOT, SEAL)}
        def files(root):
            return {str(p.relative_to(root)): p for p in root.rglob("*")
                    if p.is_file() and not p.is_symlink()}
        originals, staged = files(APP), files(app)
        for rel in set(originals) | set(staged):
            if rel in allowed:
                continue
            if rel not in originals or rel not in staged or sha(originals[rel]) != sha(staged[rel]):
                raise RuntimeError("Unexpected bootstrapper change: " + rel)
        for target, new in changes:
            if sha(new) is None:
                raise RuntimeError("Missing staged signing component: " + str(new))
            parent = target.parent
            while not parent.exists():
                parent = parent.parent
            if not os.access(parent, os.W_OK):
                raise RuntimeError("Runner account cannot modify " + str(parent) + "; no Steam files changed.")
        stopped()
        STATE.mkdir(mode=0o700)
        BACKUP.mkdir(mode=0o700)
        info = []
        # Backup and checksum every affected file before writing any file.
        try:
            for i, (target, new) in enumerate(changes):
                original = sha(target)
                backup = str(i)
                if original is not None:
                    run("/usr/bin/ditto", target, BACKUP / backup)
                    if sha(BACKUP / backup) != original:
                        raise RuntimeError("Backup checksum mismatch.")
                info.append({"path": str(target), "backup": backup,
                             "original": original, "patched": sha(new)})
            save_manifest(info)
            atomic_copy(library, LIB)
            stopped()
            if any(sha(Path(item["path"])) != item["original"] for item in info):
                raise RuntimeError("Steam files changed while staging.")
            for target, new in changes:
                atomic_copy(new, target)
            run("/usr/bin/codesign", "--verify", "--strict", APP)
            # Verify active executable bytes by exact checksum rather than
            # recursing through Steam's nonstandard, unsigned cached web assets.
            if sha(ACTIVE) != info[-1]["patched"]:
                raise RuntimeError("Active client verification failed.")
        except Exception:
            if MANIFEST.is_file():
                restore()
            raise
        refresh()
        print("INTEL_NATIVE_INSTALL_OK")
        print("Open normal Steam from Applications or the Dock. No separate launcher needed.")
        print("The installer keeps Steam updates enabled; updates may replace the modified executable.")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("install", "restore", "status"))
    args = parser.parse_args()
    if args.operation == "install":
        install()
    elif args.operation == "restore":
        restore()
    else:
        if not MANIFEST.is_file():
            print("INTEL_NATIVE_NOT_INSTALLED")
            return
        for item in json.loads(MANIFEST.read_text()):
            current = sha(Path(item["path"]))
            status = "patched" if current == item["patched"] else "original" if current == item["original"] else "changed"
            print("INTEL_NATIVE_FILE_STATUS", Path(item["path"]).name, status)

if __name__ == "__main__":
    main()
