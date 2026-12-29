# SteamPlay-Intel development status

The upstream steamplay-mac code is being ported to Intel macOS. This is not yet a usable Steam compatibility tool.

The hosted Intel CI builds the public Wine sources and their dependencies, then the Steam shim. It deliberately does not install Steam, patch the host, or download Apple D3DMetal. The native Steam injection library is a separate milestone: upstream's x86_64 slice is a stub and its resolver uses AArch64 instruction decoding. The Intel resolver and matching signatures must be implemented and validated before installing the tool.

Builds run on GitHub-hosted macos-26-intel. Homebrew is available there; it is not required on the eventual user's Mac. The native dependency scripts also accept tools installed under /opt/local. See the upstream README for provenance and license details.
