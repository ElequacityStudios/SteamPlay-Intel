#!/usr/bin/env python3
"""Read-only x86_64 Mach-O string cross-reference discovery.

Reports candidates, not validated hook signatures. No Steam code is modified,
executed, or copied into the report. Thin Mach-O files are temporary.
"""
import argparse
import bisect
import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_MEM, X86_OP_REG, X86_OP_IMM, X86_REG_RIP


def uleb(data, start, end):
    value = shift = 0
    while start < end and shift <= 63:
        byte = data[start]
        start += 1
        value |= (byte & 127) << shift
        if not byte & 128:
            return value, start
        shift += 7
    raise ValueError("invalid LC_FUNCTION_STARTS ULEB128")


def name(raw):
    return raw.split(b"\0", 1)[0].decode("ascii")


class MachO:
    def __init__(self, data):
        self.data = data
        magic, cpu, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", data)
        if magic != 0xfeedfacf or cpu != 0x01000007:
            raise ValueError("expected thin little-endian x86_64 Mach-O")
        self.sections = []
        self.text_base = None
        self.uuid = None
        function_data = None
        pos = 32
        if pos + sizeofcmds > len(data):
            raise ValueError("truncated load commands")
        for _ in range(ncmds):
            cmd, size = struct.unpack_from("<II", data, pos)
            if size < 8 or pos + size > 32 + sizeofcmds:
                raise ValueError("invalid load command")
            if cmd == 0x19:  # LC_SEGMENT_64
                _, _, segment, vmaddr, _, _, _, _, _, count, _ = struct.unpack_from(
                    "<II16sQQQQIIII", data, pos)
                if name(segment) == "__TEXT":
                    self.text_base = vmaddr
                if 72 + count * 80 > size:
                    raise ValueError("truncated section table")
                for i in range(count):
                    s = struct.unpack_from("<16s16sQQIIIIIIII", data, pos + 72 + i * 80)
                    sec, seg, addr, length, off, _, _, _, flags, *_ = s
                    if (flags & 255) in (1, 12, 18):  # zero-fill
                        continue
                    if off + length > len(data):
                        raise ValueError("truncated section")
                    self.sections.append((name(seg), name(sec), addr, off, length))
            elif cmd == 0x1b:  # LC_UUID
                if size != 24:
                    raise ValueError('invalid LC_UUID')
                self.uuid = data[pos + 8:pos + 24].hex()
            elif cmd == 0x26:  # LC_FUNCTION_STARTS
                _, _, off, length = struct.unpack_from("<4I", data, pos)
                function_data = (off, length)
            pos += size
        if self.text_base is None or function_data is None or self.uuid is None:
            raise ValueError("missing text or function starts")
        off, length = function_data
        end = off + length
        if end > len(data):
            raise ValueError("truncated function starts")
        self.starts = []
        addr = self.text_base
        while off < end:
            delta, off = uleb(data, off, end)
            if not delta:
                break
            addr += delta
            self.starts.append(addr)
        self.text = next(s for s in self.sections if s[:2] == ("__TEXT", "__text"))
        if not self.starts:
            raise ValueError("empty function starts")

    def strings(self, value):
        needle = value.encode("utf-8") + b"\0"
        hits = []
        for seg, sec, addr, off, length in self.sections:
            if not seg.startswith("__TEXT") and not seg.startswith("__DATA"):
                continue
            if sec in ("__text", "__stubs", "__stub_helper"):
                continue
            pos = off
            while True:
                pos = self.data.find(needle, pos, off + length)
                if pos < 0:
                    break
                hits.append(addr + pos - off)
                pos += 1
        return sorted(set(hits))


def describe_operands(insn):
    result = []
    for op in insn.operands:
        if op.type == X86_OP_REG:
            result.append({"reg": insn.reg_name(op.reg), "size": op.size})
        elif op.type == X86_OP_MEM:
            result.append({"base": insn.reg_name(op.mem.base), "index": insn.reg_name(op.mem.index),
                           "scale": op.mem.scale, "offset": op.mem.disp, "size": op.size})
        elif op.type == X86_OP_IMM:
            result.append({"immediate": hex(op.imm), "size": op.size})
    return result


