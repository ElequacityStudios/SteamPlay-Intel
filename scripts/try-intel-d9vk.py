#!/usr/bin/env python3
"""Developer-only opt-in for the archived D9VK macOS release.
No app rebuild, Wine recompilation, prefix modifications or native Steam edits.
The upstream release predates GitHub asset digests: record its hash locally,
but do not claim independent checksum verification or redistribute it.
"""
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile

spec=importlib.util.spec_from_file_location("bridge",Path(__file__).with_name("install-intel-bridge.py"))
bridge=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
TAG="v1.10.3-20250511"
NAME="d9vk-macOS-async-"+TAG+".tar.gz"
URL="https://github.com/Sikarugir-App/d9vk/releases/download/"+TAG+"/"+NAME

def main():
    if sys.argv[1:]!=["--accept-unverified-upstream-asset"]:
        raise SystemExit("Local experimental binary; upstream published no SHA256. To opt in: python3 scripts/try-intel-d9vk.py --accept-unverified-upstream-asset")
    bridge.stopped()
    bridge.check_tool()
    runner=bridge.TOOL/"run.py"
    if not runner.is_file() or runner.is_symlink() or not (bridge.TOOL/"python/bin/python3").is_file():
        raise RuntimeError("Expected the installed packaged Python runner.")
    if not (bridge.RUNTIME/"lib/wine/x86_64-unix/metalvulkan.so").is_file():
        raise RuntimeError("Install the existing MetalVulkan-enabled build first.")
    root=bridge.RUNTIME/"lib/renderers"
    target=root/"d9vk-test"
    if root.is_symlink() or target.is_symlink():
        raise RuntimeError("Unexpected renderer symlink.")
    if target.exists():
        raise RuntimeError("D9VK test overlay already exists. Do not overwrite it automatically.")
    bridge.SUP.mkdir(parents=True,exist_ok=True)
    root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="d9vk-stage-",dir=root) as td:
        temp=Path(td)
        archive=temp/NAME
        subprocess.run(["/usr/bin/curl","-fL","--proto","=https","--proto-redir","=https",
                        "--connect-timeout","20","--max-time","300","--output",str(archive),URL],check=True)
        sha=bridge.digest(archive)
        print("D9VK_LOCAL_ARCHIVE_SHA256",sha,flush=True)
        stage=temp/"overlay"
        stage.mkdir()
        with tarfile.open(archive,"r:gz") as tar:
            members=tar.getmembers()
            for arch,folder,machine in (("x86_64-windows","x64",0x8664),("i386-windows","x32",0x14c)):
                chosen=[m for m in members if m.isfile() and tuple(PurePosixPath(m.name).parts[-2:])==(folder,"d3d9.dll")]
                if len(chosen)!=1 or not 0<chosen[0].size<64*1024*1024:
                    raise RuntimeError("Unexpected archive D3D9 layout: "+folder)
                dst=stage/arch/"d3d9.dll"
                dst.parent.mkdir()
                with tar.extractfile(chosen[0]) as src,dst.open("wb") as out:
                    shutil.copyfileobj(src,out)
                if bridge.machine(dst)!=machine:
                    raise RuntimeError("Wrong PE architecture: "+folder)
            # Read only selected regular files; never extract archive paths.
        (stage/"source.json").write_text(json.dumps({"url":URL,"local_archive_sha256":sha,
             "upstream_digest_available":False,"experimental":True},indent=2)+"\n")
        bridge.validate_runner(bridge.RUNNER)
        bridge.stopped()
        backup_dir=bridge.SUP/"runner-backups"
        backup_dir.mkdir(exist_ok=True)
        backup=Path(tempfile.mkdtemp(prefix="d9vk-",dir=backup_dir))/"run.py"
        shutil.copy2(runner,backup)
        os.replace(stage,target)
        try:
            bridge.atomic_copy(bridge.RUNNER,runner,0o644)
        except BaseException:
            shutil.rmtree(target)
            raise
    print("INTEL_D9VK_TEST_INSTALLED")
    print("Half-Life 2 launch option: STEAMPLAY_INTEL_GRAPHICS=d9vk")
    print("Fallback: STEAMPLAY_INTEL_GRAPHICS=wined3d")
    print("An installer Repair/Update may replace this local runner; no public package created.")

if __name__=="__main__":
    try: main()
    except (OSError,RuntimeError,tarfile.TarError,subprocess.CalledProcessError) as e:
        print("SteamPlay-Intel:",e,file=sys.stderr)
        sys.exit(1)
