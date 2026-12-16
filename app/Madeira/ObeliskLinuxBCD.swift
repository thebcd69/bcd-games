// Portions copyright 2026 the Madeira and Obelisk contributors: code taken from
// https://github.com/User-8753102/madeira-linux (0.2.181-eac and 0.2.183-eac, app/Madeira/ObeliskLinux.swift and
// ObeliskLinuxDisplay.swift) under GPL-3.0-or-later and modified for BCD
// (Wine Linux, December 2026).
//
// Wine Linux in BCD: Obelisk's Linux engine (LKD, FEX and Linux Wine), from ObeliskCore.framework,
// committed from Twenty's porting kit of 13 Dec 2026 (third-party/obelisk-engine; sources: its DEPENDENCIES.md).
// Step 1: two probes ("Test Wine Linux": wine --version and cmd /c ver; "Notepad" through the WSD display),
// with the small runtime bundled in the build (obelisk-guestfiles).
// Step 2: an Epic game whose config says env.BCD_WINE_LINUX = 1 starts in the Linux engine, in the Linux
// runtime downloaded on the device (ObeliskLinuxRuntimeBCD.swift), with its own Linux Wine prefix that is
// created on its first start. Its anti-cheat is not modified: a game whose Easy Anti-Cheat supports Linux
// loads its Linux module, as on a Linux PC.
// One session per app run: after a Linux session, Wine iOS starts only once BCD was closed and opened again.

import Foundation
import SwiftUI
import UIKit
import Darwin
import QuartzCore

/// What a Wine Linux game launch needs.
struct ObeliskLinuxGame {
    /// Key of the game's Linux prefix (the Epic app name).
    let key: String
    let title: String
    /// The game's install folder on the device, mounted read-only at /opt/game.
    let folder: URL
    /// The program inside that folder, with "/" separators ("Binaries/Win64/RocketLeague_EAC.exe").
    let program: String
    /// Guest arguments, one per element. They may hold a one-use Epic code: never logged, written to a 0600 file
    /// the guest deletes as soon as it read it.
    var arguments: [String]
    let width: Int
    let height: Int
    /// JIT arena size in MiB (Madeira: 768 for Rocket League).
    let arenaMB: Int
}

final class ObeliskLinuxSession: ObservableObject {
    enum Mode: String { case diagnostic, notepad, game }
    static let shared = ObeliskLinuxSession()

    /// Both the core and its guest files are in this build.
    static var bundled: Bool {
        guard let folder = Bundle.main.privateFrameworksURL else { return false }
        return FileManager.default.fileExists(atPath: folder.appendingPathComponent("ObeliskCore.framework/ObeliskCore").path)
            && Bundle.main.url(forResource: "obelisk-guestfiles", withExtension: nil) != nil
    }

    @Published private(set) var status = "Not started"
    @Published private(set) var output = ""
    @Published private(set) var running = false
    /// Once a Linux session started, Wine iOS cannot run in this app process (and the reverse).
    @Published private(set) var requiresRestart = false
    @Published var showDesktop = false
    @Published private(set) var mode: Mode = .diagnostic
    @Published private(set) var windowsCreated: UInt32 = 0
    @Published private(set) var presentations: UInt32 = 0
    @Published private(set) var buffersAttached: UInt32 = 0
    @Published private(set) var desktopSize = CGSize(width: 1280, height: 720)
    @Published private(set) var gameTitle = ""
    /// Frames the game itself drew (its swapchain), not a launcher window's.
    @Published private(set) var gameFrames: UInt64 = 0
    @Published private(set) var stage = ""
    /// The loading screen's milestones seen so far (ObeliskLinuxLaunchProgress), and whether Wine is making the prefix now.
    @Published private(set) var milestones: Set<ObeliskLinuxLaunchProgress.Stage> = []
    @Published private(set) var creatingPrefix = false
    /// The game screen's performance line (fps, frame times, memory), switched in its menu; kept between runs.
    @Published var showStats = UserDefaults.standard.bool(forKey: "BCDWineLinuxStats") {
        didSet { UserDefaults.standard.set(showStats, forKey: "BCDWineLinuxStats") }
    }
    @Published private(set) var stats: ObeliskLinuxStats?

    var isGameSession: Bool { mode == .game && requiresRestart }
    /// The Linux game's screen is on screen (main thread): BCD's hardware keyboard and mouse (HardwareInput) treat it as the
    /// program with focus.
    static var linuxGameOnScreen = false

    private var core: Core?
    private var logURL: URL?
    private var timer: Timer?
    private var gameKey: String?
    private var linuxPointer = CGPoint.zero
    private var linuxKeys = Set<Int32>()
    private var gameHost: UIViewController?
    private var loading = ObeliskLinuxLaunchProgress()
    /// The game log, read from where the last read stopped, while the loading screen is up.
    private var loadingFile: FileHandle?

    private typealias Done = @convention(c) (UnsafeMutableRawPointer?, Int32) -> Void
    private struct Core {
        typealias Version = @convention(c) () -> UInt32
        typealias Arena = @convention(c) (UnsafeMutableRawPointer?, Int, UnsafeMutablePointer<CChar>?, Int) -> UnsafePointer<CChar>?
        typealias Run = @convention(c) (UnsafePointer<CChar>?, UnsafePointer<CChar>?, UnsafePointer<UnsafePointer<CChar>?>?, Int32, Done?, UnsafeMutableRawPointer?) -> Int32
        typealias Probe = @convention(c) (UnsafeMutableRawPointer?, UnsafeMutableRawPointer?) -> Int32
        typealias DisplayStart = @convention(c) (UnsafePointer<CChar>?, Int32, Int32) -> Int32
        typealias Layer = @convention(c) () -> UnsafeMutableRawPointer?
        typealias Touch = @convention(c) (Int32, Double, Double) -> Void
        typealias Scroll = @convention(c) (Int32, Double, Double, Double, Double) -> Void
        typealias TypeText = @convention(c) (UInt32, Int32, UnsafePointer<CChar>?) -> Void
        typealias Key = @convention(c) (UInt32, Int32, UInt32) -> Void
        typealias Release = @convention(c) () -> Void
        typealias Stats = @convention(c) (UnsafeMutablePointer<UInt32>?, UnsafeMutablePointer<UInt32>?, UnsafeMutablePointer<UInt32>?) -> Void
        typealias ServerStart = @convention(c) (UnsafePointer<CChar>?) -> Int32
        typealias RenderStart = @convention(c) (UnsafePointer<CChar>?, UnsafePointer<CChar>?) -> Int32
        typealias Void0 = @convention(c) () -> Void
        typealias SizeSetter = @convention(c) (Int) -> Void
        typealias Cleanup = @convention(c) (@convention(c) () -> Void) -> Void
        typealias StageSetter = @convention(c) (UnsafePointer<CChar>?) -> Void
        typealias IntSetter = @convention(c) (Int32) -> Void
        typealias HostMode = @convention(c) () -> Int32
        typealias HostState = @convention(c) (Int32, Int32, UInt16, UInt8, UInt8, Int16, Int16, Int16, Int16) -> Void
        typealias Count = @convention(c) () -> UInt64
        typealias Pointer = @convention(c) (Double, Double, UInt32, UInt32) -> Void
        /// md_obelisk_display_copy_frame_times(ms, capacity, window_ms, since_ms): the intervals between shown frames in the last
        /// window_ms, in milliseconds, and the time since the last one.
        typealias Frames = @convention(c) (UnsafeMutablePointer<Double>?, UInt32, UInt32, UnsafeMutablePointer<Double>?) -> UInt32
        let handle: UnsafeMutableRawPointer
        let arena: Arena
        let run: Run
        let probe: Probe
        let displayStart: DisplayStart
        let layer: Layer
        let touch: Touch
        let scroll: Scroll
        let typeText: TypeText
        let key: Key
        let release: Release
        let stats: Stats
        let renderStart: RenderStart
        let inputStart: ServerStart
        let metalCountersInstall: Void0
        let setCodeCacheMax: SizeSetter
        let setExitCleanup: Cleanup
        let setStage: StageSetter
        let setThermal: IntSetter
        let hostMode: HostMode
        let hostState: HostState
        let renderedFrames: Count
        let pointer: Pointer
        let frameTimes: Frames

        init() throws {
            guard let path = Bundle.main.privateFrameworksURL?.appendingPathComponent("ObeliskCore.framework/ObeliskCore").path,
                  let handle = dlopen(path, RTLD_NOW | RTLD_LOCAL) else {
                let reason = dlerror().map { String(cString: $0) } ?? "not bundled"
                throw Failure.message("The Obelisk core could not be loaded: \(reason)")
            }
            func symbol<T>(_ name: String, _: T.Type) throws -> T {
                guard let p = dlsym(handle, name) else { throw Failure.message("Missing Obelisk API: \(name)") }
                return unsafeBitCast(p, to: T.self)
            }
            // The image stays loaded for the life of the app, also after the session ends.
            self.handle = handle
            let version = try symbol("md_obelisk_abi_version", Version.self)
            // Madeira 0.2.181-eac's and 0.2.183-eac's cores, and the kit's (for Voile -27), report ABI 5.
            guard version() == 5 else { throw Failure.message("Unsupported Obelisk core ABI (\(version()), expected 5).") }
            arena = try symbol("md_obelisk_arena_open", Arena.self)
            run = try symbol("md_obelisk_run", Run.self)
            probe = try symbol("md_obelisk_jit_probe", Probe.self)
            displayStart = try symbol("md_obelisk_display_start", DisplayStart.self)
            layer = try symbol("md_obelisk_display_layer", Layer.self)
            touch = try symbol("md_obelisk_display_touch", Touch.self)
            scroll = try symbol("md_obelisk_display_scroll", Scroll.self)
            typeText = try symbol("md_obelisk_display_type", TypeText.self)
            key = try symbol("md_obelisk_display_key", Key.self)
            release = try symbol("md_obelisk_display_release_keys", Release.self)
            stats = try symbol("md_obelisk_display_stats", Stats.self)
            renderStart = try symbol("md_obelisk_render_start", RenderStart.self)
            inputStart = try symbol("md_obelisk_input_start", ServerStart.self)
            metalCountersInstall = try symbol("md_obelisk_metal_counters_install", Void0.self)
            setCodeCacheMax = try symbol("md_obelisk_set_code_cache_max", SizeSetter.self)
            setExitCleanup = try symbol("md_obelisk_set_exit_cleanup", Cleanup.self)
            setStage = try symbol("md_obelisk_set_stage", StageSetter.self)
            setThermal = try symbol("md_obelisk_set_thermal", IntSetter.self)
            hostMode = try symbol("md_obelisk_input_use_host_state", HostMode.self)
            hostState = try symbol("md_obelisk_input_set_host_state", HostState.self)
            renderedFrames = try symbol("md_obelisk_display_rendered_frames", Count.self)
            pointer = try symbol("md_obelisk_display_pointer", Pointer.self)
            frameTimes = try symbol("md_obelisk_display_copy_frame_times", Frames.self)
        }
    }

    private enum Failure: LocalizedError {
        case message(String)
        var errorDescription: String? { if case let .message(text) = self { return text }; return nil }
    }

