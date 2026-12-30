"""Build-time downloads, pinned by SHA256 or Git blob digest."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
PY_NAME="cpython-3.13.18+20261215-x86_64-apple-darwin-install_only.tar.gz"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-x86_64-apple-darwin-install_only.tar.gz"
PY_SHA="7acd7e68e2acfc14a3ef90b9b542083a098cd2a34372827cc3169482b7516391"
WT_COMMIT="b76e1ee79ac57d7aceb384f74518fc423265810c"
WT_FILES={"src/winetricks":"d31a93d6ee22af49b3d42fdad99a3ce3cec76e77","COPYING":"4362b49151d7b34ef83b3067a8f9c9f877d72a0e"}
CACHE=Path.home()/"Library/Application Support/SteamPlay-Intel/build-downloads"
def download(url,name,valid):
    CACHE.mkdir(parents=True,exist_ok=True)
    path=CACHE/name
    if path.is_file() and valid(path): return path
    with tempfile.TemporaryDirectory(dir=CACHE) as td:
        part=Path(td)/name
        subprocess.run(["/usr/bin/curl","-fL","--proto","=https","--retry","2","--output",str(part),url],check=True)
        if not valid(part): raise RuntimeError("Download checksum mismatch: "+name)
        part.replace(path)
    return path
def git_blob(path):
    data=path.read_bytes()
    return hashlib.sha1(("blob "+str(len(data))+"\0").encode()+data).hexdigest()
def python_into(destination):
    archive=download(PY_URL,PY_NAME,lambda p:hashlib.sha256(p.read_bytes()).hexdigest()==PY_SHA)
    with tempfile.TemporaryDirectory(dir=destination.parent) as td:
        temp=Path(td)
        with tarfile.open(archive,"r:gz") as t:
            t.extractall(temp,filter="data")
        root=temp/"python"
        if not (root/"bin/python3").is_file(): raise RuntimeError("Python payload missing")
        shutil.copytree(root,destination,symlinks=True)
    subprocess.run([str(destination/"bin/python3"),"-I","-B","-c","import platform,ssl,sqlite3,fcntl; assert platform.machine() == 'x86_64'"],check=True)
def winetricks_into(resources):
    folder=resources/"winetricks"
    folder.mkdir()
    for rel,sha in WT_FILES.items():
        name=Path(rel).name
        local=download("https://raw.githubusercontent.com/Winetricks/winetricks/"+WT_COMMIT+"/"+rel,
                       "winetricks-"+WT_COMMIT[:8]+"-"+name,lambda p:git_blob(p)==sha)
        shutil.copy2(local,folder/name)
    (folder/"winetricks").chmod(0o755)


# The builtin layout is the same one used by the upstream steamplay-mac
# Wine 11.0 runner. The newer v0.81 archive has a different layout.
DXMT_NAME="dxmt-v0.80-builtin.tar.gz"
DXMT_URL="https://github.com/3Shain/dxmt/releases/download/v0.80/"+DXMT_NAME
DXMT_SHA="8f260e36b5739e68f3bad613381441385c4dc7b85b78ba8de653d5a6a264529d"

def dxmt_into(runtime):
    from macho_intel import intel_slice
    import struct
    archive=download(DXMT_URL,DXMT_NAME,lambda p:hashlib.sha256(p.read_bytes()).hexdigest()==DXMT_SHA)
    with tempfile.TemporaryDirectory(dir=runtime.parent) as td:
        temp=Path(td)
        with tarfile.open(archive,"r:gz") as t:
            t.extractall(temp,filter="data")
        dx=temp/"v0.80"
        overlay=runtime/"lib/renderers/dxmt"
        # Repackage from the verified archive, not from an earlier overlay.
        if overlay.exists(): shutil.rmtree(overlay)
        for arch,machine in (("x86_64-windows",0x8664),("i386-windows",0x14c)):
            src=dx/arch
            dst=overlay/arch
            dst.mkdir(parents=True)
            for name in ("d3d11.dll","dxgi.dll","winemetal.dll"):
                if not (src/name).is_file(): raise RuntimeError("DXMT component missing: "+arch+"/"+name)
            for dll in sorted(src.glob("*.dll")):
                data=dll.read_bytes()
                if data[:2]!=b"MZ" or len(data)<64:
                    raise RuntimeError("Invalid DXMT PE: "+dll.name)
                off=struct.unpack_from("<I",data,60)[0]
                if data[off:off+4]!=b"PE\0\0" or struct.unpack_from("<H",data,off+4)[0]!=machine:
                    raise RuntimeError("Wrong DXMT PE architecture: "+dll.name)
                shutil.copy2(dll,dst/dll.name)
            # Wineboot needs the additional winemetal builtin for new prefixes.
            # Do not replace Wine's own D3D11/DXGI files.
            shutil.copy2(src/"winemetal.dll",runtime/"lib/wine"/arch/"winemetal.dll")
        unix=dx/"x86_64-unix/winemetal.so"
        intel_slice(unix)
        shutil.copy2(unix,runtime/"lib/wine/x86_64-unix/winemetal.so")
        (overlay/"x86_64-unix").mkdir()
        (overlay/"x86_64-unix/winemetal.so").symlink_to("../../../wine/x86_64-unix/winemetal.so")
        # Preserve licenses supplied with the pinned distribution.
        for item in dx.iterdir():
            if item.is_file() and item.name.lower().startswith(("license","copying","notice")):
                shutil.copy2(item,overlay/item.name)
        print("INTEL_DXMT_PACKAGED v0.80",flush=True)


# A matched MetalVulkan release: DXVK and VKD3D need the matching MoltenVK
# and Wine module. Keep them separate from Wine's own Vulkan and DXMT.
MV_TAG="v14.1"
MV_PACKAGES={
    "dxvk-v14.1-x86_64":"5307d6c188cf681c4f70593c89604cee6d6c6ef7dea6cad4ab29c7ff80ddb02f",
    "dxvk-v14.1-i386":"d40be8c7bba38e53d138dc1a1c86016df8eebb210062767952eb67f163d7f73a",
    "vkd3d-proton-v14.1-x86_64":"9d73dea3c6b19669c4aa3b3c964fef3289c65cfabca3a5886b73ebcff33a8df8",
    "moltenvk-v14.1-universal":"d4522dcc93647e10fe5d46f9b52db9a87301ca54f63ce2aed584500650020ecf",
    "metalvulkan-wine-v14.1":"7942e08320adddbf5518368b5fb3fdec3ea456420e4f0805a94a61969ffa46bb",
}

def metalvulkan_into(runtime):
    from macho_intel import intel_slice
    import struct
    import json
    overlay=runtime/"lib/renderers/metalvulkan"
    if overlay.exists(): shutil.rmtree(overlay)
    overlay.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=runtime.parent) as td:
        temp=Path(td)
        for package,want in MV_PACKAGES.items():
            name=package+".tar.zst"
            archive=download("https://github.com/metalsharp/MetalVulkan/releases/download/"+MV_TAG+"/"+name,
                             name,lambda p,want=want:hashlib.sha256(p.read_bytes()).hexdigest()==want)
            # Developer machine only. Prefer zstd + safe Python extraction.
            zstd=shutil.which("zstd")
            if zstd:
                tarpath=temp/(package+".tar")
                with tarpath.open("wb") as out:
                    subprocess.run([zstd,"-dc",str(archive)],stdout=out,check=True)
                with tarfile.open(tarpath,"r:") as t: t.extractall(temp,filter="data")
                tarpath.unlink()
            else:
                # macOS tar can handle zstd on newer hosts. Archive is pinned.
                result=subprocess.run(["/usr/bin/tar","-xf",str(archive),"-C",str(temp)])
                if result.returncode:
                    raise RuntimeError("Developer build needs zstd (sudo port install zstd).")
            package_root=temp/package
            if not package_root.is_dir(): raise RuntimeError("Unexpected MetalVulkan package layout: "+package)
            licenses=overlay/"licenses"/package
            licenses.mkdir(parents=True)
            for item in package_root.iterdir():
                if item.is_file() and item.name.lower().startswith(("license","copying","notice","acknowledgement")):
                    shutil.copy2(item,licenses/item.name)
        def pe_copy(source,destination,machine):
            data=source.read_bytes()
            if len(data)<64 or data[:2]!=b"MZ": raise RuntimeError("Invalid PE: "+str(source))
            off=struct.unpack_from("<I",data,60)[0]
            if off+6>len(data) or data[off:off+4]!=b"PE\0\0" or struct.unpack_from("<H",data,off+4)[0]!=machine:
                raise RuntimeError("Wrong PE architecture: "+str(source))
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(source,destination)
        module=temp/"metalvulkan-wine-v14.1/lib/wine"
        for arch,machine in (("x86_64-windows",0x8664),("i386-windows",0x14c)):
            dx=temp/("dxvk-v14.1-"+("x86_64" if machine==0x8664 else "i386"))/arch
            for name in ("d3d9.dll","dxgi.dll","d3d11.dll","d3d10core.dll"):
                pe_copy(dx/name,overlay/arch/name,machine)
            pe_copy(module/arch/"metalvulkan.dll",runtime/"lib/wine"/arch/"metalvulkan.dll",machine)
        vk=temp/"vkd3d-proton-v14.1-x86_64/x86_64-windows"
        for name in ("d3d12.dll","d3d12core.dll"):
            pe_copy(vk/name,overlay/"x86_64-windows"/name,0x8664)
        unix=runtime/"lib/wine/x86_64-unix"
        source=module/"x86_64-unix/metalvulkan.so"
        intel_slice(source)
        shutil.copy2(source,unix/"metalvulkan.so")
        mvk=temp/"moltenvk-v14.1-universal"
        dest=unix/"metalvulkan"
        dest.mkdir(exist_ok=True)
        for name in ("libMoltenVK.dylib","MoltenVK_icd.json"):
            src=mvk/name
            if name.endswith(".dylib"): intel_slice(src)
            shutil.copy2(src,dest/name)
        # The proprietary Apple converter is not appropriate for this
        # Hackintosh target. Use the open-source SPIR-V/MSL fallback.
        # Remove only a stale copy in our newly staged payload.
        for name in ("libmetalirconverter.dylib","libdxbcconverter.dylib"):
            stale=dest/name
            if stale.exists(): stale.unlink()
        for lib in (unix/"metalvulkan.so",dest/"libMoltenVK.dylib"):
            if subprocess.run(["/usr/bin/codesign","--verify",str(lib)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode:
                subprocess.run(["/usr/bin/codesign","-f","-s","-",str(lib)],check=True)
        (overlay/"version.json").write_text(json.dumps({"version":MV_TAG,"shader_converter":False})+"\n")
    print("INTEL_METALVULKAN_PACKAGED "+MV_TAG,flush=True)
