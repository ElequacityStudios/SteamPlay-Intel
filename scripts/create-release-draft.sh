#!/bin/bash
# Developer-only: create a draft with the exact app build already tested.
# No rebuild, CI, publishing, or Steam changes.
set -euo pipefail
export PATH="/opt/local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
version=0.1.10
repo=ElequacityStudios/SteamPlay-Intel
source="$ROOT/dist/SteamPlay-Intel-$version-intel-test.dmg"
test -f "$source" || { echo "Missing tested DMG: $source"; exit 1; }
command -v gh >/dev/null || { echo "Install GitHub CLI (MacPorts: sudo port install gh), then gh auth login."; exit 1; }
gh auth status --hostname github.com
work="$(mktemp -d "$ROOT/.release-stage.XXXXXX")"
mount="$work/mount"
mkdir "$mount"
attached=0
cleanup() {
    if [ "$attached" = 1 ]; then
        /usr/bin/hdiutil detach "$mount" >/dev/null || { echo "Could not detach $mount; leaving it in place."; return; }
    fi
    rm -rf "$work"
}
trap cleanup EXIT
/usr/bin/hdiutil verify "$source"
/usr/bin/hdiutil attach -readonly -nobrowse -mountpoint "$mount" "$source" >/dev/null
attached=1
app="$mount/SteamPlay-Intel.app"
plist="$app/Contents/Info.plist"
test "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$plist")" = org.elequacity.steamplay-intel
test "$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$plist")" = "$version"
revision="$(/usr/libexec/PlistBuddy -c 'Print SteamPlayIntelBuildRevision' "$plist")"
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
git cat-file -e "$revision^{commit}"
git merge-base --is-ancestor "$revision" origin/main
/usr/bin/codesign --verify --strict "$app"
test -f "$app/Contents/Resources/runtime-payload.json"
test -f "$app/Contents/Resources/app-update.py"
/usr/bin/hdiutil detach "$mount" >/dev/null
attached=0
asset="$work/SteamPlay-Intel-$version-intel.dmg"
cp "$source" "$asset"
# Tag the actual source revision compiled into the app, not the later README.
# Draft first so the developer can review third-party redistribution obligations.
gh release create "v$version" "$asset" --repo "$repo" --target "$revision" \
    --title "SteamPlay-Intel v$version" \
    --notes-file "$ROOT/docs/releases/v$version.md" --draft
echo "Draft created. Review licenses and matching-source obligations before publishing."
echo "https://github.com/$repo/releases"
