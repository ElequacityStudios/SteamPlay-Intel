#!/usr/bin/env python3
"""Developer packaging and verified installation of the prebuilt compatibility tool.

This intentionally excludes Valve's downloadable client DLLs and all user
prefixes. The native bridge installer fetches Valve packages separately.
A release build must contain the 32-bit loader which passed its local probe.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from release_deps import python_into, dxmt_into, metalvulkan_into

HOME = Path.home()
SUP = HOME / "Library/Application Support/SteamPlay-Intel"
TOOL = HOME / "Library/Application Support/Steam/compatibilitytools.d/steamplay-intel-proton"
ROOT = Path(__file__).resolve().parent.parent
MARKER = ".steamplay-intel-registration-trial"
LOADER = "runtime/lib/wine/i386-windows/ntdll.dll"
REQUIRED = (LOADER, "runtime/bin/wine", "runtime/bin/wineserver",
            "runtime/lib/wine/x86_64-windows/ntdll.dll",
            "runtime/lib/wine/x86_64-windows/lsteamclient.dll",
            "runtime/lib/wine/i386-windows/lsteamclient.dll",
            "runtime/lib/wine/x86_64-unix/lsteamclient.so",
            "bridge/steam.exe", "compatibilitytool.vdf", "toolmanifest.vdf", "run", "run.py", "python/bin/python3", MARKER)

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def inventory(root):
    root = root.resolve(strict=True)
    records = {}
    for directory, dirs, names in os.walk(root, followlinks=False):
        for name in sorted(dirs + names):
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            st = path.lstat()
            if stat.S_ISLNK(st.st_mode):
                target = os.readlink(path)
                if Path(target).is_absolute() or not path.resolve(strict=True).is_relative_to(root):
                    raise RuntimeError("Nonportable runtime symlink: " + rel)
                records[rel] = {"link":target}
            elif stat.S_ISREG(st.st_mode):
                records[rel] = {"sha256":digest(path),"mode":stat.S_IMODE(st.st_mode)}
            elif stat.S_ISDIR(st.st_mode):
                records[rel] = {"directory":True}
            else:
                raise RuntimeError("Unexpected runtime file type: " + rel)
    return records

def verify(root, manifest):
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError("Packaged runtime is not a directory.")
    record = json.loads(manifest.read_text())
    if record.get("format") != 1 or record.get("architecture") != "x86_64":
        raise RuntimeError("Unsupported runtime payload format.")
    if inventory(root) != record.get("files"):
        raise RuntimeError("Packaged runtime inventory/checksum mismatch.")
    if any(not (root / rel).is_file() for rel in REQUIRED):
        raise RuntimeError("Packaged runtime is incomplete.")
    if record.get("loader_sha256") != digest(root / LOADER):
        raise RuntimeError("Packaged loader was not the tested build.")
    for name in ("runtime/bin/wine","runtime/bin/wineserver"):
        if not os.access(root/name, os.X_OK):
            raise RuntimeError("Runtime executable is not executable: " + name)
    return record

def stopped():
    if subprocess.run(["/usr/bin/pgrep", "-x", "steam_osx"],stdout=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("Quit Steam and all games before replacing the compatibility tool.")

def package(resources):
    """Run on the build machine, after the real 32-bit probe succeeds."""
    stopped()
    if TOOL.is_symlink() or not (TOOL / MARKER).is_file():
        raise RuntimeError("Managed runtime not found.")
    record_path = SUP / "steamclient32-verified.json"
    if not record_path.is_file():
        raise RuntimeError("The real 32-bit Steamclient probe has not passed; refusing to package.")
    record = json.loads(record_path.read_text())
    if record.get("probe") != "INTEL_STEAMCLIENT32_REDIRECT_OK" or record.get("sha256") != digest(TOOL/LOADER):
        raise RuntimeError("Installed loader does not match the verified probe result.")
    destination = resources / "runtime-payload"
    manifest = resources / "runtime-payload.json"
    if destination.exists() or manifest.exists():
        raise RuntimeError("Use a fresh app build for packaging.")
    with tempfile.TemporaryDirectory(prefix=".runtime-payload-",dir=resources) as td:
        stage = Path(td)/"payload"
        stage.mkdir()
        shutil.copytree(TOOL/"runtime",stage/"runtime",symlinks=True)
        # Unverified local D9VK test binaries are never included in an app build.
        local_test=stage/"runtime/lib/renderers/d9vk-test"
        if local_test.exists(): shutil.rmtree(local_test)
        radv_test=stage/"runtime/lib/renderers/radv-test"
        if radv_test.exists(): shutil.rmtree(radv_test)
        (stage/"bridge").mkdir()
        shutil.copy2(TOOL/"bridge/steam.exe",stage/"bridge/steam.exe")
        for rel in ("compatibilitytool.vdf","toolmanifest.vdf",MARKER):
            shutil.copy2(TOOL/rel,stage/rel)
        shutil.copy2(ROOT/"intel/tool/run",stage/"run.py")
        shutil.copy2(ROOT/"intel/tool/run-wrapper.sh",stage/"run")
        (stage/"run").chmod(0o755)
        python_into(stage/"python")
        dxmt_into(stage/"runtime")
        metalvulkan_into(stage/"runtime")
        data = {"format":1,"architecture":"x86_64","loader_sha256":record["sha256"],
                "files":inventory(stage)}
        m = Path(td)/"runtime-payload.json"
        m.write_text(json.dumps(data,indent=2,sort_keys=True)+"\n")
        verify(stage,m)
        os.replace(stage,destination)
        os.replace(m,manifest)
    print("INTEL_PREBUILT_RUNTIME_PACKAGED",record["sha256"])

@contextlib.contextmanager
def install(resources):
    """Fresh install or update from a verified app payload, with rollback.

    No payload means this is an ordinary development build. The caller
    retains its existing development-tool restore logic in that case.
    """
    source=resources/"runtime-payload"
    manifest=resources/"runtime-payload.json"
    if not source.exists() and not manifest.exists():
        yield False
        return
    stopped()
    record=verify(source,manifest)
    if TOOL.is_symlink() or (TOOL.exists() and not (TOOL/MARKER).is_file()):
        raise RuntimeError("Refusing to overwrite an unmanaged compatibility tool.")
    SUP.mkdir(parents=True,exist_ok=True)
    TOOL.parent.mkdir(parents=True,exist_ok=True)
    history=SUP/"runtime-backups"
    history.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".runtime-install-",dir=SUP) as td:
        staged=Path(td)/"tool"
        shutil.copytree(source,staged,symlinks=True)
        verify(staged,manifest)
        # Local experimental overlays are not part of the signed payload.
        # Preserve only the explicitly named local directories from an owned
        # tool. Keep their source records and do not follow external links.
        if TOOL.is_dir():
            for leaf in ("d9vk-test","radv-test"):
                rel=Path("runtime/lib/renderers")/leaf
                local=TOOL/rel
                if not local.exists(): continue
                if local.is_symlink() or not local.is_dir() or not (local/"source.json").is_file():
                    raise RuntimeError("Unexpected local renderer layout: "+leaf)
                records=inventory(local)
                if any("link" in item for item in records.values()):
                    raise RuntimeError("Unexpected local renderer symlink: "+leaf)
                if (staged/rel).exists():
                    raise RuntimeError("Packaged runtime unexpectedly contains local renderer: "+leaf)
                shutil.copytree(local,staged/rel)
                if inventory(staged/rel)!=records:
                    raise RuntimeError("Local renderer copy mismatch: "+leaf)
                print("INTEL_LOCAL_RENDERER_PRESERVED",leaf)
        # Preserve the old tool outside Steam's compatibility scan directory.
        # Steam's game prefixes live elsewhere and are never copied/deleted.
        previous=None
        stopped()
        if TOOL.exists():
            previous=Path(tempfile.mkdtemp(prefix="previous-",dir=history))/"tool"
            os.replace(TOOL,previous)
        published=False
        try:
            os.replace(staged,TOOL)
            published=True
            yield True
        except BaseException:
            if published:
                os.replace(TOOL,Path(td)/"failed-tool")
            if previous is not None:
                os.replace(previous,TOOL)
            raise
        print("INTEL_PREBUILT_RUNTIME_INSTALLED",record["loader_sha256"])

if __name__=="__main__":
    if len(sys.argv)!=3 or sys.argv[1]!="package":
        raise SystemExit("Use: runtime-payload.py package /path/to/app/Contents/Resources")
    package(Path(sys.argv[2]))
