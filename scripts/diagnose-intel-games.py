#!/usr/bin/env python3
"""Small, read-only report for current Steam eligibility and graphics failures."""
from pathlib import Path
import re
import sys
import importlib.util
HOME=Path.home()
SUP=HOME/"Library/Application Support/SteamPlay-Intel"
STEAM=HOME/"Library/Application Support/Steam"

def tail(path,limit=2*1024*1024):
    if not path.is_file(): return ""
    with path.open("rb") as f:
        f.seek(max(0,path.stat().st_size-limit))
        return f.read().decode(errors="replace")

def clean(line):
    if re.search(r"token|password|authorization|cookie|sessionid|accountid|steamid|ticket",line,re.I):
        return None
    return line.replace(str(HOME),"~")[:800]

def show(lines,limit):
    cleaned=[s for line in lines if (s:=clean(line))]
    for line in cleaned[-limit:]: print(line)

def main():
    raw=tail(SUP/"live-trial/trial.log")
    start=raw.rfind("INTEL_LIVE_LIBRARY_LOADED")
    if start>=0: raw=raw[start:]
    print("=== Current native Steam session ===")
    markers=[line for line in raw.splitlines() if re.search(
        r"INTEL_LIVE_(LIBRARY_LOADED|PROFILE|GATE|OSLIST|DEFAULT_WINDOWS|MANAGER|DISPATCH|STARTUP_MAPPING|STARTUP_REFRESH|SPECIFY_MAPPING|SPECIFY_RESOLUTION|GET_TOOLS_OK|.*FAILED|.*MISMATCH)",line)]
    show(markers,30)
    spec=importlib.util.spec_from_file_location("prefixes",Path(__file__).with_name("prefix-manager.py"))
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    libraries=module.libraries()
    for appid in sys.argv[1:] or ["220","1962700"]:
        if not appid.isascii() or not appid.isdigit(): raise SystemExit("Expected numeric app ID")
        print("\n=== Game",appid,"===")
        roots=[lib/"steamapps/compatdata"/appid for lib in libraries]
        found=[root for root in roots if (root/"steamplay-intel-run.log").is_file()]
        if not found: print("No managed launch log found."); continue
        root=max(found,key=lambda p:(p/"steamplay-intel-run.log").stat().st_mtime)
        raw=tail(root/"steamplay-intel-run.log",8*1024*1024)
        start=raw.rfind("INTEL_BRIDGE_LAUNCH_BEGIN game")
        if start>=0: raw=raw[start:]
        lines=raw.splitlines()
        show([line for line in lines if re.search(
            r"INTEL_BRIDGE_|metalvulkan:|dxvk:|vkd3d:|err:|unhandled|no suitable|feature level|shader model|Vulkan.*(failed|unsupported)|failed.*(device|instance|Vulkan)|loaded.*(d3d9|dxgi|d3d12|metalvulkan)\.dll",line,re.I)],55)
        cache=root/"graphics-cache"
        if cache.is_dir():
            for path in sorted(cache.rglob("*.log"),key=lambda p:p.stat().st_mtime,reverse=True)[:3]:
                print("---",path.name,"---")
                relevant=[line for line in tail(path,128*1024).splitlines() if re.search(
                    r"err|warn|fail|feature|device|adapter|Vulkan|driver|DXVK|VKD3D|MoltenVK|extension|unsupported",line,re.I)]
                show(relevant,22)
        if appid=="1962700":
            # Allocation traces are often much noisier than the actionable
            # errors. Include a small window preceding the last failure.
            print("--- Vulkan allocation failures ---")
            failures=[i for i,line in enumerate(lines) if re.search(
                r"VK_ERROR_OUT_OF|E_OUTOFMEMORY|0x8007000e|out of (?:device|host|video) memory|failed to allocate|memory allocation failed|vkAllocateMemory.*fail|device lost|VK_ERROR_DEVICE_LOST|vkCreate\w+.*fail",line,re.I)]
            if failures:
                i=failures[-1]
                show(lines[max(0,i-18):i+8],26)
            else: print("No allocation failure in retained runner log.")
            print("--- Native RADV reported memory heaps ---")
            info=tail(SUP/"radv-native-vulkaninfo.txt",16*1024*1024)
            show([line for line in info.splitlines() if re.search(
                r"^\s*(memoryHeaps\[\d+\]|memoryTypes\[\d+\]|size\s*=|heapIndex\s*=|heapBudget\s*=|heapUsage\s*=|propertyFlags\s*=|MEMORY_PROPERTY_HOST_VISIBLE_BIT|MEMORY_PROPERTY_DEVICE_LOCAL_BIT)",line)],36)
            print("--- Game log errors ---")
            logs=list((root/"pfx/drive_c/users").glob("*/AppData/Local/*/Saved/Logs/*.log"))
            logs=[p for p in logs if p.is_file()]
            for p in sorted(logs,key=lambda p:p.stat().st_mtime,reverse=True)[:2]:
                print(p.name)
                content=tail(p,512*1024)
                show([line for line in content.splitlines() if re.search(
                    r"out of video memory|out of memory|D3D12RHI|DXGI_ERROR|E_OUTOFMEMORY|0x8007000e|fatal error|device removed|allocation failed",line,re.I)],22)
if __name__=="__main__": main()
