#!/usr/bin/env python3
"""Local-only native RADV D3D12 experiment for the installed RDNA4 driver.
No kernel, EFI, driver, native Steam or existing renderer changes.
"""
import ctypes
import fcntl
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT=Path(__file__).resolve().parent
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module
bridge=load("bridge","install-intel-bridge.py")
prefixes=load("prefixes","prefix-manager.py")
deps=load("release_deps","release_deps.py")
BUNDLE=Path("/Library/GPUBundles/AMDRadeonRDNA4MTLDriver.bundle/Contents")
ICD=BUNDLE/"Resources/radeon_icd.json"
DRIVER=BUNDLE/"Frameworks/libvulkan_radeon.dylib"
PACKAGES=[
    ("https://github.com/doitsujin/dxvk/releases/download/v3.2.1/dxvk-3.2.1.tar.gz",
     "18798917339c189a6b310f7f72a52fb85bbffc3b2c947b7934b5d271e522405c",["dxgi.dll"]),
    ("https://github.com/HansKristian-Work/vkd3d-proton/releases/download/v3.2/vkd3d-proton-3.2.tar.zst",
     "48c7bec7ce0846d045d97998a66a9d1a34bc7643ef6dae75a3cb81e810d08d9b",["d3d12.dll","d3d12core.dll"]),
]
def stopped():
    bridge.stopped()
    if prefixes.steam_running(): raise RuntimeError("Quit Steam before installing the RADV test.")

def probe():
    if not ICD.is_file() or not DRIVER.is_file():
        raise RuntimeError("RDNA4 native RADV library/manifest not installed. Leave the kernel driver alone.")
    candidates=[Path("/opt/local/lib/libvulkan.1.dylib"),Path("/opt/local/lib/libvulkan.dylib")]
    loader=next((p.resolve() for p in candidates if p.is_file()),None)
    info=Path("/opt/local/bin/vulkaninfo")
    if loader is None or not info.is_file():
        raise RuntimeError("Install MacPorts vulkan-tools (sudo port install vulkan-tools), then rerun.")
    from macho_intel import intel_slice
    intel_slice(loader)
    intel_slice(DRIVER)
    # Check exported entry points Wine uses for direct driver loading.
    lib=ctypes.CDLL(str(loader))
    for symbol in ("vkGetInstanceProcAddr","vkGetDeviceProcAddr","vkCreateMetalSurfaceEXT"):
        if not getattr(lib,symbol,None): raise RuntimeError("Vulkan loader missing "+symbol)
    # vulkaninfo 1.4.363 dlopens a bare libvulkan.dylib / libvulkan.1.dylib
    # and otherwise checks /usr/local/lib, not MacPorts' /opt/local/lib.
    # The absolute ctypes load above passed, so give this child the exact
    # MacPorts search directory rather than installing global symlinks.
    env=dict(os.environ,VK_DRIVER_FILES=str(ICD),VK_ICD_FILENAMES=str(ICD),
             DYLD_LIBRARY_PATH="/opt/local/lib",
             DYLD_FALLBACK_LIBRARY_PATH="/opt/local/lib",
             VK_LOADER_DEBUG="error,warn,driver")
    env.pop("DYLD_INSERT_LIBRARIES",None)
    for k in ("VK_ADD_DRIVER_FILES","VK_LOADER_DRIVERS_SELECT","VK_LOADER_DRIVERS_DISABLE",
              "VK_INSTANCE_LAYERS","VK_LAYER_PATH","VK_ADD_LAYER_PATH"):
        env.pop(k,None)
    report=bridge.SUP/"radv-native-vulkaninfo.txt"
    bridge.SUP.mkdir(parents=True,exist_ok=True)
    with report.open("w") as out:
        p=subprocess.run([str(info)],env=env,stdout=out,stderr=subprocess.STDOUT,timeout=90)
    raw=report.read_text(errors="replace")
    for line in raw.splitlines():
        if re.search(r"^\s*(deviceName|driverName|apiVersion|robustBufferAccess2|nullDescriptor|sparseBinding|descriptorBuffer|descriptorHeap)\s*=",line):
            print(line.strip())
    if p.returncode:
        print("--- Vulkan loader diagnostic (last 30 lines) ---",flush=True)
        for line in raw.splitlines()[-30:]: print(line)
        raise RuntimeError("Native Vulkan probe failed (exit "+str(p.returncode)+"); see "+str(report))
    if not re.search(r"deviceName\s*=.*(?:Radeon|RADV|AMD)",raw,re.I):
        raise RuntimeError("Native Radeon device not detected.")
    for feature in ("robustBufferAccess2","nullDescriptor"):
        if not re.search(r"\b"+feature+r"\s*=\s*true\b",raw,re.I):
            raise RuntimeError("Native RADV lacks "+feature+"; no renderer installed.")
    if "VK_EXT_metal_surface" not in raw:
        raise RuntimeError("RADV window presentation extension missing.")
    print("INTEL_RADV_NATIVE_PROBE_OK",flush=True)
    return loader

