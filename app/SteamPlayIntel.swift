import SwiftUI
import AppKit
import Foundation

struct LocalResult: Sendable {
    let code: Int32
    let output: String
}

enum LocalInstaller {
    static func invoke(_ script: String, _ arguments: [String] = []) -> LocalResult {
        guard let resources = Bundle.main.resourceURL else {
            return LocalResult(code: 1, output: "Installer resources are missing.")
        }
        let process = Process()
        let pipe = Pipe()
        let python = resources.appendingPathComponent("runtime-payload/python/bin/python3")
        let bundled = FileManager.default.isExecutableFile(atPath: python.path)
        process.executableURL = bundled ? python : URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = (bundled ? [] : ["python3"]) + [resources.appendingPathComponent(script).path] + arguments
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/opt/local/bin:/opt/local/sbin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONHOME"] = nil
        env["PYTHONPATH"] = nil
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["STEAMPLAY_INTEL_BACKEND_SOURCE"] = resources.appendingPathComponent("libsteamplay-intel-live.dylib").path
        env["STEAMPLAY_INTEL_REQUIRE_BUILD_INFO"] = "1"
        process.environment = env
        process.standardOutput = pipe
        process.standardError = pipe
        do {
            try process.run()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            process.waitUntilExit()
            return LocalResult(code: process.terminationStatus, output: String(decoding: data, as: UTF8.self))
        } catch {
            return LocalResult(code: 1, output: error.localizedDescription)
        }
    }

    static func status() -> LocalResult {
        let first = invoke("install-intel-native.py", ["status"])
        let second = invoke("diagnose-intel-native.py")
        let third = invoke("inspect-intel-live-trial.py")
        return LocalResult(code: first.code != 0 ? first.code : second.code,
                           output: first.output + "\n" + second.output + "\n" + third.output)
    }
}

@MainActor
final class InstallerModel: ObservableObject {
    @Published var busy = false
    @Published var prefixBusy = false
    @Published var message = "Checking local Steam installation…"
    @Published var diagnostics = ""
    @Published var lastOperation = ""
    @Published var installed = false
    @Published var backendEnabled = false
    @Published var backendMatches = false
    @Published var ready = false
    @Published var hasError = false
    @Published var steamPresent = FileManager.default.fileExists(atPath: "/Applications/Steam.app")
    @Published var steamRunning = false

    func refresh() { perform("status") }

    func perform(_ operation: String) {
        guard !busy && !prefixBusy else { return }
        busy = true
        hasError = false
        lastOperation = operation
        message = operation == "status" ? "Checking Steam…" : operation == "remove" ? "Removing integration…" : operation == "repair" ? "Repairing integration and game runner…" : "Installing or updating SteamPlay-Intel…"
        Task {
            let result = await Task.detached(priority: .userInitiated) {
                operation == "status" ? LocalInstaller.status() : LocalInstaller.invoke("manage-intel.py", [operation])
            }.value
            let status = operation == "status" ? result : await Task.detached(priority: .userInitiated) {
                LocalInstaller.status()
            }.value
            diagnostics = operation == "status" ? status.output : result.output + "\n--- Current status ---\n" + status.output
            steamPresent = FileManager.default.fileExists(atPath: "/Applications/Steam.app")
            steamRunning = status.output.contains("NATIVE_STEAM_RUNNING True")
            installed = status.output.contains("NATIVE_INSERT_DECLARED True") &&
                !status.output.contains("INTEL_NATIVE_NOT_INSTALLED")
            backendEnabled = status.output.contains("INTEL_NATIVE_BACKEND_MODE backend")
            backendMatches = status.output.contains("NATIVE_DEPLOYED_BACKEND_MATCH True")
            // A successful installation or hook test is NOT a working game runner.
            let live = status.output.components(separatedBy: "\n").filter { $0.hasPrefix("NATIVE_CURRENT_SESSION ") }.joined(separator: "\n")
            ready = status.output.contains("NATIVE_CURRENT_SESSION_RUNNING True") && live.contains("INTEL_LIVE_GET_TOOLS_OK") && (live.contains("INTEL_LIVE_RUNTIME_UI_SERVED") || live.contains("INTEL_LIVE_SESSION_UI_APPLIED")) &&
                !live.contains("INTEL_LIVE_ROUTE_REGISTRATION_FAILED") && !live.contains("INTEL_LIVE_HOOKS_BLOCKED_BY_SIGNING_POLICY")
            hasError = result.code != 0
            if hasError {
                message = "Operation failed. See local diagnostics."
            } else if operation == "remove" {
                message = "Integration removed. Game files and saves retained."
            } else if operation == "install-update" || operation == "repair" {
                message = "Installation complete. Open Steam normally."
            } else if installed && !backendMatches {
                message = "Update available."
            } else if ready {
                message = "Connected to Steam."
            } else if installed {
                if !steamRunning {
                    message = backendEnabled ? "Installed — ready for Steam." : "Integration needs updating."
                } else if live.contains("INTEL_LIVE_SESSION_UI_APPLIED") {
                    message = "Compatibility UI patch applied — tool service not verified."
                } else {
                    message = "Installed — awaiting Steam connection."
                }
            } else {
                message = "Not installed."
            }
            busy = false
        }
    }

