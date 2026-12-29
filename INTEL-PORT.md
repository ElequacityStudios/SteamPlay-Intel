# SteamPlay-Intel development status

This is an experimental Intel macOS port of steamplay-mac, not yet an installable Steam compatibility tool.

## Verified milestone

Local Intel CI run [52581052193](https://github.com/ElequacityStudios/SteamPlay-Intel/actions/runs/52581052193) successfully compiled all dependencies, native Wine 11.0, both WoW64 PE architectures, lsteamclient, and the Steam shim. The Wine executable reported its version and passed x86_64 architecture validation. The complete runtime was cached.

## Next steps

- Run the separate Intel Wine runtime smoke test against the cached build, using disposable prefixes and both 32-bit and 64-bit Windows programs.
- Port the native Steam injection library and its ARM64 instruction resolver to x86_64. The installed Steam client has Intel slices, but the upstream NotProton Intel dylib is a stub. Build and validate Intel signatures before attempting injection.
- Verify native Steam downloads and game launch, then test graphics backends.

Build CI deliberately does not install Steam, patch the host, or download Apple D3DMetal. Hosted builds use macos-26-intel and Homebrew; the local MacPorts workflow is manually dispatched. See the upstream README for provenance and license details.
