#!/usr/bin/env python3
"""Generate a build-specific Intel compatibility gate profile, fail closed."""
import json
import sys
from pathlib import Path

def need(condition, message):
    if not condition:
        raise SystemExit(message)

def only(module, suffix):
    items = [e for e in module["entries"] if e["name"].endswith(suffix)]
    need(len(items) == 1, "missing or ambiguous signature: " + suffix)
    candidates = items[0]["candidate_details"]
    need(len(candidates) == 1, "ambiguous function: " + suffix)
    return candidates[0]

def flags(candidate, direct):
    this_regs = {"rdi"}
    found = set()
    for ins in candidate["observations"]:
        ops = ins["operands"]
        if len(ops) != 2:
            continue
        a, b = ops
        if ins["mnemonic"] == "mov" and a.get("reg") and b.get("reg") == "rdi":
            this_regs.add(a["reg"])
        if (ins["mnemonic"] == "cmp" and a.get("base") in this_regs
                and a.get("index") is None and a.get("size") == 1
                and b.get("immediate") == "0x1"
                and 0x100 <= a.get("offset", 0) <= 0x2000
                and (not direct or a.get("base") == "rdi")):
            found.add(a["offset"])
    return found

def array(hex_string, count):
    b = bytes.fromhex(hex_string)
    need(len(b) == count, "invalid fingerprint")
    return "{" + ",".join("0x%02x" % v for v in b) + "}"

report = json.loads(Path(sys.argv[1]).read_text())
need(report["arch"] == "x86_64", "wrong architecture")
module = next(m for m in report["modules"] if m["module"] == "steamclient.dylib")
gate = only(module, "::BIsCompatibilityToolEnabled")
lookup = only(module, "::FindToolForTargetApp")
a, b = flags(gate, False), flags(lookup, True)
need(len(a) == 1 and a == b, "enabled flag not corroborated: %r / %r" % (a, b))
offset = a.pop()
relative = int(gate["function"], 16) - int(module["text_base"], 16)
need(relative > 0 and gate["prefix_size"] == 64, "invalid gate function bounds")
header = """/* Generated from the local Intel Steam client; no binary code embedded. */
static const struct np_intel_gate_profile generated_profile = {
    .uuid = %s,
    .entry_offset = 0x%x,
    .enabled_offset = 0x%x,
    .prefix_sha256 = %s
};
""" % (array(module["uuid"], 16), relative, offset, array(gate["prefix_sha256"], 32))
out = Path(sys.argv[2])
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(header)
print("INTEL_GATE_PROFILE_OK entry=0x%x enabled_offset=0x%x" % (relative, offset))
