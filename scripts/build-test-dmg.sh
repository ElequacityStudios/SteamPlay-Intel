#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
app="$HOME/Applications/SteamPlay-Intel.app"
res="$app/Contents/Resources"
test -d "$app" && test -f "$res/runtime-payload.json" || { echo "Build with STEAMPLAY_INTEL_BUNDLE_RUNTIME=1 first."; exit 1; }
test -x "$res/runtime-payload/python/bin/python3"
/usr/bin/codesign --verify --strict "$app"
version="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$app/Contents/Info.plist")"
revision="$(/usr/libexec/PlistBuddy -c 'Print SteamPlayIntelBuildRevision' "$app/Contents/Info.plist")"
test "$revision" = "$(git -C "$ROOT" rev-parse HEAD)" || { echo "App revision is outdated."; exit 1; }
mkdir -p "$ROOT/dist"
dest="$ROOT/dist/SteamPlay-Intel-$version-intel-test.dmg"
stage="$(mktemp -d "$ROOT/.dmg-stage.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
/usr/bin/ditto "$app" "$stage/SteamPlay-Intel.app"
ln -s /Applications "$stage/Applications"
/usr/bin/hdiutil create -ov -format UDZO -volname SteamPlay-Intel -srcfolder "$stage" "$dest"
/usr/bin/hdiutil verify "$dest"
echo "INTEL_TEST_DMG_READY $dest"
/usr/bin/open -R "$dest"
