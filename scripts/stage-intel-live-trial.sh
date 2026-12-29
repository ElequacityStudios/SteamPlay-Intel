#!/bin/bash
# Stage a separately signed copy of the active Steam bundle, never the original.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SUP="$HOME/Library/Application Support/SteamPlay-Intel/live-trial"
STEAM="$HOME/Library/Application Support/Steam"
SRC="$STEAM/Steam.AppBundle/Steam"
test -f "$SRC/Contents/MacOS/steam_osx"
test -f "$SRC/Contents/MacOS/steamclient.dylib"
test -f "$STEAM/compatibilitytools.d/steamplay-intel-proton/compatibilitytool.vdf"
if pgrep -x steam_osx >/dev/null 2>&1 || pgrep -x steam >/dev/null 2>&1; then
    echo "Quit Steam completely before staging the live trial." >&2
    exit 1
fi
mkdir -p "$SUP"
tmp="$(mktemp -d "$SUP/.stage.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
app="$tmp/SteamPlay-Intel Trial.app"
# Strip resource forks and extended attributes from the trial copy only.
/usr/bin/ditto --norsrc --noextattr "$SRC" "$app"
/usr/bin/xattr -cr "$app"
lib="$tmp/libsteamplay-intel-live.dylib"
cp "$ROOT/build/webui/libsteamplay-intel-live.dylib" "$lib"
/usr/bin/xattr -c "$lib"
/usr/bin/codesign -f -s - "$lib"
# codesign can interpret Steam's nonstandard bundle layout as nested code.
# Sign an independent Mach-O file, not the bundle or its cached web assets.
exe="$tmp/steam_osx"
cp -pL "$app/Contents/MacOS/steam_osx" "$exe"
/usr/bin/xattr -c "$exe"
/usr/bin/lipo "$exe" -verify_arch x86_64
/usr/bin/codesign -f -s - "$exe"
/usr/bin/codesign --verify --strict "$exe"
/usr/bin/codesign --verify --strict "$lib"
# Replace only the copied executable. The launcher uses direct exec, not
# LaunchServices, so do not attempt to sign the entire application bundle.
mv -f "$exe" "$app/Contents/MacOS/steam_osx"
echo "INTEL_TRIAL_EXECUTABLE_SIGNATURE_OK"
# Replace only our own trial after all new signatures verify.
if [ -e "$SUP/SteamPlay-Intel Trial.app" ]; then
    backup="$(mktemp -d "$SUP/.previous.XXXXXX")"
    for item in "SteamPlay-Intel Trial.app" "libsteamplay-intel-live.dylib" "Launch Trial.command" "Probe Trial.command"; do
        if [ -e "$SUP/$item" ]; then mv "$SUP/$item" "$backup/$item"; fi
    done
    echo "Previous trial preserved in a local backup."
fi
mv "$app" "$SUP/SteamPlay-Intel Trial.app"
mv "$lib" "$SUP/libsteamplay-intel-live.dylib"
cat > "$SUP/Launch Trial.command" <<'EOF'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if pgrep -x steam_osx >/dev/null 2>&1 || pgrep -x steam >/dev/null 2>&1; then
    echo "Quit Steam completely before launching this trial."
    exit 1
fi
export STEAMPLAY_INTEL_LIVE_TRIAL=1
export STEAMPLAY_INTEL_ACTIVE_EXE="$HOME/Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS/steam_osx"
export STEAMPLAY_INTEL_TRIAL_LOG="$PWD/trial.log"
export STEAM_EXTRA_COMPAT_TOOLS_PATHS="$HOME/Library/Application Support/Steam/compatibilitytools.d"
export DYLD_INSERT_LIBRARIES="$PWD/libsteamplay-intel-live.dylib"
: > "$STEAMPLAY_INTEL_TRIAL_LOG"
exec "$PWD/SteamPlay-Intel Trial.app/Contents/MacOS/steam_osx"
EOF
chmod 755 "$SUP/Launch Trial.command"
cat > "$SUP/Probe Trial.command" <<'EOF'
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export STEAMPLAY_INTEL_PROBE_ONLY=1
exec "$PWD/Launch Trial.command"
EOF
chmod 755 "$SUP/Probe Trial.command"
echo "INTEL_LIVE_TRIAL_STAGED_OK"
echo "Launch the separate trial with Launch Trial.command; normal Steam was not changed."
