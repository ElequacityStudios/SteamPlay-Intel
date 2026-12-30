# SteamPlay-Intel runner lifecycle

Steam's manifest-v2 compatibility tool receives several types of requests. This runner does not assume every executable is the game itself.

| Request | Behaviour |
| --- | --- |
| `run iscriptevaluator.exe ...` | Run Valve's evaluator through the Steam shim, serialized against other evaluator installations in the same prefix. |
| `run iscriptevaluator.exe --get-current-step ...` | Run a concurrent read-only progress query in the same prefix, with actual output and exit status. |
| `run` / `waitforexitandrun` (game) | Launch with the Steamworks shim; an exclusive prefix-session lock prevents conflicting game sessions. Only the latter verb waits for the server to exit. |
| `runinprefix` | Run a utility directly in Wine. |
| `getcompatpath` / `getnativepath` | Use Wine's real path conversion when an argument is provided. |

Prefix preparation has a separate kernel lock and a runtime-component stamp. Existing owned prefixes and game saves are preserved. No normal installer, status query or game exit kills the shared wineserver. A canceled game may stop only its own prefix while its exclusive session lock is held.

After the evaluator returns, the runner waits for newly registered processes for that app to be removed from Steam’s console log before returning the real exit status (bounded wait, with a short fallback grace interval). This addresses macOS Steam’s AppError_16 race at the transition from ProcessingInstallScript to CreatingProcess. No native client state is forged or modified.

The native Steam client retains responsibility for generating installer VDFs, selecting redistributables and deciding installation completion. We never forge a successful installer result or silently bypass an installscript. The pinned Valve legacycompat payload is installed into the native client directory by the bridge installer.

The synthetic regression suite (`tests/test-intel-runner.py intel/tool/run`) is required by the bridge installer before replacing the launcher. It tests concurrent queries, prefix reuse, stdout, nonzero installer results, path conversion and cancellation using mock Wine executables. It does not substitute for real macOS game testing.

This is the shared install/launch foundation, not a guarantee of universal Windows game compatibility. Graphics backends, media codecs, specific Windows APIs, anti-cheat and launchers can require additional compatibility work. The currently installed runner still defaults to WineD3D.

Sources: [Valve Proton](https://github.com/ValveSoftware/Proton), [NotProton](https://github.com/Drustburn/NotProton), [SteamTinkerLaunch first-time setup](https://github.com/sonic2kk/steamtinkerlaunch/wiki/Steam-First-Time-Setup).
