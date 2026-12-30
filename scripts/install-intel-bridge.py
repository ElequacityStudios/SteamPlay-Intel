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

HOME = Path.home()
SUP = HOME / "Library/Application Support/SteamPlay-Intel"
TOOL = HOME / "Library/Application Support/Steam/compatibilitytools.d/steamplay-intel-proton"
RES = Path(__file__).resolve().parent
BRIDGE = TOOL / "bridge"
RUNTIME = TOOL / "runtime"
WANTED = {
    "steamclient.dll": 0x14c,
    "steamclient64.dll": 0x8664,
    "tier0_s64.dll": 0x8664,
    "vstdlib_s64.dll": 0x8664,
    "legacycompat/Steam.dll": 0x14c,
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
    subprocess.run(["/usr/bin/lipo", str(RUNTIME / "lib/wine/x86_64-unix/lsteamclient.so"), "-verify_arch", "x86_64"], check=True)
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
    for line in (RES / "valve-packages.manifest").read_text().splitlines():
        p = line.split()
        if not p: continue
        if p[0] == "base": bases.append(p[1])
        elif p[0] == "package": packages[p[1]] = (p[2], p[3])
        elif p[0] == "file" and p[1] in WANTED:
            files[p[1]] = (p[2], p[3], p[4])
    if set(files) != set(WANTED):
        raise RuntimeError("Pinned Valve bridge manifest is incomplete.")
    return bases, packages, files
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
                    if digest(target) != expected or machine(target) != WANTED[rel]:
                        raise RuntimeError("Valve DLL failed hash or architecture check: " + rel)
                    print("Verified", rel)
        stopped()
        # Save old launcher, but keep the backup out of the scan directory.
        history = SUP / "runner-backups"
        history.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="previous.", dir=history))
        shutil.copy2(TOOL / "run", backup / "run")
        for rel in WANTED:
            atomic_copy(stage / rel, BRIDGE / rel)
        atomic_copy(RES / "intel-run.sh", TOOL / "run", 0o755)
        print("INTEL_STEAMWORKS_BRIDGE_INSTALLED")
        print("Existing game prefixes are retained; bridge files are staged at launch.")

if __name__ == "__main__":
    install()
