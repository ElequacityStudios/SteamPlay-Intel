#!/usr/bin/env python3
"""Repair the current Steam client with the existing signed installer backend.
No runtime replacement, app rebuild or changes to local renderer overlays.
"""
import os
from pathlib import Path
import subprocess
import sys
import importlib.util
ROOT=Path(__file__).resolve().parent
RES=Path.home()/"Applications/SteamPlay-Intel.app/Contents/Resources"
if not RES.is_dir():
    raise SystemExit("Installed SteamPlay-Intel.app not found.")
os.environ["STEAMPLAY_INTEL_BACKEND_SOURCE"]=str(RES/"libsteamplay-intel-live.dylib")
os.environ["STEAMPLAY_INTEL_REQUIRE_BUILD_INFO"]="1"
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module
native=load("native","install-intel-native.py")
bridge=load("bridge","install-intel-bridge.py")
try:
    native.stopped()
    native.verify_current_profile()
    native.packaged_payload()
    bridge.check_tool()
    subprocess.run([sys.executable,str(ROOT/"test-current-intel-ui.py")],check=True)
    # Native repair validates exact current executable and UI bytes; the
    # installed tool and every game prefix remain untouched.
    native.repair(runtime_ui=True)
    native.set_backend_mode(True)
    print("INTEL_BETA_NATIVE_REPAIR_OK")
except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as e:
    print("SteamPlay-Intel:",e,file=sys.stderr)
    sys.exit(1)