    /// Nothing of Wine iOS ran in this app process yet.
    private var processIsFresh: Bool {
        LibraryModel.shared.current == nil && LibraryModel.sessionsThisRun == 0 && !StikJITHelper.poolTaken
            && wine_process_is_running() == 0 && wineserver_is_running() == 0
    }

    // MARK: Step 1: the probes

    func start(mode: Mode = .diagnostic) {
        guard mode != .game, !running, !requiresRestart else { return }
        guard processIsFresh else {
            status = "Close BCD fully and open it again before testing Wine Linux: Wine iOS has already run in this app process."
            return
        }
        guard jit_check_debugged() else {
            status = "Enable JIT for BCD, then run this test again."
            return
        }
        let loaded: Core
        do { loaded = try Core() } catch { status = error.localizedDescription; return }
        core = loaded
        self.mode = mode
        desktopSize = CGSize(width: 1280, height: 720)
        running = true
        output = ""
        status = "Preparing the Linux environment…"
        // Lock out every Wine iOS launch before any background work begins.
        requiresRestart = true
        LogStore.shared.log("[obelisk-linux] \(mode.rawValue) starting")
        let socketDirectory: String?
        do {
            if mode == .notepad {
                let directory = try Self.prepareSocketDirectory()
                let result = directory.withCString { loaded.displayStart($0, 1280, 720) }
                guard result == 0 else { throw Failure.message("The Linux window server failed to start (\(result)).") }
                socketDirectory = directory
                showDesktop = true
            } else { socketDirectory = nil }
        } catch {
            running = false
            status = error.localizedDescription + " Restart BCD before another session."
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let paths = try Self.prepareRootfs()
                DispatchQueue.main.async {
                    self.logURL = paths.log
                    self.status = "Preparing Linux JIT memory…"
                    self.timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { _ in self.refreshOutput() }
                }
                try Self.openArena(loaded, megabytes: 256)
                // Only Linux's own home is mounted: no Wine iOS prefix, game or account file.
                guard !paths.home.path.contains(":"), !paths.home.path.contains(";") else {
                    throw Failure.message("The Linux home path contains a mount separator.")
                }
                var mounts = "/home/user=\(paths.home.path)"
                if let socketDirectory { mounts += ";/run/obelisk=\(socketDirectory)" }
                setenv("FEXDARWIN_BIND", mounts, 1)
                for key in ["FEXDARWIN_ROOT_RO", "OBH_NO_ARENA", "OBH_TRACE_SIGNALS", "OBH_FEX_CONFIG"] { unsetenv(key) }
                setenv("FEXDARWIN_TRACE", mode == .diagnostic ? "1" : "0", 1)
                let command = mode == .diagnostic
                    ? "/opt/wine/bin/wine --version && /opt/wine/bin/wine cmd /c ver; rc=$?; /opt/wine/bin/wineserver -k; exit $rc"
                    : "/opt/wine/bin/wine notepad; rc=$?; /opt/wine/bin/wineserver -k; exit $rc"
                let args = ["/bin/sh", "-c", "export USER=user LOGNAME=user WSD_SOCKET=/run/obelisk/wsd.sock WINEDLLOVERRIDES='mscoree,mshtml=;winemenubuilder.exe=d'; " + command]
                DispatchQueue.main.async {
                    self.status = mode == .diagnostic ? "Running Wine Linux: version and Windows cmd…" : "Starting Notepad through Wine Linux…"
                }
                try Self.run(loaded, root: paths.root, log: paths.log, argv: args, swapMiB: 0)
            } catch {
                DispatchQueue.main.async {
                    self.running = false
                    self.timer?.invalidate(); self.timer = nil
                    self.status = error.localizedDescription + " Restart BCD before another session."
                    LogStore.shared.log("[obelisk-linux] failed: \(error.localizedDescription)", level: .error)
                    self.refreshOutput()
                    self.writeResult(exitCode: nil, verified: false)
                }
            }
        }
    }

    /// As in Madeira: allocate the pool, open the arena, then detach before FEX/Linux starts.
    private static func openArena(_ loaded: Core, megabytes: Int) throws {
        guard let pool = StikJITHelper.allocatePool(poolSize: megabytes << 20) else {
            throw Failure.message(StikJITHelper.poolFailure ?? "Linux JIT pool allocation failed.")
        }
        guard StikJITHelper.poolHole == nil, StikJITHelper.poolHole2 == nil else {
            throw Failure.message("Wine Linux needs a contiguous JIT pool. Turn off split-pool options and restart BCD.")
        }
        // Madeira/ObeliskHello: a pool at or above 64 GiB faulted on its first instruction.
        guard UInt(bitPattern: pool.rx) < 0x10_0000_0000 else {
            throw Failure.message(String(format: "The Linux JIT pool landed at 0x%lx, above 64 GiB, where JIT code does not run. Restart BCD.", UInt(bitPattern: pool.rx)))
        }
        var details = [CChar](repeating: 0, count: 1024)
        if let error = loaded.arena(pool.rx, pool.size, &details, details.count) {
            throw Failure.message(String(cString: error) + ": " + String(cString: details))
        }
        LogStore.shared.log(String(format: "[obelisk-linux] arena ready at 0x%lx (%d MiB); detaching", UInt(bitPattern: pool.rx), pool.size >> 20))
        StikJITHelper.detachDebugger()
        guard loaded.probe(pool.rx, pool.rw) == 42 else {
            throw Failure.message("The Linux JIT execution probe did not return 42.")
        }
        LogStore.shared.log("[obelisk-linux] JIT execution verified (42); starting Linux")
    }

    private static func run(_ loaded: Core, root: URL, log: URL, argv args: [String], swapMiB: Int) throws {
        let strings = args.map { strdup($0)! }
        defer { strings.forEach { free($0) } }
        var argv: [UnsafePointer<CChar>?] = strings.map { UnsafePointer($0) }
        argv.append(nil)
        let result = root.path.withCString { rootPath in
            log.path.withCString { logPath in
                argv.withUnsafeBufferPointer { buffer in
                    loaded.run(rootPath, logPath, buffer.baseAddress, Int32(swapMiB), { _, status in
                        DispatchQueue.main.async { ObeliskLinuxSession.shared.finished(status) }
                    }, nil)
                }
            }
        }
        guard result == 0 else { throw Failure.message("The Linux engine refused to start (\(result)).") }
    }

    @MainActor private func finished(_ code: Int32) {
        running = false
        timer?.invalidate(); timer = nil
        refreshOutput()
        let passed = code == 0 && (mode == .diagnostic ? commandMarkersFound() : windowsCreated > 0 && presentations > 0)
        switch mode {
        case .notepad:
            status = "Linux Notepad ended with status \(code). Restart BCD before another session."
        case .diagnostic:
            status = passed ? "Wine Linux passed: version and Windows cmd returned successfully. Restart BCD before another session."
                : "The Linux test ended with status \(code). Check the output below. Restart BCD before another session."
        case .game:
            status = "\(gameTitle) (Wine Linux) ended with status \(code). Close BCD fully and open it again before another game."
            gameFinished()
        }
        LogStore.shared.log("[obelisk-linux] \(mode.rawValue) exit=\(code) verified=\(passed)")
        writeResult(exitCode: code, verified: passed)
    }

    private func commandMarkersFound() -> Bool {
        guard let url = logURL, let file = try? FileHandle(forReadingFrom: url) else { return false }
        defer { try? file.close() }
        var carry = Data(), version = false, windows = false
        while let chunk = try? file.read(upToCount: 32 * 1024), !chunk.isEmpty {
            carry.append(chunk)
            version = version || carry.range(of: Data("wine-".utf8)) != nil
            windows = windows || carry.range(of: Data("Microsoft Windows".utf8)) != nil
            if version && windows { return true }
            carry = Data(carry.suffix(64))
        }
        return false
    }

    private func writeResult(exitCode: Int32?, verified: Bool) {
        var result: [String: Any] = ["backend": "wine-linux", "app": "bcd", "mode": mode.rawValue, "verified": verified,
                                     "wsd_windows_created": windowsCreated, "wsd_presentations": presentations,
                                     "wsd_buffers_attached": buffersAttached, "status": status,
                                     "game_frames": gameFrames, "stage": stage,
                                     "runtime": ObeliskLinuxRuntimeFiles.installedVersion ?? "none"]
        result["state"] = running ? "running" : (exitCode == nil ? "failed" : "finished")
        if let exitCode { result["exit_code"] = Int(exitCode) }
        if let logURL { result["log_file"] = logURL.lastPathComponent }
        if let data = try? JSONSerialization.data(withJSONObject: result, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: LibraryModel.documents.appendingPathComponent("obelisk-linux-result.json"), options: .atomic)
        }
    }

    func refreshOutput() {
        if mode != .diagnostic, let core {
            var windows: UInt32 = 0, presents: UInt32 = 0, buffers: UInt32 = 0
            core.stats(&windows, &presents, &buffers)
            if windows != windowsCreated || presents != presentations || buffers != buffersAttached {
                if mode == .notepad && running && presentations == 0 && presents > 0 {
                    status = "Wine Linux is showing windows. Close Notepad to finish."
                }
                windowsCreated = windows; presentations = presents; buffersAttached = buffers
            }
            if mode == .game {
                let frames = core.renderedFrames()
                if frames != gameFrames {
                    if gameFrames == 0 && frames > 0 {
                        status = "\(gameTitle) is running."
                        LogStore.shared.log("[obelisk-linux] first game frames")
                        // A launcher's window (EAC's included) is not the game's picture: only the game's own frames end loading.
                        if loading.confirmFrames() { milestones = loading.observed }
                        try? loadingFile?.close(); loadingFile = nil
                    }
                    gameFrames = frames
                }
                if gameFrames == 0 && running { advanceLoading() }
                if showStats && gameFrames > 0 { sampleStats(core) } else if stats != nil { stats = nil }
            }
        }
        guard let url = logURL, let data = try? Data(contentsOf: url, options: .mappedIfSafe) else { return }
        // A line with an Epic sign-in value is never shown.
        let lines = String(decoding: data.suffix(64 * 1024), as: UTF8.self).components(separatedBy: .newlines)
            .filter { !$0.uppercased().contains("AUTH_" + "PASSWORD") && !$0.lowercased().contains("epicuser") }
        output = lines.joined(separator: "\n")
        if mode == .game, let last = lines.last(where: { $0.hasPrefix("[linux-game] stage=") }) {
            let value = String(last.dropFirst("[linux-game] stage=".count))
            if value != stage { stage = value }
        }
    }

    /// Reads what the engine wrote to the game log since the last read and moves the loading milestones on (Twenty's
    /// LinuxLaunchProgress: only observed lines count, never a time or a percentage).
    private func advanceLoading() {
        if loadingFile == nil, let url = logURL { loadingFile = try? FileHandle(forReadingFrom: url) }
        guard let file = loadingFile, let data = try? file.readToEnd(), !data.isEmpty else { return }
        guard loading.consume(data) else { return }
        milestones = loading.observed
        creatingPrefix = loading.creatingPrefix
        LogStore.shared.log("[obelisk-linux-loading] stage=\(loading.current.key)")
        status = loading.creatingPrefix
            ? "Creating \(gameTitle)'s Linux prefix (first start only, about a minute)…"
            : loading.current.label + "…"
    }

    /// The performance line: shown frames in the last second, their average and longest interval, and memory.
    private func sampleStats(_ core: Core) {
        var values = [Double](repeating: 0, count: 512)
        var since = 0.0
        let count = values.withUnsafeMutableBufferPointer { buffer in
            core.frameTimes(buffer.baseAddress, UInt32(buffer.count), 1000, &since)
        }
        let intervals = Array(values.prefix(Int(min(count, 512))))
        let average = intervals.isEmpty ? 0 : intervals.reduce(0, +) / Double(intervals.count)
        stats = ObeliskLinuxStats(fps: since > 1000 || average <= 0 ? 0 : 1000 / average, averageMs: average,
                                  worstMs: intervals.max() ?? since,
                                  footprintMB: Int(jit_phys_footprint() >> 20), availableMB: Int(jit_available_memory() >> 20))
    }

    func desktopLayer() -> CAMetalLayer? {
        guard let pointer = core?.layer() else { return nil }
        return Unmanaged<CAMetalLayer>.fromOpaque(pointer).takeUnretainedValue()
    }
    func touch(_ phase: Int32, _ point: CGPoint) { core?.touch(phase, Double(point.x), Double(point.y)) }
    func scroll(_ phase: Int32, _ point: CGPoint, _ delta: CGPoint) { core?.scroll(phase, Double(point.x), Double(point.y), Double(delta.x), Double(delta.y)) }
    func typeText(code: UInt32, shift: Bool = false, text: String? = nil) {
        if let text { text.withCString { core?.typeText(code, shift ? 1 : 0, $0) } }
        else { core?.typeText(code, shift ? 1 : 0, nil) }
    }
    func key(code: UInt32, down: Bool, modifiers: UInt32) { core?.key(code, down ? 1 : 0, modifiers) }
    func releaseKeys() { core?.release() }

    private static func prepareSocketDirectory() throws -> String {
        var path = NSTemporaryDirectory()
        if path.hasPrefix("/private/var/") { path.removeFirst(8) }
        let directory = URL(fileURLWithPath: path).appendingPathComponent("ol", isDirectory: true)
        guard (directory.path + "/wsd.sock").utf8.count < 104 else { throw Failure.message("The Linux window socket path is too long.") }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return directory.path
    }

    /// Builds the small Linux root of the probes from the bundled guest files once per runtime id
    /// (Application Support/ObeliskLinux/rootfs). The Linux home next to it is kept.
    private static func prepareRootfs() throws -> (root: URL, home: URL, log: URL) {
        let fm = FileManager.default
        guard let source = Bundle.main.url(forResource: "obelisk-guestfiles", withExtension: nil),
              let version = try? String(contentsOf: source.appendingPathComponent("runtime-id.txt"), encoding: .utf8) else {
            throw Failure.message("The Linux guest runtime is missing from this build.")
        }
        let base = ObeliskLinuxRuntimeFiles.support
        let root = base.appendingPathComponent("rootfs", isDirectory: true)
        let home = base.appendingPathComponent("home", isDirectory: true)
        try fm.createDirectory(at: home, withIntermediateDirectories: true)
        let stamp = root.appendingPathComponent(".runtime-id")
        if (try? String(contentsOf: stamp, encoding: .utf8)) != version {
            if fm.fileExists(atPath: root.path) { try fm.removeItem(at: root) }
            for folder in ["usr/bin", "usr/lib/x86_64-linux-gnu", "usr/lib64", "tmp", "etc", "proc", "dev", "home/user", "opt"] {
                try fm.createDirectory(at: root.appendingPathComponent(folder), withIntermediateDirectories: true)
            }
            for (path, target) in ["bin": "usr/bin", "lib": "usr/lib", "lib64": "usr/lib64",
                                    "usr/bin/sh": "dash", "usr/lib64/ld-linux-x86-64.so.2": "../lib/x86_64-linux-gnu/ld-linux-x86-64.so.2"] {
                try fm.createSymbolicLink(atPath: root.appendingPathComponent(path).path, withDestinationPath: target)
            }
            let binaries = ["dash", "true", "uname", "cat"]
            let libraries = ["libc.so.6", "ld-linux-x86-64.so.2", "libm.so.6", "libgcc_s.so.1", "libfreetype.so.6", "libz.so.1",
                             "libbz2.so.1.0", "libpng16.so.16", "libbrotlidec.so.1", "libbrotlicommon.so.1"]
            for name in binaries + libraries {
                let target = root.appendingPathComponent((binaries.contains(name) ? "usr/bin/" : "usr/lib/x86_64-linux-gnu/") + name)
                try fm.copyItem(at: source.appendingPathComponent(name), to: target)
            }
            try fm.copyItem(at: source.appendingPathComponent("wine"), to: root.appendingPathComponent("opt/wine"))
            try "root:x:0:0:root:/root:/bin/sh\nuser:x:1000:1000:user:/home/user:/bin/sh\n"
                .write(to: root.appendingPathComponent("etc/passwd"), atomically: true, encoding: .utf8)
            // iOS strips executable bits from bundled files that are not Mach-O.
            if let items = fm.enumerator(at: root, includingPropertiesForKeys: [.isSymbolicLinkKey]) {
                for case let url as URL in items where (try? url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) != true {
                    try fm.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
                }
            }
            try version.write(to: stamp, atomically: true, encoding: .utf8)
        }
        try fm.createDirectory(at: root.appendingPathComponent("run/obelisk"), withIntermediateDirectories: true)
        return (root, home, try newLog("obelisk-linux"))
    }

    private static func newLog(_ name: String) throws -> URL {
        let logs = LibraryModel.documents.appendingPathComponent("logs", isDirectory: true)
        try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
        return logs.appendingPathComponent("\(name)-\(UUID().uuidString).log")
    }

    // MARK: Step 2: a game

    static func gameHome(_ key: String) -> URL {
        ObeliskLinuxRuntimeFiles.support.appendingPathComponent("games/\(key)", isDirectory: true)
    }

    /// Why this game cannot start under Wine Linux yet, or nil.
    static func missing(for game: ObeliskLinuxGame) -> String? {
        let fm = FileManager.default
        if !bundled { return "This build has no Wine Linux engine." }
        guard let frameworks = Bundle.main.privateFrameworksURL,
              fm.fileExists(atPath: frameworks.appendingPathComponent("DXMTNative.framework/DXMTNative").path) else {
            return "DXMTNative.framework is missing from this build."
        }
        if !fm.fileExists(atPath: game.folder.appendingPathComponent(game.program).path) {
            return "\(game.program) is missing from \(game.title)'s folder."
        }
        if !ObeliskLinuxRuntimeFiles.installed, let old = ObeliskLinuxRuntimeFiles.installedVersion {
            return "The Linux runtime is \(old); this build's engine needs \(ObeliskLinuxRuntimePin.version). Install it again in Settings › Graphics › Experimental › Wine Linux (Obelisk engine)."
        }
        if !ObeliskLinuxRuntimeFiles.installed {
            return "The Linux runtime is not installed. Install it in Settings › Graphics › Experimental › Wine Linux (Obelisk engine)."
        }
        return nil
    }

    /// The guest script, as Madeira 0.2.183-eac's: reads the arguments from a private file and deletes it,
    /// creates the game's Linux prefix on its first start (wineboot, with Neptune's guest DLLs staged by the app),
    /// starts the game, then waits for the app's stop request (a launcher may exit while the game runs).
    private static let launchScript = """
    #!/bin/sh
    set +x
    set -u
    args_file=/home/user/.obelisk-args
    stop_file=/home/user/.obelisk-stop
    exe=$1
    [ -f "$args_file" ] || { echo "[linux-game] arguments missing" >&2; exit 2; }
    set --
    while IFS= read -r arg; do set -- "$@" "$arg"; done < "$args_file"
    rm -f -- "$args_file"
    [ ! -e "$args_file" ] || { echo "[linux-game] arguments not deleted" >&2; exit 2; }
    echo "[linux-game] $# arguments read and deleted" >&2
    export USER=user LOGNAME=user LANG=en_US.UTF-8 WINEARCH=win64 WINEPREFIX=/home/user/prefix
    export WINEDLLOVERRIDES='mscoree,mshtml=;winemenubuilder.exe=d;d3d11,dxgi,d3d12=n'
    export VTEST_SOCKET_NAME=/run/obelisk/vtest.sock NPT_DEBUG=force_vtest WSD_SOCKET=/run/obelisk/wsd.sock
    export TZ=${TZ:-CET-1CEST,M3.5.0,M10.5.0/3}
    if [ ! -f "$WINEPREFIX/system.reg" ]; then
        # First start of this game under Wine Linux: Wine makes its prefix, then Neptune's guest
        # DLLs from the runtime (copied to the home by the app) replace Wine's own d3d11/dxgi/d3d12.
        echo "[linux-game] stage=prefix" >&2
        /opt/wine/bin/wine wineboot -i || { echo "[linux-game] wineboot failed" >&2; exit 3; }
        /opt/wine/bin/wineserver -w
        # The registry files can land after wineserver -w returns (seen on an iPhone, 29 Nov 2026).
        n=0; while [ ! -f "$WINEPREFIX/system.reg" ] && [ $n -lt 60 ]; do sleep 1; n=$((n+1)); done
        mkdir -p "$WINEPREFIX/drive_c/windows/system32"
        for dll in /home/user/.obelisk-neptune/*.dll; do
            [ -f "$dll" ] && cp -f "$dll" "$WINEPREFIX/drive_c/windows/system32/"
        done
        [ -f "$WINEPREFIX/system.reg" ] || { echo "[linux-game] prefix not created" >&2; exit 3; }
        echo "complète créée par Wine $(date -u +%Y-%m-%dT%H:%M:%SZ)" > /home/user/prefix.etat
        echo "[linux-game] prefix created" >&2
    fi
    cd "$(dirname "$exe")"
    /opt/wine/bin/wineserver -p0
    /opt/wine/bin/wine "$exe" "$@" &
    game=$!
    set --
    echo "[linux-game] stage=game" >&2
    status=
    while :; do
        if [ -z "$status" ] && ! kill -0 "$game" 2>/dev/null; then
            wait "$game"; status=$?
            echo "[linux-game] launcher ended, status $status; waiting for the stop request" >&2
        fi
        if [ -e "$stop_file" ]; then /opt/wine/bin/wineserver -k; break; fi
        sleep 1
    done
    exit "${status:-0}"
    """

    /// The runtime's own Linux Wine (Voile v26.3.0-27: linux/wine, with the 32-bit DLLs WoW64 needs and the nptunix
    /// that matches linux/windows), as Madeira 0.2.183-eac uses; else the Wine bundled in the app, copied once.
    private static func prepareWine() throws -> URL {
        let fm = FileManager.default
        if let wine = ObeliskLinuxRuntimeFiles.wine {
            LogStore.shared.log("[obelisk-linux] Wine from the runtime: \(wine.path)")
            return wine
        }
        guard let source = Bundle.main.url(forResource: "obelisk-guestfiles", withExtension: nil),
              let version = try? String(contentsOf: source.appendingPathComponent("runtime-id.txt"), encoding: .utf8) else {
            throw Failure.message("The Linux guest runtime is missing from this build.")
        }
        let support = ObeliskLinuxRuntimeFiles.support
        let wine = support.appendingPathComponent("wine", isDirectory: true)
        let stamp = support.appendingPathComponent("wine.runtime-id")
        if (try? String(contentsOf: stamp, encoding: .utf8)) != version || !fm.fileExists(atPath: wine.path) {
            if fm.fileExists(atPath: wine.path) { try fm.removeItem(at: wine) }
            try fm.createDirectory(at: support, withIntermediateDirectories: true)
            try fm.copyItem(at: source.appendingPathComponent("wine"), to: wine)
            if let items = fm.enumerator(at: wine, includingPropertiesForKeys: [.isSymbolicLinkKey, .isDirectoryKey]) {
                for case let url as URL in items {
                    let values = try url.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey])
                    if values.isSymbolicLink != true && values.isDirectory != true { chmod(url.path, 0o755) }
                }
            }
            try version.write(to: stamp, atomically: true, encoding: .utf8)
        }
        return wine
    }

    /// Madeira 0.2.183-eac's stageNeptuneFrontends: the runtime's Neptune DLLs, for the launch script to put in a new prefix.
    private static func stageNeptuneFrontends(in home: URL) throws {
        let fm = FileManager.default
        let source = ObeliskLinuxRuntimeFiles.windows
        let staged = home.appendingPathComponent(".obelisk-neptune", isDirectory: true)
        try? fm.removeItem(at: staged)
        try fm.createDirectory(at: staged, withIntermediateDirectories: true)
        for name in (try? fm.contentsOfDirectory(atPath: source.path)) ?? [] where name.lowercased().hasSuffix(".dll") {
            try fm.copyItem(at: source.appendingPathComponent(name), to: staged.appendingPathComponent(name))
        }
    }

    /// Madeira 0.2.183-eac's installNeptuneFrontends: the runtime's unmodified copies replace those of an existing prefix.
    private static func installNeptuneFrontends(into prefix: URL) throws {
        let fm = FileManager.default
        let source = ObeliskLinuxRuntimeFiles.windows
        guard let names = try? fm.contentsOfDirectory(atPath: source.path) else { return }
        let system32 = prefix.appendingPathComponent("drive_c/windows/system32", isDirectory: true)
        for name in names where name.lowercased().hasSuffix(".dll") {
            let from = source.appendingPathComponent(name), to = system32.appendingPathComponent(name)
            if fm.contentsEqual(atPath: from.path, andPath: to.path) { continue }
            if fm.fileExists(atPath: to.path) { try fm.removeItem(at: to) }
            try fm.copyItem(at: from, to: to)
            LogStore.shared.log("[obelisk-linux] Neptune frontend \(name) installed from the runtime")
        }
    }

    /// Writes the guest arguments to a 0600 file created exclusively; the guest script deletes it.
    private static func writeArguments(_ arguments: [String], to url: URL) throws {
        try? FileManager.default.removeItem(at: url)
        var data = Data(arguments.map { $0.replacingOccurrences(of: "\n", with: " ") + "\n" }.joined().utf8)
        defer { data.resetBytes(in: 0..<data.count) }
        let fd = open(url.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw Failure.message("The guest arguments file was refused (\(errno)).") }
        let written = data.withUnsafeBytes { write(fd, $0.baseAddress, $0.count) }
        fsync(fd); close(fd)
        guard written == data.count else { try? FileManager.default.removeItem(at: url); throw Failure.message("The guest arguments were not fully written.") }
    }

    /// Deletes any guest arguments file and ownership token left behind (they can hold a one-use Epic code or a token).
    static func removeGameArguments() {
        let games = ObeliskLinuxRuntimeFiles.support.appendingPathComponent("games")
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: games.path) else { return }
        for name in names {
            unlink(gameHome(name).appendingPathComponent(".obelisk-args").path)
            try? FileManager.default.removeItem(at: gameHome(name).appendingPathComponent(".obelisk-ovt", isDirectory: true))
        }
    }

    /// Writes Epic's ownership reply as the game's .ovt file (created exclusively, 0600) in its Linux home, and returns the
    /// Windows path Wine sees it at (Z: is the Linux root).
    static func writeOwnership(_ reply: Data, name: String, key: String) throws -> String {
        guard name.hasSuffix(".ovt"), !name.contains("/"), !name.contains("\\"), !name.contains(" "), !key.contains("/") else {
            throw Failure.message("Epic's ownership token has an unusable name.")
        }
        let folder = gameHome(key).appendingPathComponent(".obelisk-ovt", isDirectory: true)
        try? FileManager.default.removeItem(at: folder)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let file = folder.appendingPathComponent(name)
        let fd = open(file.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw Failure.message("The ownership token file was refused (\(errno)).") }
        let written = reply.withUnsafeBytes { write(fd, $0.baseAddress, $0.count) }
        fsync(fd); close(fd)
        guard written == reply.count else { try? FileManager.default.removeItem(at: folder); throw Failure.message("The ownership token was not fully written.") }
        return "Z:\\home\\user\\.obelisk-ovt\\" + name
    }

    /// The settings Madeira validated with Rocket League on an iPhone (16 Nov: RAM budget, futex parking, FS cache…).
    private static func applyGameEnvironment() {
        for (key, value) in [
            ("LKD_SWAP_MIN_MB", "1"), ("LKD_RAM_BUDGET_MB", "4500"), ("OBH_RAM_BUDGET_MENU_MB", "0"),
            ("OBH_JIT_PARK_FUTEX", "1"), ("OBH_CONTEXT_CAPS", "4"), ("OBH_GAME_GENERATION", "1"),
            ("OBH_LOOKUP_VM_GB", "4"), ("OBH_FEX_CONFIG", "MULTIBLOCK=1"), ("OBH_MULTIBLOCK_GAME_ONLY", "1"),
            ("OBH_SMC_GAME_NONE", "1"), ("OBH_JIT_PARK_LAZY", "1"), ("OBH_JIT_PARK_NTSYNC", "1"),
            ("LKD_FS_CACHE", "1"), ("FEXDARWIN_ROOT_RO", "1"),
        ] { setenv(key, value, 1) }
        for key in ["OBH_PROFILE", "LKD_FS_STATS", "FEXDARWIN_GUARD_EXCLUDE", "OBH_UNCAPPED", "OBH_NO_ARENA", "OBH_TRACE_SIGNALS"] { unsetenv(key) }
    }

    /// The Linux swap file: the largest of 8, 6, 4, 2 or 1 GiB that leaves 4 GiB free (Madeira's rule), else none.
    private static func swapMiB() -> Int {
        guard let free = ObeliskLinuxRuntimeFiles.freeBytes() else { return 0 }
        for gib in [8, 6, 4, 2, 1] where free >= Int64(gib + 4) * 1_073_741_824 { return gib * 1024 }
        return 0
    }

    /// Starts a game under Wine Linux. JIT must be on, and nothing of Wine iOS ran in this app process.
    @MainActor func startGame(_ game: ObeliskLinuxGame) {
        guard !running, !requiresRestart else { return }
        guard processIsFresh else {
            status = "Close BCD fully and open it again, then start \(game.title) first: Wine iOS has already run in this app process."
            return
        }
        if let problem = Self.missing(for: game) { status = problem; return }
        guard jit_check_debugged() else { status = "Enable JIT, then start the game again."; return }
        let loaded: Core
        do { loaded = try Core() } catch { status = error.localizedDescription; return }
        guard let dxmt = Bundle.main.privateFrameworksURL?.appendingPathComponent("DXMTNative.framework/DXMTNative") else { return }
        core = loaded
        mode = .game
        gameTitle = game.title
        gameKey = game.key
        gameFrames = 0
        stage = ""
        loading = ObeliskLinuxLaunchProgress()
        try? loadingFile?.close(); loadingFile = nil
        milestones = loading.observed
        creatingPrefix = false
        stats = nil
        desktopSize = CGSize(width: game.width, height: game.height)
        running = true
        output = ""
        requiresRestart = true
        status = "Preparing \(game.title) under Wine Linux…"
        let swap = Self.swapMiB()
        let socketDirectory: String
        do {
            guard loaded.hostMode() == 0 else { throw Failure.message("The Linux input server was already started. Restart BCD.") }
            installSessionInput(loaded)
            socketDirectory = try Self.prepareSocketDirectory()
            var rc = socketDirectory.withCString { loaded.displayStart($0, Int32(game.width), Int32(game.height)) }
            guard rc == 0 else { throw Failure.message("The Linux window server failed to start (\(rc)).") }
            loaded.metalCountersInstall()
            rc = socketDirectory.withCString { dir in dxmt.path.withCString { loaded.renderStart(dir, $0) } }
            guard rc == 0 else { throw Failure.message("The Linux renderer failed to start (\(rc)).") }
            rc = socketDirectory.withCString { loaded.inputStart($0) }
            guard rc == 0 else { throw Failure.message("The Linux controller server failed to start (\(rc)).") }
        } catch {
            running = false
            status = error.localizedDescription + " Restart BCD."
            endSessionInput()
            writeResult(exitCode: nil, verified: false)
            return
        }
        UIApplication.shared.isIdleTimerDisabled = true
        presentGame()
        let arguments = game.arguments
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                let fm = FileManager.default
                let home = Self.gameHome(game.key)
                try fm.createDirectory(at: home, withIntermediateDirectories: true)
                // Neptune's guest DLLs must match the runtime's nptunix and the core's render server (Madeira, 22 Nov:
                // -26 DLLs against a -25 stack stopped Rocket League on its first image). An existing prefix gets the
                // runtime's copies now; a new one gets them from the launch script, staged here.
                let prefix = home.appendingPathComponent("prefix", isDirectory: true)
                if fm.fileExists(atPath: prefix.appendingPathComponent("system.reg").path) {
                    try Self.installNeptuneFrontends(into: prefix)
                } else {
                    try Self.stageNeptuneFrontends(in: home)
                    LogStore.shared.log("[obelisk-linux] no Linux prefix for \(game.key) yet: Wine makes one on this start")
                }
                let wine = try Self.prepareWine()
                let script = home.appendingPathComponent(".obelisk-launch")
                try? fm.removeItem(at: script)
                try Self.launchScript.write(to: script, atomically: true, encoding: .utf8)
                chmod(script.path, 0o755)
                try? fm.removeItem(at: home.appendingPathComponent(".obelisk-stop"))
                try Self.writeArguments(arguments, to: home.appendingPathComponent(".obelisk-args"))
                let log = try Self.newLog("obelisk-linux-game")
                DispatchQueue.main.async {
                    self.logURL = log
                    self.timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { _ in
                        loaded.setThermal(Int32(ProcessInfo.processInfo.thermalState.rawValue))
                        self.refreshOutput()
                    }
                }
                let guest = ObeliskLinuxRuntimeFiles.guest
                for path in [wine.path, home.path, game.folder.path, socketDirectory] + (guest.map { [$0.path] } ?? [])
                where path.contains(";") || path.contains("=") {
                    throw Failure.message("A Linux mount path contains a separator: \(path)")
                }
                let guestBind = guest.map { ";/opt/obelisk=\($0.path):ro" } ?? ""
                setenv("FEXDARWIN_BIND", "/opt/wine=\(wine.path):ro;/home/user=\(home.path);/opt/game=\(game.folder.path):ro;"
                       + "/run/obelisk=\(socketDirectory)\(guestBind)", 1)
                Self.applyGameEnvironment()
                setenv("FEXDARWIN_TRACE", "0", 1)
                // As Madeira 0.2.183-eac: the arena is one region, never a split pool.
                StikJITHelper.contiguousOnly = true
                try Self.openArena(loaded, megabytes: game.arenaMB)
                // Madeira, 16 Nov: 192 MiB per code buffer; 384 MiB no longer fitted in a fragmented arena.
                loaded.setCodeCacheMax(192 << 20)
                loaded.setExitCleanup { ObeliskLinuxSession.removeGameArguments() }
                "launch".withCString { loaded.setStage($0) }
                LogStore.shared.log("[obelisk-linux] game=\(game.key) arena=\(game.arenaMB)MB swap=\(swap)MiB ram_budget=4500MiB runtime=\(ObeliskLinuxRuntimePin.version) starting")
                try Self.run(loaded, root: ObeliskLinuxRuntimeFiles.root, log: log,
                             argv: ["/bin/sh", "/home/user/.obelisk-launch", "/opt/game/" + game.program], swapMiB: swap)
            } catch {
                Self.removeGameArguments()
                DispatchQueue.main.async {
                    self.running = false
                    UIApplication.shared.isIdleTimerDisabled = false
                    self.timer?.invalidate(); self.timer = nil
                    self.status = error.localizedDescription + " Close BCD fully and open it again before another session."
                    LogStore.shared.log("[obelisk-linux] game failed: \(error.localizedDescription)", level: .error)
                    self.endSessionInput()
                    self.writeResult(exitCode: nil, verified: false)
                }
            }
        }
    }

    /// Asks the guest script to stop Wine. If the game has not exited 20 s later, the app exits.
    @MainActor func requestGameStop() {
        guard mode == .game, running, let key = gameKey else { dismissGame(); return }
        FileManager.default.createFile(atPath: Self.gameHome(key).appendingPathComponent(".obelisk-stop").path, contents: nil)
        status = "Stopping \(gameTitle)…"
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) {
            guard self.running else { return }
            Self.removeGameArguments()
            LogStore.shared.log("[obelisk-linux] the game did not exit 20 s after the stop request: exiting BCD")
            exit(0)
        }
    }

    @MainActor private func gameFinished() {
        endSessionInput()
        UIApplication.shared.isIdleTimerDisabled = false
        Self.removeGameArguments()
    }

    // MARK: Input

    @MainActor private func installSessionInput(_ loaded: Core) {
        linuxPointer = CGPoint(x: desktopSize.width / 2, y: desktopSize.height / 2)
        // Twenty's kit (ObeliskLinux.swift, 13 Dec): BCD's hardware keyboard and mouse (HardwareInput) and the touch controls'
        // keys and mouse buttons reach the Linux window server instead of Wine iOS. Called off main: hop to it (WSD's pointer
        // call only acts on the main thread).
        SessionInput.install(
            key: { vk, down in DispatchQueue.main.async { ObeliskLinuxSession.shared.routeKey(vk, down: down != 0) } },
            pointer: { x, y, flags, data in DispatchQueue.main.async { ObeliskLinuxSession.shared.routePointer(x, y, flags, data) } },
            text: { scalar, vk, shift in
                DispatchQueue.main.async {
                    guard let character = UnicodeScalar(scalar) else { return }
                    ObeliskLinuxSession.shared.typeText(code: Self.macKey(vk) ?? 0xff, shift: shift != 0, text: String(Character(character)))
                }
            },
            cancel: { DispatchQueue.main.async { ObeliskLinuxSession.shared.releaseKeys() } })
        // The game, not BCD's library, gets the controller.
        LibraryController.shared.configure(enabled: true, ownsInput: false)
        GamepadInput.shared.setLinuxOutput { slot, state in
            loaded.hostState(slot, Int32(state?.connected ?? 0), state?.buttons ?? 0,
                             state?.left_trigger ?? 0, state?.right_trigger ?? 0,
                             state?.lx ?? 0, state?.ly ?? 0, state?.rx ?? 0, state?.ry ?? 0)
        }
    }
    @MainActor private func endSessionInput() {
        releaseKeys(); linuxKeys.removeAll()
        SessionInput.install(key: nil, pointer: nil, text: nil, cancel: nil)
        GamepadInput.shared.setLinuxOutput(nil)
        GamepadInput.shared.configureTouch(controls: [])
        LibraryController.shared.configure(enabled: true, ownsInput: true)
    }

    /// A Windows virtual key (BCD's input) as the Mac key code WSD reads, with the modifiers held.
    fileprivate func routeKey(_ vk: Int32, down: Bool) {
        guard let code = Self.macKey(vk) else { return }
        if down { linuxKeys.insert(vk) } else { linuxKeys.remove(vk) }
        var modifiers: UInt32 = 0
        if !linuxKeys.isDisjoint(with: [0x10, 0xa0, 0xa1]) { modifiers |= 2 }
        if !linuxKeys.isDisjoint(with: [0x11, 0xa2, 0xa3]) { modifiers |= 4 }
        if !linuxKeys.isDisjoint(with: [0x12, 0xa4, 0xa5]) { modifiers |= 8 }
        if !linuxKeys.isDisjoint(with: [0x5b, 0x5c]) { modifiers |= 16 }
        key(code: code, down: down, modifiers: modifiers)
    }

    /// Twenty's table: Windows virtual keys to Mac key codes.
    fileprivate static func macKey(_ vk: Int32) -> UInt32? {
        if (0x30...0x5a).contains(vk), let scalar = UnicodeScalar(UInt32(vk)),
           let value = ObeliskKeyMap.key(for: Character(scalar)) { return value.code }
        if (0x70...0x7b).contains(vk) { return ObeliskKeyMap.key(forHIDUsage: Int(vk - 0x70 + 0x3a)) }
        let codes: [Int32: UInt32] = [8: 0x33, 9: 0x30, 13: 0x24, 27: 0x35, 32: 0x31,
            0x10: 0x38, 0xa0: 0x38, 0xa1: 0x3c, 0x11: 0x3b, 0xa2: 0x3b, 0xa3: 0x3e,
            0x12: 0x3a, 0xa4: 0x3a, 0xa5: 0x3d, 0x5b: 0x37, 0x5c: 0x36,
            0x25: 0x7b, 0x26: 0x7e, 0x27: 0x7c, 0x28: 0x7d, 0x2e: 0x75, 0x24: 0x73, 0x23: 0x77,
            0x21: 0x74, 0x22: 0x79, 0xba: 0x29, 0xbb: 0x18, 0xbc: 0x2b, 0xbd: 0x1b,
            0xbe: 0x2f, 0xbf: 0x2c, 0xc0: 0x32, 0xdb: 0x21, 0xdc: 0x2a, 0xdd: 0x1e, 0xde: 0x27]
        return codes[vk]
    }

    /// BCD's mouse input (Windows flags: 0x0001 a move by dx, dy; 0x8000 with it, x and y are a place) on WSD's pointer, kept
    /// inside the game's desktop.
    fileprivate func routePointer(_ x: Int32, _ y: Int32, _ flags: UInt32, _ data: UInt32) {
        if flags & 0x8000 != 0 { linuxPointer = CGPoint(x: Int(x), y: Int(y)) }
        else if flags & 1 != 0 { linuxPointer.x += CGFloat(x); linuxPointer.y += CGFloat(y) }
        linuxPointer.x = min(max(linuxPointer.x, 0), desktopSize.width - 1)
        linuxPointer.y = min(max(linuxPointer.y, 0), desktopSize.height - 1)
        core?.pointer(Double(linuxPointer.x), Double(linuxPointer.y), flags, data)
    }

    // MARK: Screens

    /// The game's screen, over everything, until the player leaves it.
    @MainActor private func presentGame() {
        guard gameHost == nil, let top = Self.topController() else { return }
        let host = UIHostingController(rootView: ObeliskLinuxDesktopView())
        host.modalPresentationStyle = .fullScreen
        gameHost = host
        top.present(host, animated: true)
    }
    @MainActor func dismissGame() {
        gameHost?.dismiss(animated: true)
        gameHost = nil
    }
    @MainActor func reopenGame() { if mode == .game, running { presentGame() } }

    @MainActor private static func topController() -> UIViewController? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        guard let scene = scenes.first(where: { $0.activationState == .foregroundActive }) ?? scenes.first,
              var top = scene.windows.first(where: \.isKeyWindow)?.rootViewController ?? scene.windows.first?.rootViewController else { return nil }
        while let next = top.presentedViewController { top = next }
        return top
    }

    /// Opens the Wine Linux page over whatever is on screen (Settings › Graphics › Experimental).
    static func presentDiagnostics() {
        // Settings' row runs this on the main thread; its closure type names no actor.
        MainActor.assumeIsolated {
            guard let top = topController() else { return }
            let host = UIHostingController(rootView: NavigationStack { ObeliskLinuxDiagnosticsView() })
            host.modalPresentationStyle = .pageSheet
            top.present(host, animated: true)
        }
    }
}

