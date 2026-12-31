#!/usr/bin/env python3
"""Synthetic regression tests for bounded UI repairs, no Steam writes."""
import importlib.util
from pathlib import Path
import sys
import tempfile
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
spec=importlib.util.spec_from_file_location("native",ROOT/"install-intel-native.py")
native=importlib.util.module_from_spec(spec); spec.loader.exec_module(native)
def fixture(gate):
    return (
        (gate+b"&&o.push({title:A(\x60#AppProperties_CompatibilityPage\x60),route:Z.AppProperties.Compatibility()});")*2+
        b"Compatibility:{visible:t&&"+gate+b",title:A(\x60#Settings_Page_Compatibility\x60)};"+
        b"function wAr(e){return "+gate+b"?(0,Y.jsxs)(Ja,{label:A(\x60#Settings_SteamPlay_SteamPlay\x60)}):null};"+
        b"get is_invalid_os_type(){return this.most_available_per_client_data.is_invalid_os_type};"+
        gate+b"; unrelated();"
    )
def check():
    for gate in (b"gt()",b"otherGate$()"):
        original=fixture(gate)
        staged=native.compatibility_ui_bytes(original)
        assert staged.count(gate)==1 and staged.count(b"true")==4
        final=native.library_ui_bytes(staged)
        assert b"get is_invalid_os_type(){return false}" in final
        assert original.endswith(gate+b"; unrelated();")
        for bad in (original.replace(b"#Settings_Page_Compatibility",b"#other"),
                    original+original,
                    original.replace(b"return "+gate+b"?",b"return different()?"),
                    original.replace(b"most_available_per_client_data.is_invalid_os_type",b"unknown")):
            try: native.compatibility_ui_bytes(bad)
            except RuntimeError: pass
            else: raise AssertionError("Unexpected UI layout accepted")
    print("INTEL_CURRENT_UI_TRANSFORM_TEST_OK")
if __name__=="__main__": check()
