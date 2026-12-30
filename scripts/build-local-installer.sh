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
clang -arch x86_64 -dynamiclib -Iintel -I"$work/webui" \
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
echo "Building native SwiftUI installer..."
app="$work/SteamPlay-Intel.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
cp app/Info.plist "$app/Contents/Info.plist"
for script in install-intel-native.py diagnose-intel-native.py inspect-intel-live-trial.py; do
    python3 -m py_compile "scripts/$script"
    cp "scripts/$script" "$app/Contents/Resources/"
done
cp "$work/webui/libsteamplay-intel-live.dylib" "$app/Contents/Resources/"
/usr/bin/codesign -f -s - "$app/Contents/Resources/libsteamplay-intel-live.dylib"
xcrun swiftc -parse-as-library -target x86_64-apple-macos14.0 -O \
  -framework SwiftUI -framework AppKit app/SteamPlayIntel.swift -o "$app/Contents/MacOS/SteamPlay-Intel"
/usr/bin/plutil -lint "$app/Contents/Info.plist"
/usr/bin/codesign -f -s - "$app"
/usr/bin/codesign --verify --strict "$app"
mkdir -p "$HOME/Applications"
dest="$HOME/Applications/SteamPlay-Intel.app"
if [ -e "$dest" ]; then
    id="$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$dest/Contents/Info.plist" 2>/dev/null || true)"
    test "$id" = org.elequacity.steamplay-intel || { echo "Destination is an unrelated app."; exit 1; }
    backup="$(mktemp -d "$HOME/Applications/.steamplay-intel-old.XXXXXX")"
    mv "$dest" "$backup/SteamPlay-Intel.app"
fi
mv "$app" "$dest"
echo "INTEL_LOCAL_INSTALLER_APP_READY"
open "$dest"