/// The Wine Linux page: the runtime, the two probes and how to start a game.
struct ObeliskLinuxDiagnosticsView: View {
    @ObservedObject private var session = ObeliskLinuxSession.shared
    @ObservedObject private var runtime = ObeliskLinuxRuntimeModel.shared
    @Environment(\.dismiss) private var dismiss
    @State private var confirmRemove = false

    var body: some View {
        Form {
            Section {
                LabeledContent("Linux runtime", value: runtime.statusText)
                if case .downloading(let f) = runtime.phase { ProgressView(value: f) }
                if case .installing(let f) = runtime.phase { ProgressView(value: f) }
                if let error = runtime.error { Text(error).font(.footnote).foregroundStyle(.red) }
                if !runtime.busy {
                    Button(runtime.installed ? "Install again" : "Download and install (507 MB)") { runtime.install() }
                        .disabled(session.running)
                    if runtime.installed || ObeliskLinuxRuntimeFiles.unpacked {
                        Button("Remove the runtime", role: .destructive) { confirmRemove = true }.disabled(session.running)
                    }
                }
            } header: {
                Text("For games")
            } footer: {
                Text("Voile \(ObeliskLinuxRuntimePin.version) from Zagrios's GitHub: a Debian Linux system, its Linux Wine and Neptune's Direct3D, about 2.5 GB once installed. Keep BCD open while it downloads and unpacks.")
            }
            Section {
                Button("Test Wine Linux") { session.start() }
                    .disabled(session.running || session.requiresRestart)
                Button("Notepad · Wine Linux") { session.start(mode: .notepad) }
                    .disabled(session.running || session.requiresRestart)
                if session.mode == .notepad && session.requiresRestart {
                    Button("Show Linux desktop") { session.showDesktop = true }
                }
                if session.mode == .game && session.running {
                    Button("Back to the game") { dismiss(); session.reopenGame() }
                }
                if session.running { ProgressView() }
                Text(session.status).font(.footnote)
                if !session.output.isEmpty {
                    NavigationLink("Linux output") {
                        ScrollView {
                            Text(session.output).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading).padding()
                        }.navigationTitle("Wine Linux output")
                    }
                }
            } header: {
                Text("Tests")
            } footer: {
                Text("Each test uses the small runtime inside this build. JIT must be on. Close BCD fully and open it again after a test, before any game. The log is in Documents/logs, the result in Documents/obelisk-linux-result.json.")
            }
            Section {
                Text("Add the line env.BCD_WINE_LINUX = 1 to an installed Epic game's config (games with Epic's ownership token included), then press Play right after opening BCD, with JIT on. The first start creates the game's Linux prefix (about a minute). Rocket League is the game this engine was proven with on an iPhone.")
                    .font(.footnote)
            } header: {
                Text("Starting a game")
            }
        }
        .navigationTitle("Wine Linux (experimental)")
        .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        .fullScreenCover(isPresented: Binding(get: { session.showDesktop && session.mode == .notepad }, set: { session.showDesktop = $0 })) {
            ObeliskLinuxDesktopView()
        }
        .confirmationDialog("Remove the Linux runtime?", isPresented: $confirmRemove, titleVisibility: .visible) {
            Button("Remove", role: .destructive) { runtime.remove() }
        } message: {
            Text("Games set to Wine Linux cannot start until it is installed again. Each game's Linux prefix (its settings and saves) is kept.")
        }
        .onAppear { runtime.refresh() }
    }
}

