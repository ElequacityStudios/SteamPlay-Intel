#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WINE="$ROOT/build/wine-install"
SHIM="$ROOT/build/bridge/steam.exe"
OUT="$ROOT/build/intel-tool/steamplay-intel-proton"
test -x "$WINE/bin/wine"
test -x "$WINE/bin/wineserver"
test -s "$SHIM"
for arch in i386 x86_64; do
    test -s "$WINE/lib/wine/$arch-windows/lsteamclient.dll"
done
test -s "$WINE/lib/wine/x86_64-unix/lsteamclient.so"
mkdir -p "$OUT/runtime" "$OUT/bridge"
cp -a "$WINE/." "$OUT/runtime/"
cp -p "$SHIM" "$OUT/bridge/steam.exe"
install -m 755 "$ROOT/intel/tool/run" "$OUT/run"
install -m 644 "$ROOT/intel/tool/compatibilitytool.vdf" "$ROOT/intel/tool/toolmanifest.vdf" "$OUT/"
/usr/bin/lipo "$OUT/runtime/bin/wine" -verify_arch x86_64
"$OUT/runtime/bin/wine" --version
echo "INTEL_TOOL_ASSEMBLY_OK"