def verified_download(url,sha):
    # Keep the original pinned digest. A different download route is only
    # a transport retry, never permission to trust a different binary.
    if not re.fullmatch(r"[0-9a-f]{64}",sha):
        raise RuntimeError("Invalid pinned SHA256 for "+url)
    name=url.rsplit("/",1)[1]
    if name!="vkd3d-proton-3.2.tar.zst":
        return deps.download(url,name,lambda p:bridge.digest(p)==sha)
    expected_size=5739576
    asset_api="https://api.github.com/repos/HansKristian-Work/vkd3d-proton/releases/assets/832664876"
    deps.CACHE.mkdir(parents=True,exist_ok=True)
    cached=deps.CACHE/name
    def valid(p):
        return p.is_file() and p.stat().st_size==expected_size and bridge.digest(p)==sha
    if valid(cached): return cached
    with tempfile.TemporaryDirectory(dir=deps.CACHE) as td:
        part=Path(td)/name
        for route,headers in ((url,[]),(url+"?download=1",[]),
                              (asset_api,["-H","Accept: application/octet-stream"])):
            part.unlink(missing_ok=True)
            result=subprocess.run(["/usr/bin/curl","-fL","--proto","=https","--proto-redir","=https",
                 "--connect-timeout","20","--max-time","120","-H","Cache-Control: no-cache",
                 *headers,"--output",str(part),route])
            if result.returncode or not part.is_file():
                print("VKD3D download route failed:",route,flush=True)
                continue
            if valid(part):
                os.replace(part,cached)
                print("VKD3D_SHA256_VERIFIED",flush=True)
                return cached
            print("VKD3D_DOWNLOAD_MISMATCH bytes="+str(part.stat().st_size)+
                  " actual="+bridge.digest(part)+" expected="+sha,flush=True)
    raise RuntimeError("VKD3D download could not be verified using any official route; nothing installed.")

def extract(archive,stage,names,temp):
    if archive.name.endswith(".zst"):
        zstd=shutil.which("zstd",path="/opt/local/bin:/usr/bin:/bin")
        if not zstd: raise RuntimeError("Install MacPorts zstd.")
        unpacked=temp/"vkd3d.tar"
        with unpacked.open("wb") as out:
            subprocess.run([zstd,"-dc",str(archive)],stdout=out,check=True)
        archive=unpacked
    with tarfile.open(archive,"r:*") as t:
        for name in names:
            members=[m for m in t.getmembers() if m.isfile() and tuple(PurePosixPath(m.name).parts[-2:]) in (("x64",name),("x86_64",name),("x86_64-windows",name))]
            if len(members)!=1 or not 0<members[0].size<128*1024*1024:
                raise RuntimeError("Unexpected upstream archive layout: "+name)
            dest=stage/"x86_64-windows"/name
            with t.extractfile(members[0]) as src,dest.open("wb") as dst:
                shutil.copyfileobj(src,dst)
            if bridge.machine(dest)!=0x8664: raise RuntimeError("Wrong PE architecture: "+name)