/// The WSD surface: Notepad's page, or a game full screen with a small menu.
struct ObeliskLinuxDesktopView: View {
    @ObservedObject private var session = ObeliskLinuxSession.shared
    @ObservedObject private var touch = TouchControlsModel.shared
    @State private var keyboardVisible = false

    /// Twenty's loading screen (LinuxLaunchProgress): the milestones seen so far, until the game's own first frames.
    private var loadingScreen: some View {
        let stages = ObeliskLinuxLaunchProgress.Stage.allCases.filter {
            $0 != .preparing && ($0 != .antiCheat || session.milestones.contains(.antiCheat))
        }
        return VStack(spacing: 14) {
            ProgressView().tint(.white)
            Text(session.gameTitle).font(.headline).foregroundStyle(.white)
            VStack(alignment: .leading, spacing: 6) {
                ForEach(stages, id: \.self) { stage in
                    let seen = session.milestones.contains(stage)
                    HStack(spacing: 8) {
                        Image(systemName: seen ? "checkmark.circle.fill" : "circle")
                            .foregroundStyle(seen ? Color.green : Color.white.opacity(0.4))
                        Text(stage.label).foregroundStyle(Color.white.opacity(seen ? 1 : 0.55))
                    }
                    .font(.footnote)
                }
            }
            Text(session.status).font(.footnote).foregroundStyle(Color.white.opacity(0.8)).multilineTextAlignment(.center)
        }
        .padding(20)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.black.opacity(0.6))
    }

    var body: some View {
        if session.mode == .game { gameBody } else { probeBody }
    }

    private var gameBody: some View {
        ZStack(alignment: .topTrailing) {
            ObeliskDesktopSurface(keyboardVisible: keyboardVisible)
                .ignoresSafeArea()
            ObeliskLinuxTouchControls()
            if session.gameFrames == 0 {
                loadingScreen
                    .allowsHitTesting(false)
            }
            if let stats = session.stats {
                Text(stats.text)
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 8).padding(.vertical, 4)
                    .background(Color.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 6))
                    .padding(8)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    .allowsHitTesting(false)
            }
            Menu {
                Text(session.status)
                Toggle(isOn: $session.showStats) { Label("Performance stats", systemImage: "speedometer") }
                Toggle(isOn: $touch.visible) { Label("Touch controls", systemImage: "gamecontroller") }
                Button(keyboardVisible ? "Hide keyboard" : "Keyboard", systemImage: "keyboard") { keyboardVisible.toggle() }
                Button("Back to BCD", systemImage: "rectangle.portrait.and.arrow.right") { session.dismissGame() }
                Button("Quit game", systemImage: "xmark.circle", role: .destructive) { session.requestGameStop() }
            } label: {
                Image(systemName: "line.3.horizontal.circle.fill")
                    .font(.title2).foregroundStyle(.white.opacity(0.7)).padding(12)
            }
        }
        .background(Color.black)
        .statusBarHidden()
        .persistentSystemOverlays(.hidden)
        .preferredColorScheme(.dark)
        .onDisappear { session.releaseKeys() }
    }

    private var probeBody: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Wine Linux · Notepad").font(.headline)
                Spacer()
                Button(keyboardVisible ? "Hide keyboard" : "Keyboard") { keyboardVisible.toggle() }
                Button("Back") { session.showDesktop = false }
            }.padding(.horizontal).padding(.vertical, 10)
            ObeliskDesktopSurface(keyboardVisible: keyboardVisible)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            VStack(alignment: .leading, spacing: 4) {
                Text(session.status)
                Text("WSD: \(session.windowsCreated) windows created · \(session.presentations) presentations · \(session.buffersAttached) buffers attached")
                    .monospacedDigit()
            }.font(.caption).frame(maxWidth: .infinity, alignment: .leading).padding(10)
        }
        .background(Color.black)
        .preferredColorScheme(.dark)
        .onDisappear { session.releaseKeys() }
    }
}

