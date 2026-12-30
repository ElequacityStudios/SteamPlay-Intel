# First-release preparation

The initial release is intended for native Intel Steam on the specifically
verified Steam client build. It uses WineD3D, not additional graphics
translators. The release installer must not require a Git checkout, compiler,
Xcode command-line tools, MacPorts or a prior Wine installation.

## Runtime payload (developer build only)

After the real `fix-intel-steamclient32.py` probe succeeds, the exact loader
checksum is recorded. A developer can build the app with
`STEAMPLAY_INTEL_BUNDLE_RUNTIME=1 bash scripts/build-local-installer.sh`.
The build packages the existing verified runtime, the built Steam shim and
the two compatibility manifests. It does not include game prefixes or
downloaded Valve client binaries. The app verifies the full payload
inventory and can stage a fresh tool or roll back the old tool on failure.
This path is scaffolding, not a finished release.

## Release blockers

- Real 32-bit Steamclient probe and actual Half-Life gameplay must pass.
- Test first-time setup, launch, exit, relaunch, and install/update/repair/remove
  from a clean compatible macOS account.
- Bundle a relocatable Intel Python interpreter for installer and launcher.
  Remove reliance on the macOS developer-tool stubs (including lipo) on
  end-user machines. Audit all bundled Mach-O dependencies for relocatability.
- Add the Prefixes tab and Winetricks with the selected owned prefix and the
  bundled Wine runtime. Never silently modify an active game prefix.
- Check upstream licensing, redistribution terms and source-code obligations
  for the Wine build, shim, Python, dependencies and all included materials.
  Keep Valve's proprietary packages as verified client-side downloads.
- Produce and test the app-only DMG, including signing/notarization or clear
  disclosure if unavailable. Do not claim compatibility with arbitrary Steam
  client versions or arbitrary Windows games.
