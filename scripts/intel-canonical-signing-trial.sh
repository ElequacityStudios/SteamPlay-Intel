#!/bin/bash
# Opt-in, temporary local signing of the actual Steam client executable.
# Does not change global macOS security policy, Steam dylibs or update settings.
set -euo pipefail
SUP="$HOME/Library/Application Support/SteamPlay-Intel/live-trial"
EXE="$HOME/Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS/steam_osx"
LIB="$SUP/libsteamplay-intel-live.dylib"
STATE="$SUP/canonical-signing-backup"
DIR="$(dirname "$EXE")"

hash() { /usr/bin/shasum -a 256 "$1" | /usr/bin/awk '{print $1}'; }
steam_running() { /usr/bin/pgrep -x steam_osx >/dev/null 2>&1 || /usr/bin/pgrep -x steam >/dev/null 2>&1; }
require_stopped() {
    if steam_running; then
        echo "Quit Steam completely first." >&2
        return 1
    fi
}
restore() {
    if [ ! -d "$STATE" ]; then
        echo "No temporary executable to restore."
        return 0
    fi
    if ! require_stopped; then
        echo "Original executable remains backed up. Run Restore Steam.command after quitting Steam." >&2
        return 1
    fi
    if [ ! -f "$STATE/original.sha256" ] || [ ! -f "$STATE/trial.sha256" ] || [ ! -f "$STATE/steam_osx.original" ]; then
        echo "Incomplete staging record; no restoration attempted. Backup kept." >&2
        return 1
    fi
    local original trial current tmp
    original="$(cat "$STATE/original.sha256")"
    trial="$(cat "$STATE/trial.sha256")"
    if [ "$(hash "$STATE/steam_osx.original")" != "$original" ]; then
        echo "Original backup hash mismatch; refusing to restore." >&2
        return 1
    fi
    if [ ! -f "$EXE" ] || [ -L "$EXE" ]; then
        echo "Steam executable path changed; backup retained." >&2
        return 1
    fi
    current="$(hash "$EXE")"
    if [ "$current" = "$trial" ]; then
        tmp="$(mktemp "$DIR/.steamplay-intel-restore.XXXXXX")"
        if ! cp -p "$STATE/steam_osx.original" "$tmp" || [ "$(hash "$tmp")" != "$original" ]; then
            rm -f "$tmp"
            echo "Could not verify restoration copy; backup retained." >&2
            return 1
        fi
        if ! mv -f "$tmp" "$EXE"; then
            rm -f "$tmp"
            echo "Restore failed; original backup retained." >&2
            return 1
        fi
        echo "INTEL_CANONICAL_ORIGINAL_RESTORED"
    elif [ "$current" = "$original" ]; then
        echo "INTEL_CANONICAL_ALREADY_ORIGINAL"
    else
        echo "Steam replaced its executable (possibly an update). Not overwriting it."
        echo "INTEL_CANONICAL_CHANGED_EXTERNALLY"
    fi
    # Keep an original, checksum-verified backup even after restoration.
    local archived
    archived="$(mktemp -d "$SUP/.restored.XXXXXX")"
    mv "$STATE" "$archived/backup"
    echo "Original backup retained in $archived/backup"
}
if [ "${1:-}" = "--restore" ]; then
    restore
    exit
fi
require_stopped
test -f "$EXE"
test ! -L "$EXE"
test -x "$EXE"
test -f "$LIB"
/usr/bin/codesign --verify --strict "$LIB"
if [ -e "$STATE" ]; then
    echo "An earlier signing trial has not been restored. Run Restore Steam.command first." >&2
    exit 1
fi
umask 077
mkdir "$STATE"
tmp="$(mktemp -d "$SUP/.canonical-stage.XXXXXX")"
swapped=0
cleanup() {
    local rc=$?
    trap - EXIT INT TERM
    if [ "$swapped" = 1 ]; then
        restore || true
    else
        # The original has never been replaced; preserve any backup.
        if [ -d "$STATE" ]; then
            local archived
            archived="$(mktemp -d "$SUP/.unstaged.XXXXXX")"
            mv "$STATE" "$archived/backup"
        fi
    fi
    rm -rf "$tmp"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Preserve Valve's exact signed bytes and original permissions.
cp -p "$EXE" "$STATE/steam_osx.original"
original="$(hash "$EXE")"
test "$(hash "$STATE/steam_osx.original")" = "$original"
printf '%s\n' "$original" > "$STATE/original.sha256"
cp -p "$STATE/steam_osx.original" "$tmp/steam_osx"
/usr/bin/xattr -c "$tmp/steam_osx"
/usr/bin/lipo "$tmp/steam_osx" -verify_arch x86_64
# Sign this standalone file only. Do not preserve the old signing options.
/usr/bin/codesign -f -s - --options 0 "$tmp/steam_osx"
/usr/bin/codesign --verify --strict "$tmp/steam_osx"
/usr/bin/codesign -dv --verbose=4 "$tmp/steam_osx" 2>&1 | /usr/bin/grep -E 'flags=|Signature='
trial="$(hash "$tmp/steam_osx")"
test "$trial" != "$original"
printf '%s\n' "$trial" > "$STATE/trial.sha256"
require_stopped
test "$(hash "$EXE")" = "$original"
# Replace atomically on the same filesystem; no in-place edits.
replacement="$(mktemp "$DIR/.steamplay-intel-client.XXXXXX")"
cp -p "$tmp/steam_osx" "$replacement"
test "$(hash "$replacement")" = "$trial"
swapped=1
mv -f "$replacement" "$EXE"
echo "INTEL_CANONICAL_TRIAL_SIGNED"
echo "Launching temporary local Steam executable; original is backed up."
(
    export STEAMPLAY_INTEL_LIVE_TRIAL=1
    export STEAMPLAY_INTEL_ACTIVE_EXE="$EXE"
    export STEAMPLAY_INTEL_TRIAL_LOG="$SUP/trial.log"
    export STEAM_EXTRA_COMPAT_TOOLS_PATHS="$HOME/Library/Application Support/Steam/compatibilitytools.d"
    export DYLD_INSERT_LIBRARIES="$LIB"
    unset STEAMPLAY_INTEL_PROBE_ONLY
    : > "$STEAMPLAY_INTEL_TRIAL_LOG"
    exec "$EXE"
)
# If the client spawned another Steam instance, leave the original backup
# intact until all Steam processes have exited.
