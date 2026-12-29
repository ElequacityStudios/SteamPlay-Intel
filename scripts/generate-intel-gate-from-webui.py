#!/usr/bin/env python3
"""Reproduce the already-verified gate profile from the backend scan."""
import json
import sys
from pathlib import Path
r=json.loads(Path(sys.argv[1]).read_text())
c=r["functions"]["CCompatManager::BIsCompatibilityToolEnabled"]
if (r["arch"] != "x86_64" or len(c)!=1 or c[0]["relative"]!="0x68257c" or
    c[0]["prefix_sha256"]!="791fe99172aa09f7632ce1949b05cf04c3ce7e404e7520d049dcc3fe37b8eeaa"):
    raise SystemExit("Gate fingerprint changed")
def a(v,n):
    b=bytes.fromhex(v)
    if len(b)!=n: raise SystemExit("Invalid fingerprint")
    return "{"+",".join("0x%02x"%i for i in b)+"}"
Path(sys.argv[2]).write_text("static const struct np_intel_gate_profile generated_profile = { .uuid = %s, .entry_offset=0x68257c, .enabled_offset=0x810, .prefix_sha256=%s };\n"%(a(r["uuid"],16),a(c[0]["prefix_sha256"],32)))
