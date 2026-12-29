#!/bin/bash
# Test Windows executables in an isolated, temporary Wine prefix. Never use ~/.wine.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WINE="$ROOT/build/wine-install/bin/wine"
SERVER="$ROOT/build/wine-install/bin/wineserver"
test -x "$WINE"
test -x "$SERVER"
test "$(uname -m)" = x86_64
WORK="$(mktemp -d "${RUNNER_TEMP:-/tmp}/steamplay-intel-smoke.XXXXXX")"
export WINEPREFIX="$WORK/prefix"
export WINEARCH=win64
export WINEDLLOVERRIDES='mscoree,mshtml='
export WINEDEBUG=-all
cleanup() {
    "$SERVER" -k >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT
cat > "$WORK/probe.c" <<'EOF'
#include <windows.h>
#include <stdio.h>
int main(void) {
    printf("STEAMPLAY_INTEL_OK %u-bit\n", (unsigned)(sizeof(void *) * 8));
    return sizeof(void *) == EXPECTED_BYTES ? 0 : 1;
}
EOF
/usr/bin/lipo "$WINE" -verify_arch x86_64
"$WINE" --version
i686-w64-mingw32-gcc -DEXPECTED_BYTES=4 "$WORK/probe.c" -o "$WORK/probe32.exe"
x86_64-w64-mingw32-gcc -DEXPECTED_BYTES=8 "$WORK/probe.c" -o "$WORK/probe64.exe"
file "$WORK/probe32.exe" "$WORK/probe64.exe"
# Bound each process even on macOS, where GNU timeout may not exist.
python3 - "$WINE" "$WORK" <<'PY'
import os
import subprocess
import sys
wine, work = sys.argv[1:]
for bits in (64, 32):
    p = subprocess.run([wine, os.path.join(work, f"probe{bits}.exe")],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=180, check=False)
    print(p.stdout, end="", flush=True)
    if p.returncode or f"STEAMPLAY_INTEL_OK {bits}-bit" not in p.stdout:
        raise SystemExit(f"{bits}-bit Windows executable failed (exit {p.returncode})")
print("Both Windows architectures executed successfully.")
PY
