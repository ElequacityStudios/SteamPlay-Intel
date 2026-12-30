#!/usr/bin/env python3
"""Update only the compatibility runner/bridge using its verified installer."""
import importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location("bridge", Path(__file__).with_name("install-intel-bridge.py"))
bridge=importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
bridge.install()
print("RUNNER_HOTFIX_INSTALLED")
