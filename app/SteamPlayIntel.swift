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

struct AvailableRelease: Decodable, Sendable {
    let version: String?
}

@MainActor
final class InstallerModel: ObservableObject {
    @Published var busy = false
    @Published var prefixBusy = false
    @Published var diagnostics = ""
    @Published var lastOperationLog = ""
    @Published var installed = false
    @Published var backendMatches = true
    @Published var releaseVersion: String?
    @Published var steamPresent = FileManager.default.fileExists(atPath: "/Applications/Steam.app")
    @Published var steamRunning = false
    @Published var operationError: String?
    @Published var updateDiagnostic = ""
    private var refreshing = false
    private var checkingRelease = false
    private var lastReleaseCheck = Date.distantPast
    private var applyOnLaunch = ProcessInfo.processInfo.arguments.contains("--apply-release-update")
    let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
    var updateAvailable: Bool { releaseVersion != nil || (installed && !backendMatches) }
    var statusText: String {
        if !installed { return "Not installed" }
        return updateAvailable ? "Update Available" : "Installed"
    }
    var statusIcon: String {
        if !installed { return "xmark.circle" }
        return updateAvailable ? "arrow.down.circle.fill" : "checkmark.circle.fill"
    }
    var statusColor: Color {
        if !installed { return .secondary }
        return updateAvailable ? .orange : .green
    }

    init() {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let support = home.appendingPathComponent("Library/Application Support/SteamPlay-Intel/native-install/manifest.json")
        let tool = home.appendingPathComponent("Library/Application Support/Steam/compatibilitytools.d/steamplay-intel-proton/.steamplay-intel-registration-trial")
        installed = FileManager.default.fileExists(atPath: support.path) && FileManager.default.fileExists(atPath: tool.path)
        updateSteamState()
    }

    func updateSteamState() {
        steamPresent = FileManager.default.fileExists(atPath: "/Applications/Steam.app")
        steamRunning = NSWorkspace.shared.runningApplications.contains {
            $0.bundleIdentifier == "com.valvesoftware.steam" || $0.executableURL?.lastPathComponent == "steam_osx"
        }
    }

    private func consumeStatus(_ status: LocalResult) {
        updateSteamState()
        steamRunning = steamRunning || status.output.contains("NATIVE_STEAM_RUNNING True")
        let marker = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Steam/compatibilitytools.d/steamplay-intel-proton/.steamplay-intel-registration-trial")
        installed = FileManager.default.fileExists(atPath: marker.path) &&
            status.output.contains("NATIVE_INSERT_DECLARED True") &&
            !status.output.contains("INTEL_NATIVE_NOT_INSTALLED")
        backendMatches = status.output.contains("NATIVE_DEPLOYED_BACKEND_MATCH True")
    }

    func refresh() {
        updateSteamState()
        guard !busy && !prefixBusy && !refreshing else { return }
        refreshing = true
        Task {
            let status = await Task.detached(priority: .utility) { LocalInstaller.status() }.value
            refreshing = false
            if !busy && !prefixBusy {
                consumeStatus(status)
                diagnostics = status.output
                if applyOnLaunch {
                    applyOnLaunch = false
                    perform("install-update", allowAppUpdate: false)
                }
            }
        }
        checkRelease()
    }

    func checkRelease(force: Bool = false) {
        guard !checkingRelease && !busy && (force || Date().timeIntervalSince(lastReleaseCheck) > 300) else { return }
        checkingRelease = true
        lastReleaseCheck = Date()
        let current = appVersion
        Task {
            let result = await Task.detached(priority: .utility) {
                LocalInstaller.invoke("app-update.py", ["check", current])
            }.value
            if result.code == 0,
               let response = try? JSONDecoder().decode(AvailableRelease.self, from: Data(result.output.utf8)) {
                releaseVersion = response.version
                updateDiagnostic = response.version.map { "New app version: \($0)" } ?? "No newer stable release with a verified DMG."
            } else {
                // Keep the last known release on a transient connection failure.
                updateDiagnostic = "Release check failed:\n" + result.output
            }
            checkingRelease = false
        }
    }

    func perform(_ operation: String, allowAppUpdate: Bool = true) {
        updateSteamState()
        guard !busy && !prefixBusy else { return }
        guard !steamRunning else {
            operationError = "Quit Steam and all running games first."
            return
        }
        busy = true
        operationError = nil
        let remote = allowAppUpdate && operation == "install-update" ? releaseVersion : nil
        let current = appVersion
        let appPath = Bundle.main.bundleURL.path
        let pid = String(ProcessInfo.processInfo.processIdentifier)
        Task {
            if let remote {
                let update = await Task.detached(priority: .userInitiated) {
                    LocalInstaller.invoke("app-update.py", ["prepare", current, appPath, pid, remote])
                }.value
                lastOperationLog = update.output
                if update.code == 0 && update.output.contains("INTEL_APP_UPDATE_READY") {
                    NSApplication.shared.terminate(nil)
                    return
                }
                busy = false
                operationError = "The app update could not be completed. See Developer for details."
                return
            }
            let result = await Task.detached(priority: .userInitiated) {
                LocalInstaller.invoke("manage-intel.py", [operation])
            }.value
            let status = await Task.detached(priority: .utility) { LocalInstaller.status() }.value
            consumeStatus(status)
            lastOperationLog = result.output
            diagnostics = status.output
            busy = false
            if result.code != 0 { operationError = "Operation failed. See Developer for details." }
        }
    }

