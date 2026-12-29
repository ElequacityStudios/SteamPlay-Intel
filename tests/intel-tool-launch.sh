#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TOOL="$ROOT/build/intel-tool/steamplay-intel-proton"
WORK="$(mktemp -d "${RUNNER_TEMP:-/tmp}/intel-tool-test.XXXXXX")"
cleanup() {
    WINEPREFIX="$WORK/data/pfx" "$TOOL/runtime/bin/wineserver" -k >/dev/null 2>&1 || true
    WINEPREFIX="$WORK/data/pfx" "$TOOL/runtime/bin/wineserver" -w >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT
export STEAM_COMPAT_DATA_PATH="$WORK/data"
export STEAM_COMPAT_INSTALL_PATH="$WORK/game"
export STEAM_COMPAT_APP_ID=0
export WINEDLLOVERRIDES='mscoree,mshtml='
export WINEDEBUG=-all
mkdir -p "$STEAM_COMPAT_INSTALL_PATH"
test "$("$TOOL/run" getcompatpath)" = "$STEAM_COMPAT_DATA_PATH"
# An unknown pre-existing prefix must not be modified.
mkdir -p "$STEAM_COMPAT_DATA_PATH/pfx"
if "$TOOL/run" run invalid.exe; then exit 1; else test "$?" -eq 65; fi
rmdir "$STEAM_COMPAT_DATA_PATH/pfx"
cat > "$WORK/probe.c" <<'EOF'
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv) {
    if (argc != 2 || strcmp(argv[1], "argument with spaces")) return 1;
    printf("INTEL_LAUNCHER_OK %u-bit\n", (unsigned)(sizeof(void *) * 8));
    return 0;
}
EOF
i686-w64-mingw32-gcc "$WORK/probe.c" -o "$STEAM_COMPAT_INSTALL_PATH/probe32.exe"
x86_64-w64-mingw32-gcc "$WORK/probe.c" -o "$STEAM_COMPAT_INSTALL_PATH/probe64.exe"
python3 - "$TOOL/run" "$STEAM_COMPAT_INSTALL_PATH" <<'PY'
import os, subprocess, sys
run, game = sys.argv[1:]
for bits, verb in ((64, "run"), (32, "waitforexitandrun")):
    p = subprocess.run([run, verb, os.path.join(game, f"probe{bits}.exe"), "argument with spaces"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180)
    print(p.stdout, end="", flush=True)
    if p.returncode or f"INTEL_LAUNCHER_OK {bits}-bit" not in p.stdout:
        raise SystemExit(f"launcher failed for {bits}-bit program: {p.returncode}")
PY
test -s "$STEAM_COMPAT_DATA_PATH/.steamplay-intel"
echo "INTEL_TOOL_LAUNCH_PROTOCOL_OK"