/// Step 2's route from Play: an installed Epic game whose config says env.BCD_WINE_LINUX = 1.
@MainActor enum ObeliskLinuxEpicRoute {
    /// Rocket League's Epic app name and the program Madeira starts it with (its Easy Anti-Cheat bootstrapper).
    static let programs: [String: String] = ["Sugar": "Binaries/Win64/RocketLeague_EAC.exe"]

    static func wants(_ entry: LibraryEntry) -> Bool {
        BCDEpic.flag("BCD_WINE_LINUX", entry: entry, fallback: false)
    }

    /// Starts the game, or returns a message saying why it cannot.
    static func play(_ entry: LibraryEntry, failed: @escaping (String) -> Void) {
        let epic = BCDEpic.shared
        guard let record = epic.record(forEntry: entry.id), let folder = record.hostFolder else {
            failed("Wine Linux starts Epic games that BCD installed, for now."); return
        }
        guard epic.signedIn else { failed("Sign in to Epic Games in BCD first: Wine Linux starts the game signed in."); return }
        let program = programs[record.app] ?? record.launchPath.replacingOccurrences(of: "\\", with: "/")
        let size = entry.resolution.split(separator: "x").compactMap { Int($0) }
        let game = ObeliskLinuxGame(key: record.app, title: record.title, folder: folder, program: program, arguments: [],
                                    width: size.count == 2 ? size[0] : 1280, height: size.count == 2 ? size[1] : 720, arenaMB: 768)
        if let problem = ObeliskLinuxSession.missing(for: game) { failed(problem); return }
        LogStore.shared.log("[obelisk-linux] play \(record.app) program=\(program)")
        let api = epic.api
        let namespace = record.namespace, catalogItem = record.catalogItemId
        let needsToken = epic.needsOwnershipToken(record)
        Task { @MainActor in
            do {
                let credentials = try await api.credentials(namespace: namespace, catalogItemId: catalogItem, needsOwnership: needsToken)
                // A game whose copy protection asks for Epic's ownership token gets it as Epic's launcher gives it: the whole reply
                // in a .ovt file, named by its -epicovt argument. The file goes in the game's Linux home (0600), which Wine reaches
                // through Z: even before the game's prefix exists; it is deleted with the arguments file when the session ends.
                var tokenPath: String?
                if let reply = credentials.ownership {
                    guard let name = BCDEpicHostFiles.ovtName(namespace: namespace, catalogItemId: catalogItem) else {
                        failed("Epic's ownership token could not be named for this game."); return
                    }
                    tokenPath = try ObeliskLinuxSession.writeOwnership(reply, name: name, key: record.app)
                } else if needsToken {
                    failed("Epic sent no ownership token for this game."); return
                }
                guard let signed = BCDEpicSignedLaunch.epicArguments(app: record.app, namespace: record.namespace, deploymentID: record.deploymentID,
                                                                     credentials: credentials, ovtWindowsPath: nil,
                                                                     preferredLanguages: Locale.preferredLanguages) else {
                    failed("Epic's sign-in arguments could not be made for this game."); return
                }
                let own = BCDEpicLaunch.gameParts(manifestCommand: record.launchCommand, extraCommand: record.extraCommand,
                                                  exceptionArgument: record.exception?.argument).parts
                var epicSet = splitArguments(signed)
                if let tokenPath {
                    // Where Epic's launcher puts it: before -EpicPortal.
                    let at = epicSet.firstIndex(of: "-EpicPortal") ?? epicSet.endIndex
                    epicSet.insert("-epicovt=" + tokenPath, at: at)
                }
                var launch = game
                launch.arguments = own + epicSet
                ObeliskLinuxSession.shared.startGame(launch)
                if !ObeliskLinuxSession.shared.running {
                    ObeliskLinuxSession.removeGameArguments()
                    failed(ObeliskLinuxSession.shared.status)
                }
            } catch {
                ObeliskLinuxSession.removeGameArguments()
                failed("Epic sign-in failed: \(error.localizedDescription)")
            }
        }
    }

