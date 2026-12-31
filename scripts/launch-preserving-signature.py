#!/usr/bin/env python3
"""Experimental, signature-preserving SteamPlay-Intel launcher.

No executable or dylib belonging to Valve is signed, edited, or patched.
Find exactly one imported comparison that initializes the audited 0x810
compatibility flag; otherwise stop before touching the existing installation.
The injected library changes the return value only at that exact callsite.
"""
import argparse
import bisect
import hashlib
import importlib.util
import os
from pathlib import Path
import platform
import shutil
import tempfile
import time
import struct
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent.parent
SUP = Path.home() / "Library/Application Support/SteamPlay-Intel"
STATE = SUP / "signature-preserving"
STEAM = Path.home() / "Library/Application Support/Steam"
ACTIVE = STEAM / "Steam.AppBundle/Steam/Contents/MacOS/steam_osx"
OUTER = Path("/Applications/Steam.app")
TOOL = STEAM / "compatibilitytools.d/steamplay-intel-proton"
COMPARE = {"_strcmp": 1, "_strcasecmp": 2, "_strncmp": 3, "_strncasecmp": 4, "_V_strnicmp": 5}


def run(*args, **kwargs):
    return subprocess.run([str(x) for x in args], check=True, **kwargs)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ensure_capstone():
    try:
        import capstone
        if capstone.__version__ == "5.0.6":
            return
    except ImportError:
        pass
    target = STATE / "venv"
    python = target / "bin/python"
    if python.is_file() and Path(sys.prefix) != target:
        check = subprocess.run([str(python), "-c",
                                "import capstone; assert capstone.__version__ == '5.0.6'"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if check.returncode == 0:
            os.execv(str(python), [str(python), *sys.argv])
    if not python.is_file():
        venv.EnvBuilder(with_pip=True).create(target)
    run(python, "-m", "pip", "install", "--disable-pip-version-check",
        "--only-binary=:all:", "capstone==5.0.6")
    os.execv(str(python), [str(python), *sys.argv])


def indirect_symbols(data):
    """Read the exact imported symbol attached to a Mach-O stub or GOT slot."""
    _, _, _, _, ncmds, sizeofcmds, _, _ = struct.unpack_from("<8I", data)
    pos = 32
    symtab = dysymtab = None
    sections = []
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, pos)
        if size < 8 or pos + size > 32 + sizeofcmds:
            raise ValueError("Invalid Mach-O load command")
        if cmd == 2:
            symtab = struct.unpack_from("<6I", data, pos)[2:]
        elif cmd == 0xb:
            dysymtab = struct.unpack_from("<20I", data, pos)[14:16]
        elif cmd == 0x19:
            count = struct.unpack_from("<I", data, pos + 64)[0]
            if 72 + count * 80 > size:
                raise ValueError("Invalid section table")
            for i in range(count):
                s = struct.unpack_from("<16s16sQQIIIIIIII", data, pos + 72 + 80*i)
                section_type = s[8] & 255
                if section_type in (6, 7, 8, 0x10):
                    stride = s[10] if section_type == 8 else 8
                    if stride:
                        sections.append((s[2], s[3], s[9], stride))
        pos += size
    if not symtab or not dysymtab:
        raise ValueError("No indirect symbol metadata")
    symoff, nsyms, stroff, strsize = symtab
    indoff, nind = dysymtab
    if symoff + nsyms*16 > len(data) or stroff + strsize > len(data) or indoff + nind*4 > len(data):
        raise ValueError("Invalid symbol table")
    result = {}
    for address, length, first, stride in sections:
        if length % stride or first + length//stride > nind:
            continue
        for i in range(length//stride):
            index = struct.unpack_from("<I", data, indoff + 4*(first+i))[0]
            if index >= nsyms:
                continue
            string_index = struct.unpack_from("<I", data, symoff+index*16)[0]
            if string_index >= strsize:
                continue
            end = data.find(b"\0", stroff+string_index, stroff+strsize)
            if end < 0:
                continue
            symbol = data[stroff+string_index:end].decode("ascii", "replace")
            result[address+i*stride] = symbol
    return result


def compare_candidates(instructions, imports, linux, text_base):
    """Conservative x86_64 data-flow pattern: comparison, zero-test, SETE,
    byte store to the exact compatibility-manager field. No guessed callsites.
    """
    from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP
    candidates, observations = [], []

    def store(ins):
        ops = ins.operands
        return bool(ops and ops[0].type == X86_OP_MEM and ops[0].size == 1
                    and ops[0].mem.disp == 0x810 and ops[0].mem.base
                    and ops[0].mem.base != X86_REG_RIP and not ops[0].mem.index)

    def call_symbol(ins):
        if ins.mnemonic != "call" or len(ins.operands) != 1:
            return ""
        op = ins.operands[0]
        if op.type == X86_OP_IMM:
            return imports.get(op.imm, "")
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            return imports.get(ins.address+ins.size+op.mem.disp, "")
        return ""

    def zero_test(ins):
        ops = ins.operands
        if len(ops) != 2 or ops[0].type != X86_OP_REG:
            return False
        if ins.reg_name(ops[0].reg) != "eax":
            return False
        return (ins.mnemonic == "test" and ops[1].type == X86_OP_REG
                and ops[1].reg == ops[0].reg) or (
                ins.mnemonic == "cmp" and ops[1].type == X86_OP_IMM
                and ops[1].imm == 0)

    def linux_ref(ins):
        return any(op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP
                   and ins.address + ins.size + op.mem.disp in linux
                   for op in ins.operands)

    for i, write in enumerate(instructions):
        if not store(write):
            continue
        if write.mnemonic not in ("sete", "setz", "mov"):
            continue
        if write.mnemonic == "mov" and (len(write.operands) != 2 or
                                        write.operands[1].type != X86_OP_REG):
            continue
        observations.append((write.address-text_base, [
            (hex(j.address-text_base), j.mnemonic, j.op_str)
            for j in instructions[max(0,i-12):i+1]]))
        k = i
        if write.mnemonic == "mov":
            if i == 0:
                continue
            setcc = instructions[i-1]
            if (setcc.mnemonic not in ("sete", "setz") or len(setcc.operands) != 1
                    or setcc.operands[0].type != X86_OP_REG
                    or setcc.operands[0].reg != write.operands[1].reg):
                continue
            k -= 1
        if k < 2 or not zero_test(instructions[k-1]):
            continue
        call = instructions[k-2]
        symbol = call_symbol(call)
        if symbol not in COMPARE:
            continue
        window = instructions[max(0,k-14):k-2]
        anchors = [n for n, ins in enumerate(window) if linux_ref(ins)]
        if not anchors or any(j.mnemonic.startswith("j") or j.mnemonic == "call"
                              for j in window[anchors[-1]+1:]):
            continue
        candidates.append((call.address, call.address+call.size, symbol,
                           window[anchors[-1]].address, write.address+write.size))
    return candidates, observations


def self_test():
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    # lea rsi,[rip+0x100]; call 0x1100; test eax,eax;
    # sete al; mov byte ptr [rbx+0x810],al
    code = bytes.fromhex("488d3500010000e8f400000085c00f94c0888310080000")
    instructions = list(decoder.disasm(code, 0x1000))
    assert instructions[1].operands[0].imm == 0x1100
    got, _ = compare_candidates(instructions, {0x1100: "_strcasecmp"}, {0x1107}, 0x1000)
    assert len(got) == 1
    valve, _ = compare_candidates(instructions, {0x1100: "_V_strnicmp"}, {0x1107}, 0x1000)
    assert len(valve) == 1 and valve[0][2] == "_V_strnicmp"
    assert not compare_candidates(instructions, {}, {0x1107}, 0x1000)[0]
    assert not compare_candidates(instructions, {0x1100: "_strcasecmp"}, set(), 0x1000)[0]


def discover(data):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    sig = load("intel_signatures", ROOT / "scripts/discover-intel-signatures.py")
    image = sig.MachO(data)
    imports = indirect_symbols(data)
    # Cross-check the loader's imported symbols using Apple's own Mach-O tool.
    # This also handles stub encodings not covered by our indirect-table parser.
    listing = run("/usr/bin/otool", "-arch", "x86_64", "-Iv",
                  ACTIVE.parent / "steamclient.dylib", capture_output=True, text=True).stdout
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[0].startswith("0x") and fields[2] in COMPARE:
            address = int(fields[0], 16)
            if address in imports and imports[address] != fields[2]:
                raise RuntimeError("Imported symbol table disagreement")
            imports[address] = fields[2]
    linux = set(image.strings("linux"))
    _, _, begin, off, length = image.text
    end = begin + length
    starts = [a for a in image.starts if begin <= a < end]
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    decoder.skipdata = True
    indices = set()
    offset = off
    while True:
        offset = data.find(b"\x10\x08\x00\x00", offset, off+length)
        if offset < 0:
            break
        idx = bisect.bisect_right(starts, begin+offset-off)-1
        if idx >= 0:
            indices.add(idx)
        offset += 4
    candidates, observations = [], []
    for idx in sorted(indices):
        start = starts[idx]
        stop = starts[idx+1] if idx+1 < len(starts) else end
        if stop-start > 1024*1024:
            continue
        ins = [i for i in decoder.disasm(data[off+start-begin:off+stop-begin], start)
               if i.id]
        found, seen = compare_candidates(ins, imports, linux, image.text_base)
        candidates.extend(found)
        observations.extend(seen)
    if len(candidates) != 1:
        print("INTEL_PRESERVE_COMPARE_CANDIDATES", len(candidates))
        for at, rows in observations[:20]:
            print("INTEL_PRESERVE_GATE_STORE", hex(at), rows)
        raise RuntimeError("No unique imported constructor comparison. "
                           "No Steam files have been modified.")
    call, ret, symbol, first, last = candidates[0]
    site = first
    span = last-first
    if not 0 < span <= 256:
        raise RuntimeError("Invalid comparison window")
    digest = hashlib.sha256(data[off+site-begin:off+last-begin]).digest()
    def array(raw):
        return "{" + ",".join(hex(x) for x in raw) + "}"
    header = (
        "#pragma once\n"
        "#define NP_COMPARE_KIND %d\n"
        "#define NP_RETURN_OFF %s\n"
        "#define NP_SITE_OFF %s\n"
        "#define NP_SITE_SIZE %d\n"
        "static const unsigned char np_expected_uuid[16] = %s;\n"
        "static const unsigned char np_expected_digest[32] = %s;\n"
    ) % (COMPARE[symbol], hex(ret-image.text_base), hex(site-image.text_base),
         span, array(bytes.fromhex(image.uuid)), array(digest))
    print("INTEL_PRESERVE_COMPARE_VERIFIED", symbol, hex(call-image.text_base))
    return header, symbol


def prepare_native_selector(data, symbol):
    """Use only the already audited Intel dispatch and manager constructor.
    Refuse to build a selector if no supported import is available on the
    dispatch thread. The successful compatibility backend remains unchanged."""
    import json
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
    if symbol != "_V_strnicmp":
        raise RuntimeError("Selector manager capture requires the audited Valve comparison.")
    sig = load("selector_signatures", ROOT / "scripts/discover-intel-signatures.py")
    image = sig.MachO(data)
    _, _, begin, off, length = image.text
    base = image.text_base
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    def raw_at(relative, n):
        at = off + base + relative - begin
        if at < off or at + n > off + length:
            raise RuntimeError("Selector offset outside audited code")
        return data[at:at+n]
    # The precise gate call shown by the user's binary: test eax,eax;
    # sete byte ptr [rbx+0x810]. RBX is captured before the callee prologue.
    gate = list(decoder.disasm(raw_at(0x67e0dd, 9), base + 0x67e0dd))
    if len(gate) != 2 or gate[0].mnemonic != "test" or gate[0].op_str != "eax, eax" or gate[1].mnemonic != "sete" or gate[1].op_str != "byte ptr [rbx + 0x810]":
        raise RuntimeError("Selector manager register evidence changed.")
    dispatch = base + 0x93694
    index = bisect.bisect_left(image.starts, dispatch)
    if index+1 >= len(image.starts) or image.starts[index] != dispatch:
        raise RuntimeError("Dispatch function boundary changed.")
    size = image.starts[index+1] - dispatch
    if not 0 < size < 4096:
        raise RuntimeError("Unexpected dispatcher size.")
    instructions = list(decoder.disasm(raw_at(0x93694, size), dispatch))
    imports = indirect_symbols(data)
    kinds = {"_strlen":1, "_strcmp":2, "_strcasecmp":3, "_strncmp":4,
             "_memcmp":5, "_V_strnicmp":6, "_V_stricmp":7, "_strncasecmp":8}
    listing = run("/usr/bin/otool", "-arch", "x86_64", "-Iv",
                  ACTIVE.parent / "steamclient.dylib", capture_output=True, text=True).stdout
    for line in listing.splitlines():
        fields=line.split()
        if len(fields)==3 and fields[0].startswith("0x") and fields[2] in kinds:
            addr=int(fields[0],16)
            if addr in imports and imports[addr]!=fields[2]:
                raise RuntimeError("Selector imported symbol table disagreement")
            imports[addr]=fields[2]
    # Search the actual native call graph, not just imports directly in
    # DispatchJob. Keep the chain of exact return addresses for runtime
    # verification. Registration must occur before the registry lookup.
    kinds.pop("_V_stricmp", None)  # avoid another unverified provider dependency
    starts = sorted(a for a in image.starts if begin <= a < begin+length)
    boundaries = set(starts)
    cache = {dispatch: instructions}
    def function_rows(address):
        if address not in boundaries:
            return []
        if address not in cache:
            i = bisect.bisect_left(starts, address)
            stop = starts[i+1] if i+1 < len(starts) else begin+length
            size = stop-address
            cache[address] = list(decoder.disasm(raw_at(address-base,size),address)) if 0<size<=8192 else []
        return cache[address]
    def target(ins):
        if ins.mnemonic!="call" or len(ins.operands)!=1:
            return None
        op=ins.operands[0]
        if op.type==X86_OP_IMM:
            return op.imm
        if op.type==X86_OP_MEM and op.mem.base==X86_REG_RIP:
            return ins.address+ins.size+op.mem.disp
        return None
    lookup=[ins.address for ins in instructions if target(ins)==base+0x94208]
    if len(lookup)!=1:
        raise RuntimeError("Dispatcher registry lookup no longer unique.")
    candidates=set()
    def descend(rows, stop, chain, visited, depth):
        for ins in rows:
            if ins.address>=stop:
                break
            address=target(ins)
            if address is None:
                continue
            ret=ins.address+ins.size
            symbol=imports.get(address)
            if symbol in kinds:
                candidates.add((kinds[symbol], tuple(x-base for x in (ret,*chain))))
            elif depth and address in boundaries and address not in visited:
                # Never descend into the registry lookup or dispatcher.
                if address not in (base+0x94208,dispatch):
                    descend(function_rows(address), 2**64, (ret,*chain), visited|{address}, depth-1)
            if len(candidates)>=192:
                return
    descend(instructions,lookup[0],(),{dispatch},2)
    direct_or_helper=len(candidates)
    # The dispatcher may do nothing but call its registry accessor before
    # lookup. Also inspect its direct callers for a straight-line call on
    # the same thread immediately before DispatchJob. Validate each E8
    # candidate by decoding the containing function, not raw byte matches.
    if len(candidates)<192:
        text=data[off:off+length]
        pos=0
        caller_functions=set()
        while True:
            pos=text.find(b"\xe8",pos)
            if pos<0 or pos+5>len(text):
                break
            pc=begin+pos
            if pc+5+int.from_bytes(text[pos+1:pos+5],"little",signed=True)==dispatch:
                i=bisect.bisect_right(starts,pc)-1
                if i>=0:
                    caller_functions.add(starts[i])
            pos+=1
        for fn in sorted(caller_functions):
            rows=function_rows(fn)
            for i,ins in enumerate(rows):
                if target(ins)!=dispatch:
                    continue
                # Do not use calls separated by a branch, return or trap:
                # they may be in an unrelated branch of the caller.
                j=i-1
                while j>=0 and i-j<=40:
                    op=rows[j].mnemonic
                    if op.startswith(("j","ret","loop")) or op in ("ud2","int3"):
                        break
                    j-=1
                segment=rows[j+1:i]
                descend(segment,ins.address,(),{fn,dispatch},1)
                if len(candidates)>=192:
                    break
            if len(candidates)>=192:
                break
    # A missing route is also a usable dispatch-thread rendezvous, provided
    # the lookup has already returned -1 and no live route entry is held.
    # Prove the two branches from the lookup-result comparison, then accept
    # only calls exclusive to the miss branch. Do not register while inside
    # the lookup itself or while an existing entry may be in use.
    miss_paths=0
    if not candidates:
        index=next(i for i,row in enumerate(instructions) if row.address==lookup[0])
        by_address={row.address:i for i,row in enumerate(instructions)}
        def reachable(entry):
            seen=set()
            todo=[entry]
            while todo:
                pc=todo.pop()
                if pc in seen or pc not in by_address:
                    continue
                seen.add(pc)
                row=instructions[by_address[pc]]
                op=row.mnemonic
                if op.startswith("ret") or op in ("ud2","int3"):
                    continue
                next_pc=row.address+row.size
                if op.startswith("j"):
                    if len(row.operands)==1 and row.operands[0].type==X86_OP_IMM:
                        todo.append(row.operands[0].imm)
                    if op!="jmp":
                        todo.append(next_pc)
                else:
                    todo.append(next_pc)
            return seen
        for i in range(index+1,min(index+5,len(instructions)-1)):
            check,branch=instructions[i:i+2]
            # Require EAX to still be the lookup result. Only harmless
            # register copies and NOPs may precede the comparison.
            prefix=instructions[index+1:i]
            if any(row.mnemonic!="nop" for row in prefix):
                continue
            if (check.mnemonic!="cmp" or len(check.operands)!=2 or
                check.op_str not in ("eax, -1","eax, 0xffffffff") or
                branch.mnemonic not in ("je","jz","jne","jnz") or
                len(branch.operands)!=1 or branch.operands[0].type!=X86_OP_IMM):
                continue
            taken,fallthrough=branch.operands[0].imm,branch.address+branch.size
            miss,hit=(taken,fallthrough) if branch.mnemonic in ("je","jz") else (fallthrough,taken)
            exclusive=reachable(miss)-reachable(hit)
            # If the miss path loops into the registry lookup again, refuse.
            if lookup[0] in reachable(miss):
                continue
            for row in instructions:
                if row.address not in exclusive or row.address<=lookup[0]:
                    continue
                imported=imports.get(target(row))
                if imported in kinds:
                    candidates.add((kinds[imported],(row.address+row.size-base,)))
            miss_paths=len(candidates)
            if candidates:
                print("INTEL_SELECTOR_MISSING_ROUTE_PATH",hex(miss-base),
                      "direct_imports",miss_paths,flush=True)
                break
    if not candidates:
        print("INTEL_SELECTOR_DISPATCH_AUDIT_BEGIN",flush=True)
        for row in instructions:
            address=target(row)
            name=imports.get(address,"") if address is not None else ""
            print(hex(row.address-base),row.mnemonic,row.op_str,name,flush=True)
        print("INTEL_SELECTOR_DISPATCH_AUDIT_END",flush=True)
        raise RuntimeError("No supported pre-lookup or exclusive missing-route import; selector not installed.")
    candidates=sorted(candidates,key=lambda x:(len(x[1]),x[0],x[1]))
    print("INTEL_SELECTOR_TRIGGER_CANDIDATES",len(candidates),
          "dispatch_paths",direct_or_helper,"caller_paths",len(candidates)-direct_or_helper-miss_paths,
          "missing_route_paths",miss_paths,flush=True)
    # Reuse the original audit's exact SHA-256 fingerprints, not guesses.
    profiles = {
        "mapping_get":(0x681d78,"36aaef8b61fad6ae60690a11e2674f8dfe1344452b15a4b4931fad5b8f87fccf"),
        "mapping_set":(0x680a90,"82d8d91b6f168956b10ed5109dff7dcdd7d219b7a5e64b7e864870900c9a9ed7"),
        "app_tool":(0x681bb0,"7101e71752c57e7e4941a816d4d257270ff78c3b995f54623f2e6e3093acf81f"),
        "tool_lookup":(0x680692,None),
    }
    # Name lookup has no fixed hash in the old source; corroborate the two
    # audited native calls and bind the local 64 bytes to the verified UUID.
    for at in (0x681cde,0x6822a5):
        row=list(decoder.disasm(raw_at(at,5),base+at))
        if len(row)!=1 or row[0].mnemonic!="call" or row[0].operands[0].type!=X86_OP_IMM or row[0].operands[0].imm!=base+0x680692:
            raise RuntimeError("Native tool lookup evidence changed.")
    def array(b):
        return "{"+",".join(hex(x) for x in b)+"}"
    header=["#pragma once",'#include "gate.h"',
            "struct np_selector_trigger { unsigned kind, depth; uintptr_t returns[3]; };",
            "static const struct np_selector_trigger np_selector_triggers[] = {"]
    for kind,chain in candidates:
        header.append("  {"+str(kind)+","+str(len(chain))+",{"+",".join(hex(x) for x in chain)+"}},")
    header.append("};")
    for kind in sorted({kind for kind,_ in candidates}):
        header.append("#define NP_SELECTOR_KIND_"+str(kind)+" 1")
    for name,(offset,expected) in profiles.items():
        digest=hashlib.sha256(raw_at(offset,64)).hexdigest()
        if expected and digest!=expected:
            raise RuntimeError("Selector native profile changed: "+name)
        header.append("static const struct np_intel_gate_profile np_selector_"+name+" = {"+
                      ".uuid="+array(bytes.fromhex(image.uuid))+",.entry_offset="+hex(offset)+
                      ",.enabled_offset=0x810,.prefix_sha256="+array(bytes.fromhex(digest))+"};")
    resources=Path.home()/"Applications/SteamPlay-Intel.app/Contents/Resources"
    provider=resources/"libsteamplay-intel-live.dylib"
    info=json.loads((resources/"build-info.json").read_text())
    if not provider.is_file() or hashlib.sha256(provider.read_bytes()).hexdigest()!=info.get("sha256"):
        raise RuntimeError("Existing packaged WebUI provider checksum mismatch.")
    exports=set(run("/usr/bin/nm","-arch","x86_64","-gUj",provider,capture_output=True,text=True).stdout.splitlines())
    needed={"_np_intel_gate_validate","_np_intel_webui_prepare","_np_find_section",
            "_np_rtti_vptr","_np_webui_register_route","_np_webui_parse_into"}
    if not needed<=exports:
        raise RuntimeError("Packaged WebUI provider is missing required exports.")
    (STATE/"selector-profile.h").write_text("\n".join(header)+"\n")
    print("INTEL_SELECTOR_PREFLIGHT_OK",len(candidates),"verified call paths",flush=True)
    return provider


def dependencies(path):
    listing = run("/usr/bin/otool", "-arch", "x86_64", "-L", path,
                  capture_output=True, text=True).stdout
    return [line.strip().split(" (compatibility version", 1)[0]
            for line in listing.splitlines() if " (compatibility version" in line]


def comparison_provider(symbol):
    """Link to the exact original Valve dependency exporting the comparison.
    No unresolved dynamic lookup, no replacement of the original library.
    """
    client = ACTIVE.parent / "steamclient.dylib"
    providers = []
    for dep in dependencies(client):
        if dep.startswith(("/usr/lib/", "/System/Library/")):
            continue
        choices = []
        if dep.startswith(("@loader_path/", "@executable_path/", "@rpath/")):
            relative = dep.split("/", 1)[1]
            choices.append(ACTIVE.parent / relative)
        elif dep.startswith("/"):
            choices.append(Path(dep))
        choices.append(ACTIVE.parent / Path(dep).name)
        for file in dict.fromkeys(choices):
            if not file.is_file():
                continue
            resolved = file.resolve()
            if not resolved.is_relative_to(ACTIVE.parent.resolve()):
                continue
            nm = subprocess.run(["/usr/bin/nm", "-arch", "x86_64", "-gUj", str(resolved)],
                                text=True, capture_output=True)
            if nm.returncode == 0 and symbol in nm.stdout.splitlines():
                if resolved not in providers:
                    providers.append(resolved)
                break
    if len(providers) != 1:
        raise RuntimeError("Expected one Valve comparison provider, found %d" % len(providers))
    provider = providers[0]
    run("/usr/bin/codesign", "--verify", "--strict", provider)
    print("INTEL_PRESERVE_COMPARE_PROVIDER", provider.name, flush=True)
    return provider


def steam_stopped():
    for name in ("steam_osx", "steam"):
        if subprocess.run(["/usr/bin/pgrep", "-x", name],
                          stdout=subprocess.DEVNULL).returncode == 0:
            raise RuntimeError("Quit Steam completely first.")


def verify_valve(path):
    """Verify Valve's certificate and executable bytes without altering Steam."""
    requirement = '=anchor apple generic and certificate leaf[subject.OU] = "MXGJJ98X76"'
    command = ["/usr/bin/codesign", "--verify", "--strict", "-R", requirement]
    if path == ACTIVE:
        # The downloaded client has a nonstandard bundle layout and may carry
        # Finder metadata. Verify a fresh copy of the exact signed bytes, not
        # the surrounding resource envelope or the original filesystem metadata.
        with tempfile.TemporaryDirectory(prefix="verify-steam-", dir=STATE) as folder:
            copy = Path(folder) / "steam_osx"
            with path.open("rb") as source, copy.open("xb") as destination:
                shutil.copyfileobj(source, destination)
            if path.read_bytes() != copy.read_bytes():
                raise RuntimeError("Steam executable changed during verification.")
            run(*command, "--ignore-resources", copy)
        print("INTEL_PRESERVE_EXECUTABLE_SIGNATURE_VERIFIED (resource envelope not checked)",
              flush=True)
    else:
        run(*command, path)
    result = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", str(path)],
                            check=True, text=True, capture_output=True)
    metadata = result.stdout + result.stderr
    if "TeamIdentifier=MXGJJ98X76" not in metadata or "Signature=adhoc" in metadata:
        raise RuntimeError("Refusing to launch a non-Valve-signed Steam: " + str(path))


def prepare_session_ui(native):
    # Recover only a previous patch with exactly recorded checksums. Never
    # overwrite an asset Steam updated. No signed executable is changed.
    original = STATE / "steamui.original"
    patched = STATE / "steamui.patched"
    record = STATE / "ui-session.txt"
    asset = native.UI
    if record.is_file():
        before, after = record.read_text().splitlines()
        current = native.sha(asset)
        if current == after:
            if native.sha(original) != before:
                raise RuntimeError("UI backup checksum mismatch; not restoring.")
            native.atomic_copy(original, asset)
        elif current != before:
            print("INTEL_PRESERVE_UI_UPDATED_EXTERNALLY")
    raw = asset.read_bytes()
    new = native.library_ui_bytes(native.compatibility_ui_bytes(raw))
    for destination, contents in ((original, raw), (patched, new),
                                   (record, (hashlib.sha256(raw).hexdigest()+"\n"+
                                             hashlib.sha256(new).hexdigest()+"\n").encode())):
        with tempfile.NamedTemporaryFile(dir=STATE, delete=False) as temp:
            temp.write(contents)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, destination)
    print("INTEL_PRESERVE_UI_STAGED (not applied until native gate activates)")


