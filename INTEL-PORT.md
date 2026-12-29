# SteamPlay-Intel development status

Experimental Intel macOS port of steamplay-mac. Not yet a complete Steam integration.

## Verified milestones

- [Native Intel Wine build](https://github.com/ElequacityStudios/SteamPlay-Intel/actions/runs/52581052193): all seven dependencies, Wine 11.0, both WoW64 architectures, lsteamclient, Steam shim.
- [Runtime smoke test](https://github.com/ElequacityStudios/SteamPlay-Intel/actions/runs/52582677143): both 32-bit and 64-bit Windows programs ran.
- [Signature discovery and hook fixture](https://github.com/ElequacityStudios/SteamPlay-Intel/actions/runs/52584123314): Intel hook engine tested on synthetic functions; Steam signature candidates identified.
- [Compatibility gate](https://github.com/ElequacityStudios/SteamPlay-Intel/actions/runs/52585042009): build-specific profile generated, fingerprint guards and synthetic manager hook passed. No live Steam injection yet.
- [Tool assembly](https://github.com/ElequacityStudios/SteamPlay-Intel/actions/runs/52586791617): manifests and launch protocol tested with both Windows architectures. Steam shim cached.

## Registration trial

Manually dispatch Intel Steam registration trial on the local runner with Steam stopped. The stage operation installs the isolated tool in Steam's compatibilitytools.d directory; inspect reports whether Steam logs mention the tool, without exposing log contents; remove moves only the managed tool to a backup outside the scan directory. No executable modifications, signing changes, live hooks, or changes to existing prefixes.

Native Steam recognition, Windows depot selection, actual game launches, Steamworks runtime connection and accelerated graphics remain unverified. The trial uses WineD3D and does not bundle Apple D3DMetal.
