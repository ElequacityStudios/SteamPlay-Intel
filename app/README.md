# SteamPlay-Intel local installer

The installer is a native SwiftUI macOS app. It is an installer/status utility, not a game launcher. It invokes the existing local transaction scripts, and bundles the compiled x86_64 backend. No GitHub Actions or remote diagnostics are required after the initial local build.

**Current status: experimental.** Native Wine 32/64-bit probes, native signing handoff and compatibility gate have been demonstrated, but the live WebUI route registration failed. Game launching is not yet verified. This app does not claim that installation equals functional Steam Play.

## Build locally

On the Intel macOS machine, with the existing MacPorts build dependencies and Apple command-line tools:

```bash
git clone --depth 1 https://github.com/ElequacityStudios/SteamPlay-Intel.git "$HOME/SteamPlay-Intel-Installer"
cd "$HOME/SteamPlay-Intel-Installer"
bash scripts/build-local-installer.sh
```

The app is installed in ~/Applications/SteamPlay-Intel.app. It compiles only the small Intel backend and app, not Wine. The already-installed compatibility tool is required for the current prototype. For future source updates, pull the repo and run the same build script.

The app has install/repair, restore, refresh and local diagnostic controls. Launch Steam normally. Quit Steam before installing or restoring. Original Steam files and update configuration are backed up. Client updates are temporarily inhibited only during the experimental installation, and restored on uninstall. No SIP or AMFI changes.

The local app requires python3 from the already installed toolchain. The build downloads pinned Capstone/Dobby sources and a pinned Capstone Python wheel.