    /// Splits a command line on spaces, keeping "quoted parts" together (Epic's user name may be quoted).
    static func splitArguments(_ line: String) -> [String] {
        var parts: [String] = [], current = "", quoted = false
        for character in line {
            if character == "\"" { quoted.toggle(); continue }
            if character == " " && !quoted {
                if !current.isEmpty { parts.append(current); current = "" }
            } else { current.append(character) }
        }
        if !current.isEmpty { parts.append(current) }
        return parts
    }
}

/// BCD's touch controls over the Linux game, as over a Wine iOS game: their controller buttons and sticks play as GamepadInput's
/// touch player (sent to the Linux input server, setLinuxOutput), their keys and mouse buttons go through SessionInput.
private struct ObeliskLinuxTouchControls: View {
    @ObservedObject private var model = TouchControlsModel.shared

    var body: some View {
        GeometryReader { geo in
            ZStack {
                if model.visible && !model.editing {
                    BCDTouchControlsLive(screen: geo.size, session: false)
                        .opacity(model.opacity)
                }
            }
            .frame(width: geo.size.width, height: geo.size.height)
            .onAppear { configure() }
            .onChange(of: model.visible) { _, _ in configure() }
            .onChange(of: model.controls) { _, _ in configure() }
            .onDisappear {
                GamepadInput.shared.configureTouch(controls: [])
                TouchMouseGate.padOverlay = false
            }
        }
        .ignoresSafeArea()
    }

    /// TouchControlsOverlay.configureGamepad's rule: the controls bound to a controller input connect the touch player.
    private func configure() {
        let ids = model.visible
            ? model.controls.filter { $0.action.padName.map(TouchPadAction.supported) ?? false }.map(\.id) : []
        GamepadInput.shared.configureTouch(controls: Set(ids), acceptingInput: true)
        TouchMouseGate.padOverlay = !ids.isEmpty
    }
}