def update_runner(runner,target):
    # Reuse the already verified local renderer. No redownload or probe.
    if target.is_symlink() or not (target/"source.json").is_file():
        raise RuntimeError("Existing RADV test not installed.")
    record=json.loads((target/"source.json").read_text())
    if record.get("sources")!=[{"url":u,"sha256":s} for u,s,_ in PACKAGES]:
        raise RuntimeError("Unexpected RADV overlay version.")
    for _,_,names in PACKAGES:
        for name in names:
            dll=target/"x86_64-windows"/name
            if dll.is_symlink() or bridge.machine(dll)!=0x8664:
                raise RuntimeError("Invalid RADV DLL: "+name)
    bridge.validate_runner(bridge.RUNNER)
    locks=[]
    try:
        for e in prefixes.entries():
            fd=os.open(Path(e["id"])/".steamplay-intel-session.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
            locks.append(fd)
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        stopped()
        history=bridge.SUP/"runner-backups"
        history.mkdir(parents=True,exist_ok=True)
        backup=Path(tempfile.mkdtemp(prefix="radv-memory-",dir=history))/"run.py"
        shutil.copy2(runner,backup)
        bridge.atomic_copy(bridge.RUNNER,runner,0o644)
    finally:
        for fd in locks: os.close(fd)
    print("INTEL_RADV_MEMORY_PROFILE_INSTALLED")

def main():
    if sys.argv[1:] not in ([],["--update-runner"]): raise RuntimeError("Use no arguments or --update-runner.")
    stopped()
    bridge.check_tool()
    runner=bridge.TOOL/"run.py"
    if runner.is_symlink() or not runner.is_file(): raise RuntimeError("Packaged runner not found.")
    if sys.argv[1:]==["--update-runner"]:
        update_runner(runner,bridge.RUNTIME/"lib/renderers/radv-test")
        return
    loader=probe()
    root=bridge.RUNTIME/"lib/renderers"
    target=root/"radv-test"
    if root.is_symlink() or target.is_symlink(): raise RuntimeError("Unexpected renderer symlink.")
    if target.exists(): raise RuntimeError("Local RADV overlay already installed; not overwriting.")
    root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="radv-stage-",dir=root) as td:
        temp=Path(td)
        stage=temp/"overlay"
        (stage/"x86_64-windows").mkdir(parents=True)
        for url,sha,names in PACKAGES:
            archive=verified_download(url,sha)
            extract(archive,stage,names,temp)
        (stage/"source.json").write_text(json.dumps({"loader":str(loader),"icd":str(ICD),
              "sources":[{"url":u,"sha256":s} for u,s,_ in PACKAGES]},indent=2)+"\n")
        bridge.validate_runner(bridge.RUNNER)
        stopped()
        # Verify no game launcher is active for any owned prefix before
        # publishing a shared runner. No processes are killed here.
        locks=[]
        try:
            for e in prefixes.entries():
                fd=os.open(Path(e["id"])/".steamplay-intel-session.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
                locks.append(fd)
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            stopped()
            history=bridge.SUP/"runner-backups"
            history.mkdir(exist_ok=True)
            backup=Path(tempfile.mkdtemp(prefix="radv-",dir=history))/"run.py"
            shutil.copy2(runner,backup)
            os.replace(stage,target)
            try: bridge.atomic_copy(bridge.RUNNER,runner,0o644)
            except BaseException:
                shutil.rmtree(target)
                raise
        finally:
            for fd in locks: os.close(fd)
    print("INTEL_RADV_D3D12_TEST_INSTALLED")
    print("Subnautica 2 launch option: STEAMPLAY_INTEL_GRAPHICS=radv-vkd3d")
    print("Local only: app Repair/Update can replace this test.")

if __name__=="__main__":
    try: main()
    except (OSError,ValueError,RuntimeError,tarfile.TarError,subprocess.SubprocessError) as e:
        print("SteamPlay-Intel:",e,file=sys.stderr)
        sys.exit(1)
