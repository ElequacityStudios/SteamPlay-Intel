#!/bin/bash
# Stage a manifest-only experiment. Never alter, sign, launch or inject into Steam.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STEAM="$HOME/Library/Application Support/Steam"
PARENT="$STEAM/compatibilitytools.d"
TOOL="steamplay-intel-proton"
DEST="$PARENT/$TOOL"
MARKER=".steamplay-intel-registration-trial"

require_stopped() {
    if pgrep -x steam_osx >/dev/null 2>&1 || pgrep -x steam >/dev/null 2>&1; then
        echo "Quit Steam completely before staging or removing the trial tool." >&2
        exit 1
    fi
}

case "${1:-}" in
    stage)
        require_stopped
        test -d "$STEAM"
        SRC="$ROOT/build/intel-tool/$TOOL"
        test -x "$SRC/run"
        test -x "$SRC/runtime/bin/wine"
        test -s "$SRC/compatibilitytool.vdf"
        test -s "$SRC/toolmanifest.vdf"
        if [ -e "$DEST" ] || [ -L "$DEST" ]; then
            echo "Destination already exists; inspect it or remove the managed trial first." >&2
            exit 1
        fi
        mkdir -p "$PARENT"
        # Create staging outside the scan directory, but on the same volume.
        tmp="$(mktemp -d "$STEAM/.steamplay-intel-stage.XXXXXX")"
        trap 'rm -rf "$tmp"' EXIT
        cp -a "$SRC/." "$tmp/"
        printf '%s\n' 'steamplay-intel-registration-trial-v1' > "$tmp/$MARKER"
        /usr/bin/lipo "$tmp/runtime/bin/wine" -verify_arch x86_64
        "$tmp/runtime/bin/wine" --version
        require_stopped
        test ! -e "$DEST"
        test ! -L "$DEST"
        mv "$tmp" "$DEST"
        echo "INTEL_MANIFEST_STAGED_OK"
        echo "Start Steam normally and inspect compatibility choices. Registration is not yet proven."
        ;;
    inspect)
        if [ -f "$DEST/$MARKER" ] && [ -f "$DEST/compatibilitytool.vdf" ]; then
            echo "INTEL_MANIFEST_PRESENT"
        else
            echo "INTEL_MANIFEST_NOT_STAGED"
        fi
        # Only report whether our unique identifier occurred in Steam logs. Do not
        # upload or print actual log lines, library contents, account IDs or tokens.
        python3 - "$STEAM/logs" "$TOOL" <<'PY'
from pathlib import Path
import sys
root, tool = Path(sys.argv[1]), sys.argv[2]
count = 0
for path in root.glob("*.txt"):
    if not path.is_file() or path.is_symlink():
        continue
    try:
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 4 * 1024 * 1024))
            count += f.read().lower().count(tool.encode())
    except OSError:
        continue
print("INTEL_STEAM_LOG_TOOL_MENTIONS=" + str(count))
print("A mention is not proof of registration; confirm in Steam's UI.")
PY
        ;;
    remove)
        require_stopped
        test -d "$DEST"
        test ! -L "$DEST"
        test -f "$DEST/$MARKER"
        # Keep the tool as a backup outside the scan directory; no prefix deletion.
        backup="$(mktemp -d "$STEAM/.steamplay-intel-backup.XXXXXX")"
        mv "$DEST" "$backup/$TOOL"
        echo "INTEL_MANIFEST_REMOVED_FROM_SCAN_OK"
        echo "Tool backed up outside compatibilitytools.d; game prefixes unchanged."
        ;;
    *) echo "Use stage, inspect or remove." >&2; exit 64 ;;
esac