def launch_and_report(env):
    # Separate logs by launch, including dyld/Steam stderr. Do not equate
    # starting a stock Steam process with a successful compatibility backend.
    log = STATE / "trial.log"
    log.write_text("")
    console = STATE / "steam-console.log"
    with console.open("wb") as stream:
        process = subprocess.Popen([str(ACTIVE)], cwd=ACTIVE.parent, env=env,
                                   stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=True)
    print("Steam started; checking native backend activation...", flush=True)
    seen = ""
    for _ in range(160):
        current = log.read_text(errors="replace")
        if current != seen:
            print(current[len(seen):], end="", flush=True)
            seen = current
        if ("INTEL_PRESERVE_NATIVE_GATE_COMPARE_MATCHED" in current and
                "INTEL_LIVE_SESSION_UI_APPLIED" in current):
            if "STEAMPLAY_INTEL_SELECTOR_PROVIDER" not in env:
                print("Native gate activated and UI applied. Test Windows game launch and Celeste input.",
                      flush=True)
                return
            if "INTEL_SELECTOR_ROUTES_READY" in current:
                print("Native gate, UI and selector routes ready. Open a game's Compatibility tab.",
                      flush=True)
                return
        if "INTEL_LIVE_SESSION_UI_FAILED" in current:
            print("Native gate comparison intercepted, but UI swap failed.", flush=True)
            break
        time.sleep(0.25)
    if ("INTEL_PRESERVE_NATIVE_GATE_COMPARE_MATCHED" in seen and
            "INTEL_LIVE_SESSION_UI_APPLIED" in seen):
        print("INTEL_PRESERVE_CORE_ACTIVE_SELECTOR_NOT_CONFIRMED")
        print("Compatibility backend remains active. Selector registration did not confirm both native routes.")
        return
    print("INTEL_PRESERVE_BACKEND_NOT_CONFIRMED")
    if not seen:
        print("No injected-library marker: Steam may have ignored DYLD_INSERT_LIBRARIES.")
    elif "INTEL_PRESERVE_HID_ENTITLEMENT_PRESENT" not in seen:
        print("Original HID entitlement was not confirmed in the running process.")
    elif ("INTEL_PRESERVE_CLIENT_UUID_MISMATCH" in seen or
          "INTEL_PRESERVE_PROFILE_REJECTED" in seen):
        print("Loaded Steam client failed the audited UUID or instruction fingerprint.")
    elif "INTEL_PRESERVE_PROFILE_MATCHED" not in seen:
        print("The loaded client image was not resolved; no mismatch was established.")
    elif "INTEL_PRESERVE_INTERPOSER_CALLED" not in seen:
        print("Client located, but dyld did not call our comparison interposer.")
    elif "INTEL_PRESERVE_GATE_COMPARE_ARGUMENTS_NOT_MATCHED" in seen:
        print("Exact comparison call reached, but the expected linux operand was absent.")
    elif "INTEL_PRESERVE_NATIVE_GATE_COMPARE_MATCHED" not in seen:
        print("Interposer called, but not at the audited native compatibility comparison.")
    else:
        print("Native comparison intercepted, but the UI was not confirmed.")
    if process.poll() is not None:
        print("Initial Steam process exit:", process.returncode)
    else:
        print("Initial Steam process still alive:", process.pid)
    # Distinguish relaunching into another PID from an image lookup failure.
    ps = subprocess.run(["/bin/ps", "-axo", "pid,ppid,comm"],
                        text=True, capture_output=True)
    for line in ps.stdout.splitlines():
        if line.strip().endswith("/steam_osx"):
            print("INTEL_PRESERVE_PROCESS", line.strip())
    if console.stat().st_size:
        print(console.read_bytes()[-3000:].decode(errors="replace"))
    print("Runtime log:", log)
    print("Steam console:", console)
    raise RuntimeError("Steam launch does not prove that the backend is active.")


