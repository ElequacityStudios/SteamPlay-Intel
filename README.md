# SteamPlay-Intel

Steam Play for the native macOS Steam client on Intel Macs.

SteamPlay-Intel lets you download and launch Windows games directly from Steam using a bundled, patched Wine 11.0 runtime. No separate Windows Steam client, CrossOver subscription, or game launcher is required.

> **Early release:** Game compatibility is experimental. Half-Life (Windows version) and a clean installer reinstall have been tested successfully on Intel macOS Tahoe 26.6.2.

## Installation

1. Download the Intel DMG from [Releases](https://github.com/ElequacityStudios/SteamPlay-Intel/releases).
2. Open the DMG and drag **SteamPlay-Intel** into Applications.
3. Completely quit Steam, open SteamPlay-Intel and click **Install**.
4. Open Steam normally. In a game's **Properties → Compatibility**, select **SteamPlay-Intel (Wine 11.0)** if necessary, then install and play.

The app includes Wine and Python. An internet connection is required to fetch verified Steamworks components during installation. No development tools are required for the intended installer path.

## Features

- Native Steam compatibility-tool integration and Windows game downloads.
- 32-bit and 64-bit Wine (WoW64), with a bridge to native Steamworks.
- Automatic game-prefix creation and first-time installer handling.
- Prefix management with Winetricks, Wine Configuration, Registry Editor and Finder access.
- Install, Update, Repair and Remove from a native SwiftUI app.
- A Developer tab for diagnostics.

## Requirements and limitations

- An Intel (x86_64) macOS system and the native Steam client in Applications. The tested configuration uses macOS Tahoe 26.6.2 and Steam client build 1797911173.
- The integration is tied to supported Steam client fingerprints. New Steam builds may require an update to SteamPlay-Intel.
- The initial release uses WineD3D; DXMT, DXVK, D3DMetal and VKD3D are not provided as additional graphics backends. Game compatibility and performance vary. Online games and anti-cheat compatibility are not guaranteed.
- The integration modifies Steam's startup configuration and temporarily pins Steam client updates. Use **Remove** to restore the original configuration while preserving game files and prefixes. Global macOS security settings do not need to be disabled.
- The local test app is ad-hoc signed, not notarized. macOS may require approval to open it and permission to modify Steam.app.

## Credits and source

Based on [steamplay-mac](https://github.com/Drustburn/steamplay-mac) and [NotProton](https://github.com/Drustburn/NotProton), with [Wine](https://www.winehq.org/), [CodeWeavers' CrossOver sources](https://www.codeweavers.com/crossover/source), [Valve Proton](https://github.com/ValveSoftware/Proton), and [Highball](https://github.com/gauthierpiarrette/highball-engine). Also uses [Winetricks](https://github.com/Winetricks/winetricks), [python-build-standalone](https://github.com/astral-sh/python-build-standalone), Capstone and Dobby.

Repository code is licensed under [GPL-3.0](LICENSE); Wine patches and third-party components retain their respective licenses. See [developer build notes](docs/first-release.md) for packaging and testing. SteamPlay-Intel is not affiliated with Valve, Apple or CodeWeavers.
