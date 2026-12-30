#!/usr/bin/env python3
"""Read-only, bounded diagnostics for the latest Steam bootstrap session."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess

home = Path.home()
steam = home / "Library/Application Support/Steam"
sup = home / "Library/Application Support/SteamPlay-Intel"
active = steam / "Steam.AppBundle/Steam/Contents/MacOS"
state = sup / "native-install"
manifest = state / "manifest.json"
installed = manifest.stat().st_mtime if manifest.is_file() else 0
print("NATIVE_INSTALL_TIME", datetime.datetime.fromtimestamp(installed).isoformat() if installed else "unknown")

def recent(path):
    if not path.is_file():
        return False
    return path.stat().st_mtime >= installed

def digest(path):
    if not path.is_file():
        return "missing"
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

source = Path(os.environ.get("STEAMPLAY_INTEL_BACKEND_SOURCE", str(sup / "live-trial/libsteamplay-intel-live.dylib")))
packaged = source.parent / "build-info.json"
if packaged.is_file():
    try:
        info = json.loads(packaged.read_text())
        revision = info.get("revision", "")
        if re.fullmatch(r"[0-9a-f]{40}", revision):
            print("NATIVE_INSTALLER_BUILD", revision)
            expected = info.get("sha256")
            source_sha = digest(source)
            deployed_sha = digest(state / "libsteamplay-intel-live.dylib")
            print("NATIVE_PACKAGED_BACKEND_VALID", expected == source_sha)
            print("NATIVE_DEPLOYED_BACKEND_MATCH", expected == deployed_sha and expected == source_sha)
            print("NATIVE_PACKAGED_BACKEND_SHA256", source_sha)
            print("NATIVE_DEPLOYED_BACKEND_SHA256", deployed_sha)
    except (OSError, ValueError, TypeError):
        print("NATIVE_INSTALLER_BUILD_INVALID")
for label, path in (("bootstrap", Path("/Applications/Steam.app/Contents/MacOS/steam_osx")),
                    ("client", active / "steam_osx")):
    p = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", str(path)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    flags = re.search(r"flags=(0x[0-9a-fA-F]+)(?:\(([A-Za-z0-9_, -]*)\))?", p.stdout)
    print("NATIVE_DISK_SIGNATURE", label, flags.group(0) if flags else "unknown",
          "adhoc" if "Signature=adhoc" in p.stdout else "not-adhoc")

plist = Path("/Applications/Steam.app/Contents/Info.plist")
try:
    with plist.open("rb") as f:
        env = plistlib.load(f).get("LSEnvironment", {})
    wanted = str(state / "libsteamplay-intel-live.dylib")
    print("NATIVE_INSERT_DECLARED", env.get("DYLD_INSERT_LIBRARIES") == wanted)
    print("NATIVE_RUNTIME_UI_DECLARED", env.get("STEAMPLAY_INTEL_RUNTIME_UI") == "1")
    print("NATIVE_SESSION_UI_DECLARED", env.get("STEAMPLAY_INTEL_SESSION_UI") == "1")
except (OSError, ValueError, TypeError):
    print("NATIVE_INSERT_DECLARED unknown")

print("NATIVE_UI_ORIGINAL_ON_DISK",
      digest(active / "steamui/chunk~5ad53110ba.js") ==
      "507db07fded9662e992e7329aa06e4a1ae1a8d2f7c2b4ac98c5ee01831460e43")
ui_record = state / "ui-session.txt"
if ui_record.is_file():
    hashes = ui_record.read_text().splitlines()
    current = digest(active / "steamui/chunk~5ad53110ba.js")
    print("NATIVE_SESSION_UI_STATE", "patched" if len(hashes)==2 and current==hashes[1] else "original" if hashes and current==hashes[0] else "unknown")
running = subprocess.run(["/usr/bin/pgrep", "-x", "steam_osx"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
pids = {line.strip() for line in running.stdout.splitlines() if line.strip().isdigit()}
print("NATIVE_STEAM_RUNNING", bool(pids))
for label, cfg in (("outer", steam / "steam.cfg"), ("inner", active / "steam.cfg")):
    settings = []
    if cfg.is_file():
        for line in cfg.read_text(errors="replace").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == "BootStrapperInhibitUpdateOnLaunch":
                settings.append(value.strip().lower() == "enable")
    print("NATIVE_UPDATE_SETTING", label, "enabled" if settings and settings[-1] else "not-enabled",
          "count", len(settings))

log = sup / "live-trial/trial.log"
print("NATIVE_BACKEND_LOG_FRESH", recent(log))
if recent(log):
    with log.open("rb") as f:
        f.seek(max(0, log.stat().st_size - 1024*1024))
        raw = f.read().decode(errors="replace")
    # Only emit marker names, never full Steam log contents or account data.
    for marker in sorted(set(re.findall(r"INTEL_LIVE_[A-Z_]+", raw))):
        print("NATIVE_BACKEND_MARKER", marker)
    # Use the latest process, not previous successful/failed trials.
    lines = raw.splitlines()
    starts = [i for i,line in enumerate(lines) if "INTEL_LIVE_LIBRARY_LOADED" in line]
    if starts:
        session_pid = re.search(r"pid=(\d+)", lines[starts[-1]])
        print("NATIVE_CURRENT_SESSION_RUNNING", bool(session_pid and session_pid.group(1) in pids))
        current = lines[starts[-1]:]
        identity = re.search(r"STEAMPLAY_INTEL_BUILD=([0-9a-f]{40}|unversioned)", current[0])
        print("NATIVE_CURRENT_SESSION_BUILD", identity.group(1) if identity else "legacy-unidentified")
        for marker in sorted(set(re.findall(r"INTEL_LIVE_[A-Z_]+", "\n".join(current)))):
            print("NATIVE_CURRENT_SESSION", marker)
        # Report only app IDs and Boolean mapping/resolution state.
        for line in current:
            detail = re.search(r"(INTEL_LIVE_(?:GET_TOOLS_OK|SPECIFY_MAPPING_OK|SPECIFY_RESOLUTION|SPECIFY_READBACK_FAILED)) appid=(\d+)(?: selected=([01]))?(?: active=([01]))?", line)
            if detail:
                kind, appid, selected, active_flag = detail.groups()
                print("NATIVE_MAPPING_EVENT", kind, "appid=" + appid,
                      "selected=" + selected if selected is not None else "",
                      "active=" + active_flag if active_flag is not None else "")
        for line in current:
            detail = re.search(r"INTEL_LIVE_SPECIFY_APPID_DECODED appid=(\d+)", line)
            if detail:
                print("NATIVE_REQUEST_APPID", detail.group(1))
            detail = re.search(r"INTEL_LIVE_SPECIFY_NAME_DECODED layout=([1-3]) selected=([01])", line)
            if detail:
                print("NATIVE_REQUEST_STRING_LAYOUT", detail.group(1), "selected=" + detail.group(2))
            detail = re.search(r"INTEL_LIVE_SPECIFY_NAME_LAYOUT_INVALID tag=([0-7])", line)
            if detail:
                print("NATIVE_REQUEST_STRING_INVALID_TAG", detail.group(1))
        # Exact failure category (no path, address or raw Steam log).
        for line in current:
            if "webui:" in line:
                if "no" in line and "job factory" in line:
                    print("NATIVE_CURRENT_SESSION WEBUI_FACTORY_NOT_FOUND")
                elif "not walkable" in line:
                    print("NATIVE_CURRENT_SESSION WEBUI_ROUTE_TABLE_INVALID")
                elif "refused to serve" in line:
                    print("NATIVE_CURRENT_SESSION WEBUI_REGISTRATION_REJECTED")
                elif "route already exists before registration" in line:
                    print("NATIVE_CURRENT_SESSION WEBUI_ROUTE_ALREADY_PRESENT")
                elif "registration not found in native map" in line:
                    result = re.search(r"accepted=([01]) index=(-?\d+)", line)
                    print("NATIVE_CURRENT_SESSION WEBUI_REGISTRATION_NOT_FOUND", *(result.groups() if result else ()))
                elif "registered entry failed descriptor/constructor validation" in line:
                    print("NATIVE_CURRENT_SESSION WEBUI_REGISTERED_ENTRY_INVALID")
                elif "native route verified" in line:
                    print("NATIVE_CURRENT_SESSION WEBUI_NATIVE_ROUTE_VERIFIED")
                elif "do not build their own messages" in line:
                    print("NATIVE_CURRENT_SESSION WEBUI_MESSAGE_CONSTRUCTOR_INVALID")

patterns = {
    "startup": r"Startup - updater built",
    "unclean-shutdown": r"didn't shutdown cleanly|did not shut down cleanly",
    "check": r"Checking for (?:available )?updates?",
    "manifest-request": r"Downloading manifest",
    "download-skipped": r"Download skipped",
    "nothing-to-do": r"Nothing to do",
    "verifying": r"Verifying (?:installation|file sizes|all executable checksums)",
    "verification-complete": r"Verification complete",
    "verification-failure": r"verification failed|checksum mismatch|failed to verify|corrupt",
    "download-package": r"Downloading (?:package|update)|Download progress",
    "install-update": r"Installing (?:update|package)|Applying update|Extracting package",
    "bootstrapper-not-updated": r"Not updating bootstrapper",
    "relaunch": r"relaunch(?:ing|ed)|Restarting Steam",
    "update-inhibited": r"update.{0,50}(?:inhibit|disabled|blocked)|(?:inhibit|disabled|blocked).{0,50}update",
}
logs = [steam / "logs/bootstrap_log.txt", steam / "bootstrap_log.txt",
        active / "logs/bootstrap_log.txt", active / "bootstrap_log.txt"]
seen = set()
for p in logs:
    if not p.is_file() or p.resolve() in seen:
        continue
    seen.add(p.resolve())
    print("NATIVE_BOOTSTRAP_LOG", p.name, "fresh" if recent(p) else "stale")
    if not recent(p):
        continue
    with p.open("rb") as f:
        f.seek(max(0, p.stat().st_size - 1024*1024))
        raw = f.read().decode(errors="replace")
    lines = raw.splitlines()
    # Restrict to the latest startup, rather than reporting previous failed tests.
    starts = [i for i, line in enumerate(lines) if "Startup - updater built" in line]
    if starts:
        lines = lines[starts[-1]:]
    for line in lines[-500:]:
        found = [k for k, pattern in patterns.items() if re.search(pattern, line, re.I)]
        if not found:
            continue
        stamp = re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", line)
        print("NATIVE_BOOTSTRAP_EVENT", stamp.group(0) if stamp else "", ",".join(found))
        versions = re.search(r"version (\d{8,12}), installed version (\d{8,12})", line)
        if versions:
            print("NATIVE_BOOTSTRAP_VERSIONS", *versions.groups())
if not seen:
    print("NATIVE_BOOTSTRAP_LOG_NOT_FOUND")

# Report bounded bridge status without printing full Wine logs or user data.
tool = steam / "compatibilitytools.d/steamplay-intel-proton"
runner = tool / "run"
if runner.is_file():
    runner_text = ((tool / "run.py") if (tool / "run.py").is_file() else runner).read_text(errors="replace")
    print("NATIVE_RUNNER_STEAMWORKS_ENABLED", 'self.mark("SHIM_LAUNCH")' in runner_text or "INTEL_BRIDGE_SHIM_LAUNCH" in runner_text)
    print("NATIVE_RUNNER_INSTALLER_CONCURRENCY", 'self.kind == "progress"' in runner_text)
for rel in ("steam.exe", "steamclient.dll", "steamclient64.dll", "tier0_s64.dll", "vstdlib_s64.dll", "legacycompat/Steam.dll"):
    print("NATIVE_BRIDGE_FILE", rel, (tool / "bridge" / rel).is_file())
for name in ("Steam.dll", "SteamService.exe", "iscriptevaluator.exe", "steamclient.dll", "steamclient64.dll", "GameOverlayRenderer64.dll"):
    print("NATIVE_LEGACYCOMPAT_FILE", name, (active / "legacycompat" / name).is_file())
root = steam / "steamapps/compatdata"
logs = sorted(root.glob("*/steamplay-intel-run.log"), key=lambda p:p.stat().st_mtime, reverse=True) if root.is_dir() else []
for path in logs[:3]:
    if not path.parent.name.isdigit(): continue
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - 512*1024))
        data = f.read().decode(errors="replace")
    print("NATIVE_GAME_BRIDGE_LOG", path.parent.name)
    for line in data.splitlines():
        if re.fullmatch(r"INTEL_BRIDGE_[A-Z_]+(?:=\d+| [A-Za-z0-9_./-]+)?", line):
            print("NATIVE_GAME_BRIDGE_EVENT", line)
    for label, pattern in (
        ("shim-init-failed", r"steam_client_init failed|steam_client_init: no"),
        ("host-client-load-failed", r"unable to load native steamclient library"),
        ("missing-interface", r"unknown interface|missing interface|failed to create interface"),
        ("goldsrc-auth-failed", r"authentication interface"),
        ("dll-load-failed", r"err:module:import_dll"),
        ("unhandled-exception", r"Unhandled exception|unhandled page fault"),
        ("host-client-loaded", r"Loaded host steamclient"),
    ):
        if re.search(pattern,data,re.I): print("NATIVE_GAME_BRIDGE_RESULT", label)
