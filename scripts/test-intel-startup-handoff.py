import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    old=b"original test bytes"
    new=b"locally signed test bytes"
    target=p/"target"
    source=p/"source"
    target.write_bytes(old)
    source.write_bytes(new)
    target.chmod(0o755)
    before=hashlib.sha256(old).hexdigest()
    after=hashlib.sha256(new).hexdigest()
    subprocess.run([sys.argv[1],str(target),str(source),before,after],check=True)
    assert target.read_bytes()==new
    assert target.stat().st_mode & 0o777 == 0o755
    # Unknown target must not be modified, and an incorrect source must fail.
    target.write_bytes(b"unexpected updated bytes")
    r=subprocess.run([sys.argv[1],str(target),str(source),before,after])
    assert r.returncode!=0 and target.read_bytes()==b"unexpected updated bytes"
    target.write_bytes(old)
    source.write_bytes(b"invalid source")
    r=subprocess.run([sys.argv[1],str(target),str(source),before,after])
    assert r.returncode!=0 and target.read_bytes()==old
