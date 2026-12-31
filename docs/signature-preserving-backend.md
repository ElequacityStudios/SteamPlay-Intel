# Signature-preserving backend experiment

The existing full backend replaces Valve's code-signing identity on the active Steam executable. This removes its virtual HID entitlement. The probe-only test reproduced the controller failure before native compatibility hooks were installed.

The experimental launcher does not use the Dobby backend or re-sign any Valve file. It looks for a uniquely corroborated Intel constructor comparison that writes the compatibility flag at offset 0x810, then builds a small dyld interposer for the exact comparison ABI and return address. The runtime verifies the module UUID, instruction fingerprint, and original HID entitlement. It changes only the result of that specific macOS-vs-Linux comparison; it does not write executable memory or change the system's security policy. If the local Steam build has no suitable imported comparison, it stops.

The Steam compatibility-tool mapping is supplied through Steam's native launch environment. The initial test is deliberately scoped to a Windows-only App ID rather than all games. This experiment does not yet implement the custom WebUI route registration or per-game selector.

## Test

Quit Steam completely. Run from the repository:

    python3 scripts/launch-preserving-signature.py --appid 2371090

The script scans and builds first, before restoring any old integration. It checks the original signatures, uses the existing checked restore transaction where necessary, and launches the original Valve executable. It only signs its own newly compiled library.

Check that Celeste accepts controller input and that the mapped Windows-only game can be installed/launched through SteamPlay-Intel. The experiment log is at:

    ~/Library/Application Support/SteamPlay-Intel/signature-preserving/trial.log

Expected markers include INTEL_PRESERVE_HID_ENTITLEMENT_PRESENT, INTEL_PRESERVE_PROFILE_MATCHED, and INTEL_PRESERVE_NATIVE_GATE_COMPARE_MATCHED. These are diagnostic markers, not proof of game compatibility. A missing or ambiguous comparison is a hard stop, not permission to patch text or re-sign Steam.

The alternative --check-only option scans and builds without restoring or launching Steam. To return to unmodified native Steam after an experimental session, quit it and open the ordinary Steam.app. Existing game prefixes and the Wine runtime are not deleted.

The launch mapping approach is informed by the public interoperability research at https://github.com/Superd22/macos-steam/blob/main/docs/adr/0015-the-wildcard-mapping-is-stated-by-the-launcher-not-written-into-valves-config.md . That project's implementation targets Apple Silicon; the Intel interposition and its actual suitability for the current Intel client are experimental.
