#!/usr/bin/env python3
"""Find SteamPlay-Intel-owned prefixes across Steam library folders."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
HOME=Path.home()
STEAM=HOME/"Library/Application Support/Steam"
TOOL=STEAM/"compatibilitytools.d/steamplay-intel-proton"
RES=Path(__file__).resolve().parent

def vdf(path):
    tokens=re.findall(r'"(?:\\.|[^"\\])*"|[{}]|//[^\n]*',path.read_text(errors="replace"))
    tokens=[t for t in tokens if not t.startswith("//")]
    def unquote(t):
        return re.sub(r'\\(["\\])',r'\1',t[1:-1])
    def block(i,nested=False):
        result={}
        while i<len(tokens):
            key=tokens[i]; i+=1
            if key=="}" and nested: return result,i
            if not key.startswith('"') or i>=len(tokens): raise ValueError("Invalid KeyValues")
            val=tokens[i]; i+=1
            if val=="{": val,i=block(i,True)
            elif val.startswith('"'): val=unquote(val)
            else: raise ValueError("Invalid KeyValues")
            result[unquote(key).lower()]=val
        if nested: raise ValueError("Unterminated KeyValues")
        return result,i
    return block(0)[0]

def libraries():
    paths=[STEAM]
    file=STEAM/"steamapps/libraryfolders.vdf"
    if file.is_file():
        try:
            folders=vdf(file).get("libraryfolders",{})
            for key,entry in folders.items():
                if key.isdigit():
                    raw=entry.get("path","") if isinstance(entry,dict) else entry
                    if raw and Path(raw).is_absolute(): paths.append(Path(raw))
        except (OSError,ValueError,AttributeError): pass
    return list(dict.fromkeys(p.resolve() for p in paths))

def entries():
    results=[]
    for library in libraries():
        root=library/"steamapps/compatdata"
        if not root.is_dir(): continue
        for data in root.iterdir():
            if not data.name.isascii() or not data.name.isdigit() or data.is_symlink() or not data.is_dir(): continue
            marker=data/".steamplay-intel"
            prefix=data/"pfx"
            if marker.is_symlink() or not marker.is_file() or prefix.is_symlink() or not prefix.is_dir(): continue
            if marker.read_text(errors="replace").strip()!="steamplay-intel-v1": continue
            name="App "+data.name
            try:
                manifest=vdf(library/"steamapps"/("appmanifest_"+data.name+".acf")).get("appstate",{})
                name=manifest.get("name",name)
            except (OSError,ValueError,AttributeError): pass
            results.append({"id":str(data),"appid":data.name,"name":str(name),"path":str(prefix),"library":str(library)})
    return sorted(results,key=lambda e:(e["name"].casefold(),e["id"]))

def steam_running():
    return any(subprocess.run(["/usr/bin/pgrep","-x",name],stdout=subprocess.DEVNULL).returncode==0
               for name in ("steam_osx","steam"))

def operate(entry,op,args):
    if steam_running(): raise RuntimeError("Quit Steam and all games before modifying a prefix.")
    data=Path(entry["id"])
    runtime=TOOL/"runtime"
    wine=runtime/"bin/wine"
    server=runtime/"bin/wineserver"
    if not wine.is_file() or not server.is_file() or not (TOOL/".steamplay-intel-registration-trial").is_file():
        raise RuntimeError("Install SteamPlay-Intel before using prefix tools.")
    env=dict(os.environ)
    for k in tuple(env):
        if k.startswith("Steam") or k.startswith("STEAM_COMPAT_") or k in ("DYLD_INSERT_LIBRARIES","STEAM_DYLD_INSERT_LIBRARIES","WINEDLLOVERRIDES","WINEDLLPATH","WINEARCH","WINEPREFIX","WINELOADER","WINESERVER","WINE","WINE64"):
            env.pop(k,None)
    env.update(WINEPREFIX=entry["path"],WINEARCH="win64",WINE=str(wine),WINE64=str(wine),
               WINELOADER=str(wine),WINESERVER=str(server),
               PATH=str(runtime/"bin")+os.pathsep+"/opt/local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
               WINEDEBUG="err+all,fixme-all",CX_ACTIVE_GRAPHICS_BACKEND="wined3d",WINEMSYNC="0")
    fd=os.open(data/".steamplay-intel-session.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try: fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError("This prefix has an active session.")
        if steam_running(): raise RuntimeError("Steam started while preparing the prefix tool.")
        if op in ("winecfg","regedit","uninstaller"):
            if args: raise RuntimeError("Unexpected arguments")
            command=[str(wine),op]
        elif op=="winetricks":
            bundled=RES/"winetricks/winetricks"
            wt=str(bundled) if bundled.is_file() else shutil.which("winetricks",path=env["PATH"])
            if not wt: raise RuntimeError("Winetricks is not available in this build.")
            if not args or any(not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*",a) or a.lower()=="annihilate" for a in args):
                raise RuntimeError("Enter non-destructive Winetricks verb names, not shell commands.")
            command=["/bin/bash",wt]+args
        else: raise RuntimeError("Unknown prefix tool.")
        print("Prefix:",entry["name"],entry["appid"],flush=True)
        return subprocess.run(command,env=env,cwd=entry["path"]).returncode
    finally:
        os.close(fd)

def main():
    if sys.argv[1:]==["list"]:
        print(json.dumps(entries(),ensure_ascii=False))
        return 0
    if len(sys.argv)<3: raise RuntimeError("Expected operation and a selected prefix.")
    selected=next((x for x in entries() if x["id"]==sys.argv[2]),None)
    if selected is None: raise RuntimeError("The selected prefix is no longer available.")
    return operate(selected,sys.argv[1],sys.argv[3:])

if __name__=="__main__":
    try: sys.exit(main())
    except (OSError,RuntimeError,ValueError) as e:
        print("SteamPlay-Intel:",e,file=sys.stderr)
        sys.exit(1)
