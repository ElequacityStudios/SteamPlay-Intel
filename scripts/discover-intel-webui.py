#!/usr/bin/env python3
"""Locate Intel WebUI service plumbing and registration layout candidates.

Only reads the local Steam client. No loading, patching or execution of Steam.
Addresses, hashes, call relationships and bounded operand metadata are reported.
"""
import argparse
import bisect
import collections
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

spec = importlib.util.spec_from_file_location(
    "intel_signatures", Path(__file__).with_name("discover-intel-signatures.py"))
sig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sig)

ROUTES = ("CompatManager.GetCompatTools#1", "CompatManager.SpecifyCompatTool#1",
          "CompatManager.NotifyStateChanged#1")
TYPES = ("CCompatManager_GetCompatTools_Request", "CCompatManager_GetCompatTools_Response",
         "CCompatManager_SpecifyCompatTool_Request", "CCompatManager_SpecifyCompatTool_Response",
         "CCompatManager_StateChanged_Notification")
NAMES = ("CWebUIJobDispatcher::RegisterHandler", "CWebUITransport::DispatchJob",
         "CWebUIMsgJob::SendResponse", "CCompatManager::YldRegisterTool",
         "CCompatManager::BIsCompatibilityToolEnabled", "CCompatManager::FindToolForTargetApp",
         "CCompatManager::GetValidPlatforms", "CCompatManager::FindMapping",
         "CCompatManager::GetWildcardMapping", "CCompatManager::SetCompatToolMapping",
         "CCompatManager::InternalSpecifyCompatTool")

def direct_call(ins):
    if ins.id and ins.mnemonic == "call" and len(ins.operands) == 1:
        op = ins.operands[0]
        if op.type == X86_OP_IMM:
            return op.imm
    return None

def rip_targets(ins):
    if not ins.id:
        return []
    return [ins.address + ins.size + op.mem.disp for op in ins.operands
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP]

def describe(ins):
    return {"at": hex(ins.address), "op": ins.mnemonic,
            "args": sig.describe_operands(ins)}

def emit(label, data):
    print(label, json.dumps(data, separators=(",", ":")), flush=True)

def thin_client(path, target):
    arches = subprocess.check_output(["/usr/bin/lipo", str(path), "-archs"], text=True).split()
    if arches == ["x86_64"]:
        return path.read_bytes()
    subprocess.run(["/usr/bin/lipo", str(path), "-thin", "x86_64",
                    "-output", str(target)], check=True)
    return target.read_bytes()

def self_test():
    d = Cs(CS_ARCH_X86, CS_MODE_64)
    d.detail = True
    code = bytes.fromhex("e810000000488d0510000000ffd0")
    ins = list(d.disasm(code, 0x1000))
    assert direct_call(ins[0]) == 0x1015
    assert rip_targets(ins[1]) == [0x101c]
    assert direct_call(ins[2]) is None

