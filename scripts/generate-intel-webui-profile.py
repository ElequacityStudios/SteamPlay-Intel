#!/usr/bin/env python3
"""Generate the native WebUI profile only for the Intel build we actually audited."""
import json
from pathlib import Path
import sys

EXPECTED = {
    "register": ("0x934a6", "f4969c15615736b314048b0007ff9e8263293f6f8d2400cc7210c1337dd16033"),
    "dispatch": ("0x93694", "609193ff0cc252c1a05da6cf79a5590bd359d0930efa89842e53fd1bc37bb820"),
    "response": ("0x93b60", "712d0749a394416768c9b2fc1d5a119c8cad09754afbd0ac1777e97b41a3234f"),
    "accessor": ("0x9323c", "0b5a35514f5b0c48d50ef776e2776ff0b813e3651808b4cb31be3e9745b96ff3"),
    "parser": ("0xb65728", "764a7a6b323957809d674fb5bc94855a4791852bdb6b9661eb2186e976e7bd5e"),
    "lookup": ("0x94208", "bc60c6f1ac670a1147495f234a98ff2c6e26814ffc9c31ff047457a54b67b4e2"),
    "mapping_get": ("0x681d78", "36aaef8b61fad6ae60690a11e2674f8dfe1344452b15a4b4931fad5b8f87fccf"),
    "mapping_set": ("0x680a90", "82d8d91b6f168956b10ed5109dff7dcdd7d219b7a5e64b7e864870900c9a9ed7"),
    "app_tool": ("0x681bb0", "7101e71752c57e7e4941a816d4d257270ff78c3b995f54623f2e6e3093acf81f"),
    "valid_platforms": ("0x680564", "1c6af97c83b7851b9e6397689a273668126f7d505a419ead4f190e69d115dd08"),
}
def require(ok, message):
    if not ok:
        raise SystemExit(message)
def arr(value, size):
    b = bytes.fromhex(value)
    require(len(b) == size, "bad fingerprint")
    return "{" + ",".join("0x%02x" % v for v in b) + "}"
data = json.loads(Path(sys.argv[1]).read_text())
require(data["arch"] == "x86_64", "wrong architecture")
functions = data["functions"]
def only(name):
    candidates = functions[name]
    require(len(candidates) == 1, "ambiguous " + name)
    return candidates[0]
require(len(data["shared_calls"]) == 1, "ambiguous registry lookup")
require(len(data["registry_accessors"]) == 1 and data["registry_accessors"][0]["sites"] == 31,
        "registry accessor evidence changed")
parser = [p["target"] for p in data["parse_candidates"] if p["target"]["relative"] == EXPECTED["parser"][0]]
require(len(parser) == 1, "parser evidence changed")
entries = {
    "register": only("CWebUIJobDispatcher::RegisterHandler"),
    "dispatch": only("CWebUITransport::DispatchJob"),
    "response": only("CWebUIMsgJob::SendResponse"),
    "accessor": data["registry_accessors"][0]["function"],
    "parser": parser[0],
    "lookup": data["shared_calls"][0]["function"],
    "mapping_get": only("CCompatManager::FindMapping"),
    "mapping_set": only("CCompatManager::InternalSpecifyCompatTool"),
    "app_tool": only("CCompatManager::FindToolForTargetApp"),
    "valid_platforms": only("CCompatManager::GetValidPlatforms"),
}
require(all(len(v) == 1 for v in data["message_type_strings"].values()) and
        len(data["message_type_strings"]) == 5, "RTTI evidence changed")
out = ["#pragma once", '#include "gate.h"']
for key, entry in entries.items():
    expected = EXPECTED[key]
    require((entry["relative"], entry["prefix_sha256"]) == expected and entry["prefix_size"] == 64,
            "Steam changed: " + key)
    out.append("static const struct np_intel_gate_profile np_profile_%s = {" % key)
    out.append("  .uuid = %s, .entry_offset = %s, .enabled_offset = 0x810," % (arr(data["uuid"], 16), expected[0]))
    out.append("  .prefix_sha256 = %s };" % arr(expected[1], 32))
lookup = data["native_tool_lookup"]
require(lookup["corroborated"] and lookup["function"]["relative"] == "0x680692"
        and lookup["function"]["prefix_size"] == 64, "native name lookup evidence changed")
entry = lookup["function"]
out.append("static const struct np_intel_gate_profile np_profile_tool_lookup = {")
out.append("  .uuid = %s, .entry_offset = %s, .enabled_offset = 0x810," % (arr(data["uuid"], 16), entry["relative"]))
out.append("  .prefix_sha256 = %s };" % arr(entry["prefix_sha256"], 32))
oslist = data["oslist_entry"]
require(oslist["corroborated"] and oslist["function"]["relative"] == "0x682054"
        and oslist["function"]["prefix_size"] == 64, "native OS-list gate evidence changed")
entry = oslist["function"]
out.append("static const struct np_intel_gate_profile np_profile_oslist_entry = {")
out.append("  .uuid = %s, .entry_offset = %s, .enabled_offset = 0x810," % (arr(data["uuid"], 16), entry["relative"]))
out.append("  .prefix_sha256 = %s };" % arr(entry["prefix_sha256"], 32))
path = Path(sys.argv[2])
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text("\n".join(out) + "\n")
print("INTEL_WEBUI_PROFILE_VERIFIED")