private struct ObeliskDesktopSurface: UIViewRepresentable {
    let keyboardVisible: Bool
    func makeUIView(context: Context) -> ObeliskDesktopUIView { ObeliskDesktopUIView(frame: .zero) }
    func updateUIView(_ view: ObeliskDesktopUIView, context: Context) {
        view.setNeedsLayout()
        if keyboardVisible && !view.isFirstResponder { view.becomeFirstResponder() }
        if !keyboardVisible && view.isFirstResponder { view.resignFirstResponder() }
    }
    static func dismantleUIView(_ view: ObeliskDesktopUIView, coordinator: ()) { view.releaseAllInput() }
}

private final class ObeliskDesktopUIView: UIView, UIKeyInput {
    private let session = ObeliskLinuxSession.shared
    private var guest: CGSize { session.desktopSize }
    private var activeTouch: UITouch?
    private var lastPoint = CGPoint.zero
    private var scrolling = false
    private var heldKeys = Set<Int>()
    private weak var desktopLayer: CAMetalLayer?

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .black
        isMultipleTouchEnabled = true
        let scroll = UIPanGestureRecognizer(target: self, action: #selector(scroll(_:)))
        scroll.minimumNumberOfTouches = 2
        scroll.maximumNumberOfTouches = 2
        scroll.allowedTouchTypes = [NSNumber(value: UITouch.TouchType.direct.rawValue)]
        addGestureRecognizer(scroll)
        NotificationCenter.default.addObserver(self, selector: #selector(releaseAllInput), name: UIApplication.willResignActiveNotification, object: nil)
    }
    required init?(coder: NSCoder) { nil }
    deinit { NotificationCenter.default.removeObserver(self) }

    override func layoutSubviews() {
        super.layoutSubviews()
        guard let desktop = session.desktopLayer() else { return }
        desktopLayer = desktop
        if desktop.superlayer !== layer { layer.addSublayer(desktop) }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        desktop.frame = desktopRect
        desktop.contentsScale = window?.screen.scale ?? 2
        CATransaction.commit()
    }
    override func didMoveToWindow() {
        super.didMoveToWindow()
        if session.mode == .game { ObeliskLinuxSession.linuxGameOnScreen = window != nil }
        // The WSD layer is shared: detach it only if it is still ours.
        if window == nil {
            releaseAllInput()
            if let desktop = desktopLayer, desktop.superlayer === layer { desktop.removeFromSuperlayer() }
        } else {
            setNeedsLayout()
        }
    }
    private var desktopRect: CGRect { GameSurfaceLayout.rect(guest: guest, bounds: bounds, mode: .fit) }
    private func map(_ point: CGPoint) -> CGPoint { GameSurfaceLayout.map(point: point, guest: guest, bounds: bounds, mode: .fit) }

    /// In a game: a mouse whose buttons BCD's HardwareInput already sends must not click a second time as a touch, and with
    /// touch controls shown a finger that misses them is no mouse (BCD's TouchMouseGate rule, as over Wine iOS).
    private func ignoredInGame(_ touch: UITouch) -> Bool {
        guard session.mode == .game else { return false }
        if touch.type == .indirectPointer { return HardwareInput.enabled && HardwareInput.shared.reportsMouseButtons }
        return TouchMouseGate.suppressing(touchpad: false, desktop: false)
    }
    /// In a game, BCD's HardwareInput sends a connected keyboard's keys (GCKeyboard): the presses here would repeat them.
    private var hardwareKeysElsewhere: Bool {
        session.mode == .game && HardwareInput.enabled && HardwareInput.shared.keyboardConnected
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        if let first = touches.first, ignoredInGame(first) { return }
        guard event?.allTouches?.count == 1, activeTouch == nil, let touch = touches.first,
              desktopRect.contains(touch.location(in: self)) else {
            releasePointer(); return
        }
        activeTouch = touch
        lastPoint = map(touch.location(in: self))
        session.touch(0, lastPoint)
    }
    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let touch = activeTouch, touches.contains(touch) else { return }
        lastPoint = map(touch.location(in: self))
        session.touch(1, lastPoint)
    }
    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard let touch = activeTouch, touches.contains(touch) else { return }
        lastPoint = map(touch.location(in: self))
        releasePointer()
    }
    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) { releasePointer() }
    private func releasePointer() {
        if activeTouch != nil { session.touch(2, lastPoint) }
        activeTouch = nil
    }
    @objc func releaseAllInput() {
        releasePointer()
        if scrolling { session.scroll(2, .zero, .zero) }
        scrolling = false
        heldKeys.removeAll()
        session.releaseKeys()
    }
    @objc private func scroll(_ gesture: UIPanGestureRecognizer) {
        let point = gesture.location(in: self)
        let delta = gesture.translation(in: self)
        switch gesture.state {
        case .began:
            releasePointer()
            guard desktopRect.contains(point) else { return }
            scrolling = true
            session.scroll(0, map(point), delta)
        case .changed:
            if scrolling { session.scroll(1, .zero, delta) }
        case .ended, .cancelled, .failed:
            if scrolling { session.scroll(2, .zero, .zero) }
            scrolling = false
        default: break
        }
        gesture.setTranslation(.zero, in: self)
    }

    override var canBecomeFirstResponder: Bool { true }
    var hasText: Bool { true }
    var autocorrectionType: UITextAutocorrectionType { get { .no } set {} }
    var autocapitalizationType: UITextAutocapitalizationType { get { .none } set {} }
    var spellCheckingType: UITextSpellCheckingType { get { .no } set {} }
    var smartQuotesType: UITextSmartQuotesType { get { .no } set {} }
    var smartDashesType: UITextSmartDashesType { get { .no } set {} }
    var keyboardType: UIKeyboardType { get { .asciiCapable } set {} }
    func insertText(_ text: String) {
        for character in text {
            guard let key = ObeliskKeyMap.key(for: character) else { continue }
            session.typeText(code: key.code, shift: key.shift, text: String(character))
        }
    }
    func deleteBackward() { session.typeText(code: 0x33) }

    override func pressesBegan(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        if hardwareKeysElsewhere { super.pressesBegan(presses, with: event); return }
        var unhandled = Set<UIPress>()
        for press in presses {
            guard let key = press.key, let code = ObeliskKeyMap.key(forHIDUsage: key.keyCode.rawValue) else { unhandled.insert(press); continue }
            if heldKeys.insert(key.keyCode.rawValue).inserted {
                session.key(code: code, down: true, modifiers: modifiers(key.modifierFlags))
            }
        }
        if !unhandled.isEmpty { super.pressesBegan(unhandled, with: event) }
    }
    override func pressesEnded(_ presses: Set<UIPress>, with event: UIPressesEvent?) {
        if hardwareKeysElsewhere && heldKeys.isEmpty { super.pressesEnded(presses, with: event); return }
        for press in presses {
            guard let key = press.key, let code = ObeliskKeyMap.key(forHIDUsage: key.keyCode.rawValue) else { continue }
            if heldKeys.remove(key.keyCode.rawValue) != nil { session.key(code: code, down: false, modifiers: modifiers(key.modifierFlags)) }
        }
    }
    override func pressesCancelled(_ presses: Set<UIPress>, with event: UIPressesEvent?) { releaseAllInput() }
    private func modifiers(_ flags: UIKeyModifierFlags) -> UInt32 {
        var result: UInt32 = 0
        if flags.contains(.shift) { result |= 2 }
        if flags.contains(.control) { result |= 4 }
        if flags.contains(.alternate) { result |= 8 }
        if flags.contains(.command) { result |= 16 }
        return result
    }
}

// Key mapping from Madeira 0.2.181-eac ObeliskLinuxDisplay.swift (adapted there from ObeliskHello/Madeira
// HardwareInput.swift, GPL-3.0-or-later). WSD expects Mac kVK codes.
enum ObeliskKeyMap {
    private static let letters: [UInt32] = [
        0x00, 0x0B, 0x08, 0x02, 0x0E, 0x03, 0x05, 0x04, 0x22, 0x26, 0x28, 0x25, 0x2E,
        0x2D, 0x1F, 0x23, 0x0C, 0x0F, 0x01, 0x11, 0x20, 0x09, 0x0D, 0x07, 0x10, 0x06,
    ]
    private static let digits: [UInt32] = [0x12, 0x13, 0x14, 0x15, 0x17, 0x16, 0x1A, 0x1C, 0x19, 0x1D]
    private static let functionKeys: [UInt32] = [0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D, 0x67, 0x6F]
    private static let modifierKeys: [UInt32] = [0x3B, 0x38, 0x3A, 0x37, 0x3E, 0x3C, 0x3D, 0x36]

    static func key(forHIDUsage usage: Int) -> UInt32? {
        switch usage {
        case 0x04...0x1D: return letters[usage - 0x04]
        case 0x1E...0x27: return digits[usage - 0x1E]
        case 0x28: return 0x24
        case 0x29: return 0x35
        case 0x2A: return 0x33
        case 0x2B: return 0x30
        case 0x2C: return 0x31
        case 0x2D: return 0x1B
        case 0x2E: return 0x18
        case 0x2F: return 0x21
        case 0x30: return 0x1E
        case 0x31, 0x32: return 0x2A
        case 0x33: return 0x29
        case 0x34: return 0x27
        case 0x35: return 0x32
        case 0x36: return 0x2B
        case 0x37: return 0x2F
        case 0x38: return 0x2C
        case 0x39: return 0x39
        case 0x3A...0x45: return functionKeys[usage - 0x3A]
        case 0x46: return 0x69
        case 0x47: return 0x6B
        case 0x48: return 0x71
        case 0x49: return 0x72
        case 0x4A: return 0x73
        case 0x4B: return 0x74
        case 0x4C: return 0x75
        case 0x4D: return 0x77
        case 0x4E: return 0x79
        case 0x4F: return 0x7C
        case 0x50: return 0x7B
        case 0x51: return 0x7D
        case 0x52: return 0x7E
        case 0x53: return 0x47
        case 0x54: return 0x4B
        case 0x55: return 0x43
        case 0x56: return 0x4E
        case 0x57: return 0x45
        case 0x58: return 0x4C
        case 0x59...0x5F: return UInt32(0x53 + usage - 0x59)
        case 0x60...0x61: return UInt32(0x5B + usage - 0x60)
        case 0x62: return 0x52
        case 0x63: return 0x41
        case 0x64: return 0x0A
        case 0x67: return 0x51
        case 0x68: return 0x69
        case 0x69: return 0x6B
        case 0x6A: return 0x71
        case 0x6B: return 0x6A
        case 0x6C: return 0x40
        case 0x6D: return 0x4F
        case 0x6E: return 0x50
        case 0x6F: return 0x5A
        case 0xE0...0xE7: return modifierKeys[usage - 0xE0]
        default: return nil
        }
    }