def analyze(data, profile):
    image = sig.MachO(data)
    _, _, start, off, length = image.text
    end = start + length
    starts = [a for a in image.starts if start <= a < end]
    start_set = set(starts)
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    decoder.skipdata = True

    def instructions(fn):
        i = bisect.bisect_left(starts, fn)
        if i >= len(starts) or starts[i] != fn:
            return []
        stop = starts[i + 1] if i + 1 < len(starts) else end
        return [ins for ins in decoder.disasm(
            data[off + fn - start:off + stop - start], fn) if ins.id]

    def fingerprint(fn):
        i = bisect.bisect_left(starts, fn)
        if i >= len(starts) or starts[i] != fn:
            return None
        stop = starts[i + 1] if i + 1 < len(starts) else end
        n = min(64, stop - fn)
        return {"address": hex(fn), "relative": hex(fn - image.text_base),
                "size": stop - fn, "prefix_size": n,
                "prefix_sha256": hashlib.sha256(
                    data[off + fn - start:off + fn - start + n]).hexdigest()}

    # Match the existing upstream string anchors without assuming ARM64 opcodes.
    selected = {entry["name"]: entry for entry in profile["signatures"]
                if entry["name"] in NAMES}
    targets = collections.defaultdict(list)
    for name in NAMES:
        entry = selected.get(name)
        value = entry and entry.get("anchor", {}).get("value")
        if value:
            for va in image.strings(value):
                targets[va].append(name)
    refs = collections.defaultdict(set)
    # Store only direct call addresses for later cross-reference analysis.
    calls = collections.defaultdict(list)
    for i, fn in enumerate(starts):
        stop = starts[i + 1] if i + 1 < len(starts) else end
        for ins in decoder.disasm(data[off + fn - start:off + stop - start], fn):
            if not ins.id:
                continue
            for va in rip_targets(ins):
                for name in targets.get(va, ()):
                    refs[name].add(fn)
            target = direct_call(ins)
            if target in start_set:
                calls[target].append((fn, ins.address))

    symbols = {name: [fingerprint(fn) for fn in sorted(refs[name])] for name in NAMES}
    for name, candidates in symbols.items():
        emit("WEBUI_FUNCTION", {"name": name, "candidates": candidates})

    def unique(name):
        candidates = refs[name]
        return next(iter(candidates)) if len(candidates) == 1 else None

    reg = unique(NAMES[0])
    dispatch = unique(NAMES[1])
    response = unique(NAMES[2])
    if not (reg and dispatch and response):
        raise SystemExit("Required WebUI function candidates are not unique; no profile generated.")

    reg_ins = instructions(reg)
    dispatch_ins = instructions(dispatch)
    reg_calls = [(ins.address, direct_call(ins)) for ins in reg_ins if direct_call(ins)]
    dispatch_calls = [(ins.address, direct_call(ins)) for ins in dispatch_ins if direct_call(ins)]
    reg_targets = {target for _, target in reg_calls}
    dispatch_targets = {target for _, target in dispatch_calls}
    shared = sorted((reg_targets & dispatch_targets) & start_set)
    lookups = [{"function": fingerprint(fn),
                "register_sites": [hex(at) for at, target in reg_calls if target == fn],
                "dispatch_sites": [hex(at) for at, target in dispatch_calls if target == fn]}
               for fn in shared]
    emit("WEBUI_SHARED_CALLS", lookups)

    # The upstream resolver expects a registry accessor immediately before the
    # handler-registration call. Count independent callers rather than guess.
    counts = collections.Counter()
    example = {}
    for fn, pc in calls[reg]:
        insns = instructions(fn)
        i = next((i for i, ins in enumerate(insns) if ins.address == pc), None)
        if i is None:
            continue
        previous = [ins for ins in insns[max(0, i - 16):i]
                    if direct_call(ins) in start_set]
        if previous:
            candidate = direct_call(previous[-1])
            counts[candidate] += 1
            if candidate not in example:
                example[candidate] = [describe(ins) for ins in insns[max(0, i-10):i+1]]
    accessors = [{"function": fingerprint(fn), "sites": count, "example": example[fn]}
                 for fn, count in counts.most_common(8)]
    emit("WEBUI_REGISTRY_ACCESSORS", accessors)

    parse = []
    for i, ins in enumerate(dispatch_ins[:-1]):
        target = direct_call(ins)
        if target not in start_set:
            continue
        following = dispatch_ins[i+1:i+4]
        if any(j.mnemonic in ("test", "cmp") and any(
                op.get("reg") in ("al", "eax", "rax")
                for op in sig.describe_operands(j)) for j in following):
            parse.append({"target": fingerprint(target),
                          "sequence": [describe(j) for j in dispatch_ins[max(0,i-3):i+4]]})
    emit("WEBUI_PARSE_CANDIDATES", parse[:20])

    # Inspect RTTI name strings and literal route names; string presence alone
    # does not prove a live registration or a valid vtable.
    messages = {}
    for typename in TYPES:
        mangled = str(len(typename)) + typename
        locations = image.strings(mangled)
        messages[typename] = [hex(va) for va in locations]
    routes = {route: [hex(va) for va in image.strings(route)] for route in ROUTES}
    emit("WEBUI_MESSAGE_TYPES", messages)
    emit("WEBUI_ROUTE_LITERALS", routes)

    # The name lookup is reached by the existing FindToolForTargetApp path
    # and ResolveCompatToolForApp. Require both independently observed calls.
    name_lookup = 0x680692
    expected_sites = {(0x681bb0, 0x681cde), (0x682280, 0x6822a5)}
    actual_sites = set(calls[name_lookup])
    lookup_fn = fingerprint(name_lookup)
    name_lookup_evidence = {"function": lookup_fn,
                            "corroborated": expected_sites <= actual_sites,
                            "callers": len(actual_sites)}
    emit("WEBUI_NATIVE_TOOL_LOOKUP", name_lookup_evidence)

    # The previously audited OS-list entry checks the same enabled byte
    # before calling ResolveCompatToolForApp. Confirm both exact instructions
    # and the function boundary on the local Intel build, not an ARM offset.
    oslist_fn = image.text_base + 0x682054
    oslist_ins = {ins.address:ins for ins in instructions(oslist_fn)}
    check = oslist_ins.get(oslist_fn + 0x11)
    branch = oslist_ins.get(oslist_fn + 0x18)
    call = oslist_ins.get(oslist_fn + 0x49)
    gate_args = sig.describe_operands(check) if check is not None else []
    gate_ok = (check is not None and check.mnemonic == "cmp" and len(gate_args) == 2
               and gate_args[0].get("base") == "rdi" and gate_args[0].get("offset") == 0x810
               and gate_args[0].get("size") == 1 and gate_args[1].get("immediate") == "0x1"
               and branch is not None and branch.mnemonic == "jne"
               and call is not None and direct_call(call) == image.text_base + 0x682280)
    oslist_evidence = {"function": fingerprint(oslist_fn), "corroborated":gate_ok,
                       "gate":describe(check) if check is not None else None,
                       "resolver":describe(call) if call is not None else None}
    emit("WEBUI_OSLIST_ENTRY", oslist_evidence)

    # Bounded layout metadata from the actual Intel tool registration path.
    layouts = {}
    for name in (NAMES[0], NAMES[1], NAMES[2], NAMES[3], NAMES[5], NAMES[6], NAMES[7], NAMES[8], NAMES[9]):
        for fn in sorted(refs[name]):
            insns = instructions(fn)
            # Include first 90 instructions plus observations around direct calls.
            sample = [describe(ins) for ins in insns[:90]]
            layouts[name + "@" + hex(fn)] = sample
            emit("WEBUI_LAYOUT", {"name": name, "function": hex(fn), "sample": sample})
    return {"arch": "x86_64", "uuid": image.uuid, "sha256": hashlib.sha256(data).hexdigest(),
            "functions": symbols, "shared_calls": lookups, "registry_accessors": accessors,
            "parse_candidates": parse, "message_type_strings": messages,
            "route_literals": routes, "native_tool_lookup": name_lookup_evidence,
            "oslist_entry":oslist_evidence, "layout_observations": layouts}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    self_test()
    home = Path.home() / "Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS"
    roots = (home, Path("/Applications/Steam.app/Contents/MacOS"))
    path = next((root / "steamclient.dylib" for root in roots
                 if (root / "steamclient.dylib").is_file()), None)
    if path is None:
        raise SystemExit("Cannot find steamclient.dylib.")
    with tempfile.TemporaryDirectory(prefix="intel-webui-") as work:
        data = thin_client(path, Path(work) / "steamclient.dylib")
        result = analyze(data, json.loads(args.profile.read_text()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print("INTEL_WEBUI_DISCOVERY_COMPLETE (candidate profile only)")

if __name__ == "__main__":
    main()