    func openSteam() {
        NSWorkspace.shared.open(URL(fileURLWithPath: "/Applications/Steam.app"))
    }

    func quitSteam() {
        for app in NSWorkspace.shared.runningApplications where app.executableURL?.lastPathComponent == "steam_osx" {
            app.terminate()
        }
        message = "Steam quit requested. Refresh once it closes."
    }

    func openSupportFolder() {
        let folder = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/SteamPlay-Intel")
        NSWorkspace.shared.open(folder)
    }
}

struct ContentView: View {
    @StateObject private var model = InstallerModel()
    @State private var showDetails = false
    @State private var confirmation = "install-update"
    @State private var showConfirmation = false
    private let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
    private let appRevision = Bundle.main.object(forInfoDictionaryKey: "SteamPlayIntelBuildRevision") as? String ?? "unidentified"

    private var installationView: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 13) {
                Image(systemName: "gamecontroller.fill").font(.system(size: 36)).foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 3) {
                    Text("SteamPlay-Intel").font(.title.weight(.semibold))
                    Text("Version \(appVersion) • \(appRevision.prefix(8))").font(.caption.monospaced()).foregroundStyle(.secondary)
                }
                Spacer()
            }
            Divider()
            HStack(alignment: .top, spacing: 10) {
                if model.busy {
                    ProgressView().controlSize(.small)
                } else {
                    Image(systemName: model.hasError ? "exclamationmark.triangle.fill" : model.installed ? "checkmark.circle.fill" : "info.circle")
                        .foregroundStyle(model.hasError ? Color.orange : model.installed ? Color.green : Color.secondary)
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text(model.message).font(.headline)
                    Text(model.steamRunning ? "Quit Steam and any running games before making changes." : "Launch games directly from Steam.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
            }
            HStack {
                Button("Install / Update") { confirmation = "install-update"; showConfirmation = true }
                    .buttonStyle(.borderedProminent)
                    .disabled(model.busy || model.prefixBusy || model.steamRunning || !model.steamPresent)
                Button("Repair") { confirmation = "repair"; showConfirmation = true }
                    .disabled(model.busy || model.prefixBusy || model.steamRunning || !model.steamPresent)
                Spacer()
                Button("Remove", role: .destructive) { confirmation = "remove"; showConfirmation = true }
                    .disabled(model.busy || model.prefixBusy || model.steamRunning || !model.installed)
            }
            DisclosureGroup("Diagnostics", isExpanded: $showDetails) {
                ScrollView {
                    Text(model.diagnostics.isEmpty ? "No diagnostics yet." : model.diagnostics)
                        .font(.system(.caption, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }.frame(minHeight: 140, maxHeight: 260)
                    .padding(8)
                    .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
                Text("Select and copy the diagnostic text if needed.").font(.caption).foregroundStyle(.secondary)
            }
            Text("Steam client updates are pinned while installed. Remove restores the original client configuration. Games and saves are retained.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    var body: some View {
        TabView {
            installationView.tabItem { Label("Installation", systemImage: "gamecontroller") }
            PrefixesView(model: model).tabItem { Label("Prefixes", systemImage: "folder") }
        }
        .padding(12)
        .frame(minWidth: 620, minHeight: 420)
        .task { model.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if !model.busy { model.refresh() }
        }
        .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didTerminateApplicationNotification)) { _ in
            if !model.busy { model.refresh() }
        }
        .confirmationDialog(confirmation == "remove" ? "Remove SteamPlay-Intel?" : confirmation == "repair" ? "Repair SteamPlay-Intel?" : "Install or update SteamPlay-Intel?",
                            isPresented: $showConfirmation,
                            titleVisibility: .visible) {
            Button(confirmation == "remove" ? "Remove" : "Continue", role: confirmation == "remove" ? .destructive : nil) {
                model.perform(confirmation)
            }
            Button("Cancel", role: .cancel) { }
        } message: {
            Text(confirmation == "repair" ? "Quit Steam and all games first. Repair will stop leftover Wine processes in SteamPlay-Intel-owned prefixes and restore the managed integration." :
                 confirmation == "remove" ? "Restore Steam and remove the compatibility tool from its scan directory. Games, saves, and the reusable runtime will be preserved." :
                 "Install the native integration and Steamworks bridge together. No Wine rebuild.")
        }
    }
}

struct GamePrefix: Decodable, Identifiable, Sendable {
    let id: String
    let appid: String
    let name: String
    let path: String
    let library: String
}

struct PrefixesView: View {
    @ObservedObject var model: InstallerModel
    @State private var prefixes: [GamePrefix] = []
    @State private var selection: String? = nil
    @State private var search = ""
    @State private var verbs = ""
    @State private var output = ""
    @State private var loading = false
    @State private var confirmVerbs = false
    private var selected: GamePrefix? { prefixes.first { $0.id == selection } }
    private var filtered: [GamePrefix] {
        prefixes.filter { search.isEmpty || $0.name.localizedCaseInsensitiveContains(search) || $0.appid.contains(search) }
    }
    private var canRun: Bool { selected != nil && !model.busy && !model.prefixBusy && !model.steamRunning }

    private func refresh() {
        guard !loading && !model.prefixBusy else { return }
        loading = true
        Task {
            let result = await Task.detached(priority: .userInitiated) { LocalInstaller.invoke("prefix-manager.py", ["list"]) }.value
            if result.code == 0, let decoded = try? JSONDecoder().decode([GamePrefix].self, from: Data(result.output.utf8)) {
                prefixes = decoded
                if !prefixes.contains(where: { $0.id == selection }) { selection = prefixes.first?.id }
            } else { output = result.output.isEmpty ? "Could not read the prefix list." : result.output }
            loading = false
        }
    }

    private func run(_ operation: String, _ arguments: [String] = []) {
        guard canRun, let item = selected else { return }
        model.prefixBusy = true
        output = "Running \(operation) for \(item.name)…"
        Task {
            let result = await Task.detached(priority: .userInitiated) {
                LocalInstaller.invoke("prefix-manager.py", [operation, item.id] + arguments)
            }.value
            output = result.output + "\nExit status: \(result.code)"
            model.prefixBusy = false
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Game prefixes").font(.title2.weight(.semibold))
                Spacer()
                if loading || model.prefixBusy { ProgressView().controlSize(.small) }
                Button { refresh() } label: { Image(systemName: "arrow.clockwise") }
                    .help("Refresh prefix list").disabled(loading || model.prefixBusy)
            }
            TextField("Search games or app IDs", text: $search)
            List(selection: $selection) {
                ForEach(filtered) { item in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(item.name).fontWeight(.medium)
                        Text("App ID \(item.appid) · Wine 11.0 / WoW64").font(.caption).foregroundStyle(.secondary)
                    }.tag(item.id)
                }
            }.frame(minHeight: 125, maxHeight: 200)
            if prefixes.isEmpty && !loading {
                Text("No managed prefixes yet. Launch a Windows game in Steam to create one.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let item = selected {
                Text(item.path).font(.caption).foregroundStyle(.secondary).textSelection(.enabled).lineLimit(2)
                HStack {
                    Button("Open in Finder") { NSWorkspace.shared.open(URL(fileURLWithPath: item.path)) }
                    Button("Wine Configuration") { run("winecfg") }.disabled(!canRun)
                    Button("Registry Editor") { run("regedit") }.disabled(!canRun)
                }
                Divider()
                HStack {
                    TextField("Winetricks verbs (e.g. corefonts)", text: $verbs)
                    Button("List verbs") { run("winetricks", ["list-all"]) }.disabled(!canRun)
                    Button("Run") { confirmVerbs = true }
                        .buttonStyle(.borderedProminent)
                        .disabled(!canRun || verbs.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            Text(model.steamRunning ? "Quit Steam before modifying a prefix." : "Winetricks uses the selected prefix and bundled Wine. Some verbs require optional utilities such as cabextract.")
                .font(.caption).foregroundStyle(.secondary)
            if !output.isEmpty {
                ScrollView {
                    Text(output).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }.frame(minHeight: 70, maxHeight: 170)
            }
            Spacer(minLength: 0)
        }
        .padding(16)
        .task { refresh() }
        .confirmationDialog("Run Winetricks in this prefix?", isPresented: $confirmVerbs, titleVisibility: .visible) {
            Button("Run Winetricks") {
                run("winetricks", verbs.split(whereSeparator: { $0.isWhitespace }).map(String.init))
            }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Winetricks can download and install components and change the selected prefix. Game files are not removed.") }
    }
}

@main
struct SteamPlayIntelApp: App {
    var body: some Scene {
        WindowGroup { ContentView() }
            .windowResizability(.contentSize)
    }
}
