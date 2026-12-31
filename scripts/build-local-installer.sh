#!/bin/bash
# Build the small native backend and SwiftUI installer locally. No CI or Wine rebuild.
set -euo pipefail
export PATH="/opt/local/bin:/opt/local/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
test "$(uname -m)" = x86_64 || { echo "This build is for Intel macOS."; exit 1; }
for cmd in git python3 cmake ninja clang xcrun; do
    command -v "$cmd" >/dev/null || { echo "Missing required command: $cmd"; exit 1; }
done
# Do not replace a bundle while its old SwiftUI process is still alive.
if /usr/bin/pgrep -x SteamPlay-Intel >/dev/null; then
    echo "Quit SteamPlay-Intel.app completely (Command-Q), then rerun this script."
    exit 1
fi
revision="$(git rev-parse --verify HEAD)"
echo "Building SteamPlay-Intel revision $revision"
git submodule update --init --recursive
work="$(mktemp -d "$ROOT/.installer-build.XXXXXX")"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/webui"
echo "Checking local Steam build and resolving Intel interfaces..."
python3 -m venv "$work/venv"
"$work/venv/bin/python" -m pip install --disable-pip-version-check --only-binary=:all: capstone==5.0.6
"$work/venv/bin/python" scripts/discover-intel-webui.py \
  --profile notproton/signatures/macos.arm64/1790904859.json --output "$work/profile.json"
python3 scripts/generate-intel-webui-profile.py "$work/profile.json" "$work/webui/intel-webui-profile.h"
python3 scripts/generate-intel-gate-from-webui.py "$work/profile.json" "$work/webui/generated-profile.h"
echo "Building native backend (no Wine build)..."
git clone --quiet --no-checkout https://github.com/capstone-engine/capstone.git "$work/capstone"
git -C "$work/capstone" checkout --quiet accf4df62f1fba6f92cae692985d27063552601c
cmake -S "$work/capstone" -B "$work/capstone-build" -G Ninja \
  -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=x86_64 -DBUILD_SHARED_LIBS=OFF \
  -DCAPSTONE_BUILD_TESTS=OFF -DCAPSTONE_BUILD_CSTOOL=OFF \
  -DCAPSTONE_ARCHITECTURE_DEFAULT=OFF -DCAPSTONE_X86_SUPPORT=ON
cmake --build "$work/capstone-build" --parallel "$(sysctl -n hw.ncpu)"
cap="$(find "$work/capstone-build" -name libcapstone.a -type f | head -n 1)"
test -n "$cap"
git clone --quiet --no-checkout https://github.com/jmpews/Dobby.git "$work/dobby"
git -C "$work/dobby" checkout --quiet 5dfc8546954ce3b3198132ab13fddb89ee92cdd7
cmake -S "$work/dobby" -B "$work/dobby-build" -G Ninja \
  -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=x86_64 -DCMAKE_OSX_DEPLOYMENT_TARGET=14.0
cmake --build "$work/dobby-build" --target dobby_static --parallel "$(sysctl -n hw.ncpu)"
lib="$(find "$work/dobby-build" -name libdobby.a -type f | head -n 1)"
test -n "$lib"
clang -arch x86_64 -dynamiclib "-DNP_BUILD_REVISION=\"$revision\"" -Iintel -I"$work/webui" \
  -I"$work/capstone/include" -I"$work/dobby/include" \
  -Inotproton/dylib/core -Inotproton/dylib/util \
  intel/live.c intel/ui-runtime.c intel/startup-handoff.c intel/webui.c intel/rtti.c intel/gate.c \
  notproton/dylib/core/macho.c notproton/dylib/util/log.c notproton/dylib/util/file.c "$cap" "$lib" -lc++ \
  -Wl,-rpath,@loader_path -o "$work/webui/libsteamplay-intel-live.dylib"
/usr/bin/lipo "$work/webui/libsteamplay-intel-live.dylib" -verify_arch x86_64
clang -arch x86_64 -DNP_UI_TRANSFORM_ONLY intel/ui-runtime.c tests/intel-ui-runtime.c -o "$work/ui-fixture"
python3 scripts/test-intel-ui-runtime.py "$work/ui-fixture"
clang -arch x86_64 -DNP_STARTUP_SWAP_ONLY intel/startup-handoff.c tests/intel-startup-handoff.c -o "$work/handoff-fixture"
python3 scripts/test-intel-startup-handoff.py "$work/handoff-fixture"
clang -arch x86_64 -O2 -Iintel tests/intel-webui-bool-abi.c -o "$work/webui-bool-fixture"
"$work/webui-bool-fixture"
clang -arch x86_64 -O2 -Iintel tests/intel-request-string.c -o "$work/request-string-fixture"
"$work/request-string-fixture"
clang -arch x86_64 -O2 -Iintel tests/intel-default-tool.c -o "$work/default-tool-fixture"
"$work/default-tool-fixture"
clang -arch x86_64 -O2 -Iintel tests/intel-startup-refresh.c -o "$work/startup-refresh-fixture"
"$work/startup-refresh-fixture"
clang -arch x86_64 -O2 -Iintel tests/intel-insert-filter.c -o "$work/insert-filter-fixture"
"$work/insert-filter-fixture"
python3 scripts/test-current-intel-ui.py
python3 tests/test-app-update.py
echo "Building native SwiftUI installer..."
app="$work/SteamPlay-Intel.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp app/Info.plist "$app/Contents/Info.plist"
for script in install-intel-native.py diagnose-intel-native.py inspect-intel-live-trial.py install-intel-bridge.py manage-intel.py runtime-payload.py release_deps.py macho_intel.py prefix-manager.py app-update.py; do
    python3 -m py_compile "scripts/$script"
    cp "scripts/$script" "$app/Contents/Resources/"
