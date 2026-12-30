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
