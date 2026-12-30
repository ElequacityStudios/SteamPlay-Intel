#!/usr/bin/env python3
"""Offline tests of the stable-release selection rules."""
import importlib.util
from pathlib import Path
import copy
module=Path(__file__).resolve().parents[1]/"scripts/app-update.py"
spec=importlib.util.spec_from_file_location("updater",module)
u=importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
asset={"name":"SteamPlay-Intel-0.1.11-intel.dmg","digest":"sha256:"+"a"*64,
       "browser_download_url":"https://github.com/"+u.REPO+"/releases/download/v0.1.11/SteamPlay-Intel-0.1.11-intel.dmg"}
release={"tag_name":"v0.1.11","draft":False,"prerelease":False,"assets":[asset]}
def check(value, current="0.1.10"):
    u.fetch_release=lambda:value
    return u.latest(current)
assert check(None) is None
assert check(release)["version"]=="0.1.11"
assert check(release,"0.1.11") is None
assert check(release,"0.1.12") is None
assert check(release,"0.1.9")["version"]=="0.1.11"
for change in ({"draft":True},{"prerelease":True},{"tag_name":"nightly"},{"assets":[]}):
    assert check(dict(release,**change)) is None
for change in ({"digest":None},{"digest":"sha256:bad"},{"name":"SteamPlay-Intel-0.1.11-intel-test.dmg"},
               {"browser_download_url":"https://example.com/SteamPlay-Intel-0.1.11-intel.dmg"}):
    bad=copy.deepcopy(release)
    bad["assets"][0].update(change)
    assert check(bad) is None
print("INTEL_APP_UPDATE_RELEASE_SELECTION_OK")
