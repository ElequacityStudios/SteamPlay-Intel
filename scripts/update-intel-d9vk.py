#!/usr/bin/env python3
"""Update the existing local D9VK experiment without replacing its binaries.
Stop only an idle, owned Half-Life 2 prefix before installing a tested runner.
"""
import importlib.util
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parent
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module
bridge=load("bridge","install-intel-bridge.py")
prefixes=load("prefixes","prefix-manager.py")

def main():
    bridge.stopped()
    if prefixes.steam_running(): raise RuntimeError("Quit Steam before updating D9VK.")
    bridge.check_tool()
    runner=bridge.TOOL/"run.py"
    overlay=bridge.RUNTIME/"lib/renderers/d9vk-test"
    if not runner.is_file() or runner.is_symlink() or not (overlay/"source.json").is_file():
        raise RuntimeError("Local D9VK test is not installed.")
    for arch,machine in (("x86_64-windows",0x8664),("i386-windows",0x14c)):
        if bridge.machine(overlay/arch/"d3d9.dll")!=machine: raise RuntimeError("Unexpected D9VK DLL.")
    bridge.validate_runner(bridge.RUNNER)
    bridge.stopped()
    if prefixes.steam_running(): raise RuntimeError("Steam started while testing.")
    # No global process names or killall. This targets only owned app 220.
    for entry in prefixes.entries():
        if entry["appid"]!="220": continue
        data=Path(entry["id"])
        fd=os.open(data/".steamplay-intel-session.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Half-Life 2 still has an active launcher. Stop it and close the stuck Dock app first.")
            if prefixes.steam_running(): raise RuntimeError("Steam started.")
            env=dict(os.environ,WINEPREFIX=entry["path"],WINESERVER=str(bridge.RUNTIME/"bin/wineserver"))
            for k in ("SteamAppId","SteamGameId","STEAM_COMPAT_APP_ID","DYLD_INSERT_LIBRARIES"):
                env.pop(k,None)
            server=str(bridge.RUNTIME/"bin/wineserver")
            subprocess.run([server,"-k"],env=env,timeout=15,check=False)
            subprocess.run([server,"-w"],env=env,timeout=15,check=True)
            print("HL2_PREFIX_IDLE",flush=True)
        finally: os.close(fd)
    history=bridge.SUP/"runner-backups"
    history.mkdir(parents=True,exist_ok=True)
    backup=Path(tempfile.mkdtemp(prefix="d9vk-tune-",dir=history))/"run.py"
    shutil.copy2(runner,backup)
    bridge.atomic_copy(bridge.RUNNER,runner,0o644)
    print("INTEL_D9VK_TUNING_INSTALLED")

if __name__=="__main__":
    try: main()
    except (OSError,RuntimeError,subprocess.SubprocessError) as e:
        print("SteamPlay-Intel:",e,file=sys.stderr)
        sys.exit(1)
