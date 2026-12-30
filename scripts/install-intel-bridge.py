#!/usr/bin/env python3
"""Stage a Steamworks bridge into the existing, owned Intel tool.

Valve DLLs are downloaded locally from pinned official client packages.
No Wine rebuild, Windows Steam installation or native Steam binary changes.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile
from macho_intel import intel_slice

HOME = Path.home()
SUP = HOME / "Library/Application Support/SteamPlay-Intel"
TOOL = HOME / "Library/Application Support/Steam/compatibilitytools.d/steamplay-intel-proton"
RES = Path(__file__).resolve().parent
BRIDGE = TOOL / "bridge"
RUNTIME = TOOL / "runtime"
LEGACY = HOME / "Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS/legacycompat"
LEGACY_RECORD = SUP / "managed-legacycompat.json"
MANIFEST = RES / "valve-packages.manifest"
if not MANIFEST.is_file():
    MANIFEST = RES.parent / "notproton/app/Sources/NotProtonApp/Resources/valve-packages.manifest"
RUNNER = RES / "intel-run.sh"
if not RUNNER.is_file():
    RUNNER = RES.parent / "intel/tool/run"
WANTED = {
    "steamclient.dll": 0x14c,
    "steamclient64.dll": 0x8664,
    "tier0_s64.dll": 0x8664,
    "vstdlib_s64.dll": 0x8664,
    "legacycompat/Steam.dll": 0x14c,
    "legacycompat/SteamService.exe": (0x14c, 0x8664),
    "legacycompat/iscriptevaluator.exe": (0x14c, 0x8664),
    "legacycompat/steamclient.dll": 0x14c,
    "legacycompat/steamclient64.dll": 0x8664,
    "legacycompat/GameOverlayRenderer64.dll": 0x8664,
}
BUILT = {
    "bridge/steam.exe": 0x8664,
    "runtime/lib/wine/i386-windows/lsteamclient.dll": 0x14c,
    "runtime/lib/wine/x86_64-windows/lsteamclient.dll": 0x8664,
}
def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()
def machine(path):
    with path.open("rb") as f:
        if f.read(2) != b"MZ":
            raise RuntimeError("Not a PE file: " + path.name)
        f.seek(60)
        offset, = struct.unpack("<I", f.read(4))
        f.seek(offset)
        if f.read(4) != b"PE\0\0":
            raise RuntimeError("Invalid PE signature: " + path.name)
        return struct.unpack("<H", f.read(2))[0]
def check_tool():
    if TOOL.is_symlink() or not (TOOL / ".steamplay-intel-registration-trial").is_file():
        raise RuntimeError("Existing managed Intel Wine tool not found.")
    for rel, arch in BUILT.items():
        path = TOOL / rel
        if not path.is_file() or machine(path) != arch:
            raise RuntimeError("Missing or incompatible built component: " + rel)
    intel_slice(RUNTIME / "lib/wine/x86_64-unix/lsteamclient.so")
def stopped():
    if subprocess.run(["/usr/bin/pgrep", "-x", "steam_osx"], stdout=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("Quit Steam before updating the game runner.")
def atomic_copy(src, dst, mode=None):
    if dst.is_symlink() or dst.parent.is_symlink():
        raise RuntimeError("Refusing to overwrite a symbolic link: " + dst.name)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".intel-bridge.", dir=dst.parent)
    os.close(fd)
    try:
        shutil.copyfile(src, temp)
        os.chmod(temp, mode if mode is not None else stat.S_IMODE(src.stat().st_mode))
        os.replace(temp, dst)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
def load_manifest():
    bases, packages, files = [], {}, {}
    for line in MANIFEST.read_text().splitlines():
        p = line.split()
        if not p: continue
        if p[0] == "base": bases.append(p[1])
        elif p[0] == "package": packages[p[1]] = (p[2], p[3])
        elif p[0] == "file" and p[1] in WANTED:
            files[p[1]] = (p[2], p[3], p[4])
    if set(files) != set(WANTED):
        raise RuntimeError("Pinned Valve bridge manifest is incomplete.")
    return bases, packages, files
def legacy_entries():
    return {Path(rel).name: rel for rel in WANTED if rel.startswith("legacycompat/")}

def read_legacy_record():
    if not LEGACY_RECORD.exists():
        return {}
    if LEGACY_RECORD.is_symlink():
        raise RuntimeError("Unexpected legacycompat ownership record.")
    records = json.loads(LEGACY_RECORD.read_text())
    if not isinstance(records, dict) or not set(records).issubset(legacy_entries()):
        raise RuntimeError("Unexpected legacycompat ownership record.")
    if any(not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value) for value in records.values()):
        raise RuntimeError("Invalid legacycompat ownership checksum.")
    return records

def write_legacy_record(records):
    fd, filename = tempfile.mkstemp(prefix=".legacy-record.", dir=SUP)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(records, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(filename, LEGACY_RECORD)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)

def preflight_legacy(stage):
    if LEGACY.is_symlink():
        raise RuntimeError("Unexpected Steam legacycompat directory symlink.")
    records = read_legacy_record()
    for name, rel in legacy_entries().items():
        target = LEGACY / name
        if target.is_symlink():
            raise RuntimeError("Unexpected Steam legacycompat symlink: " + name)
        if target.exists():
            if not target.is_file() or digest(target) != digest(stage / rel):
                raise RuntimeError("Existing Steam legacycompat file differs; not overwriting: " + name)
    return records

def install_legacy(stage, records):
    """Steam invokes installscript evaluation by absolute host-side path.
    Add the official files alongside Steam's generated evaluator scripts;
    never overwrite an unrelated file or touch the VDFs."""
    stopped()
    LEGACY.mkdir(exist_ok=True)
    for name, rel in legacy_entries().items():
        target = LEGACY / name
        source = stage / rel
        expected = digest(source)
        if target.is_symlink():
            raise RuntimeError("Unexpected Steam legacycompat symlink: " + name)
        if target.exists():
            if not target.is_file() or digest(target) != expected:
                raise RuntimeError("Existing Steam legacycompat file differs: " + name)
            print("INTEL_LEGACYCOMPAT_PRESENT", name)
            continue
        records[name] = expected
        write_legacy_record(records)
        atomic_copy(source, target, 0o644)
        if digest(target) != expected:
            raise RuntimeError("Installed legacycompat checksum mismatch: " + name)
        print("INTEL_LEGACYCOMPAT_INSTALLED", name)
    print("INTEL_LEGACYCOMPAT_READY")

def remove_legacy():
    stopped()
    records = read_legacy_record()
    if LEGACY.is_symlink():
        raise RuntimeError("Unexpected Steam legacycompat directory symlink.")
    for name, expected in list(records.items()):
        target = LEGACY / name
        if target.is_symlink() or (target.exists() and (not target.is_file() or digest(target) != expected)):
            print("INTEL_LEGACYCOMPAT_PRESERVED_CHANGED", name)
            continue
        if target.is_file():
            target.unlink()
            print("INTEL_LEGACYCOMPAT_REMOVED", name)
        del records[name]
        write_legacy_record(records)
    # Keep the directory and Steam's generated evaluator scripts intact.

def validate_runner(path):
    import sys
    compile(path.read_bytes(), str(path), "exec")
    fixture = RES / "test-intel-runner.py"
    if not fixture.is_file():
        fixture = RES.parent / "tests/test-intel-runner.py"
    if not fixture.is_file():
        raise RuntimeError("Runner regression tests missing.")
    subprocess.run([sys.executable, str(fixture), str(path)], check=True, timeout=360)

def install():
    stopped()
    check_tool()
    bases, packages, files = load_manifest()
    cache = SUP / "valve-package-cache"
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".bridge-stage.", dir=SUP) as td:
        stage = Path(td)
        for id in sorted({p[0] for p in files.values()}):
            filename, want = packages[id]
            local = cache / filename
            if not local.is_file() or digest(local) != want:
                for base in bases:
                    part = stage / filename
                    print("Fetching verified Valve package:", id, flush=True)
                    r = subprocess.run(["/usr/bin/curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https", "--connect-timeout", "20", "--max-time", "300", "--output", str(part), base + "/" + filename])
                    if r.returncode == 0 and digest(part) == want:
                        os.replace(part, local)
                        break
                else:
                    raise RuntimeError("Could not obtain checksum-matching Valve package: " + id)
            with zipfile.ZipFile(local) as z:
                for rel, (pkg, inner, expected) in files.items():
                    if pkg != id: continue
                    target = stage / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(inner) as source, target.open("wb") as out:
                        shutil.copyfileobj(source, out)
                    allowed = WANTED[rel] if isinstance(WANTED[rel], tuple) else (WANTED[rel],)
                    if digest(target) != expected or machine(target) not in allowed:
                        raise RuntimeError("Valve DLL failed hash or architecture check: " + rel)
                    print("Verified", rel)
        stopped()
        records = preflight_legacy(stage)
        # Run the lifecycle regression suite before publishing anything.
        validate_runner(RUNNER)
        # Save old launcher, but keep the backup out of the scan directory.
        history = SUP / "runner-backups"
        history.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="previous.", dir=history))
        shutil.copy2(TOOL / "run", backup / "run")
        for rel in WANTED:
            atomic_copy(stage / rel, BRIDGE / rel)
        install_legacy(stage, records)
        if (TOOL / "python/bin/python3").is_file():
            wrapper = RES / "intel-run-wrapper.sh"
            if not wrapper.is_file():
                wrapper = RES.parent / "intel/tool/run-wrapper.sh"
            atomic_copy(RUNNER, TOOL / "run.py", 0o644)
            atomic_copy(wrapper, TOOL / "run", 0o755)
        else:
            atomic_copy(RUNNER, TOOL / "run", 0o755)
        print("INTEL_STEAMWORKS_BRIDGE_INSTALLED")
        print("Existing game prefixes are retained; bridge files are staged at launch.")

if __name__ == "__main__":
    install()