def merge_colon(existing, value):
    items = [item for item in existing.split(":") if item]
    if value not in items:
        items.insert(0,value)
    return ":".join(items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--appid", type=int, help="Known Windows-only app to test")
    group.add_argument("--all-windows", action="store_true", help="Native wildcard mapping")
    parser.add_argument("--native-selector", action="store_true",
                        help="Opt-in experimental native WebUI selector")
    parser.add_argument("--check-only", action="store_true",
                        help="Scan and build, without restoring or launching Steam")
    args = parser.parse_args()
    if not args.check_only and not args.all_windows and not (args.appid and 0 < args.appid < 2**32):
        parser.error("Choose --appid for a known Windows-only game, or --all-windows")
    if platform.system() != "Darwin" or platform.machine() != "x86_64":
        raise RuntimeError("Intel macOS required.")
    steam_stopped()
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    ensure_capstone()
    self_test()
    native = load("native_installer", ROOT / "scripts/install-intel-native.py")
    native.verify_current_profile()
    if not (TOOL / "compatibilitytool.vdf").is_file():
        raise RuntimeError("Existing SteamPlay-Intel compatibility tool is missing.")
    from macho_intel import intel_slice
    data = intel_slice(ACTIVE.parent / "steamclient.dylib")
    header, symbol = discover(data)
    selector_provider = None
    if args.native_selector:
        try:
            selector_provider = prepare_native_selector(data, symbol)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print("INTEL_SELECTOR_PREFLIGHT_UNAVAILABLE:", error, flush=True)
            raise RuntimeError("Selector preflight stopped before launching Steam. "
                               "Use the normal launcher without --native-selector for the working backend.") from error
    (STATE / "preserve-profile.h").write_text(header)
    lib = STATE / "libsteamplay-intel-preserve.dylib"
    candidate = STATE / ".libsteamplay-intel-preserve.dylib"
    provider = comparison_provider(symbol) if symbol == "_V_strnicmp" else None
    def compile_backend(with_selector):
        run("/usr/bin/clang", "-arch", "x86_64", "-dynamiclib", "-O2",
            "-Wl,-headerpad_max_install_names", "-I", ROOT / "intel", "-I", STATE,
            "-framework", "Security", "-framework", "CoreFoundation",
            *(["-DNP_ENABLE_SELECTOR", ROOT / "intel/preserve-selector.c"] if with_selector else []),
            ROOT / "intel/preserve-signature.c", ROOT / "intel/startup-handoff.c",
            *([provider] if provider else []), "-o", candidate)
    try:
        compile_backend(selector_provider is not None)
    except subprocess.CalledProcessError:
        if selector_provider is None:
            raise
        selector_provider = None
        print("INTEL_SELECTOR_BUILD_FAILED; compiling the working backend instead.", flush=True)
        compile_backend(False)
    if provider:
        # The provider's install name may use @loader_path, which would otherwise
        # be relative to our own directory. Change only our new library's reference.
        linked = [dep for dep in dependencies(candidate)
                  if Path(dep).name == provider.name]
        if len(linked) != 1:
            raise RuntimeError("Could not verify the linked Valve dependency")
        if linked[0] != str(provider):
            run("/usr/bin/install_name_tool", "-change", linked[0], provider, candidate)
    # Sign our own newly compiled library only; never sign a Valve file.
    run("/usr/bin/codesign", "-f", "-s", "-", candidate)
    run("/usr/bin/codesign", "--verify", "--strict", candidate)
    os.replace(candidate, lib)
    print("INTEL_PRESERVE_LIBRARY_BUILT")
    if args.check_only:
        return
    steam_stopped()
    # Existing installer uses checked backups and restores only its own changes.
    if native.MANIFEST.is_file():
        native.restore()
    elif native.STATE.exists():
        raise RuntimeError("Incomplete legacy installation; backups preserved.")
    if (SUP / "live-trial/canonical-signing-backup").exists():
        raise RuntimeError("An older signing trial must be restored first.")
    verify_valve(OUTER)
    verify_valve(ACTIVE)
    result = run("/usr/bin/codesign", "-d", "--xml", "--entitlements", "-", ACTIVE,
                 capture_output=True)
    import plistlib
    entitlements = {}
    for output in (result.stdout, result.stderr):
        start = output.find(b"<?xml")
        end = output.find(b"</plist>", start) if start >= 0 else -1
        if end >= 0:
            entitlements = plistlib.loads(output[start:end+len(b"</plist>")])
            break
        if output.startswith(b"bplist00"):
            entitlements = plistlib.loads(output)
            break
    if entitlements.get("com.apple.developer.hid.virtual.device") is not True:
        raise RuntimeError("Original Steam lacks its expected virtual HID entitlement.")
    prepare_session_ui(native)
    env = dict(os.environ)
    env.pop("STEAMPLAY_INTEL_PROBE_ONLY", None)
    for key in ("STEAMPLAY_INTEL_STARTUP_HANDOFF", "STEAMPLAY_INTEL_LIVE_TRIAL",
                "STEAMPLAY_INTEL_SESSION_UI", "STEAMPLAY_INTEL_RUNTIME_UI",
                "STEAMPLAY_INTEL_STATE_DIR"):
        env.pop(key, None)
    mapping = "%d 250 steamplay-intel-proton" % (0 if args.all_windows else args.appid)
    existing = env.get("STEAM_COMPAT_TOOL_MAPPINGS", "")
    if existing and existing != mapping:
        raise RuntimeError("Existing external compatibility mapping; not overwriting it.")
    env["STEAM_COMPAT_TOOL_MAPPINGS"] = mapping
    env["STEAM_EXTRA_COMPAT_TOOLS_PATHS"] = merge_colon(
        env.get("STEAM_EXTRA_COMPAT_TOOLS_PATHS", ""), str(TOOL.parent))
    env["DYLD_INSERT_LIBRARIES"] = merge_colon(env.get("DYLD_INSERT_LIBRARIES", ""), str(lib))
    # Reuse the established checked UI swap, never the signing handoff.
    env["STEAMPLAY_INTEL_STATE_DIR"] = str(STATE)
    env["STEAMPLAY_INTEL_ACTIVE_EXE"] = str(ACTIVE)
    env["STEAMPLAY_INTEL_SESSION_UI"] = "1"
    env["STEAMPLAY_INTEL_TRIAL_LOG"] = str(STATE / "trial.log")
    env.pop("STEAMPLAY_INTEL_SELECTOR_PROVIDER", None)
    if selector_provider:
        env["STEAMPLAY_INTEL_SELECTOR_PROVIDER"] = str(selector_provider)
    env["STEAMPLAY_INTEL_PRESERVE_LIB"] = str(lib)
    env["STEAMPLAY_INTEL_PRESERVE_EXE"] = str(ACTIVE)
    env["STEAMPLAY_INTEL_PRESERVE_LOG"] = str(STATE / "trial.log")
    print("INTEL_PRESERVE_VALVE_SIGNATURE_VERIFIED")
    print("Launching Valve's original executable with mapping:", mapping, flush=True)
    launch_and_report(env)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("SteamPlay-Intel:", error, file=sys.stderr)
        sys.exit(1)
