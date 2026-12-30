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
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = ["python3", resources.appendingPathComponent(script).path] + arguments
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/opt/local/bin:/opt/local/sbin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        env["PYTHONUNBUFFERED"] = "1"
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
        message = operation == "status" ? "Checking Steam…" : operation == "restore" ? "Restoring original Steam files…" : "Installing experimental Intel integration…"
        Task {
            let result = await Task.detached(priority: .userInitiated) {
                operation == "status" ? LocalInstaller.status() : operation == "update-bridge" ? LocalInstaller.invoke("install-intel-bridge.py") : LocalInstaller.invoke("install-intel-native.py", [operation])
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
            } else if operation == "update-bridge" {
                message = "Steamworks bridge installed. Launch your game normally."
            } else if operation == "restore" {
                message = "Original Steam files restored."
            } else if installed && !backendMatches {
                message = "A different backend is installed. Update backend before testing."
            } else if ready {
                message = "Tool-list service responded. Game launching remains experimental."
            } else if installed {
                if !steamRunning {
                    message = backendEnabled ? "Native hooks configured for next launch." : "UI-only mode configured for next launch."
                } else if live.contains("INTEL_LIVE_SESSION_UI_APPLIED") {
                    message = "Compatibility UI patch applied — tool service not verified."
                } else {
                    message = backendEnabled ? "Installed — experimental backend not verified." : "Installed — UI-only diagnostic mode."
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
    @State private var installConfirm = false
    @State private var restoreConfirm = false
    @State private var showDetails = false
    @State private var backendConfirm = false
    private let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
    private let appRevision = Bundle.main.object(forInfoDictionaryKey: "SteamPlayIntelBuildRevision") as? String ?? "unidentified"

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(alignment: .center, spacing: 14) {
                Image(systemName: "gamecontroller.fill")
                    .font(.system(size: 38, weight: .medium))
                    .foregroundStyle(.secondary)
                VStack(alignment: .leading, spacing: 4) {
                    Text("SteamPlay-Intel").font(.system(size: 27, weight: .semibold))
                    Text("Native Steam compatibility • Intel macOS").foregroundStyle(.secondary)
                    Text("Version \(appVersion) • \(appRevision.prefix(8))").font(.caption.monospaced()).foregroundStyle(.secondary)
                }
                Spacer()
                Text("Experimental").font(.caption.weight(.medium)).foregroundStyle(.secondary)
            }
            Divider()
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: model.hasError ? "exclamationmark.triangle.fill" : model.ready ? "checkmark.circle.fill" : "info.circle")
                    .font(.title2)
                    .foregroundStyle(model.hasError ? Color.orange : model.ready ? Color.green : Color.secondary)
                VStack(alignment: .leading, spacing: 5) {
                    Text(model.message).font(.headline)
                    Text(model.steamPresent ? "Steam detected at /Applications/Steam.app" : "Steam.app is not installed.")
                        .font(.caption).foregroundStyle(.secondary)
                    if model.busy { ProgressView().controlSize(.small) }
                }
                Spacer()
            }
            Text("Install or repair the native client, then open Steam as usual. This build does not yet support verified game launching. No GitHub Actions are used by this app.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button(model.installed ? "Repair integration" : "Install integration") { installConfirm = true }
                    .buttonStyle(.borderedProminent)
                    .disabled(model.busy || !model.steamPresent)
                if model.installed {
                    Button("Update backend") { model.perform("update-backend") }
                        .disabled(model.busy || model.steamRunning || model.backendMatches)
                }
                Button("Restore Steam…") { restoreConfirm = true }
                    .disabled(model.busy || !model.installed)
                Spacer()
                Button("Refresh") { model.refresh() }.disabled(model.busy)
            }
            HStack {
                Button("Open Steam") { model.openSteam() }.disabled(model.busy || !model.steamPresent)
                Button("Quit Steam") { model.quitSteam() }.disabled(model.busy)
                Spacer()
                Button("Support folder") { model.openSupportFolder() }
            }
            HStack {
                Text(model.backendEnabled ? "Experimental native hooks enabled" : "UI-only diagnostic mode")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button(model.backendEnabled ? "Disable native hooks" : "Test native hooks…") {
                    if model.backendEnabled { model.perform("ui-only") }
                    else { backendConfirm = true }
                }.disabled(model.busy || !model.installed || model.steamRunning || !model.backendMatches)
            }
            HStack {
                Text("Wine game runner").font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("Install / Update Steamworks bridge") { model.perform("update-bridge") }
                    .disabled(model.busy || !model.installed || model.steamRunning)
            }
            DisclosureGroup("Local diagnostics", isExpanded: $showDetails) {
                VStack(alignment: .trailing, spacing: 8) {
                    ScrollView {
                        Text(model.diagnostics.isEmpty ? "No diagnostics yet." : model.diagnostics)
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(minHeight: 140, maxHeight: 280)
                    .padding(9)
                    .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
                    Button("Copy diagnostics") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(model.diagnostics, forType: .string)
                    }.disabled(model.diagnostics.isEmpty)
                }.padding(.top, 8)
            }
            Spacer(minLength: 0)
            Text("Steam client updates are temporarily inhibited by the experimental install. Restore Steam to return to the original configuration.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(25)
        .frame(minWidth: 620, minHeight: 420)
        .task { model.refresh() }
        .confirmationDialog("Install experimental native integration?", isPresented: $installConfirm, titleVisibility: .visible) {
            Button("Install / Repair") { model.perform("repair-upstream") }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Quit Steam first. Installation starts in UI-only diagnostic mode, with native hooks disabled. The installer backs up Steam files and temporarily inhibits client updates.")
        }
        .confirmationDialog("Enable experimental native hooks?", isPresented: $backendConfirm, titleVisibility: .visible) {
            Button("Enable for next Steam launch") { model.perform("enable-backend") }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("This activates the unverified native backend, which may crash or hang Steam. Quit Steam first; you can return to UI-only mode after closing it.")
        }
        .confirmationDialog("Restore original Steam files?", isPresented: $restoreConfirm, titleVisibility: .visible) {
            Button("Restore", role: .destructive) { model.perform("restore") }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Quit Steam first. Game installations and Wine prefixes will be retained.") }
    }
}

@main
struct SteamPlayIntelApp: App {
    var body: some Scene {
        WindowGroup { ContentView() }
            .windowResizability(.contentMinSize)
            .defaultSize(width: 650, height: 465)
    }
}
