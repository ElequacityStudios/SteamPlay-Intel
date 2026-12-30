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
        guard !busy else { return }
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
    @State private var confirmation: String? = nil
    private let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
    private let appRevision = Bundle.main.object(forInfoDictionaryKey: "SteamPlayIntelBuildRevision") as? String ?? "unidentified"

    var body: some View {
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
                Button("Install / Update") { confirmation = "install-update" }
                    .buttonStyle(.borderedProminent)
                    .disabled(model.busy || model.steamRunning || !model.steamPresent)
                Button("Repair") { confirmation = "repair" }
                    .disabled(model.busy || model.steamRunning || !model.steamPresent)
                Spacer()
                Button("Remove", role: .destructive) { confirmation = "remove" }
                    .disabled(model.busy || model.steamRunning || !model.installed)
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
        .frame(minWidth: 480, idealWidth: 500)
        .task { model.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if !model.busy { model.refresh() }
        }
        .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didTerminateApplicationNotification)) { _ in
            if !model.busy { model.refresh() }
        }
        .confirmationDialog(confirmation == "remove" ? "Remove SteamPlay-Intel?" : confirmation == "repair" ? "Repair SteamPlay-Intel?" : "Install or update SteamPlay-Intel?",
                            isPresented: Binding(get: { confirmation != nil }, set: { if !$0 { confirmation = nil } }),
                            titleVisibility: .visible) {
            Button(confirmation == "remove" ? "Remove" : "Continue", role: confirmation == "remove" ? .destructive : nil) {
                if let operation = confirmation { model.perform(operation) }
                confirmation = nil
            }
            Button("Cancel", role: .cancel) { confirmation = nil }
        } message: {
            Text(confirmation == "repair" ? "Quit Steam and all games first. Repair will stop leftover Wine processes in SteamPlay-Intel-owned prefixes and restore the managed integration." :
                 confirmation == "remove" ? "Restore Steam and remove the compatibility tool from its scan directory. Games, saves, and the reusable runtime will be preserved." :
                 "Install the native integration and Steamworks bridge together. No Wine rebuild.")
        }
    }
}

@main
struct SteamPlayIntelApp: App {
    var body: some Scene {
        WindowGroup { ContentView() }
            .windowResizability(.contentSize)
    }
}
