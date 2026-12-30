# First release candidate — developer test build

Scope: native Intel Steam on the currently fingerprinted Steam client, WineD3D,
verified Steamworks bridge, standard first-time setup, and owned-prefix tools.
No new graphics translator is included.

Quit Steam and SteamPlay-Intel, then on the developer Mac:

    git pull
    STEAMPLAY_INTEL_BUNDLE_RUNTIME=1 bash scripts/build-local-installer.sh
    bash scripts/build-test-dmg.sh

The app carries the runtime containing the exact previously verified i386
loader, pinned relocatable Intel Python 3.13.18 (Astral python-build-standalone
20261215), pinned Winetricks 20260125 and the existing Steam integration.
The launcher in a packaged installation invokes its own Python; no developer
toolchain is needed by the intended end-user path. The installer checks the
Mach-O slice directly rather than invoking lipo. Valve proprietary files are
downloaded locally from the pinned manifest, not redistributed in the DMG.
Winetricks uses the selected owned prefix, with an exclusive session lock and
stopped-Steam check; certain verbs require optional external utilities.

The test DMG is not a public release. Build and verify on the real Mac,
then test uninstall/reinstall without erasing any existing game data.
For a true clean-prefix and no-developer-tools test, use a separate compatible
macOS environment/account after restoring the native Steam integration.
Test normal Steam launch, install/download, Half-Life fresh setup, gameplay,
exit/relaunch, another 32-bit and 64-bit title where available, and remove/repair.
Audit relocatable native dependencies and all upstream licenses/source-code
obligations before public distribution. Ad-hoc signing is not notarization.

## App updates

The Installation tab derives its label from installed integration state and newer releases, not Steam connectivity. The updater only accepts a newer stable GitHub release with a versioned `vX.Y.Z` tag (or `X.Y.Z`) and an asset named `SteamPlay-Intel-X.Y.Z-intel.dmg` with a GitHub SHA-256 digest. The local `-intel-test.dmg` is intentionally not an automatic update asset. Test release selection offline using `python3 tests/test-app-update.py`. Test the full download, replacement, relaunch and integration installation using a published release only after approval. No release is published by the build scripts.