    static func key(for ch: Character) -> (code: UInt32, shift: Bool)? {
        if ch == "\r\n" { return (0x24, false) }
        guard let a = ch.asciiValue else { return nil }
        switch a {
        case 10, 13: return (0x24, false)
        case 9: return (0x30, false)
        case 32: return (0x31, false)
        case 65...90: return (letters[Int(a - 65)], true)
        case 97...122: return (letters[Int(a - 97)], false)
        case 48...57: return (digits[Int((a - 48 + 9) % 10)], false)
        default: break
        }
        let plain = "-=[]\\;',./`"
        let shifted = "_+{}|:\"<>?~"
        let keys: [UInt32] = [0x1B, 0x18, 0x21, 0x1E, 0x2A, 0x29, 0x27, 0x2B, 0x2F, 0x2C, 0x32]
        if let i = Array(plain).firstIndex(of: ch) { return (keys[i], false) }
        if let i = Array(shifted).firstIndex(of: ch) { return (keys[i], true) }
        if let i = Array("!@#$%^&*()").firstIndex(of: ch) { return (digits[i], true) }
        return nil
    }
}

/// The loading screen's milestones, from Twenty's kit (LinuxLaunchProgress.swift, 13 Dec 2026): only lines the engine
/// writes move it on, never a time or a percentage. The markers are the ones the -27 engine prints (checked against a
/// Rocket League log of 14 Dec 2026: "arène JIT 624 Mio", "[linux-game] stage=…", "[wsd-ios] client … : fenêtre …",
/// "neptune: guest swapchain: created"). A line that carries an Epic sign-in value is never read.
struct ObeliskLinuxLaunchProgress {
    enum Stage: Int, CaseIterable, Hashable {
        case preparing, arena, prefix, program, antiCheat, window, renderer, frames
        var key: String {
            ["preparing", "arena", "prefix", "program", "anti-cheat", "window", "renderer", "frames"][rawValue]
        }
        var label: String {
            ["Preparing Wine Linux", "JIT memory ready", "Linux prefix ready", "Wine started the game",
             "Anti-cheat launcher started", "Game window created", "Graphics ready", "First frames"][rawValue]
        }
    }
    private(set) var observed: Set<Stage> = [.preparing]
    /// Wine is making the game's prefix (its first start): "[linux-game] stage=prefix" until "prefix created".
    private(set) var creatingPrefix = false
    private var pending = Data()
    private var discardingLine = false

    var current: Stage { observed.max { $0.rawValue < $1.rawValue } ?? .preparing }

    @discardableResult mutating func mark(_ stage: Stage) -> Bool { observed.insert(stage).inserted }

    /// The game's own swapchain showed frames: loading is over.
    @discardableResult mutating func confirmFrames() -> Bool {
        let renderer = mark(.renderer)
        let frames = mark(.frames)
        return renderer || frames
    }

    /// Whole lines only; a line longer than 64 KiB is skipped.
    @discardableResult mutating func consume(_ bytes: Data) -> Bool {
        pending.append(bytes)
        var changed = false
        var start = pending.startIndex
        while let newline = pending[start...].firstIndex(of: 10) {
            if !discardingLine && pending.distance(from: start, to: newline) <= 64 * 1024 {
                changed = consumeLine(String(decoding: pending[start..<newline], as: UTF8.self)) || changed
            }
            discardingLine = false
            start = pending.index(after: newline)
        }
        pending.removeSubrange(pending.startIndex..<start)
        if pending.count > 64 * 1024 { pending.removeAll(keepingCapacity: false); discardingLine = true }
        return changed
    }

    @discardableResult mutating func consumeLine(_ line: String) -> Bool {
        if line.uppercased().contains("AUTH_" + "PASSWORD") { return false }
        if line.contains("arène JIT") && line.contains("Mio") { return mark(.arena) }
        if line.contains("[linux-game] stage=prefix") {
            let was = creatingPrefix
            creatingPrefix = true
            return !was
        }
        if line.contains("[linux-game] prefix created") {
            creatingPrefix = false
            mark(.prefix)
            return true
        }
        if line.contains("[linux-game] stage=game") {
            // A prefix made on an earlier start says nothing of itself: it is ready when Wine starts the game.
            creatingPrefix = false
            let prefix = mark(.prefix)
            return mark(.program) || prefix
        }
        if line.localizedCaseInsensitiveContains("EasyAntiCheat") || line.localizedCaseInsensitiveContains("anticheatlauncher") {
            return mark(.antiCheat)
        }
        if line.hasPrefix("[wsd-ios] client ") && line.contains(" : fenêtre ") { return mark(.window) }
        if line.contains("neptune: guest swapchain: created") { return mark(.renderer) }
        return false
    }
}

/// One reading of the game screen's performance line.
struct ObeliskLinuxStats: Equatable {
    var fps: Double
    var averageMs: Double
    var worstMs: Double
    var footprintMB: Int
    var availableMB: Int

    var text: String {
        String(format: "%.0f FPS · %.1f ms (max %.0f) · %.1f GB used · %.1f GB left", fps, averageMs, worstMs,
               Double(footprintMB) / 1024, Double(availableMB) / 1024)
    }
}

/// Twenty's SessionInput (kit of 13 Dec 2026, SessionInput.swift): BCD's keyboard, mouse and touch-control input goes to
/// the Linux session while one is installed (ObeliskLinuxSession.installSessionInput), and to Wine iOS otherwise, exactly
/// as before. The pad sampler and the mouse queue may call it off the main thread.
enum SessionInput {
    private final class Routes: @unchecked Sendable {
        let lock = NSLock()
        var key: ((Int32, Int32) -> Void)?
        var pointer: ((Int32, Int32, UInt32, UInt32) -> Void)?
        var text: ((UInt32, Int32, Int32) -> Void)?
        var cancel: (() -> Void)?
    }
    private static let routes = Routes()
    /// A Linux session is taking the input.
    static var linux: Bool {
        routes.lock.lock(); defer { routes.lock.unlock() }
        return routes.key != nil
    }
    static func install(key: ((Int32, Int32) -> Void)?, pointer: ((Int32, Int32, UInt32, UInt32) -> Void)?,
                        text: ((UInt32, Int32, Int32) -> Void)?, cancel: (() -> Void)?) {
        routes.lock.lock(); defer { routes.lock.unlock() }
        routes.key = key; routes.pointer = pointer; routes.text = text; routes.cancel = cancel
    }
    static func key(_ vk: Int32, _ down: Int32) {
        routes.lock.lock(); let route = routes.key; routes.lock.unlock()
        if let route { route(vk, down) } else { winios_post_key(vk, down) }
    }
    static func pointer(_ x: Int32, _ y: Int32, _ flags: UInt32, _ data: UInt32) {
        routes.lock.lock(); let route = routes.pointer; routes.lock.unlock()
        if let route { route(x, y, flags, data) } else { winios_pointer(x, y, flags, data) }
    }
    static func text(_ scalar: UInt32, _ vk: Int32, _ shift: Int32, _ interval: Int32) -> Int32 {
        routes.lock.lock(); let route = routes.text; routes.lock.unlock()
        if let route { route(scalar, vk, shift); return 1 }
        return winios_try_post_text(scalar, vk, shift, interval)
    }
    static func cancelText() {
        routes.lock.lock(); let route = routes.cancel; routes.lock.unlock()
        if let route { route() } else { winios_cancel_text() }
    }
}

// MARK: The game page (Twenty's kit, INTEGRATION-BCD.md §3: the engine choice and "Reset Linux prefix")

extension ObeliskLinuxSession {
    /// Takes a game's Linux prefix away at once (Wine makes a new one at the game's next start) and deletes it in the
    /// background. The rest of its Linux home stays.
    static func resetPrefix(_ key: String) {
        let fm = FileManager.default
        let home = gameHome(key)
        let prefix = home.appendingPathComponent("prefix", isDirectory: true)
        guard fm.fileExists(atPath: prefix.path) else { return }
        let removed = home.appendingPathComponent(".prefix-removed-\(UUID().uuidString)", isDirectory: true)
        try? fm.removeItem(at: home.appendingPathComponent("prefix.etat"))
        do { try fm.moveItem(at: prefix, to: removed) } catch {
            LogStore.shared.log("[obelisk-linux] reset of \(key)'s Linux prefix failed: \(error.localizedDescription)", level: .error)
            return
        }
        LogStore.shared.log("[obelisk-linux] \(key)'s Linux prefix reset: Wine makes a new one at the next start")
        DispatchQueue.global(qos: .utility).async { try? FileManager.default.removeItem(at: removed) }
    }
}

extension BCDGamePageLive {
    /// The Wine Linux section of an Epic game that BCD installed, in a build with the engine.
    func wineLinuxGroup(_ game: BCDGame, _ entry: LibraryEntry) -> BCDGameSettingGroup? {
        guard game.store == .epic, ObeliskLinuxSession.bundled, let record = BCDEpic.shared.record(forEntry: entry.id) else { return nil }
        let on = ObeliskLinuxEpicRoute.wants(entry)
        var settings = [BCDGameSetting(id: "winelinux.engine", title: "Start with Wine Linux", kind: .toggle,
                                       value: on ? "1" : "0", defaultValue: "0",
                                       note: "Starts the game in the Linux engine (Linux Wine on FEX), where an Easy Anti-Cheat that supports Linux runs unmodified. Rocket League is the game it was proven with. Open BCD fresh with JIT on, then press Play. Off, the game starts with Wine iOS as before.")]
        let prefix = ObeliskLinuxSession.gameHome(record.app).appendingPathComponent("prefix", isDirectory: true)
        if FileManager.default.fileExists(atPath: prefix.path) {
            settings.append(BCDGameSetting(id: "winelinux.reset", title: "Reset Linux prefix", kind: .action,
                                           note: "Deletes the game's Linux Wine prefix (its Windows settings under Wine Linux). Wine makes a new one at the next start, which takes about a minute. The game's files stay; saves kept in the prefix go.",
                                           locked: ObeliskLinuxSession.shared.requiresRestart ? "Close BCD fully and open it again first: Wine Linux ran in this app run." : nil,
                                           question: BCDGameQuestion(title: "Reset \(game.title)'s Linux prefix?",
                                                                     message: "Wine Linux makes a new prefix at the game's next start (about a minute). Settings and saves the game keeps inside the prefix go; its install stays.",
                                                                     confirm: "Reset", destructive: true),
                                           destructive: true))
        }
        return BCDGameSettingGroup(id: "winelinux", title: "Wine Linux", symbol: "cpu", settings: settings,
                                   headline: on ? "Starts with Wine Linux" : "Off")
    }

    /// The Wine Linux section's rows; false for any other row.
    func wineLinuxSet(_ setting: String, to value: String, for game: BCDGame) -> Bool {
        guard setting.hasPrefix("winelinux.") else { return false }
        guard let entry = entry(for: game) else { return true }
        switch setting {
        case "winelinux.engine":
            // Written as 1 or 0 in the game's own file, which wins over a line typed into its config by hand.
            setLine(game, "env.BCD_WINE_LINUX", value == "1" ? "1" : "0")
        case "winelinux.reset":
            guard !ObeliskLinuxSession.shared.requiresRestart, let record = BCDEpic.shared.record(forEntry: entry.id) else { return true }
            ObeliskLinuxSession.resetPrefix(record.app)
        default:
            break
        }
        onChange?()
        return true
    }
}