    func openSupportFolder() {
        let folder = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/SteamPlay-Intel")
        NSWorkspace.shared.open(folder)
    }
}

struct ContentView: View {
    @StateObject private var model = InstallerModel()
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
                    Text("Version \(appVersion)").font(.caption.monospaced()).foregroundStyle(.secondary)
                }
                Spacer()
            }
            Divider()
            HStack(spacing: 10) {
                Image(systemName: model.statusIcon).foregroundStyle(model.statusColor)
                Text(model.statusText).font(.headline)
                Spacer()
                if model.busy { ProgressView().controlSize(.small) }
            }
            HStack {
                Button(model.installed ? "Update" : "Install") {
                    confirmation = "install-update"
                    showConfirmation = true
                }
                .buttonStyle(.borderedProminent)
                .disabled(model.busy || model.prefixBusy || model.steamRunning || !model.steamPresent || (model.installed && !model.updateAvailable))
                Button("Repair") { confirmation = "repair"; showConfirmation = true }
                    .disabled(model.busy || model.prefixBusy || model.steamRunning || !model.steamPresent || !model.installed)
                Spacer()
                Button("Remove", role: .destructive) { confirmation = "remove"; showConfirmation = true }
                    .disabled(model.busy || model.prefixBusy || model.steamRunning || !model.installed)
            }
            Spacer(minLength: 0)
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var developerView: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Diagnostics").font(.title2.weight(.semibold))
                Spacer()
                Button("Refresh") { model.refresh() }.disabled(model.busy || model.prefixBusy)
                Button("Copy") {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(developerText, forType: .string)
                }
            }
            ScrollView {
                Text(developerText)
                    .font(.system(.caption, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(8)
            .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
            HStack {
                Button("Check for Updates") { model.checkRelease(force: true) }.disabled(model.busy)
                Spacer()
                Button("Open Support Folder") { model.openSupportFolder() }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var developerText: String {
        "App version: \(appVersion) (\(appRevision.prefix(8)))\n" +
        "Steam running: \(model.steamRunning)\n" +
        model.updateDiagnostic + "\n\n" +
        (model.lastOperationLog.isEmpty ? "" : "--- Last operation ---\n" + model.lastOperationLog + "\n\n") +
        model.diagnostics
    }

    var body: some View {
        TabView {
            installationView.tabItem { Label("Installation", systemImage: "gamecontroller") }
            PrefixesView(model: model).tabItem { Label("Prefixes", systemImage: "folder") }
            developerView.tabItem { Label("Developer", systemImage: "hammer") }
        }
        .padding(12)
        .frame(minWidth: 620, minHeight: 420)
        .task { model.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            model.refresh()
        }
        .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didLaunchApplicationNotification)) { _ in
            model.updateSteamState()
        }
        .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didTerminateApplicationNotification)) { _ in
            model.refresh()
        }
        .alert("SteamPlay-Intel", isPresented: Binding(get: { model.operationError != nil }, set: { if !$0 { model.operationError = nil } })) {
            Button("OK") { model.operationError = nil }
        } message: { Text(model.operationError ?? "") }
        .confirmationDialog(confirmation == "remove" ? "Remove SteamPlay-Intel?" : confirmation == "repair" ? "Repair SteamPlay-Intel?" : model.releaseVersion != nil ? "Update SteamPlay-Intel?" : "Install or update SteamPlay-Intel?",
                            isPresented: $showConfirmation, titleVisibility: .visible) {
            Button(confirmation == "remove" ? "Remove" : "Continue", role: confirmation == "remove" ? .destructive : nil) {
                model.perform(confirmation)
            }
            Button("Cancel", role: .cancel) { }
        } message: {
            Text(confirmation == "repair" ? "Quit Steam and all games first. Repair will stop leftover Wine processes in owned prefixes and restore the managed integration." :
                 confirmation == "remove" ? "Restore Steam and remove the compatibility tool. Games, saves, and the reusable runtime will be preserved." :
                 model.releaseVersion != nil ? "Download the verified release, replace this app, and install the updated integration. Steam must remain closed." :
                 "Install the native integration and Steamworks bridge together. Steam client updates are pinned while the integration is installed.")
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
                    Button("Installed Programs") { run("uninstaller") }.disabled(!canRun)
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
