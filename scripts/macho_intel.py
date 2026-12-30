"""Read the x86_64 Mach-O slice without requiring Xcode lipo."""
import struct
from pathlib import Path
X86_64=0x01000007
def intel_slice(path):
    raw=Path(path).read_bytes()
    if len(raw)<32: raise RuntimeError("Truncated Mach-O")
    if raw[:4]==b"\xcf\xfa\xed\xfe":
        if struct.unpack_from("<I",raw,4)[0]==X86_64: return raw
        raise RuntimeError("Not Intel: "+str(path))
    kinds={b"\xca\xfe\xba\xbe":(">",False),b"\xbe\xba\xfe\xca":("<",False),
           b"\xca\xfe\xba\xbf":(">",True),b"\xbf\xba\xfe\xca":("<",True)}
    if raw[:4] not in kinds: raise RuntimeError("Not Mach-O: "+str(path))
    endian,wide=kinds[raw[:4]]
    n=struct.unpack_from(endian+"I",raw,4)[0]
    width=32 if wide else 20
    if n>64 or 8+n*width>len(raw): raise RuntimeError("Invalid fat Mach-O")
    for i in range(n):
        pos=8+i*width
        if struct.unpack_from(endian+"I",raw,pos)[0]!=X86_64: continue
        off,size=struct.unpack_from(endian+("QQ" if wide else "II"),raw,pos+8)
        if off<8+n*width or size<32 or off+size>len(raw): raise RuntimeError("Invalid slice bounds")
        thin=raw[off:off+size]
        if thin[:4]!=b"\xcf\xfa\xed\xfe" or struct.unpack_from("<I",thin,4)[0]!=X86_64:
            raise RuntimeError("Invalid Intel slice")
        return thin
    raise RuntimeError("No Intel slice: "+str(path))
