#!/usr/bin/env python3
"""Three installer operations, using existing native/bridge transactions."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

RES = Path(__file__).resolve().parent
def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, RES / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
native = module("native", "install-intel-native.py")
bridge = module("bridge", "install-intel-bridge.py")
payload = module("payload", "runtime-payload.py")
tool = bridge.TOOL
archive = native.SUP / "removed-runner"
marker = ".steamplay-intel-registration-trial"

def cleanup_owned_prefixes():
    """Only stopped Steam and marked, numeric game prefixes. No save deletion."""
    native.stopped()
    server = tool / "runtime/bin/wineserver"
    root = native.STEAM / "steamapps/compatdata"
    if not server.is_file() or not root.is_dir():
        return
    for entry in root.iterdir():
        if not entry.name.isdigit() or entry.is_symlink() or not entry.is_dir():
            continue
        if not (entry / ".steamplay-intel").is_file():
            continue
        prefix = entry / "pfx"
        if prefix.is_symlink() or not prefix.is_dir():
            continue
        env = dict(os.environ)
        for key in ("SteamAppId", "SteamGameId", "STEAM_COMPAT_APP_ID", "DYLD_INSERT_LIBRARIES"):
            env.pop(key, None)
        env.update(WINEPREFIX=str(prefix), WINEARCH="win64")
        result = subprocess.run([str(server), "-k"], env=env, timeout=15)
        if result.returncode:
            print("INTEL_PREFIX_CLEANUP_WARNING", entry.name, result.returncode)
        lock = entry / ".steamplay-intel-launch"
        if lock.is_dir() and not lock.is_symlink():
            pidfile = lock / "pid"
            owner = pidfile.read_text().strip() if pidfile.is_file() and not pidfile.is_symlink() else ""
            if owner.isdigit():
                try:
                    os.kill(int(owner), 0)
                    print("INTEL_PREFIX_LOCK_OWNER_LIVE", entry.name)
                    continue
                except ProcessLookupError:
                    pass
                except PermissionError:
                    continue
            if pidfile.is_file() and not pidfile.is_symlink():
                pidfile.unlink()
            if not any(lock.iterdir()):
                lock.rmdir()
        print("INTEL_PREFIX_CLEANUP_COMPLETE", entry.name)

def restore_runner():
    if tool.exists():
        bridge.check_tool()
        return
    if tool.is_symlink():
        raise RuntimeError("Unexpected compatibility tool symlink.")
    if archive.is_dir() and (archive / marker).is_file() and not archive.is_symlink():
        tool.parent.mkdir(parents=True, exist_ok=True)
        os.replace(archive, tool)
        bridge.check_tool()
        return
    raise RuntimeError("The native Wine runtime is missing. This installer update requires the previously installed Intel runtime.")

def install_or_repair(repair):
    native.stopped()
    native.verify_current_profile()
    # Stop old prefix servers before replacing a runtime, not afterwards.
    if repair or (RES / "runtime-payload").is_dir():
        if tool.exists():
            cleanup_owned_prefixes()
    with payload.install(RES) as bundled:
        if not bundled:
            restore_runner()
        else:
            bridge.check_tool()
        # Fetch verified Valve files and the launcher before changing Steam.
        bridge.install()
        policy = native.STATE / "ui-policy-version"
        if repair or not native.MANIFEST.is_file() or not policy.is_file() or policy.read_text().strip() != "3":
            native.repair(runtime_ui=True)
        else:
            native.update_backend()
        native.set_backend_mode(True)
    print("INTEL_MANAGED_INSTALL_OK")

def remove():
    native.stopped()
    if tool.exists():
        bridge.check_tool()
        cleanup_owned_prefixes()
        if archive.exists() or archive.is_symlink():
            raise RuntimeError("A runner archive already exists; refusing to overwrite it.")
    native.restore()
    bridge.remove_legacy()
    if tool.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        os.replace(tool, archive)
    print("INTEL_MANAGED_REMOVE_OK")
    print("Game files, prefixes and reusable Wine runtime preserved.")

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("install-update", "repair", "remove"):
        raise SystemExit("Use install-update, repair or remove.")
    if sys.argv[1] == "remove":
        remove()
    else:
        install_or_repair(sys.argv[1] == "repair")
