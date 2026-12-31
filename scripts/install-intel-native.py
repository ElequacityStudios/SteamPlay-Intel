#!/usr/bin/env python3
"""Install the already-built Intel backend into normal macOS Steam.

Only the Steam bootstrapper, active client executable, and bootstrapper's
LaunchServices metadata/signature are changed. All changed files are backed
up, and global macOS security policy stays intact. The optional repair-pin-client
operation temporarily inhibits Steam client updates, with a backed-up config.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import stat
import struct
import subprocess
import tempfile
from macho_intel import intel_slice

HOME = Path.home()
SUP = HOME / "Library/Application Support/SteamPlay-Intel"
STATE = SUP / "native-install"
BACKUP = STATE / "backup"
MANIFEST = STATE / "manifest.json"
SOURCE = Path(os.environ.get("STEAMPLAY_INTEL_BACKEND_SOURCE", str(SUP / "live-trial/libsteamplay-intel-live.dylib")))
LIB = STATE / "libsteamplay-intel-live.dylib"
LOG = SUP / "live-trial/trial.log"
APP = Path("/Applications/Steam.app")
STEAM = HOME / "Library/Application Support/Steam"
ACTIVE = STEAM / "Steam.AppBundle/Steam/Contents/MacOS/steam_osx"
PLIST = APP / "Contents/Info.plist"
BOOT = APP / "Contents/MacOS/steam_osx"
SEAL = APP / "Contents/_CodeSignature/CodeResources"
CFG = STEAM / "steam.cfg"
INNER_CFG = ACTIVE.parent / "steam.cfg"
UI = ACTIVE.parent / "steamui/chunk~5ad53110ba.js"
UI_STATE = SUP / "ui-visibility-trial"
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

def packaged_payload():
    """When called by the local SwiftUI app, require the exact packaged backend."""
    path = SOURCE.parent / "build-info.json"
    if not path.is_file():
        if os.environ.get("STEAMPLAY_INTEL_REQUIRE_BUILD_INFO") == "1":
            raise RuntimeError("Installer has no build information. Rebuild the app.")
        return None
    data = json.loads(path.read_text())
    revision = data.get("revision", "")
    if len(revision) != 40 or any(c not in "0123456789abcdef" for c in revision):
        raise RuntimeError("Invalid installer build revision.")
    if sha(SOURCE) != data.get("sha256"):
        raise RuntimeError("Packaged backend checksum mismatch.")
    if ("STEAMPLAY_INTEL_BUILD=" + revision).encode() not in SOURCE.read_bytes():
        raise RuntimeError("Packaged library does not contain the declared build revision.")
    return data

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

def restore(archive_changed=False):
    stopped()
    if not MANIFEST.is_file():
        print("No native installation record.")
        return
    info = json.loads(MANIFEST.read_text())
    # Validate all originals before changing any installed file.
    for item in info:
        if item["original"] is not None and sha(BACKUP / item["backup"]) != item["original"]:
            raise RuntimeError("Backup checksum mismatch; no files restored.")
    # Never mix old bootstrapper files with an externally updated bundle.
    for item in info:
        target = Path(item["path"])
        if target in (PLIST, BOOT, SEAL) and sha(target) not in (item["original"], item["patched"]):
            raise RuntimeError("Outer Steam bundle changed externally; backups preserved. No files restored.")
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
        print("Steam has externally changed some files. Newer files were not overwritten.")
        if not archive_changed:
            raise SystemExit(1)
    # Retain exact original backups, but allow a future installation.
    archived = Path(tempfile.mkdtemp(prefix=".native-restored.", dir=SUP))
    os.replace(STATE, archived / "native-install")
    print("INTEL_NATIVE_RESTORE_OK")

def verify_current_profile():
    """Require the actual x86_64 text fingerprints used by the compiled library."""
    expected = {
        0x934a6: "f4969c15615736b314048b0007ff9e8263293f6f8d2400cc7210c1337dd16033",
        0x93694: "609193ff0cc252c1a05da6cf79a5590bd359d0930efa89842e53fd1bc37bb820",
        0x93b60: "712d0749a394416768c9b2fc1d5a119c8cad09754afbd0ac1777e97b41a3234f",
        0x9323c: "0b5a35514f5b0c48d50ef776e2776ff0b813e3651808b4cb31be3e9745b96ff3",
        0xb65728: "764a7a6b323957809d674fb5bc94855a4791852bdb6b9661eb2186e976e7bd5e",
        0x94208: "bc60c6f1ac670a1147495f234a98ff2c6e26814ffc9c31ff047457a54b67b4e2",
        0x68257c: "791fe99172aa09f7632ce1949b05cf04c3ce7e404e7520d049dcc3fe37b8eeaa",
        0x681bb0: "7101e71752c57e7e4941a816d4d257270ff78c3b995f54623f2e6e3093acf81f",
        0x680564: "1c6af97c83b7851b9e6397689a273668126f7d505a419ead4f190e69d115dd08",
    }
    source = ACTIVE.parent / "steamclient.dylib"
    raw = intel_slice(source)
    magic, cpu, _, _, ncmds, size, _, _ = struct.unpack_from("<8I", raw)
    if magic != 0xfeedfacf or cpu != 0x01000007 or size + 32 > len(raw):
        raise RuntimeError("Unexpected Intel Mach-O.")
    pos = 32
    text = None
    for _ in range(ncmds):
        cmd, length = struct.unpack_from("<II", raw, pos)
        if length < 8 or pos + length > 32 + size:
            raise RuntimeError("Invalid Mach-O command.")
        if cmd == 0x19 and length >= 72:
            _, _, name, vm, _, off, filesize, _, _, _, _ = struct.unpack_from("<II16sQQQQIIII", raw, pos)
            if name.rstrip(b"\0") == b"__TEXT":
                text = (off, filesize)
        pos += length
    if text is None:
        raise RuntimeError("No text segment.")
    off, size = text
    for relative, digest in expected.items():
        if relative + 64 > size or off + relative + 64 > len(raw) or hashlib.sha256(raw[off+relative:off+relative+64]).hexdigest() != digest:
            raise RuntimeError("Steam client build changed. Regenerate Intel backend before installing; no new files changed.")
    print("INTEL_NATIVE_PROFILE_STILL_MATCHES")

def compatibility_ui_bytes(raw):
    """Match the same semantic gate sites across minifier renames.
    Require all four sites, one shared predicate, and the original getter.
    No unrestricted substitution of a minified identifier.
    """
    import re
    ident=rb"[A-Za-z_$][A-Za-z0-9_$]*"
    gate=rb"(?P<gate>"+ident+rb"\(\))"
    app=re.compile(gate+rb"&&"+ident+rb"\.push\(\{title:"+ident+
                   rb"\(\x60#AppProperties_CompatibilityPage\x60\),route:"+ident+
                   rb"\.AppProperties\.Compatibility\(\)")
    settings=re.compile(rb"Compatibility:\{visible:"+ident+rb"&&"+gate+
                        rb",title:"+ident+rb"\(\x60#Settings_Page_Compatibility\x60\)")
    section=re.compile(rb"function "+ident+rb"\("+ident+rb"\)\{return "+gate+
                       rb"\?\(0,"+ident+rb"\.jsxs\)\("+ident+
                       rb",\{label:"+ident+rb"\(\x60#Settings_SteamPlay_SteamPlay\x60\)")
    groups=[list(p.finditer(raw)) for p in (app,settings,section)]
    counts=tuple(map(len,groups))
    sites=[m for group in groups for m in group]
    if counts!=(2,1,1) or len({m.group("gate") for m in sites})!=1:
        print("INTEL_UI_GATE_COUNTS",*counts)
        raise RuntimeError("SteamUI compatibility layout changed; no new patch applied. Run scripts/intel-ui-visibility.py audit.")
    if raw.count(b"get is_invalid_os_type(){return this.most_available_per_client_data.is_invalid_os_type}")!=1:
        raise RuntimeError("SteamUI library getter changed; no new patch applied.")
    result=raw
    for m in sorted(sites,key=lambda m:m.start("gate"),reverse=True):
        a,b=m.span("gate")
        result=result[:a]+b"true"+result[b:]
    return result

def ui_repair_bytes():
    """Stage a fresh transformation of Valve's current, unmodified asset.
    The existing backend uses this one fixed chunk name. Fail closed if
    Valve moved it or changed the structure beyond the audited patterns.
    """
    raw=UI.read_bytes() if sha(UI) is not None else None
    if raw is None:
        raise RuntimeError("SteamUI asset moved; backend rebuild required.")
    # Only the historical standalone UI trial may have left its intermediate
    # patch on disk. Recognize it by checksum, not by heuristic unpatching.
    manifest=UI_STATE/"manifest.json"
    if manifest.is_file():
        for item in json.loads(manifest.read_text()):
            if Path(item["path"])!=UI: continue
            if hashlib.sha256(raw).hexdigest()==item["patched_sha"]:
                original=UI_STATE/item["backup"]
                if sha(original)!=item["original_sha"]:
                    raise RuntimeError("Historical UI backup checksum mismatch.")
                compatibility_ui_bytes(original.read_bytes())
                return None
    result=compatibility_ui_bytes(raw)
    print("INTEL_NATIVE_UI_CURRENT_ASSET_VERIFIED",UI.name,hashlib.sha256(raw).hexdigest())
    return result

def library_ui_bytes(raw):
    """Match NotProton's macOS OS-type getter override on the audited asset.
    This is a UI policy, not proof that each game runs. Keep other platform
    flags and game-launch checks unchanged."""
    anchor = b"get is_invalid_os_type(){return this.most_available_per_client_data.is_invalid_os_type}"
    replacement = b"get is_invalid_os_type(){return false}"
    if raw.count(anchor) != 1:
        raise RuntimeError("Unexpected library UI getter count.")
    patched = raw.replace(anchor, replacement, 1)
    # Preserve the old macOS reminder on uninstalled games when the unique
    # minified render expression is recognizable.
    pattern = rb"\b([A-Za-z_$][\w$]*)\.is_invalid_os_type&&\(0,([A-Za-z_$][\w$]*)\.jsx\)\(([A-Za-z_$][\w$]*),\{\}\)"
    import re
    matches = list(re.finditer(pattern, patched))
    if len(matches) == 1:
        m = matches[0]
        obj = m.group(1)
        prefix = b"!" + obj + b".local_per_client_data?.installed&&" + obj + b".most_available_per_client_data?.is_invalid_os_type"
        patched = patched[:m.start()] + prefix + m.group(0)[len(obj+b".is_invalid_os_type"):] + patched[m.end():]
        print("INTEL_LIBRARY_UI_REMINDER_PRESERVED")
    else:
        print("INTEL_LIBRARY_UI_REMINDER_PATTERN_COUNT",len(matches))
    print("INTEL_LIBRARY_UI_PATCH_STAGED")
    return patched

def staged_config(path):
    # Match NotProton UpdateBlock.swift: both outer and inner configuration.
    # Preserve unrelated settings; remove the previous experimental InhibitAll.
    original = path.read_bytes() if sha(path) is not None else b""
    keys = {b"bootstrapperinhibitupdateonlaunch", b"bootstrapperinhibitall"}
    lines = [line for line in original.splitlines(keepends=True)
             if line.split(b"=", 1)[0].strip().lower() not in keys]
    raw = b"".join(lines)
    if raw and not raw.endswith(b"\n"):
        raw += b"\n"
    return raw + b"BootStrapperInhibitUpdateOnLaunch=enable\n"

def repair(runtime_ui=False):
    stopped()
    verify_current_profile()
    if MANIFEST.is_file():
        restore(archive_changed=True)
    elif STATE.exists():
        raise RuntimeError("Incomplete native-install state; backups preserved.")
    prepared=ui_repair_bytes()
    if runtime_ui and prepared is not None: library_ui_bytes(prepared)
    install(pin=True, runtime_ui=runtime_ui)

def install(pin=False, runtime_ui=False):
    stopped()
    payload = packaged_payload()
    if pin:
        verify_current_profile()
        ui_bytes = ui_repair_bytes()
    if STATE.exists():
        raise RuntimeError("Native installation state already exists. Restore first.")
    if (SUP / "live-trial/canonical-signing-backup").exists():
        raise RuntimeError("Earlier temporary signing trial is still active; restore it first.")
    for path in (PLIST, BOOT, ACTIVE, SOURCE):
        if sha(path) is None:
            raise RuntimeError("Missing required file: " + str(path))
    for path in (BOOT, ACTIVE):
        intel_slice(path)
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
    if runtime_ui:
        env["STEAMPLAY_INTEL_RUNTIME_UI"] = "1"
        env["STEAMPLAY_INTEL_SESSION_UI"] = "1"
        env["STEAMPLAY_INTEL_STARTUP_HANDOFF"] = "1"
        env["STEAMPLAY_INTEL_STATE_DIR"] = str(STATE)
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
            if file == client or payload is None:
                run("/usr/bin/codesign", "-f", "-s", "-", "--options", "0", file)
            run("/usr/bin/codesign", "--verify", "--strict", file)
        if payload and sha(library) != payload["sha256"]:
            raise RuntimeError("Staging altered the packaged backend.")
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
        if pin:
            for i, target in enumerate((CFG, INNER_CFG)):
                cfg = tmp / ("steam.cfg.%d" % i)
                cfg.write_bytes(staged_config(target))
                if target.is_file():
                    os.chmod(cfg, stat.S_IMODE(target.stat().st_mode))
                changes.insert(i, (target, cfg))
            if runtime_ui:
                # Stage the known-good UI transformation for use only after the
                # native bootstrapper hands off. Keep the original in place
                # between sessions and before any update verification.
                if ui_bytes is None:
                    records=json.loads((UI_STATE/"manifest.json").read_text())
                    item=next(x for x in records if Path(x["path"])==UI)
                    original_ui=UI_STATE/item["backup"]
                    if sha(original_ui)!=item["original_sha"] or sha(UI)!=item["patched_sha"]:
                        raise RuntimeError("Historical UI trial changed during staging.")
                    atomic_copy(original_ui,UI)
                    ui_bytes=ui_repair_bytes()
                # Re-run against actual on-disk bytes before staging. The
                # transaction records both current hashes for the C handoff.
                if ui_bytes is None or compatibility_ui_bytes(UI.read_bytes())!=ui_bytes:
                    raise RuntimeError("SteamUI changed during staging.")
                staged_ui = tmp / UI.name
                staged_ui.write_bytes(library_ui_bytes(ui_bytes))
                os.chmod(staged_ui, stat.S_IMODE(UI.stat().st_mode))
                changes.append((UI, staged_ui))
            elif ui_bytes is not None:
                staged_ui = tmp / UI.name
                staged_ui.write_bytes(ui_bytes)
                os.chmod(staged_ui, stat.S_IMODE(UI.stat().st_mode))
                changes.append((UI, staged_ui))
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
            if payload:
                if sha(LIB) != payload["sha256"]:
                    raise RuntimeError("Installed backend checksum mismatch.")
                print("INTEL_NATIVE_DEPLOYED_BUILD", payload["revision"])
            if runtime_ui:
                active_record = next(item for item in info if item["path"] == str(ACTIVE))
                atomic_copy(BACKUP / active_record["backup"], STATE / "steam_osx.original")
                atomic_copy(client, STATE / "steam_osx.signed")
                (STATE / "client-handoff.txt").write_text(active_record["original"] + "\n" + active_record["patched"] + "\n")
                (STATE / "backend-mode").write_text("backend\n")
                (STATE / "ui-policy-version").write_text("3\n")
                ui_record = next(item for item in info if item["path"] == str(UI))
                atomic_copy(BACKUP / ui_record["backup"], STATE / "steamui.original")
                atomic_copy(staged_ui, STATE / "steamui.patched")
                (STATE / "ui-session.txt").write_text(ui_record["original"] + "\n" + ui_record["patched"] + "\n")
            stopped()
            if any(sha(Path(item["path"])) != item["original"] for item in info):
                raise RuntimeError("Steam files changed while staging.")
            for target, new in changes:
                # Leave Valve's client on disk until native bootstrap handoff.
                if runtime_ui and target in (ACTIVE, UI):
                    continue
                atomic_copy(new, target)
            run("/usr/bin/codesign", "--verify", "--strict", APP)
            # Verify active executable bytes by exact checksum rather than
            # recursing through Steam's nonstandard, unsigned cached web assets.
            if sha(ACTIVE) != next(item["original" if runtime_ui else "patched"] for item in info if item["path"] == str(ACTIVE)):
                raise RuntimeError("Active client verification failed.")
        except Exception:
            if MANIFEST.is_file():
                restore()
            raise
        refresh()
        print("INTEL_NATIVE_INSTALL_OK")
        print("Open normal Steam from Applications or the Dock. No separate launcher needed.")
        if pin:
            print("INTEL_NATIVE_CLIENT_UPDATE_PIN_ACTIVE")
            print("Steam client updates temporarily inhibited; restore to resume normal updates.")
            print("INTEL_NATIVE_DUAL_CONFIG_PIN_OK")
            print("Compatibility UI asset verified; session-scoped fallback:", runtime_ui)
            if runtime_ui:
                print("INTEL_NATIVE_STARTUP_HANDOFF_PREPARED")
                print("INTEL_NATIVE_SESSION_UI_PREPARED")
        else:
            print("Steam updates remain enabled and may replace modified files.")

def update_backend():
    """Update only our own dylib; retain the working Steam transaction and mode."""
    stopped()
    payload = packaged_payload()
    if not payload:
        raise RuntimeError("Use the rebuilt installer app to update the backend.")
    if not MANIFEST.is_file() or not LIB.is_file():
        raise RuntimeError("No existing native installation. Use Install integration.")
    verify_current_profile()
    with PLIST.open("rb") as f:
        env = plistlib.load(f).get("LSEnvironment", {})
    if env.get("DYLD_INSERT_LIBRARIES") != str(LIB) or env.get("STEAMPLAY_INTEL_SESSION_UI") != "1" or env.get("STEAMPLAY_INTEL_STATE_DIR") != str(STATE):
        raise RuntimeError("Native layout is not compatible with a backend-only update. Use Repair integration.")
    required = {PLIST, BOOT, SEAL, ACTIVE, CFG, INNER_CFG, UI}
    records = {Path(x["path"]): x for x in json.loads(MANIFEST.read_text())}
    if not required.issubset(records):
        raise RuntimeError("Incomplete installation manifest. Use Repair integration.")
    for target in required:
        item = records[target]
        valid = (item["original"], item["patched"]) if target in (ACTIVE, UI) else (item["patched"],)
        if sha(target) not in valid:
            raise RuntimeError("Steam files changed; use Repair integration.")
    for file in ("client-handoff.txt", "ui-session.txt", "backend-mode",
                 "steam_osx.original", "steam_osx.signed", "steamui.original", "steamui.patched"):
        if sha(STATE / file) is None:
            raise RuntimeError("Missing installation state: " + file)
    intel_slice(SOURCE)
    with tempfile.TemporaryDirectory(prefix=".backend-update.", dir=STATE) as td:
        staged = Path(td) / LIB.name
        atomic_copy(SOURCE, staged)
        run("/usr/bin/codesign", "--verify", "--strict", staged)
        if sha(staged) != payload["sha256"]:
            raise RuntimeError("Staged backend checksum mismatch.")
        stopped()
        if sha(LIB) != payload["sha256"]:
            history = STATE / "backend-backups"
            history.mkdir(exist_ok=True, mode=0o700)
            backup = Path(tempfile.mkdtemp(prefix="previous.", dir=history)) / LIB.name
            atomic_copy(LIB, backup)
            atomic_copy(staged, LIB)
            if sha(LIB) != payload["sha256"]:
                atomic_copy(backup, LIB)
                raise RuntimeError("Backend replacement checksum mismatch; previous library restored.")
    print("INTEL_NATIVE_DEPLOYED_BUILD", payload["revision"])
    print("INTEL_NATIVE_BACKEND_UPDATE_OK")
    print("Steam files, UI patch, update settings and native-hook mode were not changed.")

def set_backend_mode(enabled):
    stopped()
    if not MANIFEST.is_file():
        raise RuntimeError("Integration is not installed.")
    mode = STATE / "backend-mode"
    fd, filename = tempfile.mkstemp(prefix=".backend-mode.", dir=STATE)
    try:
        with os.fdopen(fd, "w") as f:
            f.write("backend\n" if enabled else "ui-only\n")
        os.replace(filename, mode)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)
    print("INTEL_NATIVE_BACKEND_MODE", "backend" if enabled else "ui-only")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("install", "repair-pin-client", "repair-upstream", "restore", "status", "ui-only", "enable-backend", "update-backend"))
    args = parser.parse_args()
    if args.operation == "install":
        install()
    elif args.operation == "repair-pin-client":
        repair()
    elif args.operation == "repair-upstream":
        repair(runtime_ui=True)
    elif args.operation == "restore":
        restore()
    elif args.operation == "update-backend":
        update_backend()
    elif args.operation in ("ui-only", "enable-backend"):
        set_backend_mode(args.operation == "enable-backend")
    else:
        if not MANIFEST.is_file():
            print("INTEL_NATIVE_NOT_INSTALLED")
            return
        mode_path = STATE / "backend-mode"
        print("INTEL_NATIVE_BACKEND_MODE", "backend" if mode_path.is_file() and mode_path.read_text() == "backend\n" else "ui-only")
        for config in (CFG, INNER_CFG):
            enabled = config.is_file() and any(line.strip() == "BootStrapperInhibitUpdateOnLaunch=enable" for line in config.read_text(errors="replace").splitlines())
            print("INTEL_NATIVE_UPDATE_CONFIG", "outer" if config == CFG else "inner", "enabled" if enabled else "absent")
        for directory in (BOOT.parent, ACTIVE.parent):
            for marker in (".crash", ".forceupdate"):
                print("INTEL_NATIVE_RELAUNCH_MARKER", "outer" if directory == BOOT.parent else "inner", marker, (directory / marker).exists())
        for item in json.loads(MANIFEST.read_text()):
            current = sha(Path(item["path"]))
            status = "patched" if current == item["patched"] else "original" if current == item["original"] else "changed"
            print("INTEL_NATIVE_FILE_STATUS", Path(item["path"]).name, status)

if __name__ == "__main__":
    main()
