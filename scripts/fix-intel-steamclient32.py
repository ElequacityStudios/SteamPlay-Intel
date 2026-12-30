#!/usr/bin/env python3
"""Build only the corrected i386 PE ntdll and verify the actual Steam redirect.

Uses the existing MacPorts toolchain and previous build if available. If not,
prepare the same pinned source and configure an ntdll-only build. No GitHub
Actions, full Wine build, native Steam changes or game-prefix deletion.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
SUP = HOME / "Library/Application Support/SteamPlay-Intel"
TOOL = HOME / "Library/Application Support/Steam/compatibilitytools.d/steamplay-intel-proton"
RUNTIME = TOOL / "runtime"
LIVE = RUNTIME / "lib/wine/i386-windows/ntdll.dll"
RUNNER_WORKSPACE = HOME / "SteamPlay-Intel/actions-runner/_work/SteamPlay-Intel/SteamPlay-Intel"
TARGET = "dlls/ntdll/i386-windows/ntdll.dll"
OLD = "wm->ldr.Flags |= LDR_DONT_RESOLVE_REFS;\n            flags |= LDR_DONT_RESOLVE_REFS;"
NEW = "wm->ldr.Flags |= LDR_DONT_RESOLVE_REFS;\n            flags |= DONT_RESOLVE_DLL_REFERENCES;"
ENV = dict(os.environ)
ENV["PATH"] = "/opt/local/bin:/opt/local/sbin:/usr/local/opt/bison/bin:/usr/local/opt/flex/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:" + ENV.get("PATH", "")
ENV["MACOSX_DEPLOYMENT_TARGET"] = "14.0"
for k in ("DYLD_INSERT_LIBRARIES", "STEAM_DYLD_INSERT_LIBRARIES", "WINEPREFIX", "WINEDLLPATH", "WINEDLLPATH_PREPEND", "WINEDLLOVERRIDES", "WINELOADER", "WINESERVER", "PROTON_DISABLE_LSTEAMCLIENT", "WINESTEAMNOEXEC"):
    ENV.pop(k, None)

def run(args, cwd=None, env=ENV, **kw):
    return subprocess.run([str(a) for a in args], cwd=cwd, env=env, check=True, **kw)

def stopped():
    if subprocess.run(["/usr/bin/pgrep", "-x", "steam_osx"], stdout=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("Quit Steam and all games before replacing Wine's loader.")

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def pe_contract(p):
    """Compare architecture, export names/ordinals, and import DLL names."""
    b = p.read_bytes()
    if b[:2] != b"MZ": raise ValueError("Invalid DOS header")
    pe = struct.unpack_from("<I", b, 0x3c)[0]
    if b[pe:pe+4] != b"PE\0\0": raise ValueError("Invalid PE signature")
    machine, sections = struct.unpack_from("<HH", b, pe+4)
    opt_size, characteristics = struct.unpack_from("<HH", b, pe+20)
    opt = pe+24
    if machine != 0x14c or struct.unpack_from("<H",b,opt)[0] != 0x10b or not characteristics & 0x2000:
        raise ValueError("Expected an i386 PE DLL: " + p.name)
    if b"Wine builtin DLL" not in b[:512]: raise ValueError("Not a Wine builtin DLL")
    if opt_size < 112 or sections > 96: raise ValueError("Unexpected PE headers")
    ranges = []
    for i in range(sections):
        off = opt+opt_size+40*i
        vsize, va, rawsize, raw = struct.unpack_from("<IIII",b,off+8)
        ranges.append((va, max(vsize,rawsize), rawsize,raw))
    def loc(rva, size=1):
        for va, span, rawsize, raw in ranges:
            delta = rva-va
            if 0 <= delta and delta+size <= rawsize and raw+delta+size <= len(b):
                return raw+delta
        raise ValueError("Unmapped PE RVA")
    def cstr(rva):
        start = loc(rva)
        end = b.find(b"\0",start,min(len(b),start+4096))
        if end<0: raise ValueError("Unterminated PE name")
        return b[start:end].decode("ascii")
    er, es, ir, ins = struct.unpack_from("<IIII",b,opt+96)
    exp = loc(er,40)
    base, nfunc, nname, funcs, names, ords = struct.unpack_from("<IIIIII", b, exp+16)
    if nfunc>10000 or nname>10000: raise ValueError("Unexpected export count")
    named = []
    for i in range(nname):
        name_rva = struct.unpack_from("<I",b,loc(names+i*4,4))[0]
        ordinal = struct.unpack_from("<H",b,loc(ords+i*2,2))[0]
        if ordinal >= nfunc: raise ValueError("Invalid export ordinal")
        named.append((cstr(name_rva),base+ordinal))
    slots = []
    for i in range(nfunc):
        rva = struct.unpack_from("<I",b,loc(funcs+i*4,4))[0]
        slots.append((bool(rva), cstr(rva) if er<=rva<er+es else None))
    imports = []
    if ir:
        for i in range(512):
            fields = struct.unpack_from("<IIIII",b,loc(ir+i*20,20))
            if not any(fields): break
            imports.append(cstr(fields[3]).lower())
        else: raise ValueError("Unterminated import table")
    return (machine, base, tuple(sorted(named)), tuple(slots), tuple(sorted(imports)))

def source_and_build():
    for workspace in (ROOT, RUNNER_WORKSPACE):
        src = workspace/"src/wine"
        build = workspace/"build/wine-x86_64"
        loader = src/"dlls/ntdll/loader.c"
        if loader.is_file() and (build/"Makefile").is_file() and (build/"config.status").is_file():
            text = loader.read_text()
            if text.count(OLD)+text.count(NEW)==1 and "unix_steamclient_setup_trampolines" in text:
                # The build must refer to this actual source tree.
                if str(src) in (build/"config.status").read_text(errors="replace") or str(src) in (build/"Makefile").read_text(errors="replace"):
                    print("Reusing the existing configured Wine build:",build,flush=True)
                    return src,build
    src = ROOT/"src/wine"
    if not src.exists():
        # Reuse the already-downloaded pinned source archive if it survived
        # earlier local runner cleanup; prepare-wine-src checks its SHA-256.
        cache = ROOT/"downloads"
        archive = "crossover-sources-26.3.0.tar.gz"
        saved = RUNNER_WORKSPACE/"downloads"/archive
        if saved.is_file() and not (cache/archive).exists():
            cache.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(saved,cache/archive)
        run(["/bin/bash",ROOT/"scripts/prepare-wine-src.sh"])
    loader = src/"dlls/ntdll/loader.c"
    if not loader.is_file() or "unix_steamclient_setup_trampolines" not in loader.read_text():
        raise RuntimeError("Pinned patched Wine sources are not available.")
    build = ROOT/"build/ntdll32-hotfix"
    build.mkdir(parents=True,exist_ok=True)
    if not (build/"Makefile").is_file():
        print("Configuring a targeted PE-only build (no optional native libraries needed).",flush=True)
        args = [src/"configure", "--host=x86_64-apple-darwin", "--build=x86_64-apple-darwin",
                "--enable-archs=i386,x86_64", "--with-mingw", "--disable-tests",
                "--without-freetype", "--without-x", "--without-wayland", "--without-alsa",
                "--without-coreaudio", "--without-cups", "--without-dbus", "--without-fontconfig",
                "--without-gnutls", "--without-gstreamer", "--without-ffmpeg", "--without-vulkan",
                "--without-sdl", "--without-opencl", "--without-krb5", "--without-pulse",
                "CC=clang -arch x86_64", "CXX=clang++ -arch x86_64", "OBJC=clang -arch x86_64",
                "i386_CC=i686-w64-mingw32-gcc", "x86_64_CC=x86_64-w64-mingw32-gcc",
                "CFLAGS=-O2 -g0", "CROSSCFLAGS=-O2 -g0"]
        run(args,cwd=build)
    return src,build

def atomic_copy(src,dst):
    if dst.is_symlink(): raise RuntimeError("Unexpected destination symlink.")
    fd,name=tempfile.mkstemp(prefix=".ntdll32-",dir=dst.parent)
    os.close(fd)
    try:
        shutil.copy2(src,name)
        os.replace(name,dst)
    finally:
        if os.path.exists(name): os.unlink(name)

def probe(report):
    # The installed runner creates and stages an isolated prefix; do not
    # touch Half-Life or any existing game prefix. No auth call is necessary.
    compiler = shutil.which("i686-w64-mingw32-gcc",path=ENV["PATH"])
    if not compiler: raise RuntimeError("MacPorts i686-w64-mingw32-gcc missing.")
    with tempfile.TemporaryDirectory(prefix="steamclient32-probe-",dir=SUP) as td:
        root=Path(td)
        exe=root/"probe.exe"
        run([compiler,ROOT/"tests/intel-steamclient32.c","-O2","-o",exe])
        data=root/"12345"
        # Test the current checkout's prefix bootstrap, not the previously
        # installed runner. Only the scratch tool view is created here.
        probe_tool=root/"tool"
        probe_tool.mkdir()
        shutil.copy2(ROOT/"intel/tool/run",probe_tool/"run")
        (probe_tool/"runtime").symlink_to(RUNTIME,target_is_directory=True)
        (probe_tool/"bridge").symlink_to(TOOL/"bridge",target_is_directory=True)
        env=dict(ENV,STEAM_COMPAT_DATA_PATH=str(data),STEAM_COMPAT_APP_ID="12345",
                 WINESTEAMNOEXEC="0", PROTON_DISABLE_LSTEAMCLIENT="0",
                 WINEDLLOVERRIDES="mscoree,mshtml=",
                 WINEDEBUG="err+all,fixme-all,+steamclient,+loaddll")
        try:
            result = subprocess.run([sys.executable,str(probe_tool/"run"),"runinprefix",str(exe)],
                       env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=780)
            log=data/"steamplay-intel-run.log"
            log_text=log.read_text(errors="replace") if log.is_file() else ""
            report.write_text("PROBE_EXIT=" + str(result.returncode) + "\n"
                              + result.stdout + "\n--- Wine log ---\n" + log_text)
            print("PROBE_EXIT",result.returncode)
            print(result.stdout,end="")
            if result.returncode or "INTEL_STEAMCLIENT32_REDIRECT_OK" not in result.stdout:
                import re
                selected=[line for line in log_text.splitlines()
                          if re.search(r"INTEL_BRIDGE_|err:|trace:steamclient:|probe\.exe", line, re.I)]
                print("\n".join(selected[-50:]))
                print("PROBE_REPORT",report)
                raise RuntimeError("Real 32-bit Steamclient redirect test failed.")
        finally:
            prefix=data/"pfx"
            if prefix.is_dir():
                subprocess.run([str(RUNTIME/"bin/wineserver"),"-k"],env=dict(ENV,WINEPREFIX=str(prefix)),
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)

def main():
    stopped()
    if TOOL.is_symlink() or not (TOOL/".steamplay-intel-registration-trial").is_file() or not LIVE.is_file():
        raise RuntimeError("Managed Intel Wine runtime not found.")
    # Verify the currently installed runner supports isolated utility calls.
    if 'self.kind == "utility"' not in (TOOL/"run").read_text():
        raise RuntimeError("Install the current Steamworks runner first.")
    if not shutil.which("i686-w64-mingw32-gcc",path=ENV["PATH"]):
        raise RuntimeError("The original MacPorts MinGW compiler is missing.")
    original_contract=pe_contract(LIVE)
    original_hash=digest(LIVE)
    src,build=source_and_build()
    loader=src/"dlls/ntdll/loader.c"
    text=loader.read_text()
    if text.count(OLD)==1 and text.count(NEW)==0:
        loader.write_text(text.replace(OLD,NEW,1))
    elif text.count(NEW)!=1 or OLD in text:
        raise RuntimeError("Unexpected ntdll source; refusing to guess.")
    print("Building only",TARGET,flush=True)
    jobs=subprocess.check_output(["/usr/sbin/sysctl","-n","hw.ncpu"],text=True).strip()
    new=build/TARGET
    # Make performs an incremental dependency check and reuses the already
    # compiled DLL when no sources have changed.
    run(["/usr/bin/make","-j"+jobs,TARGET],cwd=build)
    if pe_contract(new)!=original_contract:
        raise RuntimeError("New ntdll export/import ABI differs from installed runtime; no replacement.")
    stopped()
    if digest(LIVE)!=original_hash:
        raise RuntimeError("Installed runtime changed during compilation.")
    SUP.mkdir(parents=True,exist_ok=True)
    history=SUP/"ntdll32-backups"
    history.mkdir(exist_ok=True)
    backup=Path(tempfile.mkdtemp(prefix="previous-",dir=history))/"ntdll.dll"
    shutil.copy2(LIVE,backup)
    atomic_copy(new,LIVE)
    try:
        probe(SUP/"steamclient32-probe.log")
    except BaseException:
        atomic_copy(backup,LIVE)
        print("Restored previous ntdll; existing prefixes unchanged.",file=sys.stderr)
        raise
    # A packaging build may only use the exact DLL that passed the probe.
    record = SUP / "steamclient32-verified.json"
    temp = record.with_suffix(".tmp")
    temp.write_text(json.dumps({"sha256":digest(LIVE),"probe":"INTEL_STEAMCLIENT32_REDIRECT_OK"},indent=2)+"\n")
    os.replace(temp,record)
    print("INTEL_STEAMCLIENT32_HOTFIX_INSTALLED",digest(LIVE))
    print("Native Steam and existing game prefixes were not modified.")
if __name__=="__main__":
    main()