def detail_candidates(entries, decoder, data, starts, start, off, end, module):
    """Bounded operand metadata for the compat manager, not raw code or whole functions."""
    focus = ("BIsCompatibilityToolEnabled", "YldRegisterTool",
             "GetOSListOverrideForApp.oslist_gate", "ResolveCompatToolForApp.local_redirect",
             "SetCompatToolMapping", "FindToolForTargetApp")
    for entry in entries:
        if not any(entry["name"].endswith(name) for name in focus):
            continue
        details = []
        for candidate in entry["candidate_functions"]:
            fn = int(candidate, 16)
            i = bisect.bisect_left(starts, fn)
            if i == len(starts) or starts[i] != fn:
                continue
            stop = starts[i + 1] if i + 1 < len(starts) else end
            insns = [insn for insn in decoder.disasm(
                data[off + fn - start:off + stop - start], fn) if insn.id]
            refs = {int(r["instruction"], 16) for r in entry["references"]
                    if r["function"] == candidate}
            chosen = set(range(min(36, len(insns))))
            for j, insn in enumerate(insns):
                if insn.address in refs:
                    chosen.update(range(max(0, j - 12), min(len(insns), j + 13)))
            rows = []
            for j in sorted(chosen)[:90]:
                insn = insns[j]
                rows.append({"offset": hex(insn.address - fn), "mnemonic": insn.mnemonic,
                             "operands": describe_operands(insn)})
            prefix_size = min(64, stop - fn)
            prefix = data[off + fn - start:off + fn - start + prefix_size]
            details.append({"function": candidate, "size": stop - fn, "observations": rows,
                            "prefix_size": prefix_size,
                            "prefix_sha256": hashlib.sha256(prefix).hexdigest()})
            print("INTEL_LAYOUT", module, entry["name"], candidate,
                  json.dumps(rows, separators=(",", ":")), flush=True)
        entry["candidate_details"] = details


def analyze(path, profile, module):
    with tempfile.TemporaryDirectory(prefix="steam-intel-scan-") as work:
        thin = Path(work) / module
        arches = subprocess.check_output(["/usr/bin/lipo", str(path), "-archs"], text=True).split()
        if arches == ["x86_64"]:
            data = path.read_bytes()
        else:
            subprocess.run(["/usr/bin/lipo", str(path), "-thin", "x86_64",
                            "-output", str(thin)], check=True)
            data = thin.read_bytes()
        image = MachO(data)
        selected = [s for s in profile["signatures"]
                    if s.get("module", "steamclient.dylib") == module
                    and not s.get("deprecated")]
        entries = []
        targets = {}
        for sig in selected:
            anchor = sig.get("anchor", {})
            value = anchor.get("value")
            entry = {"name": sig["name"], "kind": anchor.get("kind"),
                     "requires_followup": bool(anchor.get("indirect") or
                         anchor.get("caller_hops") or anchor.get("kind") != "string"),
                     "string_addresses": [], "references": []}
            entries.append(entry)
            if not isinstance(value, str) or not value:
                entry["status"] = "requires non-string resolver"
                continue
            addresses = image.strings(value)
            entry["string_addresses"] = [hex(a) for a in addresses]
            for addr in addresses:
                targets.setdefault(addr, []).append(entry)
        _, _, start, off, length = image.text
        end = start + length
        starts = [a for a in image.starts if start <= a < end]
        decoder = Cs(CS_ARCH_X86, CS_MODE_64)
        decoder.detail = True
        decoder.skipdata = True
        if targets:
            for i, fn in enumerate(starts):
                stop = starts[i + 1] if i + 1 < len(starts) else end
                for insn in decoder.disasm(data[off + fn - start:off + stop - start], fn):
                    if insn.id == 0:
                        continue
                    for op in insn.operands:
                        if op.type != X86_OP_MEM or op.mem.base != X86_REG_RIP:
                            continue
                        addr = insn.address + insn.size + op.mem.disp
                        for entry in targets.get(addr, ()):
                            entry["references"].append({"function": hex(fn),
                                                        "instruction": hex(insn.address)})
        for entry in entries:
            refs = entry["references"]
            entry["candidate_functions"] = sorted({r["function"] for r in refs})
            entry.setdefault("status", "candidate only" if refs else "unresolved")
            print(module, entry["name"], entry["status"],
                  "functions=" + str(len(entry["candidate_functions"])), flush=True)
        detail_candidates(entries, decoder, data, starts, start, off, end, module)
        return {"module": module, "x86_64_sha256": hashlib.sha256(data).hexdigest(),
                "text_base": hex(image.text_base), "uuid": image.uuid, "function_count": len(starts),
                "entries": entries}


def self_test():
    assert uleb(bytes([0x81, 0x01]), 0, 2) == (129, 2)
    d = Cs(CS_ARCH_X86, CS_MODE_64)
    d.detail = True
    i = next(d.disasm(bytes.fromhex("488d0510000000"), 0x1000))
    assert i.operands[1].mem.base == X86_REG_RIP
    assert i.address + i.size + i.operands[1].mem.disp == 0x1017


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    self_test()
    profile = json.loads(args.profile.read_text())
    roots = [Path.home() / "Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS",
             Path("/Applications/Steam.app/Contents/MacOS")]
    results = []
    for module in ("steamclient.dylib", "steamui.dylib"):
        path = next((r / module for r in roots if (r / module).is_file()), None)
        if path is None:
            raise SystemExit(f"Cannot locate {module}; install native Steam first")
        results.append(analyze(path, profile, module))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"schema": 1, "arch": "x86_64",
                                      "modules": results}, indent=2) + "\n")


if __name__ == "__main__":
    main()