done
cp intel/tool/run "$app/Contents/Resources/intel-run.sh"
cp intel/tool/run-wrapper.sh "$app/Contents/Resources/intel-run-wrapper.sh"
python3 - "$app/Contents/Resources" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0,"scripts")
from release_deps import winetricks_into
winetricks_into(Path(sys.argv[1]))
PY
cp tests/test-intel-runner.py "$app/Contents/Resources/test-intel-runner.py"
if [ "${STEAMPLAY_INTEL_BUNDLE_RUNTIME:-0}" = 1 ]; then
    python3 scripts/runtime-payload.py package "$app/Contents/Resources"
    PYTHONDONTWRITEBYTECODE=1 "$app/Contents/Resources/runtime-payload/python/bin/python3" -B "$app/Contents/Resources/test-intel-runner.py" "$app/Contents/Resources/intel-run.sh"
fi
cp notproton/app/Sources/NotProtonApp/Resources/valve-packages.manifest "$app/Contents/Resources/"
cp "$work/webui/libsteamplay-intel-live.dylib" "$app/Contents/Resources/"
/usr/bin/codesign -f -s - "$app/Contents/Resources/libsteamplay-intel-live.dylib"
/usr/libexec/PlistBuddy -c "Add :SteamPlayIntelBuildRevision string $revision" "$app/Contents/Info.plist"
python3 - "$app/Contents/Resources" "$revision" <<'PY'
import hashlib, json, pathlib, sys
resources = pathlib.Path(sys.argv[1])
revision = sys.argv[2]
payload = (resources / "libsteamplay-intel-live.dylib").read_bytes()
assert ("STEAMPLAY_INTEL_BUILD=" + revision).encode() in payload, "Compiled backend revision missing"
(resources / "build-info.json").write_text(json.dumps({
    "revision": revision, "sha256": hashlib.sha256(payload).hexdigest()
}, indent=2) + "\n")
print("INTEL_PACKAGED_BACKEND_VERIFIED", revision)
PY
xcrun swiftc -parse-as-library -target x86_64-apple-macos14.0 -O \
  -framework SwiftUI -framework AppKit app/SteamPlayIntel.swift -o "$app/Contents/MacOS/SteamPlay-Intel"
/usr/bin/plutil -lint "$app/Contents/Info.plist"
/usr/bin/codesign -f -s - "$app"
/usr/bin/codesign --verify --strict "$app"
mkdir -p "$HOME/Applications"
archive="$HOME/Library/Application Support/SteamPlay-Intel/installer-archives"
mkdir -p "$archive"
dest="$HOME/Applications/SteamPlay-Intel.app"
if /usr/bin/pgrep -x SteamPlay-Intel >/dev/null; then
    echo "Quit SteamPlay-Intel.app before replacing the installer."
    exit 1
fi
# Move only our old automatically generated backups outside Applications, and
# unregister them so Spotlight cannot launch an obsolete installer.
lsregister="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
archive_app() {
    local src="$1" id backup
    id="$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$src/Contents/Info.plist" 2>/dev/null || true)"
    test "$id" = org.elequacity.steamplay-intel || return 1
    backup="$(mktemp -d "$archive/installer.XXXXXX")"
    "$lsregister" -u "$src" || true
    mv "$src" "$backup/SteamPlay-Intel.app"
}
for old in "$HOME/Applications"/.steamplay-intel-old.*/SteamPlay-Intel.app; do
    [ -d "$old" ] || continue
    if archive_app "$old"; then rmdir "$(dirname "$old")" 2>/dev/null || true; fi
done
if [ -e "$dest" ]; then
    archive_app "$dest" || { echo "Destination is an unrelated app."; exit 1; }
fi
mv "$app" "$dest"
"$lsregister" -f "$dest" || true
echo "INTEL_LOCAL_INSTALLER_APP_READY $revision"
open -n "$dest"
