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

## Experimental graphics update (0.1.11)

The bundled runtime now includes DXMT v0.80's SHA-256-pinned builtin package (Direct3D 11 → Metal), using the existing Wine overlay search patch. The first automatic opt-in is ULTRAKILL (Steam AppID 1229490); other games retain WineD3D. Set a game's Steam launch options to `STEAMPLAY_INTEL_GRAPHICS=dxmt` to opt in manually or `STEAMPLAY_INTEL_GRAPHICS=wined3d` to restore the baseline. Do not use %command% for these native macOS launch options. Installers and progress queries do not use the overlay. GPU execution must be verified on Intel macOS; RDNA4 Hackintosh is not officially supported by DXMT. Do not publish this update until it has been tested.

## Experimental Vulkan backends (0.1.12)

MetalVulkan v14.1 provides a matched DXVK, VKD3D-Proton, MoltenVK and Wine module. The local test build downloads five pinned packages at build time. The proprietary Apple shader converter is excluded; the open-source SPIR-V/MSL path is selected, and experimental ray tracing is disabled. Half-Life 2 (AppID 220) defaults to DXVK, Subnautica 2 (1962700) defaults to VKD3D, ULTRAKILL keeps DXMT v0.80. Override a game with `STEAMPLAY_INTEL_GRAPHICS=dxvk`, `=vkd3d`, `=dxmt`, or `=wined3d` (without %command%). Native DLLs are backed up and staged in the selected prefix under the exclusive game-session lock, then restored on exit; a persistent journal allows recovery after interrupted sessions. No permanent registry overrides or global Vulkan replacement. Per-game Vulkan logs/caches live in compatdata/<appid>/graphics-cache. Existing DXMT caches remain untouched. Apple Silicon upstream test results do not establish support for AMD RDNA4 or UE5 games. This is a local experimental build, not a release claim; verify real game rendering, failure/rollback, and third-party distribution obligations before publishing.

## Local legacy D3D9 experiment

The Radeon RX 9070 XT on the experimental macOS RDNA4 driver was detected by MetalVulkan v14.1, but DXVK 3.2.1 refused it due to missing robustBufferAccess2. Both Half-Life 2 and Subnautica 2 failed at DXVK adapter creation; Half-Life 2 worked with WineD3D. Half-Life 2 therefore defaults back to WineD3D. On the developer machine only, `python3 scripts/try-intel-d9vk.py --accept-unverified-upstream-asset` stages the archived Sikarugir D9VK v1.10.3-20250511 DLLs and updates the managed runner. This official legacy asset has no published GitHub digest; its SHA256 is recorded locally, not independently authenticated. No test binaries are included in app packaging. Test `STEAMPLAY_INTEL_GRAPHICS=d9vk` explicitly. D9VK uses the existing MetalVulkan module as Vulkan provider, without changing DXMT or permanent prefix DLLs, and stores separate caches. This is not a verified solution for DX12. Do not remove graphics feature validation or claim D3D12 support on this GPU based on the old D3D9 test.

The local D9VK tuning helper (`python3 scripts/update-intel-d9vk.py`, Steam closed) preserves the existing overlay and cache. It converts the cache path with winepath, sets a dedicated config with four async and four cache compiler threads, removes verbose Wine tracing for D9VK only, and waits for prefix shutdown before DLL restoration. After eight seconds it stops only that prefix's wineserver if needed. If shutdown cannot be verified, the rollback journal is retained. The mock fixture checks the graceful and stalled shutdown paths; actual shader latency and native process retirement need Mac testing.

## Native RADV D3D12 experiment (RDNA4 only)

The RDNA4 v0.6.0 driver ships a native RADV ICD in its GPU bundle. Unlike MetalVulkan/MoltenVK, this path translates D3D12 to Vulkan directly on Radeon hardware. Developer-only: install MacPorts vulkan-tools and zstd, quit Steam, then `python3 scripts/try-intel-radv.py`. The script requires the native ICD and the key robustness features to pass vulkaninfo, then downloads SHA256-pinned official DXVK 3.2.1 and VKD3D-Proton 3.2. Explicitly select `STEAMPLAY_INTEL_GRAPHICS=radv-vkd3d` for Subnautica 2. Only the matching native DXGI and D3D12 DLLs are temporarily staged in the 64-bit prefix, and Wine loads the installed Khronos loader with the Radeon ICD manifest exclusively. No MetalVulkan shim. The D3D12 runtime initially disables descriptor heap and the two extensions reported troublesome in some Linux Subnautica 2 tests. This remains a real-device experiment: WSI, descriptor support, shader model, sparse resources, and game rendering are not yet verified. No changes to the kernel, driver, existing D9VK/DXMT binaries or global Vulkan configuration. The local overlay is excluded from app builds.
