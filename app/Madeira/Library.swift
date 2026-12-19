// Portions copyright 2026 alantangok, ft7t8drgwf-wq and Connor Gow: code taken from https://github.com/willfaust/Madeira (pull requests #464, #536 and #551;
// commits abca30a and facd2cc) under GPL-3.0-or-later and modified for BCD in October and November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
// under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 Paulo Eduardo Correa (pauloec): the native iPhone Duo interface (Liquid Glass, system tabs, controller navigation, Windows desktop on Home), from thebcd69/bcd-games pull request #43; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
import SwiftUI
import UniformTypeIdentifiers
import UIKit
import Darwin
import ImageIO
import Combine
@preconcurrency import GameController
import SafariServices

// ============================================================================
// Library front end.
//
// A game library in front of the existing launch path: entries are Windows
// executables inside the prefix's drive_c, each with its own launch profile
// (arguments, resolution and scaling, frame limit, x87 precision, on-screen
// controls). Play starts ContentView's runWineFullSequence; the session runs
// full screen with BCD's in-game menu. Wave 3 (2026-10-19): this file is the
// library engine only; the classic library screens, the developer interface and
// the interface choice are gone (BCD's interface, BCDLiveFrontEnd, is the only one).
// Every switch below is read with MadeiraConfig.flag, so `env.NAME = 0` in
// bcd.cfg turns it off.
// ============================================================================

/// Thermal state, Low Power Mode, screen capture, battery and brightness every
/// 10 s while a session runs: the device conditions that explain a slow run in
/// a log (447: the CPU was held at 1.31/1.70 GHz from the start of play with
/// thermal=nominal; charging and screen recording also draw from the power
/// budget). MADEIRA_DEVICE_STATS=0 turns the line off.
enum DeviceLoadDiagnostics {
    private static var lastReport = 0.0
    private static var timer: Timer?
    /// Opt-in (env.MADEIRA_DEVICE_STATS = 1): a line every 10 s during every
    /// session is a diagnostic, so it is off by default.
    static func start() {
        guard timer == nil, MadeiraConfig.flag("MADEIRA_DEVICE_STATS", fallback: false) else { return }
        UIDevice.current.isBatteryMonitoringEnabled = true
        let value = Timer(timeInterval: 10, repeats: true) { _ in report() }
        timer = value
        RunLoop.main.add(value, forMode: .common)
    }
    static func report() {
        guard wine_process_is_running() != 0 else { return }
        let now = CACurrentMediaTime()
        guard now - lastReport >= 10 else { return }
        lastReport = now
        let process = ProcessInfo.processInfo
        let thermal = thermalName(process.thermalState)
        let device = UIDevice.current
        if !device.isBatteryMonitoringEnabled { device.isBatteryMonitoringEnabled = true }   // the HUD turns it off when it closes
        let level = device.batteryLevel < 0 ? "?" : String(Int((device.batteryLevel * 100).rounded()))
        let battery: String
        switch device.batteryState {
        case .charging: battery = "charging"
        case .full: battery = "full"
        case .unplugged: battery = "unplugged"
        default: battery = "unknown"
        }
        fputs("[device-load] thermal=\(thermal) low-power=\(process.isLowPowerModeEnabled ? 1 : 0) capture=\(UIScreen.main.isCaptured ? 1 : 0) "
              + "battery=\(level)% \(battery) brightness=\(String(format: "%.2f", UIScreen.main.brightness))\n", stderr)
    }
    static func thermalName(_ state: ProcessInfo.ThermalState) -> String {
        switch state {
        case .nominal: return "nominal"
        case .fair: return "fair"
        case .serious: return "serious"
        case .critical: return "critical"
        @unknown default: return "unknown"
        }
    }
}

/// Which build is installed, logged once at start ([build]). A build that writes
/// `MadeiraBuild` into Info.plist (a round tag and build time) shows that; other
/// builds show the bundle version.
enum BuildStamp {
    static let text: String = {
        let info = Bundle.main.infoDictionary ?? [:]
        if let stamp = info["MadeiraBuild"] as? String, !stamp.isEmpty { return stamp }
        let version = info["CFBundleShortVersionString"] as? String ?? "?"
        let build = info["CFBundleVersion"] as? String ?? "?"
        return "v\(version) (\(build))"
    }()
}

/// Controller navigation of the library, fed by GamepadInput's sampler (player
/// 1's physical pad) so there is no second timer. While the library owns input
/// (no session, or the in-game menu is open) GamepadInput publishes a neutral
/// pad to Windows. D-pad or left stick moves the focus, A opens, B goes back,
/// Y adds a game, a shoulder switches tabs; in a session Back+Start opens the
/// menu. MADEIRA_FRONTEND_CONTROLLER=0 turns navigation off.
final class LibraryController: ObservableObject, @unchecked Sendable {
    static let shared = LibraryController()
    @Published var connected = false
    let commands = PassthroughSubject<String, Never>()
    private let lock = NSLock()
    private var enabled = false
    private var owns = false
    private var last: UInt16 = 0
    private var announced = false
    private var heldNavigation: UInt16 = 0
    private var nextNavigationRepeat: TimeInterval = 0
    /// Repeating directions at BCD Home of the native Duo interface (thebcd69/bcd-games#43). A plain flag, off: MadeiraApp sets it from
    /// `BCDDuoFeatures.active` once at launch, so this class names no other type (the host checks compile it on its own).
    static var duoNavigation = false
    private let allowed = MadeiraConfig.flag("MADEIRA_FRONTEND_CONTROLLER")
    /// BCD (2026-10-18): holding the Home button opens and closes the in-game menu (BCDSessionLive.swift).
    static let homeHold = MadeiraConfig.flag("MADEIRA_MENU_HOME_HOLD", fallback: false)   // 1: holding a controller's Home (PS) button for half a second opens and closes BCD's in-game menu; iOS hands Home over at once only with env.MADEIRA_PAD_SYSTEM_GESTURES = 1. Off (default): Back + Start and the menu button only
    private let holdHome = LibraryController.homeHold   // read once, on the main thread
    private var homeSince: TimeInterval?
    private var homeSent = false
    private var chord = BCDChordTracker()   // madeira-bcd (round 604): hold Start opens the menu, when the player chose it in the menu (BCDSessionFeel.swift)
    var ownsInput: Bool { lock.lock(); defer { lock.unlock() }; return enabled && owns }
    func configure(enabled: Bool, ownsInput: Bool) {
        lock.lock()
        if self.enabled != (enabled && allowed) || owns != ownsInput {
            heldNavigation = 0; nextNavigationRepeat = 0
        }
        self.enabled = enabled && allowed; owns = ownsInput
        lock.unlock()
    }
    /// One sample of player 1's pad, in XInput button bits and stick units.
    func sample(buttons raw: UInt16, lx: Int16, ly: Int16) {
        lock.lock()
        guard enabled else { lock.unlock(); return }
        var buttons = raw
        if owns {
            if lx < -16000 { buttons |= 4 }; if lx > 16000 { buttons |= 8 }
            if ly > 16000 { buttons |= 1 }; if ly < -16000 { buttons |= 2 }
        }
        var pressed = buttons & ~last; last = buttons
        // The live frontend uses this sampler, not BCDFocus's preview polling loop.
        // Repeat only directions; never repeat A/B, tab changes, or a destructive action.
        if Self.duoNavigation {
            let direction = owns ? buttons & 0x0f : 0
            let now = ProcessInfo.processInfo.systemUptime
            if direction != heldNavigation {
                heldNavigation = direction
                nextNavigationRepeat = now + 0.35
            } else if direction != 0 && now >= nextNavigationRepeat {
                if pressed & ~UInt16(0x0f) == 0 { pressed |= direction }
                nextNavigationRepeat = now + 0.12
            }
        }
        let own = owns, announce = !announced; announced = true
        var homeHeld = false
        if holdHome || BCDChordSetting.mode == .holdGuide { homeHeld = holdingHome(buttons) }   // BCD: env.MADEIRA_MENU_HOME_HOLD (opt-in), or the menu's "Hold Home"; off, nothing is timed
        var startHeld = false
        if BCDChordSetting.mode == .holdStart { startHeld = !own && chord.update(buttons: buttons, now: ProcessInfo.processInfo.systemUptime, mode: .holdStart); if own { chord.reset() } }   // madeira-bcd (round 604)
        lock.unlock()
        if announce { DispatchQueue.main.async { self.connected = true; fputs("[frontend-controller] navigation active\n", stderr) } }
        var command: String?
        // Reserve the Back+Start chord in gameplay, leaving ordinary Start intact.
        if !own, buttons & 0x30 == 0x30, pressed & 0x30 != 0 { command = "menu" }
        if own {
            // BCD (2026-10-18): the shoulders say which way (BCD's interface has three tabs);
            // X and View reach BCD's screens too. The classic library takes either shoulder as "tab".
            for (mask, name): (UInt16, String) in [(1, "up"), (2, "down"), (4, "left"), (8, "right"), (0x1000, "accept"), (0x2000, "back"), (0x8000, "add"), (0x10, "menu"), (0x100, "tab-previous"), (0x200, "tab-next"), (0x4000, "x"), (0x20, "options")] {
                if pressed & mask != 0 { command = name; break }
            }
        }
        if homeHeld { command = "home" }
        if startHeld { command = "menu" }
        if let command { DispatchQueue.main.async { self.commands.send(command) } }
    }

    /// The Home button (0x0400) held for half a second, once per hold. Called with the lock held.
    private func holdingHome(_ buttons: UInt16) -> Bool {
        guard buttons & 0x0400 != 0 else { homeSince = nil; homeSent = false; return false }
        let now = ProcessInfo.processInfo.systemUptime
        guard let since = homeSince else { homeSince = now; return false }
        guard !homeSent, now - since >= 0.5 else { return false }
        homeSent = true
        return true
    }
}

/// One game in the library and its launch profile, stored in
/// Documents/bcd-library.json (version 1). New fields must be optional so
/// older files keep decoding; unknown keys are ignored.
struct LibraryEntry: Codable, Identifiable {
    var id = UUID()
    var title: String
    /// The executable, relative to drive_c ("Games/Foo/foo.exe").
    var relativePath: String
    /// 32 or 64 from the PE header, 0 when unknown.
    var bits: Int
    /// A user-chosen cover in Documents/bcd-art/.
    var coverFile: String?
    /// The Steam store app this game was matched to (Game details › Find on
    /// Steam). Only its public artwork is used: the library cover and the
    /// starting screen's background, when no cover file is chosen.
    var steamID: Int?
    var arguments = ""
    /// The virtual monitor's size ("WxH"): the session default a game renders
    /// for (GuestDisplay.configureSessionDefault), and the Desktop entry's
    /// desktop size. ml1172: new entries default to this screen's shape at
    /// 1280x720's pixel count (ResolutionChoices: 1408x648 on a 19.5:9 iPhone,
    /// as before, and 1152x800 on an 11-inch iPad, where a fixed 1408x648 left bars).
    var resolution = ResolutionChoices.defaultValue
    /// How the monitor is scaled to the screen (DisplayMode raw value; nil = Fit).
    var display: String?
    /// FPS limit: 1 = 60, 3 = 30, 4 = 40, 0 = display maximum, 2 = uncapped (madeira_set_vsync_locked).
    var fpsMode = 1
    /// FEX's X87ReducedPrecision for this game. Off by default, as in FEX; only
    /// an explicit choice exports FEX_X87REDUCEDPRECISION=1.
    var reducedX87 = false
    var liveLogs = false
    var performance = false
    var touchControls = false
    var controls: [TouchControl]?
    /// The named layout (TouchControlPresets.swift) `controls` came from, so the
    /// Session menu shows it and an edit is written back to it; nil for controls
    /// no layout holds. Older files have none.
    var controlLayout: String?
    var lastPlayed: Date?
    var graphicsAPI: String?
    var folderBytes: Int64?
    var metadataChecked: Date?
    var metadataRevision: Int?
    var overlayFields: [String]?
    /// This game's performance HUD (BCDHUDCore.swift): the layout, the Custom list and where it sits. nil until the player changes the HUD:
    /// the entry then follows `performance` and `overlayFields` (an old overlay becomes the same readings, BCDHUDMigration) or, with the
    /// overlay off, the choice for every game (Settings). Optional, so older library files decode.
    var hud: BCDHUDSetup?
    /// The Wine desktop (explorer and services in a virtual desktop).
    var desktop: Bool?
    /// Touch controls' opacity (0.15...1, nil = 0.7) and overall size (0.5...2,
    /// nil = 1) in this game's sessions.
    var controlOpacity: Double?
    var controlSize: Double?
    // ml1163: how a game starts. All optional, so older library files decode and
    // entries that never set them start as before.
    /// "desktop": the program runs inside the Wine desktop, as explorer.exe's
    /// first child (explorer.exe /desktop=shell,<resolution> "<exe>" args), so
    /// every window shows. nil or "direct": the program is Wine's first process,
    /// with no desktop; only its small windows (launchers, message boxes) are
    /// drawn over the game.
    var launchMode: String?
    /// The working directory, a C:\ path (exported as MADEIRA_WORKDIR); nil or
    /// empty = the program's own folder (Steam's for "The game").
    var workingDirectory: String?
    /// Start services.exe (the SCM, and through it rpcss: out-of-process COM,
    /// which Steam-style launchers need) before the program, from a generated
    /// C:\bcd-games\<id>.bat (servicesScript).
    var startServices: Bool?
    /// Round 625 (owner's item 25): services the batch sets to start on demand before services.exe, when the prefix has them
    /// (BCDLauncherSpec.demandStartServices: the EA app's and Battle.net's entries; nil for every other entry).
    var demandStartServices: [String]?
    /// How a physical controller reaches this game: nil, the game's own support
    /// (XInput, as before); "dinput", XInput and a DirectInput joystick of the same
    /// pad (for games older than XInput; a game reading both APIs sees two
    /// controllers); "keys", keyboard and mouse (PadKeyboardMouse: the pad
    /// presses keys and moves the mouse, the game sees no controller). For games
    /// without controller support. Optional, so older files decode.
    var controllerMode: String?
    /// Keyboard-and-mouse mode: what each controller input does in this game
    /// (PadBindings.buttonNames plus "LS"/"RS" → key, mouse button, key stick or
    /// .none), on top of the layout's bindings and the built-in template. Only
    /// inputs the player changed are stored. Optional, so older files decode.
    var controllerBinds: [String: ControlAction]?
    /// Keyboard-and-mouse mode: vertical speed of the right-stick mouse relative
    /// to horizontal (PadBindings.mouseVertical); nil = 1.
    var padMouseVertical: Double?
    /// Processors reported to Windows code in this game's sessions
    /// (MADEIRA_CPU_COUNT, ntdll); nil = automatic.
    var cpuCount: Int?
    /// D3D9 anisotropic filtering limit (DXMT_D9_ANISO_LIMIT: 1, 2, 4 or 8);
    /// nil = the application's own choice.
    var anisotropyLimit: Int?
    /// "Report an NVIDIA GPU": DXGI names NVIDIA as the vendor (GeForce RTX
    /// 3060, 10DE:2544), DXMT's NVAPI answers, and win32u registers the same
    /// display adapter, for games that refuse a GPU without a known vendor's
    /// driver. nil = off.
    var reportNVIDIA: Bool?
    /// A Steam game (SteamGames.swift): Madeira Dock starts it by this App ID
    /// through Valve's client, with Steam's default launch option.
    /// `relativePath` is then its install folder, relative to drive_c.
    var steamAppID: Int?
    /// How a Steam game starts (Game details › Steam › Start with): nil is Madeira
    /// Dock, the default; "game" is the game's own program in Wine, without Steam
    /// (SteamDirectStart).
    var steamStart: String?
    /// "The game": the program, relative to the install folder ("bin/game.exe"), its
    /// arguments, and its working folder (relative to the install folder; nil: the
    /// program's own folder, "": the install folder), from Steam's launch configuration
    /// for the app ("steam"), the Program picker ("choice") or the folder's only
    /// program ("only").
    var steamProgram: String?
    var steamProgramArguments: String?
    var steamProgramFolder: String?
    var steamProgramSource: String?
    /// BCD Dock's Steam launch option (Game details › Steam › Steam launch option, 2026-10-24): the `config.launch` key of the
    /// entry the Dock start asks Valve's client for. nil: what every Dock start used before (SteamDirectStart.dockLaunch).
    /// Optional, so older library files decode.
    var steamLaunchOption: Int?
    /// The install folder, build and picked program a Steam game's `bits` and
    /// `graphicsAPI` were read for, and whether Steam's launch configuration was
    /// cached (LibraryModel.refreshSteamMetadata); any change reads them again.
    var steamMetadataInstall: String?
    /// Fastsync's per-game switches, used only while Settings › Sync engine is
    /// Fastsync: "Fast synchronization" (nil = on; off gives this game Wine's
    /// standard sync) and "Fast semaphore waits" (nil = off). Optional, so older
    /// library files decode; the fork's files carry the same keys.
    var fastSync: Bool?
    var semaphoreFastPath: Bool?
    /// This game's own lines in bcd.cfg's syntax (Game details › This game's
    /// config). At launch a key set here wins over bcd.cfg, env.NAME lines are
    /// exported after bcd.cfg's and dxmt options are added to its own
    /// (MadeiraConfig.applyGame). nil: none.
    var config: String?
    /// AVX and AVX2 for this game (FEX's 128-bit AVX emulation, MADEIRA_FEX_AVX);
    /// nil = off, FEX's iOS default.
    var avx: Bool?
    /// Experimental MetalFX frame interpolation between the game's frames
    /// (DXMT's present path, MADEIRA_FRAMEGEN); nil = off.
    var frameGeneration: Bool?
    /// MetalFX spatial upscaling factor (Display › MetalFX upscaling: 1.5 or 2;
    /// nil = off), passed on as this game's `metalfx-upscale` line.
    var metalFXUpscale: Double?
    /// This game's screen orientation during its sessions (BCDOrientation.swift: "off", "landscape",
    /// "landscape-camera-left", "landscape-camera-right"); nil follows Settings, which by default
    /// follows the device. Optional, so older library files decode.
    var orientationLock: String?

    /// What MadeiraConfig.applyGame writes for this game: the lines its pickers
    /// stand for, then its own config, which wins where both set a key.
    var gameConfigText: String? {
        var lines: [String] = []
        if let metalFXUpscale { lines.append("metalfx-upscale = \(metalFXUpscale)") }
        if let config, !config.isEmpty { lines.append(config) }
        return lines.isEmpty ? nil : lines.joined(separator: "\n")
    }

    var displayMode: DisplayMode { display.flatMap(DisplayMode.init(rawValue:)) ?? .fit }

    var launchArguments: String {
        if desktop == true { return "/desktop=shell,\(resolution) C:\\windows\\system32\\services.exe" }
        return launchCommand.args
    }

    /// ml1163: a .bat or .cmd target runs through cmd.exe. For "The game" (a Steam
    /// game started as its own program) the target is that program.
    var isBatch: Bool {
        let path = launchRelativePath.lowercased()
        return path.hasSuffix(".bat") || path.hasSuffix(".cmd")
    }
    /// ml1163's launch options apply to what the library starts itself: a game you
    /// added, or a Steam game's "The game". A Steam game started through Madeira
    /// Dock has Dock's own desktop and command (ContentView.startDock).
    var usesLaunchOptions: Bool { desktop != true && (steamAppID == nil || startsSteamGameDirectly) }
    /// ml1163: a game (not the Desktop entry) started inside the Wine desktop.
    var runsInDesktop: Bool { usesLaunchOptions && launchMode == "desktop" }
    /// The program's own arguments: Steam's launch configuration for "The game" followed by the entry's Launch arguments
    /// (2026-11-20; Steam puts its Launch Options after its own the same way), else the entry's Launch arguments.
    var programArguments: String {
        guard startsSteamGameDirectly else { return arguments }
        return [steamProgramArguments ?? "", arguments].map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }.joined(separator: " ")
    }
    /// ml1163: the directory the program starts in (MADEIRA_WORKDIR): the chosen
    /// working folder, else Steam's for "The game", else the program's own folder.
    /// A desktop-mode game inherits explorer's directory and a .bat runs as
    /// cmd.exe, whose own folder is system32, so configureLaunch exports it
    /// whenever what starts lives elsewhere.
    var launchDirectory: String {
        let chosen = (workingDirectory ?? "").trimmingCharacters(in: .whitespaces)
        if !chosen.isEmpty { return chosen }
        return steamWorkingWindowsPath ?? Self.folder(of: launchWindowsPath)
    }
    /// C:\a\b\x.exe -> C:\a\b (C:\ for a file in the root).
    static func folder(of windowsPath: String) -> String {
        guard let i = windowsPath.lastIndex(of: "\\") else { return "C:\\" }
        let dir = String(windowsPath[..<i])
        return dir.count <= 2 ? dir + "\\" : dir
    }
    /// drive_c on the host. LibraryModel.drive is the same folder; this struct
    /// stands alone so the host tests can compile it.
    static var hostDrive: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("wine/drive_c", isDirectory: true)
    }
    /// C:\a\b -> <prefix>/drive_c/a/b; nil for another drive or a ".." element.
    static func hostURL(ofWindowsPath path: String) -> URL? {
        let p = path.trimmingCharacters(in: .whitespaces)
        guard p.count >= 3, p.prefix(3).uppercased() == "C:\\" else { return nil }
        let parts = p.dropFirst(3).split(separator: "\\").map(String.init)
        guard !parts.contains("..") else { return nil }
        return parts.reduce(hostDrive) { $0.appendingPathComponent($1) }
    }
    /// madeira-bcd (build 632): a GOG game's redistributable installers still to run in this prefix, as batch lines (GOGSetup.batchLines)
    /// that the services batch runs before the program. BCDGOG.prepareStart sets them (or nil) at every start of a GOG game; they are
    /// never part of the saved entry, and an entry nothing sets them for starts exactly as before.
    private static var gogSetup: [UUID: String] = [:]
    private static let gogSetupLock = NSLock()
    static func setGOGSetup(_ lines: String?, for id: UUID) {
        gogSetupLock.lock(); defer { gogSetupLock.unlock() }
        gogSetup[id] = lines
    }
    static func gogSetup(for id: UUID) -> String? {
        gogSetupLock.lock(); defer { gogSetupLock.unlock() }
        return gogSetup[id]
    }
    /// The services batch is wanted: the entry asks for it (startServices), or installers of its GOG game are still to run, or (night round
    /// 2026-11-11) it is a local Rockstar launcher entry whose settings turn the services batch on (wantsRockstarServices).
    private var wantsServicesBatch: Bool {
        startServices == true || wantsRockstarServices || !(Self.gogSetup(for: id) ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
    /// Night round 2026-11-11 (R1 S5; HXPE5R, XTZBDN, MRX800 and 8 more archive starts): a LOCAL entry of a Rockstar title (the game's folder added
    /// by hand, not an Epic or Steam library entry) starts no Windows services, and Rockstar's Launcher needs the service manager: every one of
    /// the 11 logged local starts ends at "Unable to open SC manager! (1722)". The services batch (services.exe first, then the program) is what
    /// the entry's own "Start Windows services first" switch and the Epic path already use. env.MADEIRA_ROCKSTAR_LOCAL_SERVICES = 1 (the game's
    /// own settings or bcd.cfg; off unless set, and auto-tune offers it after this failure) turns it on for the programs named here when the
    /// entry itself says nothing (startServices unset).
    static let rockstarLauncherPrograms: Set<String> = ["playgtav.exe", "playrdr2.exe", "rdr2.exe", "rdr2launcher.exe", "playgtaiv.exe",
                                                       "rockstar-games-launcher.exe"]
    var canUseRockstarServicesSetting: Bool {
        startServices == nil && steamAppID == nil && desktop != true
            && Self.rockstarLauncherPrograms.contains(launchWindowsPath.split(whereSeparator: { $0 == "\\" || $0 == "/" }).last.map { $0.lowercased() } ?? "")
    }
    var wantsRockstarServices: Bool {
        guard canUseRockstarServicesSetting else { return false }
        let key = "env.MADEIRA_ROCKSTAR_LOCAL_SERVICES"
        let entryValue = MadeiraConfig.parse(config ?? "")[key].flatMap { $0.isEmpty ? nil : $0 }
        return (MadeiraConfig.gameValue(key) ?? entryValue ?? MadeiraConfig.get(key)) == "1"
    }
    /// ml1163: where startServices writes its batch file, one per entry.
    var servicesScriptPath: String { "C:\\bcd-games\\\(id.uuidString).bat" }
    /// ml1163: the services batch, CRLF. services.exe is STARTed; then a .bat is
    /// CALLed so it runs in this console, and an exe is STARTed so cmd exits and
    /// its console closes straight away (the pattern of Steam's batch). nil
    /// unless startServices.
    var servicesScript: String? {
        guard usesLaunchOptions, wantsServicesBatch else { return nil }
        func quoted(_ s: String) -> String { "\"\(s)\"" }
        // Text put into the batch keeps one line each (a line break in the arguments
        // or the title would start another command), and its '%' is doubled once per
        // expansion: cmd expands '%' in a batch file, so C:\Games\100% Juice became
        // C:\Games\100 Juice and "%~" in a title was a syntax error that stopped the
        // whole batch; CALL expands its line a second time.
        func batchText(_ s: String, expansions: Int = 1) -> String {
            var text = s.replacingOccurrences(of: "\r", with: " ").replacingOccurrences(of: "\n", with: " ")
            for _ in 0..<expansions { text = text.replacingOccurrences(of: "%", with: "%%") }
            return text
        }
        let expansions = isBatch ? 2 : 1   // the program's line: CALL for a .bat
        let extra = batchText(programArguments.trimmingCharacters(in: .whitespaces), expansions: expansions)
        // Round 620: a folder or program name that is not ASCII comes from the environment (see servicesScriptEnvironment).
        let unicode = servicesScriptEnvironment != nil
        let target = unicode ? "\"%BCD_SERVICES_TARGET%\"" : quoted(batchText(launchWindowsPath, expansions: expansions))
        let run = isBatch ? "call \(target)" : "start \"\" \(target)"
        // Round 625 (owner's item 25): a service of the list is set to start on demand, only when its key exists (no key is made).
        let demand = (demandStartServices ?? []).filter { !$0.isEmpty && $0.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_") } }.map {
            "reg query \"HKLM\\System\\CurrentControlSet\\Services\\\($0)\" >nul 2>&1 && reg add \"HKLM\\System\\CurrentControlSet\\Services\\\($0)\" /v Start /t REG_DWORD /d 3 /f >nul"
        }
        let setup = (Self.gogSetup(for: id) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        var lines: [String] = [
            "@echo off",
            "rem Generated by BCD (ml1163) for \(batchText(title)); rewritten at every launch.",
        ]
        lines += demand
        lines.append("start \"\" \"C:\\windows\\system32\\services.exe\"")
        if !setup.isEmpty { lines.append(setup) }   // a GOG game's installers (GOGSetup), already batch text
        lines.append(unicode ? "cd /d \"%BCD_SERVICES_DIR%\"" : "cd /d \(quoted(batchText(launchDirectory)))")
        lines.append(extra.isEmpty ? run : run + " " + extra)
        return lines.joined(separator: "\r\n") + "\r\n"
    }

    /// Round 620: the services batch is a file, and Wine's cmd.exe decodes each line of a batch file with the console's code
    /// page (437 here; programs/cmd/batch.c get_current_code_page), so a folder or program name outside ASCII written into it
    /// as UTF-8 became other characters: a Chinese bundle's start .bat (log 94E642, build 614) ended with "Can't recognize
    /// '"C:\DNF60A4\1....bat"'" and BCD waited 218 s on services.exe with a black screen. For such a name the batch reads the
    /// folder and the program from these two variables, which the session environment carries as Unicode
    /// (LibraryEntry.applyEnvironment exports them; Windows sees the process environment in UTF-16). nil, and the batch
    /// exactly as before, for an ASCII name, and for a name with '%', which a variable's value would expand again on CALL.
    var servicesScriptEnvironment: [String: String]? {
        guard usesLaunchOptions, wantsServicesBatch else { return nil }
        let names = launchDirectory + launchWindowsPath
        guard !names.allSatisfy({ $0.isASCII }), !names.contains("%"), !names.contains("\r"), !names.contains("\n") else { return nil }
        return ["BCD_SERVICES_DIR": launchDirectory, "BCD_SERVICES_TARGET": launchWindowsPath]
    }

    /// ml1163: what a game starts (the Desktop entry keeps its own command
    /// above). MADEIRA_ARGS goes through
    /// WineProcessBridge's quote-aware tokenizer; Wine re-quotes an argument
    /// with spaces.
    ///   Wine desktop: explorer.exe /desktop=shell,WxH "<exe>" args, or cmd /c "x.bat" args
    ///   direct:       the exe with its arguments, or cmd.exe /c "x.bat" args
    /// With startServices the target is the services batch, which carries the
    /// arguments itself. The exe is launchWindowsPath: "The game"'s program for
    /// a Steam game started as its own program.
    private var launchCommand: (exe: String, args: String) {
        func quoted(_ s: String) -> String { "\"\(s)\"" }
        var path = launchWindowsPath
        var extra = programArguments.trimmingCharacters(in: .whitespaces)
        var batch = isBatch
        if servicesScript != nil { path = servicesScriptPath; extra = ""; batch = true }
        func withExtra(_ s: String) -> String { extra.isEmpty ? s : s + " " + extra }
        /// madeira-bcd (round 630, agent G1 S6; Call of Duty batch starts 4VHEPN, Q6Q7Q8): cmd.exe /c strips the quotes round a path that
        /// holds any of & < > ( ) @ ^ | (Windows' rule, Wine's cmd the same) and then reads "C:\Program" as the command: every batch file
        /// under "Program Files (x86)" failed with "Can't recognize". CALL first keeps the quotes; any other path keeps today's form.
        func cmdTarget(_ s: String) -> String { (s.contains { "&<>()@^|".contains($0) } ? "call " : "") + quoted(s) }
        if runsInDesktop {
            return ("explorer.exe", "/desktop=shell,\(resolution) " + withExtra(batch ? "cmd /c \(cmdTarget(path))" : quoted(path)))
        }
        if batch { return ("C:\\windows\\system32\\cmd.exe", withExtra("/c \(cmdTarget(path))")) }
        return (path, programArguments)   // upstream's direct launch, arguments verbatim
    }
    /// The details page's "command that runs" line: the program's file name and
    /// its arguments, as upstream shows a direct start; ml1163: what starts it
    /// otherwise (explorer.exe or cmd.exe with its whole command), and with the
    /// services batch also what that batch starts.
    var commandPreview: String {
        func name(_ path: String) -> String { path.split(separator: "\\").last.map(String.init) ?? path }
        let command = launchCommand
        let program = ([name(launchWindowsPath)] + (programArguments.isEmpty ? [] : [programArguments])).joined(separator: " ")
        if command.exe == launchWindowsPath { return program }
        let line = name(command.exe) + " " + command.args
        return servicesScript == nil ? line : line + "\n(the batch runs services.exe first, then " + program + ")"
    }

    /// A Steam game that starts as its own program ("Start with: The game").
    var startsSteamGameDirectly: Bool { steamAppID != nil && steamStart == "game" }
    /// What a launch starts, relative to drive_c: "The game"'s program inside the
    /// install folder, else `relativePath`.
    var launchRelativePath: String {
        guard startsSteamGameDirectly, let program = steamProgram, !program.isEmpty else { return relativePath }
        return relativePath + "/" + program
    }
    var launchWindowsPath: String { "C:\\" + launchRelativePath.replacingOccurrences(of: "/", with: "\\") }
    /// "The game"'s working folder as a Windows path, or nil for the program's own folder.
    var steamWorkingWindowsPath: String? {
        guard startsSteamGameDirectly, let folder = steamProgramFolder else { return nil }
        return "C:\\" + (folder.isEmpty ? relativePath : relativePath + "/" + folder).replacingOccurrences(of: "/", with: "\\")
    }

    static let desktopID = UUID(uuidString: "AF046C35-C32A-497B-92BC-0BBD14F8CB61")!
    static var desktopEntry: LibraryEntry {
        var entry = LibraryEntry(title: "Desktop", relativePath: "windows/system32/explorer.exe", bits: 64)
        entry.id = desktopID; entry.desktop = true; entry.graphicsAPI = "Wine desktop"
        return entry
    }

    var windowsPath: String { "C:\\" + relativePath.replacingOccurrences(of: "/", with: "\\") }
    /// madeira-bcd: the folder of the program the player plays (BCD_GAME_FOLDER): a Steam game's install folder, else the folder of the
    /// entry's program. With env.MADEIRA_POOL_CODE_FOREGROUND = 1 the session's other programs get smaller FEX code buffers than
    /// its processes (virtual_ios.c ios_pool_fg_class); nil for the Desktop entry.
    var gameFolder: String? {
        if desktop == true { return nil }
        return steamAppID != nil ? windowsPath : Self.folder(of: launchWindowsPath)
    }

    /// The vsync mode to apply: a saved 30 or 40 FPS limit runs as 60 when it is
    /// not offered (DXMT without that cap would present uncapped).
    var effectiveFPSMode: Int32 { ProMotionIntent.supportedMode(fpsMode) }

    func validate() throws {
        let size = resolution.split(separator: "x").compactMap { Int($0) }
        guard size.count == 2, (320...4096).contains(size[0]), (240...4096).contains(size[1]),
              (0...4).contains(fpsMode), !arguments.contains("\0"), !windowsPath.contains("\0"),
              !launchArguments.contains("\0"), !launchWindowsPath.contains("\0"),
              launchWindowsPath.utf8.count < 1024, (steamWorkingWindowsPath?.utf8.count ?? 0) < 512 else {
            throw LibraryError.message("A display or argument value saved for this game is not valid.")
        }
        var quoted = false, inToken = false, tokens = 0
        for character in launchArguments {
            if character == "\"" { quoted.toggle() }
            if !quoted && (character == " " || character == "\t") { inToken = false }
            else if !inToken { tokens += 1; inToken = true }
        }
        // WineProcessBridge takes at most 64 arguments in 4 KB.
        guard launchArguments.utf8.count < 4096 else { throw LibraryError.message("The full launch command is longer than BCD can pass on.") }
        guard !quoted, tokens <= 64 else { throw LibraryError.message("Close every double quote you open, and keep the launch to 64 arguments or fewer.") }
        // build/madeira_cfg.h reads at most 64 KB of a file.
        guard (config?.utf8.count ?? 0) < 60_000, config?.contains("\0") != true else {
            throw LibraryError.message("The config for this game is over the size limit.")
        }
        // ml1163: the launch options.
        guard launchMode == nil || launchMode == "desktop" || launchMode == "direct" else {
            throw LibraryError.message("The launch mode saved for this game is not valid.")
        }
        if usesLaunchOptions, let chosen = workingDirectory?.trimmingCharacters(in: .whitespaces), !chosen.isEmpty {
            // WineProcessBridge maps MADEIRA_WORKDIR onto drive_c (C:\ only), and the
            // services batch quotes it, so only an existing C:\ folder without
            // quotes is accepted.
            var isFolder: ObjCBool = false
            guard !chosen.contains("\""), !chosen.contains("\0"), chosen.utf8.count < 500,
                  let url = Self.hostURL(ofWindowsPath: chosen),
                  FileManager.default.fileExists(atPath: url.path, isDirectory: &isFolder), isFolder.boolValue else {
                throw LibraryError.message("Pick a working folder that exists on drive C:, for example C:\\Games\\Some Game.")
            }
        }
        // The local Rockstar option can come from the launch profile or Auto-Tune.
        // ContentView prepares that batch once the effective profile is exported.
        if !canUseRockstarServicesSetting { try prepareServicesScript() }
    }

    func prepareServicesScript() throws {
        guard let script = servicesScript else { return }
        guard let url = Self.hostURL(ofWindowsPath: servicesScriptPath) else {
            throw LibraryError.message("\(servicesScriptPath) is unavailable.")
        }
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try script.write(to: url, atomically: true, encoding: .utf8)
        } catch {
            throw LibraryError.message("\(servicesScriptPath) could not be saved: \(error.localizedDescription)")
        }
    }

    // epic-host-hold:begin
    /// madeira-bcd (2026-10-24): BCD Host as the first program of an Epic game's signed-in start. BCDEpic.applyLaunch (main thread, right after the
    /// first configureLaunch) sets MADEIRA_EXE / MADEIRA_ARGS to the host; applyEnvironment below runs configureLaunch AGAIN on the launch worker and
    /// put the game's own program back in builds 590 to 597, so no Epic game ever started through the host ("[bcd-host] no report" in all twelve Epic
    /// sessions of the logs of 2026-10-23/24, the game's argv[1] its own exe with Epic's public arguments only). With env.BCD_EPIC_HOST_START = 1 in the
    /// game's own config BCDEpic holds the host's two values here and they are set again once, right after that second configureLaunch. Nothing is held
    /// otherwise (the default): the start is exactly what builds 590 to 597 did.
    private static let epicHostLock = NSLock()
    private static var epicHostHold: (entry: UUID, exe: String, args: String, desktop: Bool)?

    /// `desktop` (round 668, R1 S2): the host runs inside the Wine desktop although the entry itself does not (Epic's Rockstar route), so
    /// MADEIRA_DESKTOP must survive the second configureLaunch too.
    static func holdEpicHostStart(entry: UUID, exe: String, args: String, desktop: Bool = false) {
        epicHostLock.lock(); defer { epicHostLock.unlock() }
        epicHostHold = (entry, exe, args, desktop)
    }

    static func clearEpicHostStart() {
        epicHostLock.lock(); defer { epicHostLock.unlock() }
        epicHostHold = nil
    }

    /// The held values go back into MADEIRA_EXE and MADEIRA_ARGS when they are this entry's; whatever was held is spent either way.
    static func restoreEpicHostStart(for entry: UUID) {
        epicHostLock.lock()
        let hold = epicHostHold
        epicHostHold = nil
        epicHostLock.unlock()
        guard let hold, hold.entry == entry else { return }
        setenv("MADEIRA_EXE", hold.exe, 1)
        setenv("MADEIRA_ARGS", hold.args, 1)
        if hold.desktop { setenv("MADEIRA_DESKTOP", "1", 1) }
    }
    // epic-host-hold:end

    /// Runs on the launch worker, before the JIT pool is taken.
    func applyEnvironment() {
        configureLaunch()
        Self.restoreEpicHostStart(for: id)   // madeira-bcd: BCD Host stays an Epic game's first program when its config says so (env.BCD_EPIC_HOST_START)
        // Round 620: the services batch's non-ASCII folder and program (servicesScriptEnvironment); unset for every other launch.
        if let names = servicesScriptEnvironment {
            for (key, value) in names { setenv(key, value, 1) }
        } else {
            unsetenv("BCD_SERVICES_DIR"); unsetenv("BCD_SERVICES_TARGET")
        }
        // Unset unless chosen: FEX's own default then applies, as for any other launch.
        if reducedX87 { setenv("FEX_X87REDUCEDPRECISION", "1", 1) } else { unsetenv("FEX_X87REDUCEDPRECISION") }
        // Exported only when chosen: unset keeps the engine's own default (and any
        // bcd.cfg setting), as before these choices existed.
        // Unset otherwise, so a previous game's choice (a launch that died before the
        // session-end unset) never beats bcd.cfg for this one.
        if let cpuCount, (1..<64).contains(cpuCount) { setenv("MADEIRA_CPU_COUNT", String(cpuCount), 1) }
        else { unsetenv("MADEIRA_CPU_COUNT") }
        // "dinput": the host pad also as a DirectInput joystick (wine/dlls/dinput/joystick_ios.c,
        // off by default because a game reading both APIs would see two controllers).
        // Exported only for that choice, and it wins over bcd.cfg's MADEIRA_DINPUT_PAD
        // (ml1240: in ml1184's per-launch list, unset when the session ends); the cfg's
        // own value still applies to the other choices.
        if GamepadInput.keyboardMouseAvailable, controllerMode == "dinput" { setenv("MADEIRA_DINPUT_PAD", "1", 1) }
        else if MadeiraConfig.get("env.MADEIRA_DINPUT_PAD") == nil { unsetenv("MADEIRA_DINPUT_PAD") }
        if let anisotropyLimit, [1, 2, 4, 8].contains(anisotropyLimit) { setenv("DXMT_D9_ANISO_LIMIT", String(anisotropyLimit), 1) }
        else { unsetenv("DXMT_D9_ANISO_LIMIT") }
        // Set or unset, so a previous session's choice never stays.
        if avx == true { setenv("MADEIRA_FEX_AVX", "1", 1) } else { unsetenv("MADEIRA_FEX_AVX") }
        if frameGeneration == true { setenv("MADEIRA_FRAMEGEN", "1", 1) } else { unsetenv("MADEIRA_FRAMEGEN") }
        // "Report an NVIDIA GPU": DXMT's vendor extension (DXGI vendor 10DE,
        // NVAPI), with DXGI's output carrying user32's monitor and mode list so
        // the game finds its monitor on the adapter. The device id goes into
        // DXMT_CONFIG (ContentView); win32u reads DXMT_ENABLE_NVEXT for the
        // registry adapter. Set or unset, so one game's choice never leaks into
        // the next session; when set, it wins over bcd.cfg's lines for the
        // same keys (ml1184's per-launch list in WineProcessBridge.m).
        if reportNVIDIA == true {
            setenv("DXMT_ENABLE_NVEXT", "1", 1)
            setenv("DXMT_WSI_MONITOR_IDENTITY", "1", 1)
            setenv("DXMT_WSI_MODE_TABLE", "1", 1)
        } else {
            unsetenv("DXMT_ENABLE_NVEXT")
            unsetenv("DXMT_WSI_MONITOR_IDENTITY")
            unsetenv("DXMT_WSI_MODE_TABLE")
        }
        // Fastsync's per-game switches, only when Settings chose Fastsync; with Madsync
        // (the default) or Wine's standard sync nothing is exported here.
        if SyncEngine.current == .fastsync {
            let mode = MadeiraConfig.get("env.MADEIRA_FASTSYNC") ?? "auto"
            setenv("MADEIRA_FASTSYNC", fastSync == false ? "0" : mode, 1)
            // Only a game's own choice; otherwise bcd.cfg's env.MADEIRA_FASTSYNC_SEM applies.
            if let sem = semaphoreFastPath { setenv("MADEIRA_FASTSYNC_SEM", sem ? "1" : "0", 1) }
            else { unsetenv("MADEIRA_FASTSYNC_SEM") }
        }
        madeira_set_vsync_locked(effectiveFPSMode)
        // madeira-bcd (round 626, agent H S2): the rate this session holds the panel at; win32u reports it to Windows programs only with
        // env.MADEIRA_REPORT_HZ = 1 (sysparams_ios.c ios_report_hz); nothing else reads it. Fixed for the session.
        setenv("BCD_SESSION_HZ", String(ProMotionIntent.sessionHz(for: effectiveFPSMode)), 1)
        // This game's own lines; a launch without any unsets the previous game's.
        do {
            let pairs = try MadeiraConfig.applyGame(gameConfigText)
            if !pairs.isEmpty {
                LogStore.shared.log("[game-cfg] " + pairs.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: " "))
                for note in GameConfigNotes.notes(pairs) { LogStore.shared.log("[game-cfg] note: " + note) }   // night round 2026-11-11 (A5 S1)
                // Round 630 (agent T1 S26; The Amazing Spider-Man VTX0DG): which FEX memory-order preset the game's file amounts to, in one word.
                let preset = BCDFEXPresets.current(pairs)
                if !preset.isEmpty {
                    LogStore.shared.log("[fex-preset] \(preset) (the game's file sets FEX's memory-order lines; BCD's own choice sets none)")
                }
            }
        } catch {
            LogStore.shared.log("[game-cfg] this game's config could not be written: \(error.localizedDescription)")
        }
        // madeira-bcd (round 602): DXMT's Direct3D 9 is a 64-bit Direct3D 9 game's default when its folder shows nothing of Direct3D 11, DXGI or
        // Direct3D 12 (BCDGraphicsDefaults.swift); the game's own env.MADEIRA_D3D9_X64 line, read just above, always wins.
        // Round 714 (A1 S2; N5CYTD, T2TYGT on iPhone19,4): the log is written synchronously, so the last of these names the step a start
        // that vanished was in.
        LogStore.shared.log("[launch-step] d3d9-x64 begin")
        BCDGraphicsDefaults.applyD3D9X64(for: self)
        LogStore.shared.log("[launch-step] game-setup begin")
        BCDGameSetup.prepare(self)   // madeira-bcd (round 604): the game's Windows version, Wine desktop settings and fixes, before the wineserver exists (BCDGameSetup/BCDGameSetupLaunch.swift)
        fputs("[frontend] launch profile applied\n", stderr)
        if usesLaunchOptions {
            fputs("[library] ml1163 start=\(runsInDesktop ? "desktop" : "direct") batch=\(isBatch ? 1 : 0) services=\(servicesScript != nil ? 1 : 0) cwd=\(launchDirectory)\n", stderr)
        }
        LogStore.shared.log("[display-shape] resolution=\(resolution) mode=\(displayMode.rawValue)")
    }

    /// What the bridge starts. Set on the main thread before the session begins.
    func configureLaunch() {
        // "The game"'s identity and the launch's working folder, for this launch only
        // (the bridge reads and clears them); every other launch starts without them.
        unsetenv("MADEIRA_STEAM_APPID"); unsetenv("MADEIRA_STEAM_APPPATH"); unsetenv("MADEIRA_WORKDIR")
        if steamAppID != nil {
            // A Steam game through Madeira Dock: Dock has set what starts (ContentView.startDock);
            // the virtual monitor follows this entry's Resolution, as below. "The game" starts
            // its own program below, like any library game.
            if !startsSteamGameDirectly {
                GuestDisplay.configureSessionDefault(view: CGSize(width: 1280, height: 720), knob: resolution)
                return
            }
        }
        let command = desktop == true ? (exe: "explorer.exe", args: launchArguments) : launchCommand
        setenv("MADEIRA_EXE", command.exe, 1)
        setenv("MADEIRA_ARGS", LaunchArgumentText.plain(command.args), 1)   // round 632: Smart Punctuation's dashes and quotes put back (ASCII is unchanged)
        if desktop == true || runsInDesktop { setenv("MADEIRA_DESKTOP", "1", 1) } else { unsetenv("MADEIRA_DESKTOP") }
        // madeira-bcd: the folder of the program the player plays, for the session's code-buffer budget (virtual_ios.c
        // ios_pool_fg_class); a Dock start publishes its game's in MadeiraDock.configure.
        if let gameFolder { setenv("BCD_GAME_FOLDER", gameFolder, 1) } else { unsetenv("BCD_GAME_FOLDER") }
        if startsSteamGameDirectly, let steamAppID {
            // The game's own Steam identity (SteamAppId, SteamGameId, SteamAppPath = its install
            // folder) instead of the bridge's fixed one.
            setenv("MADEIRA_STEAM_APPID", String(steamAppID), 1)
            setenv("MADEIRA_STEAM_APPPATH", windowsPath, 1)
        }
        // ml1163: a game starts in launchDirectory (a chosen folder, Steam's for "The game",
        // else the program's own). It is exported when the bridge's default, the folder of
        // what it starts, differs: explorer.exe (desktop mode) and cmd.exe (a .bat, the
        // services batch) live elsewhere. The Desktop entry keeps explorer's default.
        if desktop != true, launchDirectory != Self.folder(of: command.exe) {
            setenv("MADEIRA_WORKDIR", launchDirectory, 1)
        }
        // Every session's virtual monitor takes this entry's Resolution
        // (MADEIRA_SCREEN_W/H, source "knob"); for the Desktop entry it is the
        // same size as its /desktop= argument.
        GuestDisplay.configureSessionDefault(view: CGSize(width: 1280, height: 720), knob: resolution)
    }
}

final class LibraryModel: ObservableObject {
    static let shared = LibraryModel()
    static var documents: URL { FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0] }
    static var drive: URL { documents.appendingPathComponent("wine/drive_c", isDirectory: true).resolvingSymlinksInPath() }
    @Published var entries: [LibraryEntry] = []
    @Published var current: UUID?
    @Published var activeEntry: LibraryEntry?
    @Published var menu = false
    @Published var performance = false
    @Published var liveLogs = false
    @Published var fpsMode = 1
    /// The session's controller mode (LibraryEntry.controllerMode): "keys" or nil.
    @Published var controllerMode: String? {
        didSet { if oldValue != controllerMode { applyControllerMode() } }
    }
    /// The session's binds table (LibraryEntry.controllerBinds); a change rebuilds
    /// the driver's bindings at once, so the binds page is live.
    @Published var controllerBinds: [String: ControlAction] = [:] {
        didSet { if oldValue != controllerBinds { applyControllerMode() } }
    }
    /// The session's right-stick mouse vertical speed (LibraryEntry.padMouseVertical).
    @Published var padMouseVertical: Double = 1 {
        didSet { if oldValue != padMouseVertical { applyControllerMode() } }
    }
    /// The session's touch-control opacity (the entry's Control opacity).
    @Published var opacity = 0.7
    /// The session's Aspect & scaling; MetalBackedView lays the game out with it.
    @Published var displayMode = DisplayMode.fit {
        didSet { if displayMode != oldValue { MetalBackedView.refreshDisplayMode(reason: "mode-toggle") } }
    }
    @Published var error: String?
    @Published var sessionMessage = ""
    @Published var desktopHome = false
    @Published var desktopCloseError: String?
    var desktopClosing: Bool { activeEntry?.desktop == true && quitRequested }

    func showDesktopHome() {
        guard BCDDuoFeatures.active, activeEntry?.desktop == true, !launching else { return }
        LibraryKeyboard.hide()
        if HardwareInput.shared.pointerHeldByProgram { HardwareInput.shared.togglePointerLock(why: "BCD Home") }
        menu = false
        desktopHome = true
        MetalHostView.shared.isHidden = true
        winios_compositor_set_backgrounded(1)
        GamepadInput.shared.setKeyboardMouse(nil)
        LibraryController.shared.configure(enabled: true, ownsInput: true)
        NotificationCenter.default.post(name: Notification.Name("BCDDesktopDidQuit"), object: nil)
    }

    func showWindowsDesktop() {
        guard current != nil, activeEntry?.desktop == true, !quitRequested else { return }
        desktopHome = false
        winios_compositor_set_backgrounded(0)
        MetalHostView.shared.isHidden = false
        applyControllerMode()
        LibraryController.shared.configure(enabled: true, ownsInput: false)
    }
    @Published var launching = false
    @Published var overlayFields = ["FPS", "Frame time", "RAM", "Battery"]
    private var launchPresent: UInt64 = 0
    private var launchSurface: UInt64 = 0
    private var launchStarted = Date()
    /// Read by the starting screen for its elapsed-time line.
    var launchStartedAt: Date { launchStarted }
    @Published var launchSlow = false
    /// madeira-bcd (round 624, agent D2 S1 / Discord W1: BioShock 2 sat 62 minutes at "Loading" on a dead Wine server): ten minutes on
    /// the starting screen and not one frame drawn.
    @Published var launchVerySlow = false
    @Published var launchLogs = false
    private var launchDismissLogged = false
    var menuButtonRect = CGRect.zero
    var performanceRect = CGRect.zero
    /// The in-game menu and the starting screen take every touch.
    var blocksGameplayTouch: Bool { current != nil && (menu || launching) }
    private var timer: Timer?
    private var sawProcess = false
    // Why a session ended by itself (not Quit): the program the app launched
    // exited with a Windows error (wine_crash_exit_status, WineProcessBridge.m).
    // MADEIRA_EXIT_REPORT=0 returns to the library without a message.
    private var quitRequested = false
    /// madeira-bcd (round 707, G1-S15; Hollow Knight DEQCHZ): a game that ignores Close. When the player first asked to close, when they chose
    /// "End the game now", and what is offered now (SessionForceEnd.swift). The menu's quit row reads `forceEnd`.
    private var quitRequestedAt: Date?
    private var forceEndAskedAt: Date?
    @Published private(set) var forceEnd = SessionForceEnd.Phase.none
    /// madeira-bcd (round 577, GTA IV freeze): the program's exit code when the library itself ended the session
    /// because the engine never reported the program's end (watchProgramEnd); nil otherwise.
    private var endedByWatch: Int32?
    /// What watchProgramEnd logged last, so each state is logged once.
    private var endWatchNote = ""
    /// madeira-bcd (round 579, BCD Dock): the library itself ended the session because the game's last process ended
    /// with an error status and nothing of it was left (watchDockGameEnd); nothing is asked again.
    private var endedByDockGame = false
    /// madeira-bcd (round 624, agent D2 S3 and S7): the Windows desktop's exit watch (watchDesktopExits, DesktopExitRules). The `after`
    /// of the engine's table of ended processes (nil: not a desktop session), the pool's refusals when the session began, the
    /// programs already named, the lines written, and the notices waiting for the session line.
    private var desktopEndsAfter: UInt32?
    private var desktopPoolBase: UInt = 0
    private var desktopPoolNoticed = false
    private var desktopNamed: Set<String> = []
    private var desktopExitLines = 0
    private var desktopNotices: [String] = []
    /// Night round 2026-11-11 (A4 S2): the list rules already named by a notice this session (once each).
    private var desktopRecsNamed: Set<String> = []
    /// Night round 2026-11-11 (A4 S1): the player closed the Windows desktop. Close presses this session and when the last one was, when Start >
    /// Shut Down's wineboot ended, that the session is being ended, and that the "a program is still open" line was shown (env.MADEIRA_DESKTOP_CLOSE).
    private var desktopAsks = 0
    private var desktopAskedAt: Date?
    private var desktopShutdownAt: Date?
    private var desktopCloseRunning = false
    private var desktopProgramNoted = false
    /// madeira-bcd (round 580, BCD Dock: the launch failed and no game ran): when watchDockFailedLaunch first saw the host's failed
    /// launch with nothing of the game running; nil while that does not hold.
    private var dockFailedAt: Date?
    /// The host's failure in words, once the library itself ended the session for it (exitReport shows it).
    private var endedByDockFailure: String?
    /// Round 625 (N-S18): the game closed by itself with 0 before it drew a picture and the library ended the session (exitReport shows it).
    private var endedByDockShortExit: String?
    /// What watchDockGameEnd logged last, so each state is logged once.
    private var dockEndNote = ""
    private func exitReport() -> String? {
        guard !quitRequested, MadeiraConfig.flag("MADEIRA_EXIT_REPORT") else { return nil }
        // madeira-bcd (round 580): the Dock host reported the launch failed and nothing ran; the library ended the session (watchDockFailedLaunch).
        if let words = endedByDockFailure {
            LogStore.shared.log("[exit-report] the Dock host reported the launch failed (the session-end watch)")
            return words
        }
        if let words = endedByDockShortExit {
            LogStore.shared.log("[exit-report] the game closed by itself before it showed a picture (the session-end watch)")
            return words
        }
        var status: UInt32 = 0
        guard wine_crash_exit_status(&status) != 0 else {
            // madeira-bcd (round 577): a plain nonzero exit code of a session the library ended itself
            guard let code = endedByWatch, let words = SessionEndRules.message(exitCode: code) else { return nil }
            LogStore.shared.log("[exit-report] code=\(code) (the session-end watch)")
            return words
        }
        LogStore.shared.log("[exit-report] status=0x\(String(status, radix: 16))")
        // madeira-bcd (round 580, Stellar Blade demo DBKP8Z): the game's file asked for a wider executable window, this run
        // could not make it (StikJITHelper.exeWindowWidenFailedMB), and the program ended with c0000018: it did not fit.
        // iOS lays the app's memory out anew at every start, so the same game starts after BCD is closed and opened again.
        // Text only; nothing is held back.
        if status == 0xC0000018, let mb = StikJITHelper.exeWindowWidenFailedMB {
            LogStore.shared.log("[exit-report] the executable window could not be widened to \(mb) MB in this run")
            return "The game quit with Windows error 0xC0000018 (conflicting addresses). This run of BCD could not widen the memory its program starts in to the \(mb) MB the game's settings ask for, because iOS had put something else there. Quit BCD (swipe it away in the app switcher), open it again and start the game."
        }
        // madeira-bcd (round 624, agent E1 S12-b, S13-d): the words name what the log already knows (ExitWords, the log's last 512 KB).
        if status == 0xC0000142 || status == 0xC0000018 {
            let tail = Self.sessionLogTail()
            if status == 0xC0000142 {
                let name = ExitWords.failedLibrary(inTail: tail)
                if let name { LogStore.shared.log("[exit-report] the library that failed to start: \(name)") }
                return ExitWords.libraryStart(name)
            }
            if let program = ExitWords.fixedProgramMiB(inTail: tail), let window = ExitWords.windowMB(inTail: tail),
               let words = ExitWords.windowTooSmall(programMiB: program, windowMB: window) {
                LogStore.shared.log("[exit-report] the program (\(program) MB) is larger than the executable window (\(window) MB)")
                return words
            }
        }
        // madeira-bcd (round 630, agent G3 S19; RVW5FD): Wine's stub status; the log names the function the game asked for.
        if status == 0x80000100 {
            let name = ExitWords.unimplementedFunction(inTail: Self.sessionLogTail())
            if let name { LogStore.shared.log("[exit-report] the function the game called: \(name)") }
            return ExitWords.stubAbort(name)
        }
        // madeira-bcd (round 624, agent E1 S1, VMJ4WV): 0xC0000135 is a DLL the program imports that was not found (Aliens: Colonial Marines
        // without its steam_api.dll); the game's page names the file when the readiness check finds it missing.
        // Night round 2026-11-11 (G7 S2, Meccha Chameleon F4WD9B): 3 is the exit code of abort() and of Unreal's crash handler.
        let kind = status == 0xC0000005 ? " (access violation)" : status == 0xC0000017 ? " (not enough memory)"
            : status == 0xC0000135 ? " (a file the game needs was not found)"
            : status == DockGameEndRules.abortStatus ? " (the game stopped itself: a crash or an abort)" : ""
        return "The game quit with Windows error 0x\(String(status, radix: 16, uppercase: true))\(kind). To report the problem, export the diagnostic log."
    }
    /// madeira-bcd (round 624): the last 512 KB of the session's log (bcd-log.txt), complete when the exit report is built.
    private static func sessionLogTail(bytes: UInt64 = 512 << 10) -> String {
        guard let handle = try? FileHandle(forReadingFrom: LogStore.shared.logFileURL) else { return "" }
        defer { try? handle.close() }
        let size = (try? handle.seekToEnd()) ?? 0
        try? handle.seek(toOffset: size > bytes ? size - bytes : 0)
        let data = (try? handle.readToEnd()) ?? Data()
        return String(decoding: data, as: UTF8.self)
    }
    private var readOnly = false
    private var metadataInFlight = Set<UUID>()
    private var steamMetadataInFlight = Set<Int>()
    private var savedControls: [TouchControl] = []
    private var savedLayout: String?
    private var savedVisible = true
    private var savedSize = 1.0
    /// The session's first frame makes the drawable's shape known (Aspect).
    private var laidOutAfterFirstPresent = false
    private struct Document: Codable { var version: Int; var entries: [LibraryEntry] }
    private var file: URL { Self.documents.appendingPathComponent("bcd-library.json") }

    private init() {
        refreshFlag()
        if FileManager.default.fileExists(atPath: file.path) {
            do {
                let doc = try JSONDecoder().decode(Document.self, from: Data(contentsOf: file))
                guard doc.version == 1 else { throw LibraryError.message("This library file uses a format this version of BCD does not read.") }
                entries = doc.entries
            } catch {
                readOnly = true
                self.error = "BCD could not open your library. The file itself was left untouched. " + error.localizedDescription
            }
        }
        resetPhoneResolution()
        applyRecommendations()
        RecommendationsSource.start(idle: { [weak self] in self?.current == nil && wine_process_is_running() == 0 }, onChange: { [weak self] in self?.applyRecommendations() })   // BCD: the online recommended settings (GameRecommendationsSource.swift): at most one check in 6 hours; a newer list reaches the library's games at once, never a running game
        // madeira-bcd: a tuned session that never came back (AutoTune.swift); off, nothing.
        if AutoTune.enabled { AutoTune.recoverUnfinishedSession() }
        BCDSessionRecorder.appStarted()   // madeira-bcd: a session that never came back asks once whether to send its log; Send Log learns screenshots (BCDSessionRecorderLive.swift)
    }

    /// madeira-bcd: games already in the library get Madeira's recommended settings
    /// when they are due (GameRecommendationsApply.swift); the entries' own fields
    /// are saved here.
    private func applyRecommendations() {
        guard !readOnly else { return }
        var next = entries
        var changed = false
        for i in next.indices {
            if GameRecommendations.prepare(&next[i]) { changed = true }
        }
        if changed { persist(next) }
    }

    /// ml1172: every new entry used to get 1408x648, a 19.5:9 phone's shape.
    /// On a screen of another shape (an iPad: a third of it black in Fit)
    /// those entries are reset once to this device's default. Nothing tells a
    /// deliberate 1408x648 from the old default, so a game set to it on purpose
    /// is reset too; on a 19.5:9 iPhone nothing changes.
    private func resetPhoneResolution() {
        let key = "madeira.ml1172.resolution-reset"
        guard !readOnly, !UserDefaults.standard.bool(forKey: key) else { return }
        let phone = "1408x648"
        let reset = ResolutionChoices.fills(1408, 648) ? 0 : entries.filter { $0.resolution == phone }.count
        if reset > 0 {
            var next = entries
            for i in next.indices where next[i].resolution == phone { next[i].resolution = ResolutionChoices.defaultValue }
            guard persist(next) else { return }   // try again at the next start
        }
        UserDefaults.standard.set(true, forKey: key)
        LogStore.shared.log("[library] ml1172 resolution default \(ResolutionChoices.defaultValue); \(reset) entries reset from \(phone)")
    }

    private var flagAnnounced = false
    func refreshFlag() {
        guard current == nil, wine_process_is_running() == 0 else { return }
        // BCD's interface is the only interface (wave 3, 2026-10-19): the library engine is always on
        // and always owns the controller's navigation (it was the default choice until then).
        if !flagAnnounced { flagAnnounced = true; fputs("[frontend] library enabled=1\n", stderr) }
        LibraryController.shared.configure(enabled: true, ownsInput: true)
    }

    func save(_ entry: LibraryEntry) {
        guard !readOnly else { error = "BCD could not read the library file. Keep a copy or fix it before you change anything."; return }
        var next = entries
        var entry = entry
        // madeira-bcd: a game seen for the first time gets Madeira's recommended settings
        // (GameRecommendationsApply.swift): a finished Steam download, a new or saved entry.
        let isNew = !next.contains { $0.id == entry.id || (entry.steamAppID != nil && $0.steamAppID == entry.steamAppID) }
        GameRecommendations.prepare(&entry, new: isNew)
        // A Steam game has one entry: a details page opened before its card first saved
        // one (refreshSteamMetadata) updates that entry.
        if let i = next.firstIndex(where: { $0.id == entry.id }) ??
            next.firstIndex(where: { entry.steamAppID != nil && $0.steamAppID == entry.steamAppID }) {
            // A details sheet may predate an asynchronous metadata refresh.
            if (next[i].metadataChecked ?? .distantPast) > (entry.metadataChecked ?? .distantPast) {
                entry.folderBytes = next[i].folderBytes; entry.graphicsAPI = next[i].graphicsAPI
                entry.bits = next[i].bits; entry.steamMetadataInstall = next[i].steamMetadataInstall
                entry.metadataChecked = next[i].metadataChecked
                entry.metadataRevision = next[i].metadataRevision
            }
            next[i] = entry
        } else { next.append(entry) }
        persist(next)
    }
    func remove(_ id: UUID) {
        persist(entries.filter { $0.id != id })
    }
    /// A Steam game's library entry, which holds its per-game settings
    /// (SteamGames.swift). A game without one gets a new entry made from what
    /// Steam installed; it is saved when its details page closes or it is
    /// played. An existing entry follows the install folder Steam records.
    func steamEntry(_ game: DockGame, title: String? = nil) -> LibraryEntry {
        let folder = game.library + "/common/" + game.installDir
        if var entry = entries.first(where: { $0.steamAppID == game.id }) {
            entry.relativePath = folder
            return entry
        }
        var entry = LibraryEntry(title: title ?? game.name, relativePath: folder, bits: 0)
        entry.steamAppID = game.id
        entry.folderBytes = SteamInstallFiles.sizeOnDisk(appID: game.id, steamApps: Self.drive.appendingPathComponent(game.library, isDirectory: true))
        return entry
    }
    /// A Steam download finished (SteamOwnedLibrary): the game gets its library
    /// entry, or an existing one keeps its title, artwork and settings.
    func upsertSteam(_ game: DockGame, title: String) {
        guard !readOnly else { return }
        var entry = steamEntry(game, title: title)
        entry.folderBytes = SteamInstallFiles.sizeOnDisk(appID: game.id, steamApps: Self.drive.appendingPathComponent(game.library, isDirectory: true)) ?? entry.folderBytes
        save(entry)
    }
    /// A Steam game was uninstalled: its entry goes with its files.
    func removeSteam(appID: Int) {
        guard entries.contains(where: { $0.steamAppID == appID }) else { return }
        persist(entries.filter { $0.steamAppID != appID })
    }
    /// BCD (2026-11-07): the games of the External SSD folder of builds 600 to 634, which was linked as C:\External itself,
    /// move to the drive it now is (ExternalDrives.migrateLegacyFolder). `legacyExternalEntries` lists them (entry id -> path)
    /// before anything changes; `rebaseExternal` moves exactly those whose path is still the listed one, External/<path> to
    /// External/<name>/<path>, with a working folder there and the settings BCD keeps under the game's path (BCDGameRekey), so a
    /// second run after an interruption changes nothing twice. Returns how many entries moved, nil when the library could not be
    /// written (the moves are then tried again).
    func legacyExternalEntries() -> [String: String] {
        var moves: [String: String] = [:]
        for entry in entries where entry.desktop != true && entry.relativePath.lowercased().hasPrefix("external/") {
            moves[entry.id.uuidString] = entry.relativePath
        }
        return moves
    }
    func rebaseExternal(_ moves: [String: String], to name: String) -> Int? {
        guard !readOnly, !name.isEmpty else { return nil }
        var next = entries, moved: [(String, String)] = []
        for i in next.indices where next[i].desktop != true {
            let path = next[i].relativePath
            guard let listed = moves[next[i].id.uuidString], listed == path, path.lowercased().hasPrefix("external/") else { continue }
            let old = next[i].windowsPath
            next[i].relativePath = "External/\(name)/" + path.dropFirst("External/".count)
            if let folder = next[i].workingDirectory, folder.lowercased().hasPrefix("c:\\external\\") {
                next[i].workingDirectory = "C:\\External\\\(name)\\" + folder.dropFirst("C:\\External\\".count)
            }
            moved.append((old, next[i].windowsPath))
        }
        guard !moved.isEmpty else { return 0 }
        guard persist(next) else { return nil }
        for (old, new) in moved { BCDGameRekey.carry(from: old, to: new) }   // its settings follow it (LibraryBCD.swift)
        return moved.count
    }
    @discardableResult
    private func persist(_ next: [LibraryEntry]) -> Bool {
        guard !readOnly else { return false }
        do {
            let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            try encoder.encode(Document(version: 1, entries: next)).write(to: file, options: .atomic)
            entries = next
            return true
        } catch { self.error = "Saving the library failed: " + error.localizedDescription; return false }
    }

    /// Install size and graphics API, at most once a day per entry.
    @MainActor
    func refreshMetadata(_ id: UUID) async {
        let revision = 12
        guard !metadataInFlight.contains(id), let entry = entries.first(where: { $0.id == id }), entry.desktop != true,
              entry.metadataRevision != revision || Date().timeIntervalSince(entry.metadataChecked ?? .distantPast) > 86400,
              let url = try? Self.executable(entry.relativePath) else { return }
        metadataInFlight.insert(id)
        defer { metadataInFlight.remove(id) }
        let result = await LibraryMetadataScanner.shared.scan(url, drive: Self.drive)
        guard !Task.isCancelled, var updated = entries.first(where: { $0.id == id }) else { return }
        updated.folderBytes = result.bytes
        if let api = result.api { updated.graphicsAPI = api }
        updated.metadataChecked = Date(); updated.metadataRevision = revision; save(updated)
        fputs("[library-metadata] install scan api=\(updated.graphicsAPI ?? "unknown") bytes=\(result.bytes ?? -1)\n", stderr)
    }

    /// An installed Steam game's library pills (SteamGames.swift): 32-bit or 64-bit and
    /// the graphics API of the program "Start with: The game" would start
    /// (SteamDirectStart.program), and the install size from Steam's install record.
    /// Read off the main thread once per install folder, build and picked program
    /// (again when Steam's launch configuration arrives, or after a day while no
    /// program is known) and kept on the game's entry.
    @MainActor
    func refreshSteamMetadata(_ game: DockGame, title: String) async {
        let revision = 1
        guard !readOnly, game.installed, !steamMetadataInFlight.contains(game.id) else { return }
        steamMetadataInFlight.insert(game.id)
        defer { steamMetadataInFlight.remove(game.id) }
        let drive = Self.drive
        let folder = game.library + "/common/" + game.installDir
        let root = drive.appendingPathComponent(folder, isDirectory: true)
        let steamApps = drive.appendingPathComponent(game.library, isDirectory: true)
        let record = await Task.detached(priority: .utility) {
            (build: SteamInstallFiles.buildID(appID: game.id, steamApps: steamApps),
             size: SteamInstallFiles.sizeOnDisk(appID: game.id, steamApps: steamApps))
        }.value
        let stored = entries.first { $0.steamAppID == game.id }
        let picked = stored?.steamProgramSource == "choice" ? stored?.steamProgram : nil
        let known = SteamOwnedLibrary.shared.game(game.id)?.launches != nil
        let install = "\(folder)#\(record.build ?? 0)#\(picked ?? "")#\(known ? 1 : 0)"
        if let stored, stored.steamMetadataInstall == install, stored.metadataRevision == revision,
           stored.bits != 0 || Date().timeIntervalSince(stored.metadataChecked ?? .distantPast) < 86400 { return }
        // Steam's launch configuration is asked for only when no picked program is installed.
        let kept = await Task.detached(priority: .utility) { picked.flatMap { SteamDirectStart.onDisk($0, in: root, directory: false) } }.value
        let options = kept == nil ? await SteamOwnedLibrary.shared.launchOptions(appID: game.id) : nil
        let program = await Task.detached(priority: .utility) { () -> (url: URL, bits: Int, api: String?)? in
            guard let path = SteamDirectStart.program(picked: kept, options: options, installFolder: root),
                  let inspected = try? LibraryModel.inspect(root.appendingPathComponent(path)) else { return nil }
            return (root.appendingPathComponent(path), inspected.bits, inspected.graphicsAPI)
        }.value
        var api = program?.api
        if let program, let scanned = await LibraryMetadataScanner.shared.scan(program.url, drive: drive, countBytes: false).api { api = scanned }
        guard !Task.isCancelled else { return }
        var updated = entries.first { $0.steamAppID == game.id } ?? LibraryEntry(title: title, relativePath: folder, bits: 0)
        updated.steamAppID = game.id
        updated.relativePath = folder
        updated.bits = program?.bits ?? 0
        updated.graphicsAPI = api
        updated.folderBytes = record.size ?? updated.folderBytes
        updated.steamMetadataInstall = install
        updated.metadataChecked = Date(); updated.metadataRevision = revision
        save(updated)
        LogStore.shared.log("[steam-games] metadata app=\(game.id) bits=\(updated.bits) api=\(api ?? "unknown")")
    }

    /// What an entry can start: an executable, or (ml1163) a batch file run through cmd.exe.
    static let programExtensions: Set<String> = ["exe", "bat", "cmd"]
    /// The path relative to drive_c that reaches `url`, or nil when it is
    /// outside drive_c. Files on an external drive are reached through
    /// drive_c/External/<name> (ExternalDrives.swift). BCD reads the opened drives
    /// through `ExternalDrives.openedRoots`, so this answers on any thread.
    static func relativeToDrive(_ url: URL) -> String? {
        let path = url.resolvingSymlinksInPath().standardizedFileURL.path
        if path.hasPrefix(drive.path + "/") { return String(path.dropFirst(drive.path.count + 1)) }
        for root in ExternalDrives.openedRoots {
            if path == root.path { return "External/" + root.name }
            if path.hasPrefix(root.path + "/") {
                return "External/" + root.name + "/" + path.dropFirst(root.path.count + 1)
            }
        }
        return nil
    }
    static func executable(_ relative: String) throws -> URL {
        let url = drive.appendingPathComponent(relative).resolvingSymlinksInPath().standardizedFileURL
        guard relativeToDrive(url) != nil, programExtensions.contains(url.pathExtension.lowercased()),
              FileManager.default.fileExists(atPath: url.path) else {
            throw LibraryError.message("Pick a program in drive_c: an .exe, .bat or .cmd file.")
        }
        return url
    }
    /// What Add a game says about a file that does not start with a Windows program's "MZ" header (thebcd69/bcd-games#17: a
    /// player saw only "This file is not a Windows program." and could not tell why). The first bytes name the usual causes:
    /// an archive or a web page saved under a .exe name, or a copy that did not finish. Words only; the file is refused as before.
    static func notWindowsProgramText(_ head: Data) -> String {
        let b = [UInt8](head)
        func starts(_ p: [UInt8]) -> Bool { b.count >= p.count && Array(b.prefix(p.count)) == p }
        if b.isEmpty { return "This file is empty (0 bytes): its download or copy did not finish. Copy it again, then add it." }
        var kind: String?
        if starts([0x50, 0x4b, 0x03, 0x04]) { kind = "a ZIP archive" }
        else if starts([0x52, 0x61, 0x72, 0x21]) { kind = "a RAR archive" }
        else if starts([0x37, 0x7a, 0xbc, 0xaf, 0x27, 0x1c]) { kind = "a 7-Zip archive" }
        else if let text = String(bytes: b.prefix(64), encoding: .isoLatin1)?.lowercased(),
                text.contains("<!doctype html") || text.contains("<html") { kind = "a web page" }
        if let kind { return "This file is \(kind), not a Windows program. Unpack or download the game itself, then add its .exe." }
        if b.count < 64 { return "This file is too short to be a Windows program (\(b.count) bytes): its download or copy may not have finished." }
        return "This file is not a Windows program: it does not start with a Windows program's header. It may be damaged or only partly downloaded; copy it again."
    }

    static func inspect(_ url: URL) throws -> LibraryEntry {
        guard let relative = relativeToDrive(url) else {
            throw LibraryError.message("Only programs inside drive_c or on an external drive can be added.")
        }
        if ["bat", "cmd"].contains(url.pathExtension.lowercased()) {
            // ml1163: a batch file has no PE header. Like every entry it starts
            // directly by default, as upstream starts every game; the details page
            // warns that Wine then stops when cmd.exe, its first process, exits.
            return LibraryEntry(title: url.deletingPathExtension().lastPathComponent.replacingOccurrences(of: "_", with: " "),
                                relativePath: relative, bits: 0)
        }
        let h = try FileHandle(forReadingFrom: url); defer { try? h.close() }
        let dos = try h.read(upToCount: 64) ?? Data()
        guard dos.count == 64, dos[0] == 0x4d, dos[1] == 0x5a else { throw LibraryError.message(Self.notWindowsProgramText(dos)) }
        let offset = (0..<4).reduce(UInt64(0)) { $0 | (UInt64(dos[60 + $1]) << ($1 * 8)) }
        guard offset >= 64, offset < 16 * 1024 * 1024 else { throw LibraryError.message("The program's header is not valid.") }
        try h.seek(toOffset: offset)
        let pe = try h.read(upToCount: 6) ?? Data()
        guard pe.count == 6, Array(pe.prefix(4)) == [0x50, 0x45, 0, 0] else { throw LibraryError.message("The file has no PE header.") }
        let machine = Int(pe[4]) | Int(pe[5]) << 8
        guard machine == 0x14c || machine == 0x8664 else { throw LibraryError.message("BCD runs x86 and x64 programs only.") }
        let name = url.deletingPathExtension().lastPathComponent.replacingOccurrences(of: "_", with: " ")
        var entry = LibraryEntry(title: name, relativePath: relative, bits: machine == 0x14c ? 32 : 64)
        entry.graphicsAPI = graphicsImports(url)
        return entry
    }

    // Read the PE import directory, rather than guessing from the executable's name.
    static func apiNames(_ imports: [String]) -> Set<String> {
        var levels = Set<String>()
        for name in imports {
            switch name {
            case "ddraw.dll": levels.insert("DirectDraw")
            case "d3d8.dll": levels.insert("D3D8")
            case "d3d9.dll": levels.insert("D3D9")
            case "d3d10.dll", "d3d10_1.dll": levels.insert("D3D10")
            case "d3d11.dll": levels.insert("D3D11")
            case "d3d12.dll": levels.insert("D3D12")
            case "opengl32.dll": levels.insert("OpenGL")
            case "vulkan-1.dll": levels.insert("Vulkan")
            default: break
            }
        }
        return levels
    }
    static func graphicsImports(_ url: URL) -> String? {
        var levels = apiNames(importNames(url))
        if levels.isEmpty { levels = folderAPIs(url, imports: { apiNames(importNames($0)) }) }
        return levels.isEmpty ? nil : levels.sorted().joined(separator: " / ")
    }
    /// madeira-bcd (2026-10-24): the API a program's own imports do not name, from what lies beside it (the idea is MaPC's
    /// GraphicsProbe, Apache-2.0; written anew here, no code taken). A Unity game's exe is a stub that imports UnityPlayer.dll, whose
    /// imports name the API; a game with the D3D12 Agility SDK ships D3D12\D3D12Core.dll beside it, and the DXIL compiler DLLs
    /// (dxil.dll, dxilconv*.dll) come with D3D12 games that load d3d12.dll at run time. Only for what the library shows (the game
    /// page's facts, the log line): nothing a game does depends on it.
    static func folderAPIs(_ exe: URL, imports: (URL) -> Set<String>) -> Set<String> {
        let fm = FileManager.default
        let folder = exe.deletingLastPathComponent()
        let names = (try? fm.contentsOfDirectory(atPath: folder.path)) ?? []
        let lower = Dictionary(names.map { ($0.lowercased(), $0) }, uniquingKeysWith: { first, _ in first })
        if let unity = lower["unityplayer.dll"] {
            let found = imports(folder.appendingPathComponent(unity))
            if !found.isEmpty { return found }
        }
        if let sdk = lower["d3d12"],
           ((try? fm.contentsOfDirectory(atPath: folder.appendingPathComponent(sdk).path)) ?? []).contains(where: { $0.lowercased() == "d3d12core.dll" }) {
            return ["D3D12"]
        }
        if lower["dxil.dll"] != nil || lower.keys.contains(where: { $0.hasPrefix("dxilconv") && $0.hasSuffix(".dll") }) { return ["D3D12"] }
        return []
    }
    static func importNames(_ url: URL) -> [String] {
        guard let h = try? FileHandle(forReadingFrom: url) else { return [] }
        defer { try? h.close() }
        func read(_ offset: UInt64, _ count: Int) -> Data {
            do { try h.seek(toOffset: offset); return try h.read(upToCount: count) ?? Data() } catch { return Data() }
        }
        func u32(_ data: Data, _ offset: Int) -> UInt32 {
            guard offset >= 0, offset + 4 <= data.count else { return 0 }
            return (0..<4).reduce(0) { $0 | UInt32(data[offset + $1]) << ($1 * 8) }
        }
        let dos = read(0, 64); guard dos.count == 64, dos[0] == 0x4d, dos[1] == 0x5a else { return [] }
        let base = UInt64(u32(dos, 60)); guard base < 16 * 1024 * 1024 else { return [] }
        let header = read(base, 264); guard header.count == 264, u32(header, 0) == 0x4550 else { return [] }
        let sections = Int(header[6]) | Int(header[7]) << 8
        let optSize = Int(header[20]) | Int(header[21]) << 8
        guard sections <= 96, optSize >= 120 else { return [] }
        let pe64 = header[24] == 0x0b && header[25] == 2
        guard header[24] == 0x0b, header[25] == 1 || pe64 else { return [] }
        let imports = u32(header, pe64 ? 144 : 128)
        let delayed = optSize >= (pe64 ? 224 : 208) ? u32(header, pe64 ? 240 : 224) : 0
        let table = read(base + 24 + UInt64(optSize), sections * 40)
        func fileOffset(_ rva: UInt32) -> UInt64? {
            guard table.count == sections * 40 else { return nil }
            for index in 0..<sections {
                let i = index * 40, va = u32(table, index * 40 + 12), size = u32(table, index * 40 + 16)
                if rva >= va, rva - va < size { return UInt64(u32(table, i + 20)) + UInt64(rva - va) }
            }
            return nil
        }
        var names: [String] = []
        for (rva, stride, nameField) in [(imports, 20, 12), (delayed, 32, 4)] {
            guard rva != 0, let start = fileOffset(rva) else { continue }
            for i in 0..<256 {
                let descriptor = read(start + UInt64(i * stride), stride)
                guard descriptor.count == stride else { break }
                var nameRVA = u32(descriptor, nameField); if nameRVA == 0 { break }
                if stride == 32 && u32(descriptor, 0) & 1 == 0 {
                    let imageBase = u32(header, 52)
                    guard !pe64, nameRVA >= imageBase else { continue }
                    nameRVA -= imageBase
                }
                guard let offset = fileOffset(nameRVA) else { continue }
                let data = read(offset, 128)
                let name = String(decoding: data.prefix(while: { $0 != 0 }), as: UTF8.self).lowercased()
                names.append(name)
            }
        }
        return names
    }

    // MARK: session

    /// Wine sessions started in this app run. A second one cannot start in the
    /// same process: the wineserver's permanent objects from the first session
    /// are still there and init_registry aborts on "\Registry". Madeira asks for
    /// a restart instead. MADEIRA_ONE_SESSION_PER_RUN=0 lets the launch go ahead.
    static var sessionsThisRun = 0
    static let restartMessage = "BCD can start one game each time it opens. To play another, swipe BCD away in the app switcher and open it again."
    @Published var restartNotice: String?
    /// CS_DEBUGGED is set but no debugger is attached (JIT was enabled outside
    /// Madeira): the text of the alert that offers Madeira's own Enable JIT.
    @Published var jitNotice: String?
    /// Play is enabling JIT before starting this entry (ContentView.jitReadyForLaunch):
    /// its Play button reads Starting JIT, with a spinner, until JIT is on or fails.
    @Published var startingJIT: UUID?
    /// Night round 2026-11-11 (M7, A2 S1 / G10 S10 / A5 S8): a line the starting screen shows while BCD waits for the debugger's answer to the JIT
    /// memory request: before the request on the risky path (StikDebug attached long ago, or a hot phone), and after 30 s without an answer.
    /// StikJITHelper sets and clears it (poolWait, JIT pool request watch); nil shows nothing.
    @Published var poolWait: String?
    /// A Steam game's saves may not be the latest (SteamOwnedLibrary.cloudHold):
    /// the alert Play shows before starting it.
    struct CloudNotice: Equatable {
        enum Kind { case syncing, unchecked, conflict }
        var appID: Int
        var kind: Kind
        var title: String
        var message: String
    }
    @Published var cloudNotice: CloudNotice?
    /// Starts the game the notice is about again.
    var cloudRetry: (() -> Void)?
    /// The game (App ID) allowed to start once without the check ("Launch anyway").
    var cloudBypass: Int?
    /// The entry whose details page the library should open (the notice's "Choose").
    @Published var showDetail: UUID?

    /// `remember: false` runs a session that is not a library entry (a Madeira
    /// Dock start): it is neither added to the library nor stamped as played.
    /// `dock`: the game a Madeira Dock start launches (DockStartScreen).
    func begin(_ entry: LibraryEntry, remember: Bool = true, dock: DockGame? = nil) {
        wine_exit_status_reset()
        desktopHome = BCDDuoFeatures.active && entry.desktop == true
        desktopCloseError = nil
        if BCDDuoFeatures.active { winios_compositor_set_backgrounded(desktopHome ? 1 : 0) }   // native Duo interface: the desktop may run behind BCD Home
        quitRequested = false
        quitRequestedAt = nil; forceEndAskedAt = nil; forceEnd = .none
        endedByWatch = nil; endWatchNote = ""
        endedByDockGame = false; dockEndNote = ""; dockFailedAt = nil; endedByDockFailure = nil; endedByDockShortExit = nil
        // round 624 (agent D2 S3/S7): only what ends after this moment, only on the Windows desktop
        desktopEndsAfter = entry.desktop == true ? madeira_child_ends_since(UInt32.max, nil, 0) : nil
        desktopPoolBase = madeira_jit_pool_refusals(); desktopPoolNoticed = false
        desktopNamed = []; desktopExitLines = 0; desktopNotices = []; desktopRecsNamed = []
        desktopAsks = 0; desktopAskedAt = nil; desktopShutdownAt = nil; desktopCloseRunning = false; desktopProgramNoted = false
        poolWait = nil   // night round 2026-11-11 (M7): the JIT memory request's line belongs to one start
        // madeira-bcd: auto-tune's session marker (AutoTune.swift); off, nothing.
        if AutoTune.enabled { AutoTune.sessionBegan(entry, remember: remember, dockWithoutEntry: dock != nil && !remember) }
        LibraryController.shared.configure(enabled: true, ownsInput: false)
        Self.sessionsThisRun += 1
        launchPresent = madeira_get_present_count(); launchStarted = Date(); launchSlow = false; launchVerySlow = false; launchLogs = entry.liveLogs
        launchSurface = winios_surface_present_count()
        MetalBackedView.presentCountAtLaunch = launchPresent; laidOutAfterFirstPresent = false
        MetalBackedView.touchesSinceLaunch = 0   // round 625: the no-input hint counts this session's touches
        windowedSince = nil                      // round 625: the window hint's clock starts with each session
        Self.clearOpenURLRequests()              // round 625: a page asked for in an earlier session is not asked about now
        launching = true; overlayFields = entry.overlayFields ?? ["FPS", "Frame time", "RAM", "Battery"]
        displayMode = entry.displayMode
        activeEntry = entry; current = entry.id; menu = false; performance = entry.performance; liveLogs = entry.liveLogs
        LogStore.shared.setDisplayActive(entry.liveLogs)
        fpsMode = entry.fpsMode; sessionMessage = "Starting…"
        opacity = min(max(entry.controlOpacity ?? 0.7, 0.15), 1)
        let controls = TouchControlsModel.shared
        savedControls = controls.controls; savedVisible = controls.visible; savedSize = controls.sizeScale
        savedLayout = controls.layoutID
        if let profile = entry.controls {
            controls.controls = profile
            // The game's controls come with the layout they were loaded from (if that
            // layout still exists), so a later edit is not written to another game's.
            if ControlPresetsModel.enabled {
                controls.layoutID = ControlPresetsModel.shared.store.resolvedID(entry.controlLayout)
            }
        }
        controls.visible = entry.touchControls
        controls.sizeScale = min(max(entry.controlSize ?? 1, 0.5), 2)
        // madeira-bcd 578 (lead): the built-in default is NOT put on screen at session start: a player may keep touch
        // controls on with an empty overlay and use the touches as the mouse. It comes only when the player turns touch
        // controls on in the in-game menu (BCDTouchLive.setVisible), an explicit request for controls.
        ControlPresetsModel.shared.sessionBegan()
        controllerBinds = GamepadInput.keyboardMouseAvailable ? (entry.controllerBinds ?? [:]) : [:]
        padMouseVertical = GamepadInput.keyboardMouseAvailable ? (entry.padMouseVertical ?? 1) : 1
        controllerMode = GamepadInput.keyboardMouseAvailable ? entry.controllerMode : nil
        applyControllerMode()
        if desktopHome {
            GamepadInput.shared.setKeyboardMouse(nil)
            LibraryController.shared.configure(enabled: true, ownsInput: true)
        }
        MetalHostView.shared.isHidden = desktopHome
        ProMotionIntent.apply(mode: entry.effectiveFPSMode)
        // madeira-bcd (round 626, agent H S1): the display rate this session holds and the one Windows programs are told (log only)
        LogStore.shared.log("[display-rate] session start: limit=mode \(entry.effectiveFPSMode) panel_max=\(ProMotionIntent.panelMaxFPS) Hz "
                            + "held=\(ProMotionIntent.maxHz(for: entry.effectiveFPSMode)) Hz reported-to-Windows=\(ProMotionIntent.reportedHz(for: entry.effectiveFPSMode)) Hz")
        BCDOrientationLive.sessionBegan(entry)   // madeira-bcd: Settings › Graphics › Screen orientation, or the game's own choice; "follow the device" (the default) does nothing
        ThermalPacing.shared.begin()
        BCDHUDState.shared.sessionBegan(entry)   // madeira-bcd: the performance HUD this session takes (BCDHUDLive.swift): the game's own, an old overlay switch carried over, or the choice for every game (Off unless chosen)
        BCDFeelLive.sessionBegan(entry)   // madeira-bcd (round 604): the game's saved menu settings (touch feel, picture filter, cooling, pointer ...), BCDSessionFeelLive.swift; a game with none saved changes nothing
        BCDSessionRecorder.sessionBegan(entry)   // madeira-bcd: the frame statistics start and the open-session marker is written (BCDSessionRecorderLive.swift)
        BCDSteamDesktopLive.sessionBegan(entry)   // madeira-bcd (branch steam-client, M1): a Steam for Windows session starts its log watch; any other session, nothing
        if remember { var played = entry; played.lastPlayed = Date(); save(played) }
        launchDismissLogged = false
        DockStartScreen.shared.begin(dock, at: launchStarted)
        sawProcess = false
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in self?.poll() }
    }
    private func poll() {
        let dockStart = DockStartScreen.shared
        if dockStart.active {
            // A Dock start: the desktop's own frames (explorer, the host's console window)
            // do not end this starting screen; the game's window does (DockStartScreen).
            dockStart.poll(self, rendered: madeira_get_present_count() >= launchPresent + 3)
        }
        if dockStart.holding {
            if launching && !launchSlow && Date().timeIntervalSince(launchStarted) > 30 { launchSlow = true }
        } else if launching {
            if madeira_get_present_count() >= launchPresent + 3 {
                showGameView(reason: "present")
            } else if winios_surface_present_count() > launchSurface {
                showGameView(reason: "surface")
            } else if Date().timeIntervalSince(launchStarted) > 30 {
                launchSlow = true
                if !launchVerySlow && Date().timeIntervalSince(launchStarted) > 600 {
                    launchVerySlow = true
                    LogStore.shared.log("[launch] nothing drawn for 10 minutes; the starting screen says to close BCD and start again")
                }
            }
        }
        if wine_process_is_running() != 0 {
            sawProcess = true
            if sessionMessage == "Starting…" { sessionMessage = "" }
            watchProgramEnd()
            watchDockGameEnd()
            watchNoInputHint()
            watchWindowedHint()
            watchOpenURL()
            watchDesktopExits()
            watchDesktopClose()
            watchForceEnd()   // round 707 (G1-S15): the last watch, so the older watches keep their places
        } else if sawProcess && wineserver_is_running() == 0 { finish() }
        // The first frame gives Aspect and Fill height the drawable's shape.
        if current != nil, !laidOutAfterFirstPresent, madeira_get_present_count() != MetalBackedView.presentCountAtLaunch {
            laidOutAfterFirstPresent = true
            MetalBackedView.refreshDisplayMode(reason: "first-present")
        }
    }
    /// madeira-bcd (round 577, GTA IV freeze): the program the app launched ended on a thread other than the engine's
    /// boot thread, so the engine never reports the end and the last frame would stay for good (the session ends when
    /// __wine_main returns, WineProcessBridge.m "Session end"). The library leaves it when none of the program's own
    /// processes is left (SessionEndRules). Only a session the engine already knows is over and cannot end by itself:
    /// a program that is running, or ended on the boot thread (the normal path), is never touched here.
    /// Round 624 (agent B S1b, Animal Well 4S7NA9/RK9NPZ/37F86Z "black screen with sound, can't control anything"): one log line when the game has
    /// been presenting for 45 s and nothing can drive it: no pad, keyboard or mouse is connected and no touch control is on. Log only: the touches
    /// still move the mouse, so the line says nothing about games that work that way (76 of 177 logs of 2026-10-29 had no touch control on).
    private var noInputHintFor: UUID?
    private func watchNoInputHint() {
        guard !launching, let id = current, noInputHintFor != id, Date().timeIntervalSince(launchStarted) > 45,
              madeira_get_present_count() > launchPresent + 60 else { return }
        noInputHintFor = id
        let touch = TouchControlsModel.shared
        let pads = GCController.controllers().count, keyboard = GCKeyboard.coalesced != nil, mice = GCMouse.mice().count
        guard pads == 0, !keyboard, mice == 0, touch.controls.isEmpty else { return }
        LogStore.shared.log("[touch] hint: game presenting \(Int(Date().timeIntervalSince(launchStarted))) s with no input device "
                            + "(pads=0 keyboard=0 mice=0 touch-controls=0 visible=\(touch.visible ? 1 : 0))")
        // Round 625 (owner's item 18): the same, on screen for 6 s, when the player has not touched the game either (a game played by
        // touch as a mouse gets no text once a finger was down) and nothing else is on the session line. env.MADEIRA_NO_INPUT_HINT = 0: log only.
        guard MetalBackedView.touchesSinceLaunch == 0, sessionMessage.isEmpty, MadeiraConfig.flag("MADEIRA_NO_INPUT_HINT") else { return }
        let words = Self.noInputWords
        sessionMessage = words
        LogStore.shared.log("[touch] hint: shown on screen (no touch on the game yet)")
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in
            if self?.sessionMessage == words { self?.sessionMessage = "" }
        }
    }
    /// Round 625 (owner's item 18): the session line of watchNoInputHint.
    static let noInputWords = "No controller or touch controls are on. Open the menu and turn on Touch controls."

    /// Round 625 (the owner's item 29; Discord cluster W: Fallout 4, Resident Evil 7, Metro Exodus, Dying Light): in a Windows desktop
    /// session, a game whose display mode is "Windowed" gets a window with a title bar, and when that window is larger than BCD's screen
    /// part of the picture is off it. Once the game has drawn and its swapchain window has stayed so for 5 s (a start often passes
    /// through such a window for a moment), the log says so once, and the session line says for 8 s what to choose in the game
    /// (winios_windowed_too_big, Winios.m). env.MADEIRA_WINDOWED_HINT = 0: the log line only. Text only; no setting changes.
    private var windowedHintFor: UUID?
    private var windowedSince: Date?
    private func watchWindowedHint() {
        guard !launching, let id = current, windowedHintFor != id, madeira_get_present_count() > launchPresent + 60 else { return }
        var w: Int32 = 0, h: Int32 = 0, screenW: Int32 = 0, screenH: Int32 = 0
        guard winios_windowed_too_big(&w, &h, &screenW, &screenH) != 0 else { windowedSince = nil; return }
        guard let since = windowedSince else { windowedSince = Date(); return }
        guard Date().timeIntervalSince(since) >= 5, sessionMessage.isEmpty else { return }
        windowedHintFor = id
        LogStore.shared.log("[window] hint: the game's swapchain window is \(w)x\(h) with a title bar, larger than the \(screenW)x\(screenH) screen")
        guard MadeiraConfig.flag("MADEIRA_WINDOWED_HINT") else { return }
        let words = Self.windowedWords(width: Int(screenW), height: Int(screenH))
        sessionMessage = words
        LogStore.shared.log("[window] hint: shown on screen")
        DispatchQueue.main.asyncAfter(deadline: .now() + 8) { [weak self] in
            if self?.sessionMessage == words { self?.sessionMessage = "" }
        }
    }
    /// Round 625 (the owner's item 23; Satisfactory's Epic sign-in SAZFJQ/TPDQQ3, BeamNG's crash page, the Steam client's links): a
    /// Windows program asked to open a web page, and BCD's winebrowser.exe left the address in drive_c/ProgramData/BCD/OpenURL
    /// (BCDOpenURL). While the app is in front, each request is taken (the file deleted), checked again and put to the player: Open
    /// (inside BCD, so the game keeps running), Open in Safari, Copy link or Not now. One question at a time, at most three a minute; a
    /// request past that, one that is not a web page, or any with env.MADEIRA_OPEN_URL = 0 is left with a log line. Nothing opens
    /// without a tap; the log names the host only (the rest of an address can carry a sign-in code).
    private var openURLGate = BCDOpenURL.Gate()
    private func watchOpenURL() {
        guard UIApplication.shared.applicationState == .active else { return }
        let folder = Self.drive.appendingPathComponent(BCDOpenURL.folder, isDirectory: true)
        for file in BCDOpenURL.requests(in: folder) {
            let text = BCDOpenURL.read(file) ?? ""
            try? FileManager.default.removeItem(at: file)
            guard let url = BCDOpenURL.page(text) else {
                LogStore.shared.log("[open-url] a request that is not a web page was left (\(text.utf8.count) bytes)")
                continue
            }
            let host = url.host ?? "?"
            guard MadeiraConfig.flag("MADEIRA_OPEN_URL") else {
                LogStore.shared.log("[open-url] a page on \(host) was left: env.MADEIRA_OPEN_URL = 0")
                continue
            }
            guard openURLGate.admit(now: Date()) else {
                LogStore.shared.log("[open-url] a page on \(host) was left: one question at a time, at most \(BCDOpenURL.perMinute) a minute")
                continue
            }
            askOpenURL(url, game: activeEntry?.title ?? "The game")
        }
    }

    private func askOpenURL(_ url: URL, game: String) {
        let host = url.host ?? "?"
        let finish: (String) -> Void = { [weak self] what in
            self?.openURLGate.answered()
            LogStore.shared.log("[open-url] \(game): a page on \(host) -> \(what)")
        }
        guard let top = Self.topController() else { finish("not asked (no screen to ask on)"); return }
        let alert = UIAlertController(title: BCDOpenURL.title, message: BCDOpenURL.message(game: game, url: url), preferredStyle: .alert)
        let open = UIAlertAction(title: "Open", style: .default) { _ in
            finish("opened inside BCD")
            if let over = Self.topController() { over.present(SFSafariViewController(url: url), animated: true) }
            else { UIApplication.shared.open(url) }
        }
        alert.addAction(open)
        alert.addAction(UIAlertAction(title: "Open in Safari", style: .default) { _ in
            finish("opened in Safari")
            UIApplication.shared.open(url)
        })
        alert.addAction(UIAlertAction(title: "Copy link", style: .default) { _ in
            finish("copied")
            UIPasteboard.general.string = url.absoluteString
        })
        alert.addAction(UIAlertAction(title: "Not now", style: .cancel) { _ in finish("not now") })
        alert.preferredAction = open
        LogStore.shared.log("[open-url] \(game) asks to open a page on \(host); asking the player")
        top.present(alert, animated: true)
    }

    /// Round 625: requests an earlier session left behind (the app was closed while one was waiting) are deleted at a start.
    private static func clearOpenURLRequests() {
        let folder = drive.appendingPathComponent(BCDOpenURL.folder, isDirectory: true)
        for file in BCDOpenURL.requests(in: folder) { try? FileManager.default.removeItem(at: file) }
    }

    /// The view controller a question goes on: the front scene's key window's, past what it already presents.
    private static func topController() -> UIViewController? {
        let scenes = UIApplication.shared.bcdAppScenes
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        var top = scene?.keyWindow?.rootViewController
        while let presented = top?.presentedViewController, !presented.isBeingDismissed { top = presented }
        return top
    }

    /// Round 625 (the owner's item 29): the session line of watchWindowedHint.
    static func windowedWords(width: Int, height: Int) -> String {
        "The window is larger than the screen. In the game's display settings choose Fullscreen or Borderless, \(width)x\(height)."
    }

    /// madeira-bcd (round 624, agent D2 S3 and S7; Geometry Dash VDFZHN, Steam with Rockstar's launcher RX4AK5): a Windows desktop session
    /// only. The programs that ended since the last look (the engine's table, process_ios.c): a [desktop-exit] line for one that ended
    /// at once with an error, and the session line once per program that asked for OpenGL and ended (DesktopExitRules.needsOpenGL);
    /// the first image the JIT pool refuses in the session: the session line once. Text and log only; nothing of the session changes.
    private func watchDesktopExits() {
        guard let after = desktopEndsAfter, activeEntry?.desktop == true else { return }
        var text = [CChar](repeating: 0, count: 8192)
        let next = madeira_child_ends_since(after, &text, Int32(text.count))
        if next != after {
            desktopEndsAfter = next
            let ends = DesktopExitRules.parse(String(decoding: text.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self))
            for end in ends {
                if desktopExitLines < DesktopExitRules.maxLines, let line = DesktopExitRules.logLine(end) {
                    desktopExitLines += 1
                    LogStore.shared.log(line)
                }
                if DesktopExitRules.needsOpenGL(end), desktopNamed.insert(end.fileName.lowercased()).inserted {
                    desktopNotices.append(DesktopExitRules.openGLWords(end.fileName))
                }
                // night round 2026-11-11 (A4 S2; BPR8JP, BWGQE7, N1455G, YMDKBS: RDR2 started from the desktop failed with the 28 GB reserve): the
                // desktop does not read a program's list row (only a library game or a Dock start does), so a program with a row that ended
                // at once with an error is told how to get its settings. Text and one log line; the program and the desktop are untouched.
                if !end.helper, DesktopExitRules.logLine(end) != nil,
                   let rec = GameRecommendations.match(windowsPath: end.path, steamAppID: nil, fileExists: GameRecommendations.driveFileExists),
                   rec.id != GameRecommendations.standardID, desktopRecsNamed.insert(rec.id).inserted {
                    LogStore.shared.log("[desktop-exit] exe=\(end.fileName) recs=\(rec.id) v\(rec.version) notice=library")
                    desktopNotices.append(DesktopExitRules.recommendedWords(rec.title))
                }
                // night round 2026-11-11 (A4 S1): Start > Shut Down's wineboot ended (the watch below ends the session)
                if DesktopExitRules.isShutdown(end), desktopShutdownAt == nil, MadeiraConfig.flag("MADEIRA_DESKTOP_CLOSE") {
                    desktopShutdownAt = Date()
                    LogStore.shared.log("[desktop-close] Start > Shut Down: wineboot ended with 0")
                }
            }
        }
        let refusals = madeira_jit_pool_refusals()
        if !desktopPoolNoticed, refusals > desktopPoolBase {
            desktopPoolNoticed = true
            LogStore.shared.log("[desktop-exit] pool-exhausted=1 refusals=\(refusals - desktopPoolBase) notice=pool")
            desktopNotices.append(DesktopExitRules.poolWords)
        }
        // one notice at a time, never over another message on the session line
        guard !desktopNotices.isEmpty, sessionMessage.isEmpty else { return }
        let words = desktopNotices.removeFirst()
        sessionMessage = words
        DispatchQueue.main.asyncAfter(deadline: .now() + DesktopExitRules.noticeSeconds) { [weak self] in
            if self?.sessionMessage == words { self?.sessionMessage = "" }
        }
    }

    /// Night round 2026-11-11 (A4 S1; 1MQV99, DR1MW9, C7DQPR and 9 more Windows desktop logs; 19 of the 85 desktop logs of the archive have a
    /// Shut Down): a Windows desktop session cannot be left from inside. BCD's Close posts Alt+F4 into a desktop that has no window to close,
    /// and Start > Shut Down runs wineboot --end-session --shutdown, which ends with 0 and kills nothing; the desktop's explorer and services
    /// never exit, so nothing ended the session and the player swiped BCD away. Once the player has pressed Close or wineboot has ended,
    /// DesktopExitRules.closeVerdict decides (nothing of the player's runs, or a second Close, or 8 s after Shut Down) and the session ends
    /// as BCD Dock's quit does (wine_session_desktop_closed: status 0, no error box). A desktop session only (a library or Dock session never
    /// gets here); env.MADEIRA_DESKTOP_CLOSE = 0 brings back the old behaviour (nothing ends it).
    private func watchDesktopClose() {
        guard activeEntry?.desktop == true, !desktopCloseRunning, desktopAskedAt != nil || desktopShutdownAt != nil, !BCDDuoFeatures.active,
              MadeiraConfig.flag("MADEIRA_DESKTOP_CLOSE") else { return }
        var names = [CChar](repeating: 0, count: 160)
        let programs = Int(madeira_live_user_processes(&names, Int32(names.count)))
        let listed = String(decoding: names.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
        let sinceAsk = desktopAskedAt.map { -$0.timeIntervalSinceNow }
        let sinceShutdown = desktopShutdownAt.map { -$0.timeIntervalSinceNow }
        switch DesktopExitRules.closeVerdict(asks: desktopAsks, sinceAsk: sinceAsk, sinceShutdown: sinceShutdown, programs: programs) {
        case .end:
            desktopCloseRunning = true
            LogStore.shared.log("[desktop-close] ending the session: closes=\(desktopAsks) shutdown=\(desktopShutdownAt != nil ? 1 : 0) programs=\(programs)"
                                + (programs > 0 ? " (\(listed))" : ""))
            sessionMessage = DesktopExitRules.closingWords
            DispatchQueue.global(qos: .userInitiated).async { _ = wine_session_desktop_closed() }
        case .wait:
            // the first Close found a program of the player's still running (Alt+F4 went to it first)
            guard !desktopProgramNoted, desktopShutdownAt == nil, desktopAsks == 1, programs > 0,
                  let since = sinceAsk, since >= DesktopExitRules.closeSeconds else { return }
            desktopProgramNoted = true
            LogStore.shared.log("[desktop-close] a program is still open (\(listed)); Close again ends the desktop")
            let words = DesktopExitRules.programOpenWords
            sessionMessage = words
            DispatchQueue.main.asyncAfter(deadline: .now() + DesktopExitRules.noticeSeconds) { [weak self] in
                if self?.sessionMessage == words { self?.sessionMessage = "" }
            }
        }
    }

    private func watchProgramEnd() {
        guard endedByWatch == nil else { return }
        var code: Int32 = 0
        var seconds = 0.0
        guard wine_launched_exit_stuck(&code, &seconds) != 0 else { return }
        let dock = DockStartScreen.shared.active
        var names = [CChar](repeating: 0, count: 256)
        let running = Int(madeira_live_user_processes(&names, Int32(names.count)))
        switch SessionEndRules.verdict(secondsSinceExit: seconds, userProcesses: running, dockSession: dock) {
        case .wait:
            if dock, endWatchNote != "dock" {
                endWatchNote = "dock"
                LogStore.shared.log("[session-end] main program exited code=\(code); a BCD Dock session is left as it is")
            }
        case .keep(let count):
            let note = "keep \(count)"
            if endWatchNote != note {
                endWatchNote = note
                let list = String(decoding: names.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
                LogStore.shared.log("[session-end] main program exited code=\(code); \(count) process(es) of its own still run (\(list)); the session goes on")
            }
        case .leave:
            endedByWatch = code
            LogStore.shared.log("[session-end] main program exited code=\(code); no game process left; returning")
            // The engine's own end work: it joins the wineserver thread, which is not for the main queue.
            DispatchQueue.global(qos: .userInitiated).async { wine_session_abandon() }
        }
    }
    /// madeira-bcd (round 707, G1-S15; Hollow Knight DEQCHZ: Unity's Mono waits for a thread at shutdown and the game never ends; 31 of 330
    /// archive logs with a close request show no return to the library a minute later): the player asked to close and the session is
    /// still up 45 s later. The session line says what to do and the menu's quit row becomes "End the game now" (endGameNow). Only a
    /// game that is showing: not the Windows desktop (watchDesktopClose ends it its own way), not a start under way. Nothing here
    /// ends anything; a game that closes meanwhile goes through finish() as always.
    private func watchForceEnd() {
        guard let asked = quitRequestedAt, SessionForceEnd.applies(desktop: activeEntry?.desktop == true, launching: launching) else { return }
        let sinceClose = -asked.timeIntervalSinceNow
        let phase = SessionForceEnd.phase(sinceClose: sinceClose, sinceEnd: forceEndAskedAt.map { -$0.timeIntervalSinceNow }, sessionUp: true)
        guard phase != forceEnd else { return }
        forceEnd = phase
        switch phase {
        case .offered:
            LogStore.shared.log("[force-end] the game is still up \(Int(sinceClose)) s after Close; End the game now is offered")
            sessionMessage = SessionForceEnd.offerWords
        case .stuck:
            LogStore.shared.log("[force-end] the session is still up \(Int(SessionForceEnd.recoverAfter)) s after the player ended the game; only closing BCD is left", level: .error)
            sessionMessage = SessionForceEnd.stuckWords
        case .none, .ending:
            break
        }
    }

    /// The player chose "End the game now" (the menu's quit row, offered by watchForceEnd). It ends the session the way the Dock's game-end watch does
    /// once nothing of the game is left (wine_session_dock_game_quit: the engine's end work runs, the status is the player's quit and not a crash,
    /// so no error box and auto-tune reads a quit): the wineserver stops, poll() then finds the session over and finish() returns to the library,
    /// which also clears the open-session marker (BCDSessionRecorder.sessionEnded), so the next start is no crash question. If the session is still
    /// up 10 s later, watchForceEnd says so. Nothing is killed from here.
    func endGameNow() {
        guard current != nil, forceEnd == .offered, let asked = quitRequestedAt else { return }
        var names = [CChar](repeating: 0, count: 256)
        let running = Int(madeira_live_user_processes(&names, Int32(names.count)))
        let list = String(decoding: names.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
        LogStore.shared.log(SessionForceEnd.logLine(secondsAfterClose: Int(-asked.timeIntervalSinceNow), running: running, names: list))
        forceEndAskedAt = Date()
        forceEnd = .ending
        sessionMessage = SessionForceEnd.endingWords
        menu = false
        DispatchQueue.global(qos: .userInitiated).async {
            let ended = wine_session_dock_game_quit(0)
            LogStore.shared.log("[force-end] the engine's end work " + (ended == 1 ? "ran" : "had nothing to do (the session was already over)"))
        }
    }

    /// madeira-bcd (round 579, BCD Dock: the game died and the session stayed open): a Dock session's initial program is
    /// Wine's desktop, which never ends by itself on iOS, so a game that crashed left its dead desktop on the screen for
    /// good (Dying Light 32FEAT, The Binding of Isaac VV5NHZ). Only a Dock session, only after the game was seen
    /// to run, and only when DockGameEndRules says it is over: the game's last process ended with an error status
    /// (c0000005 ...), nothing of it runs, the grace time has passed and the host finished. The session then ends as any
    /// other does: finish() shows the library with the exit report (the game's status) and hands the status to
    /// auto-tune. Off: env.MADEIRA_DOCK_GAME_END = 0; env.MADEIRA_DOCK_GAME_END_GRACE = seconds (default 10).
    private func watchDockGameEnd() {
        guard !endedByDockGame, DockStartScreen.shared.active, MadeiraConfig.flag("MADEIRA_DOCK_GAME_END") else { return }
        var text = [CChar](repeating: 0, count: 32768)
        guard madeira_child_report(&text, Int32(text.count)) > 0 else { return }
        let table = DockGameEndRules.parse(String(decoding: text.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self))
        // madeira-bcd (round 624, Cuphead PDKQP7 "Close game bug"; JW6GEB, J1QBHE): once the player has asked to close (requestQuit),
        // a game that ended with any status ends the session too, after the shortest grace, when the host finished and nothing of the
        // game is left; before, only an error status did, and Close posted Alt+F4 into the empty desktop for good.
        let asked = quitRequested
        let grace = asked ? DockGameEndRules.graceRange.lowerBound
                          : DockGameEndRules.grace(MadeiraConfig.get("env.MADEIRA_DOCK_GAME_END_GRACE"))
        // Round 625 (N-S18): frames reached the screen in this session (the starting screen's own test); with
        // env.MADEIRA_DOCK_SHORT_EXIT_END = 0 the session is treated as rendered, so a short clean exit is left as before.
        let drewFrames = madeira_get_present_count() >= launchPresent + 3
        let rendered = !MadeiraConfig.flag("MADEIRA_DOCK_SHORT_EXIT_END") || drewFrames
        let closeRenderedCleanExit = drewFrames && MadeiraConfig.flag("MADEIRA_DOCK_END_AFTER_CLEAN_EXIT", fallback: false)
        let verdict = DockGameEndRules.verdict(table, places: .standard, grace: grace, anyStatus: asked, rendered: rendered,
                                               closeRenderedCleanExit: closeRenderedCleanExit) {
            let report = MainActor.assumeIsolated { MadeiraDock.pollReport() }
            return DockHostState(gameRan: report.fields["launch-game-running"] == "1",
                                 gameOver: report.fields["launch-game-ended"] == "1", finished: report.result != nil,
                                 finishedCleanly: report.result == 0)
        }
        switch verdict {
        case .none:
            watchDockFailedLaunch(table)
        case .wait(let status, let file, let why):
            let note = "\(file) \(status) \(why)"
            if dockEndNote != note {
                dockEndNote = note
                LogStore.shared.log("[dock-game-end] \(file) ended with status 0x\(String(status, radix: 16)); the session goes on for now (\(why))")
            }
            watchDockFailedLaunch(table)
        case .end(let status, let file, let lived):
            endedByDockGame = true
            if !asked && !DockGameEndRules.isCrash(status) {
                // Round 625 (N-S18): it closed by itself with 0 before any picture (its own error box, then exit): the session ends
                // with the reason in words; the status is not made a crash status, and auto-tune reads the start as failed (exited early).
                // Night round 2026-11-11 (G2 S11, T2 S-IS1): the same for any other status that is not an error status (exit code 1 after a crash
                // handler's dump, Black Mesa 8V90T6; an odd code of the game's own, Isaac CMXRG6).
                LogStore.shared.log("[dock-game-end] \(file) ended with status 0x\(String(status, radix: 16)) after \(Int(lived)) s, no picture was drawn, the host finished and nothing of the game runs: ending the session")
                endedByDockShortExit = DockGameEndRules.shortExitWords(file: file, lived: lived, status: status)   // night round 2026-11-11: any status, not only 0
                DispatchQueue.global(qos: .userInitiated).async { _ = wine_session_dock_game_left(Int32(bitPattern: status)) }
                return
            }
            LogStore.shared.log("[dock-game-end] \(file) ended with status 0x\(String(status, radix: 16)) after \(Int(lived)) s, the host finished and nothing of the game runs\(asked ? " (the player had asked to close)" : ""): ending the session")
            if DockGameEndRules.isCrash(status) {
                DispatchQueue.global(qos: .userInitiated).async { _ = wine_session_dock_game_ended(Int32(bitPattern: status)) }
            } else {
                // round 624: a quit after the player's Close, not a crash: the status is not made the session's crash status
                // (no error box, and auto-tune reads the end as the player's quit).
                DispatchQueue.global(qos: .userInitiated).async { _ = wine_session_dock_game_quit(Int32(bitPattern: status)) }
            }
        case .cleanExitAfterHostCrash(let file, let lived):
            endedByDockGame = true
            LogStore.shared.log("[dock-clean-end] \(file) quit normally after \(Int(lived)) s and the Dock host crashed during shutdown. Ending the session.")
            DispatchQueue.global(qos: .userInitiated).async { _ = wine_session_dock_game_quit(0) }
        case .renderedCleanExit(let file, let lived):
            endedByDockGame = true
            LogStore.shared.log("[dock-clean-end] \(file) quit normally after \(Int(lived)) s and the Dock host finished. Ending the session.")
            DispatchQueue.global(qos: .userInitiated).async { _ = wine_session_dock_game_quit(0) }
        }
    }
    /// madeira-bcd (round 580, BCD Dock: the launch failed and no game ran): the host finished with a failure and Valve's
    /// client never ran the game (Spec Ops: The Line and Risen 2, Steam's per-account executable, `probe-result=49`), so no
    /// program of the game ever exists for watchDockGameEnd's rule above, and the session sat on its desktop until the user
    /// closed BCD (271 s in the longest log). When nothing of the game runs and the failure has stood for
    /// `DockGameEndRules.failedLaunchGrace` seconds, the session ends and the library shows the host's reason in words (the
    /// starting screen showed it already). Only a failed launch: a host that finished well, a game that ran, and a
    /// program of the game that runs are not touched. Off with env.MADEIRA_DOCK_GAME_END = 0 (the guard of the caller).
    private func watchDockFailedLaunch(_ table: DockProcessTable) {
        var words: String?
        let failed = DockGameEndRules.failedLaunch(table, places: .standard) {
            let report = MainActor.assumeIsolated { MadeiraDock.pollReport() }
            words = report.failure
            return DockGameEndRules.DockHostResult(result: report.result, gameRan: report.fields["launch-game-running"] == "1")
        }
        guard let failed, failed.blocked == nil else {
            dockFailedAt = nil
            if let failed, let why = failed.blocked {
                let note = "launch-failed \(failed.result) \(why)"
                if dockEndNote != note {
                    dockEndNote = note
                    LogStore.shared.log("[dock-game-end] the host reported the launch failed (code \(failed.result)); the session goes on for now (\(why))")
                }
            }
            return
        }
        let since = dockFailedAt ?? Date()
        if dockFailedAt == nil {
            dockFailedAt = since
            LogStore.shared.log("[dock-game-end] the host reported the launch failed (code \(failed.result)) and no game process runs; the session ends in \(Int(DockGameEndRules.failedLaunchGrace)) s unless one starts")
        }
        guard Date().timeIntervalSince(since) >= DockGameEndRules.failedLaunchGrace else { return }
        endedByDockGame = true
        endedByDockFailure = words ?? "BCD Dock ended before any game window showed up (code \(failed.result)). Export the diagnostic log to see why."
        LogStore.shared.log("[dock-game-end] the host reported the launch failed (code \(failed.result)) and no game process ran: ending the session")
        // The engine's end work records the number as the session's exit status (auto-tune reads a failed session from it).
        DispatchQueue.global(qos: .userInitiated).async { _ = wine_session_dock_game_ended(Int32(failed.result)) }
    }
    /// `reason`: what stopped the launch, when the caller knows (the JIT pool's failure).
    /// `offerJIT`: the launch failed because no debugger is attached, so the alert
    /// offers Enable JIT instead of only reporting.
    func launchFailed(_ reason: String? = nil, offerJIT: Bool = false) {
        guard current != nil && !sawProcess else { return }
        finish()
        if offerJIT, let reason { jitNotice = reason }
        else { error = reason ?? "The game did not start. Look in the diagnostic log, and make sure JIT is on." }
    }
    /// Both flags change in one transaction without animation: the animated
    /// removal of a scrolling view with live content could leave the starting
    /// screen up (and unresponsive) while the game was already presenting.
    func showGameView(reason: String = "button") {
        if launching && !launchDismissLogged {
            launchDismissLogged = true
            fputs("[launch-view] dismissed reason=\(reason) logs=\(launchLogs ? 1 : 0)\n", stderr)
        }
        LogStore.shared.setDisplayActive(liveLogs)
        var transaction = Transaction(); transaction.disablesAnimations = true
        withTransaction(transaction) { launchLogs = false; launching = false }
    }
    func toggleLaunchLogs() {
        launchLogs.toggle()
        LogStore.shared.setDisplayActive(launching ? launchLogs : liveLogs)
        fputs("[startup-log] visible=\(launchLogs ? 1 : 0)\n", stderr)
    }

    /// Hand the session's mode to the pad sampler. In keyboard-and-mouse mode the
    /// bindings follow the touch layout on screen, so they are rebuilt when the
    /// controls change (TouchControlsModel.controls, observed below).
    func applyControllerMode() {
        guard GamepadInput.keyboardMouseAvailable else { return }
        if current != nil, controllerMode == "keys" {
            GamepadInput.shared.setKeyboardMouse(PadBindings.build(controls: TouchControlsModel.shared.controls, binds: controllerBinds, mouseVertical: padMouseVertical))
            if controlsSink == nil {
                controlsSink = TouchControlsModel.shared.$controls.sink { [weak self] controls in
                    guard let self, self.controllerMode == "keys", self.current != nil else { return }
                    GamepadInput.shared.setKeyboardMouse(PadBindings.build(controls: controls, binds: self.controllerBinds, mouseVertical: self.padMouseVertical))
                }
            }
        } else {
            controlsSink = nil
            GamepadInput.shared.setKeyboardMouse(nil)
        }
    }
    private var controlsSink: AnyCancellable?

    func setFPS(_ mode: Int) {
        fpsMode = mode
        ThermalPacing.shared.userChose()
        let applied = ProMotionIntent.supportedMode(mode)
        madeira_set_vsync_locked(applied)
        ProMotionIntent.apply(mode: applied)
        saveCurrentProfile()
    }
    func showMenu() {
        if BCDDuoFeatures.active { LogStore.shared.log("[session-menu] requested home=\(desktopHome) current=\(current != nil)") }
        LibraryKeyboard.hide()
        LibraryController.shared.configure(enabled: true, ownsInput: true)
        menu = true
    }
    func requestQuit() {
        if BCDDuoFeatures.active { guard current != nil else { return } }
        if BCDDuoFeatures.active, activeEntry?.desktop == true {
            guard !quitRequested, !launching else { return }
            quitRequested = true
            BCDPauseLive.resume()
            LibraryKeyboard.hide()
            sessionMessage = "Closing Windows…"
            menu = false
            let session = current
            DispatchQueue.global(qos: .userInitiated).async {
                let result = wine_session_quit_desktop()
                if result <= 0 {
                    DispatchQueue.main.async { [weak self] in
                        guard let self, self.current == session else { return }
                        if result == 0 {
                            self.quitRequested = false
                            self.sessionMessage = "Windows is not ready to close. Try again once startup finishes."
                            return
                        }
                        self.desktopCloseError = "Windows could not finish closing. Restart BCD to recover."
                        self.sessionMessage = self.desktopCloseError ?? ""
                    }
                }
            }
            return
        }
        BCDPauseLive.resume()   // madeira-bcd (round 604): a paused game could not answer Alt+F4; nothing when it is not paused
        LibraryKeyboard.hide()
        quitRequested = true
        if quitRequestedAt == nil { quitRequestedAt = Date() }   // round 707: the first Close starts the 45 s (watchForceEnd)
        // Ask the application to close (Alt+F4) through the normal input queue,
        // so it can save; the surface stays up until the native session ends.
        winios_post_key(0x12, 1); winios_post_key(0x73, 1)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) {
            winios_post_key(0x73, 0); winios_post_key(0x12, 0)
        }
        // night round 2026-11-11 (A4 S1): on the Windows desktop Close ends the session (watchDesktopClose); the words say so
        if activeEntry?.desktop == true, MadeiraConfig.flag("MADEIRA_DESKTOP_CLOSE") {
            desktopAsks += 1; desktopAskedAt = Date()
            LogStore.shared.log("[desktop-close] Close pressed (\(desktopAsks))")
            sessionMessage = DesktopExitRules.closingWords
        } else {
            sessionMessage = "The game was asked to close. Confirm in the game if it asks."
        }
        menu = false
        fputs("[frontend] graceful close requested\n", stderr)
    }
    func saveCurrentProfile() {
        let controls = TouchControlsModel.shared
        if let id = current, var entry = entries.first(where: { $0.id == id }) {
            let controlsChanged = entry.controls != nil || controls.controls != savedControls || controls.layoutID != savedLayout
            if controlsChanged {
                entry.controls = controls.controls
                if ControlPresetsModel.enabled { entry.controlLayout = controls.layoutID }
            }
            entry.touchControls = controls.visible
            entry.fpsMode = fpsMode; entry.performance = performance
            entry.overlayFields = overlayFields
            BCDHUDState.shared.save(into: &entry)   // madeira-bcd: the HUD is kept with the entry once the player has changed it
            entry.controlOpacity = opacity; entry.controlSize = controls.sizeScale
            if GamepadInput.keyboardMouseAvailable { entry.controllerMode = controllerMode }
            if GamepadInput.keyboardMouseAvailable { entry.controllerBinds = controllerBinds.isEmpty ? nil : controllerBinds }
            if GamepadInput.keyboardMouseAvailable { entry.padMouseVertical = padMouseVertical == 1 ? nil : padMouseVertical }
            // The in-game Aspect & scaling choice sticks to the game. MADEIRA_SESSION_TOOLS=0
            // hides that picker and leaves the stored choice alone.
            if MadeiraConfig.flag("MADEIRA_SESSION_TOOLS") { entry.display = displayMode.rawValue }
            save(entry)
        }
    }
    /// madeira-bcd (round 579): reads the log on a utility queue and, if the game said Steam was missing, shows the hint in
    /// place of the generic report (or alone), unless something else has taken the alert meanwhile.
    private func sayNoSteam(replacing report: String?, local: Bool = false) {
        let log = LogStore.shared.logFileURL
        DispatchQueue.global(qos: .utility).async {
            guard SteamStartHint.logSaysNoSteam(log, local: local) else { return }
            DispatchQueue.main.async { [weak self] in
                guard let self, self.error == report else { return }
                if local {
                    // madeira-bcd (round 624, Mafia: Definitive Edition 49T3ST): a program added by hand, not a Steam start.
                    LogStore.shared.log("[steam-start] a program added by hand said it found no Steam and closed")
                    self.error = SteamStartHint.localText
                } else {
                    LogStore.shared.log("[steam-start] the game said it found no Steam and closed; it was started without BCD Dock")
                    self.error = SteamStartHint.text
                }
            }
        }
    }
    private func finish() {
        let returnHome = BCDDuoFeatures.active && quitRequested && activeEntry?.desktop == true
        BCDSessionRecorder.sessionEnded()   // madeira-bcd: the [session] summary line, and the open-session marker goes (BCDSessionRecorderLive.swift)
        BCDSteamDesktopLive.sessionEnded()   // madeira-bcd (branch steam-client, M1): a Steam for Windows session's last lines, and BCD's own Steam connection may come back; any other session, nothing
        // madeira-bcd: auto-tune reads this session's log afterwards (AutoTune.swift); off, nothing.
        if AutoTune.enabled { autoTuneSessionEnded() }
        // madeira-bcd (round 603): the session's times for "Find where it saves", and, with the game's switch on, its saves backed up (BCDSaveBackups/GameSaveAuto.swift).
        GameSaveAuto.sessionEnded(activeEntry, started: launchStarted)
        var report = sawProcess ? exitReport() : nil
        // Night round 2026-11-11 (G3 S11): a library entry that is a setup or language tool and closed at once with 0 and no picture says so.
        if report == nil, sawProcess, !quitRequested, let entry = activeEntry, entry.desktop != true, !DockStartScreen.shared.active {
            let program = entry.windowsPath.split(whereSeparator: { $0 == "\\" || $0 == "/" }).last.map(String.init) ?? ""
            if let words = SessionEndRules.setupToolWords(fileName: program, exitCode: Int32(wine_process_exit_code()),
                                                          seconds: Date().timeIntervalSince(launchStarted), presented: madeira_get_present_count() > launchPresent) {
                LogStore.shared.log("[session-end] \(program) is a setup or language tool that closed at once with 0; the player is told")
                report = words
            }
        }
        if let report { error = report }
        // madeira-bcd (round 579): a Steam game started without Dock that said it found no Steam: text only, read once from
        // the log after a short session that ended by itself (SteamStartHint). Every other session is not touched.
        // Round 624 (agent C S8, 49T3ST): a program added by hand (no Steam app, not the Windows desktop) gets its own words.
        let localProgram = activeEntry != nil && activeEntry?.steamAppID == nil && activeEntry?.desktop != true
        if sawProcess, SteamStartHint.applies(directSteamStart: activeEntry?.startsSteamGameDirectly == true,
                                              localProgram: localProgram,
                                              quitRequested: quitRequested,
                                              seconds: Date().timeIntervalSince(launchStarted)) {
            sayNoSteam(replacing: report, local: localProgram)
        }
        timer?.invalidate(); timer = nil
        saveCurrentProfile()
        controllerMode = nil
        controllerBinds = [:]
        padMouseVertical = 1
        let controls = TouchControlsModel.shared
        controls.editing = false; controls.selected = nil
        controls.controls = savedControls; controls.visible = savedVisible; controls.sizeScale = savedSize
        if ControlPresetsModel.enabled { controls.layoutID = savedLayout }
        quitRequestedAt = nil; forceEndAskedAt = nil; forceEnd = .none   // round 707 (G1-S15)
        current = nil; activeEntry = nil; menu = false; sessionMessage = ""
        desktopHome = false
        desktopEndsAfter = nil; desktopNotices = []; poolWait = nil
        displayMode = .fit
        LogStore.shared.setDisplayActive(true)
        launching = false; launchLogs = false; LibraryKeyboard.hide()
        DockStartScreen.shared.finish()
        LibraryController.shared.configure(enabled: true, ownsInput: true)
        MetalHostView.shared.isHidden = true
        ProMotionIntent.shared.setActive(false)
        SystemGestures.endSession()   // madeira-bcd: env.MADEIRA_PAD_SYSTEM_GESTURES; without it nothing to undo
        BCDOrientationLive.sessionEnded()   // madeira-bcd: the interface follows the device again; with no lock on, nothing to undo
        BCDFeelLive.sessionEnded()   // madeira-bcd (round 604): the menu's session settings are put back; the gate of Pause opens
        ThermalPacing.shared.end()
        if returnHome {
            NotificationCenter.default.post(name: Notification.Name("BCDDesktopDidQuit"), object: nil)
        }
        fputs("[frontend] returned to library\n", stderr)
    }
    /// madeira-bcd: what auto-tune needs from a session that ended (AutoTune.swift).
    private func autoTuneSessionEnded() {
        guard AutoTune.enabled else { return }
        var status: UInt32 = 0
        let crashed = wine_crash_exit_status(&status) != 0
        let now = madeira_get_present_count()
        AutoTune.sessionEnded(AutoTuneSessionEnd(sawProcess: sawProcess, quitRequested: quitRequested,
                                                 crashStatus: crashed ? status : nil,
                                                 presents: now >= launchPresent ? Int(now - launchPresent) : 0,
                                                 seconds: Date().timeIntervalSince(launchStarted)))
    }
}

// MARK: - Rules (session end)

/// madeira-bcd (round 577, GTA IV freeze): when the library leaves a session whose program has ended but whose engine never
/// reported it (LibraryModel.watchProgramEnd). Pure: what the engine says goes in, a verdict comes out
/// (tests/host/check-session-end.py).
enum SessionEndRules {
    /// Seconds the program must have been gone: the boot thread coming back by itself, a process it started a
    /// moment before it ended, its last log lines: all settle in less.
    static let grace = 4.0

    enum Verdict: Equatable {
        /// Nothing to do yet: inside the grace time, or a BCD Dock session (left as it is).
        case wait
        /// Processes the program started still run: the session goes on until they end.
        case keep(Int)
        /// Nothing of the program's own is left.
        case leave
    }

    /// `userProcesses`: the program's own processes that still run (not Wine's own, not helpers; a process the
    /// engine could not track counts). A BCD Dock session has its own start and end, and its processes are
    /// Valve's client's: never ended from here.
    static func verdict(secondsSinceExit: Double, userProcesses: Int, dockSession: Bool) -> Verdict {
        guard !dockSession, secondsSinceExit >= grace else { return .wait }
        return userProcesses > 0 ? .keep(userProcesses) : .leave
    }

    /// Night round 2026-11-11 (G3 S11; DOOM 3: BFG Edition DVXP0H and RATRZ0): a library entry whose program is a language chooser or a settings tool
    /// (DOOM 3's Qt language_setup.exe) closes by itself with 0 a few seconds after it starts and never draws a frame: the game was never started, and
    /// the session ended without a word. A program whose file name says language, config or settings, that ended with 0 within this many seconds with no
    /// picture, is named as such. (A plain setup.exe is not guessed at: the player may have started an installer on purpose.)
    static let setupToolSeconds = 15.0

    static func looksLikeSetupTool(_ fileName: String) -> Bool {
        let name = fileName.lowercased()
        return name.hasSuffix(".exe") && (name.contains("language") || name.contains("config") || name.contains("settings"))
    }

    static func setupToolWords(fileName: String, exitCode: Int32, seconds: Double, presented: Bool) -> String? {
        guard exitCode == 0, !presented, seconds >= 0, seconds <= setupToolSeconds, looksLikeSetupTool(fileName) else { return nil }
        return "\(fileName) closed by itself \(Int(seconds)) seconds after it started. It looks like a setup or language tool, not the game. "
            + "Add the game's own program from the same folder (Add a game) and start that one."
    }

    /// What the user reads: a plain exit code, in a few words (an NTSTATUS error has its own report). Nil for 0.
    static func message(exitCode: Int32) -> String? {
        guard exitCode != 0 else { return nil }
        let shown = exitCode > 0 && exitCode < 65536 ? String(exitCode) : "0x" + String(UInt32(bitPattern: exitCode), radix: 16, uppercase: true)
        return "The game closed (exit code \(shown)). If it keeps happening, open its page and send its log."
    }
}

/// Night round 2026-11-11 (A5 S1; Fallout 3 GOTY K2J61G and YBZ3HX: a player's config held `FalloutLauncher.exe=Fallout3.exe` as a line of its own, with no key,
/// and an `env.MADEIRA_SPAWN_SWAP` with nothing after it): a line that is not a setting is read as one by the config parser (the key is the program's name)
/// and does nothing, and the log never said so. Log only: one sentence for each such line; the config is exported exactly as before.
enum GameConfigNotes {
    /// `pairs`: the game's config as the parser read it. A key that ends in .exe is a program pair written without its key; an empty program swap is a
    /// key with no value.
    static func notes(_ pairs: [String: String]) -> [String] {
        var out: [String] = []
        for key in pairs.keys.sorted() {
            let value = pairs[key] ?? ""
            if key.lowercased().hasSuffix(".exe") {
                out.append("\"\(key)=\(value)\" is a line without a key; a program swap is written env.MADEIRA_SPAWN_SWAP = \(key)=\(value) "
                           + "(and it only changes a program that another program starts, not the one BCD starts first)")
            } else if key == "env.MADEIRA_SPAWN_SWAP", value.trimmingCharacters(in: .whitespaces).isEmpty {
                out.append("env.MADEIRA_SPAWN_SWAP has no value; write it as env.MADEIRA_SPAWN_SWAP = launcher.exe=game.exe")
            } else if value.range(of: #"^(?:[+-]?[0-9]+|0[xX][0-9a-fA-F]+)[ \t]+.*\benv\.(?:MADEIRA|BCD)_[A-Z0-9_]+[ \t]*="#,
                                  options: .regularExpression) != nil {
                out.append("The value for \(key) appears to contain another setting. Put each setting on its own line.")
            }
        }
        return out
    }
}

/// madeira-bcd (round 624, agent D2 S3 and S7): why a program started on the Windows desktop ended at once, and when the desktop ran
/// out of room. Desktop sessions are never auto-tuned, so nothing said either. Geometry Dash (Steam 322170, VDFZHN, build 623) was
/// started six times from the desktop: each time it asked BCD's OpenGL stub table for a pixel format, got none and ended with code 1
/// about 2 s later, without a window. Steam with Rockstar's launcher (RX4AK5) filled the JIT pool, and the launcher's next libraries
/// could not load. The engine keeps each ended process with its status, how long it lived and whether it made a real OpenGL call
/// (process_ios.c, madeira_child_ends_since); these rules read that text. Pure (tests/host/check-desktop-exit.py);
/// LibraryModel.watchDesktopExits logs and shows what they say, in Windows desktop sessions only.
enum DesktopExitRules {
    struct End: Equatable {
        var number: UInt32
        var status: UInt32
        var lived: Double
        /// The process made a real call into the OpenGL stub table (loading opengl32.dll alone does not count).
        var openGL: Bool
        /// A crash reporter or other helper by the engine's file-name rule.
        var helper: Bool
        var path: String

        /// The program's file name as it was started, the case kept (for the words); never the folder.
        var fileName: String {
            let name = path.split(whereSeparator: { $0 == "\\" || $0 == "/" }).last.map(String.init) ?? path
            return name.isEmpty ? "?" : name
        }
    }

    /// A program that ended within this many seconds ended at once (an error box it showed first counts in it).
    static let quickSeconds = 60.0
    /// At most this many [desktop-exit] lines a session.
    static let maxLines = 32
    /// Seconds a notice stays on the session line.
    static let noticeSeconds = 12.0

    /// The engine's text: one line per end, tab separated, the path last. A line this reader does not know is skipped.
    static func parse(_ text: String) -> [End] {
        text.split(separator: "\n", omittingEmptySubsequences: true).compactMap { line in
            let f = line.split(separator: "\t", maxSplits: 5, omittingEmptySubsequences: false).map(String.init)
            guard f.count == 6, let number = UInt32(f[0]), let status = UInt32(f[1], radix: 16), let lived = Double(f[2]),
                  lived.isFinite, let gl = Int(f[3]), let helper = Int(f[4]) else { return nil }
            return End(number: number, status: status, lived: lived, openGL: gl != 0, helper: helper != 0, path: f[5])
        }
    }

    /// The program asked for OpenGL and then ended at once with an error code of its own, not a crash status (Geometry Dash's
    /// exit(1)). A crash after a failed OpenGL call, a helper and Steam's own OpenGL driver probe (gldriverquery, which Steam starts by
    /// itself) get the log line only.
    static func needsOpenGL(_ e: End) -> Bool {
        e.openGL && e.status != 0 && !isCrash(e.status) && e.lived < quickSeconds && !e.helper
            && !e.fileName.lowercased().hasPrefix("gldriverquery")
    }

    /// A crash or hard failure status, read as BCD Dock's game-end watch reads one (DockGameEndRules.isCrash, the same test, kept
    /// here so these rules stay Foundation only): an NTSTATUS error or exception code, the breakpoint exit, a negative exit code.
    /// Not exit code 3 (the Dock watch's abort status, night round 2026-11-11): a program that asks for OpenGL and aborts with 3 keeps
    /// the notice below.
    static func isCrash(_ status: UInt32) -> Bool {
        status & 0xC000_0000 == 0xC000_0000 || status == 0x8000_0003
    }

    /// The [desktop-exit] line for an end worth one: a program that ended with a nonzero status within quickSeconds.
    static func logLine(_ e: End) -> String? {
        guard e.status != 0, e.lived < quickSeconds else { return nil }
        return "[desktop-exit] exe=\(e.fileName) code=0x\(String(e.status, radix: 16)) seconds=\(String(format: "%.1f", e.lived)) "
            + "gl=\(e.openGL ? 1 : 0)" + (e.helper ? " helper=1" : "") + (needsOpenGL(e) ? " notice=opengl" : "")
    }

    /// BCD 2026-12-17. A quick exit is a hint, not proof that OpenGL caused it.
    static func openGLWords(_ exe: String) -> String {
        "\(exe) closed after requesting OpenGL. In the game's Direct3D settings, try Desktop OpenGL."
    }
    /// What the session line says the first time the JIT pool refuses an image in a desktop session.
    static let poolWords = "The Windows desktop is out of room for programs: what runs on it now is too big for this device. "
        + "Close a program, or start the game from BCD's library."

    /// Night round 2026-11-11 (A4 S2): what the session line says when a program that has a list row ended at once with an error on the desktop,
    /// which does not use list rows. The game's name is the row's title without a trailing "(Steam)" or "(not Steam)".
    static func recommendedWords(_ title: String) -> String {
        var name = title
        if name.hasSuffix(")"), let open = name.lastIndex(of: "("), open > name.startIndex {
            name = String(name[..<open]).trimmingCharacters(in: .whitespaces)
        }
        if name.isEmpty { name = title }
        return "BCD has recommended settings for \(name). The Windows desktop does not use them. "
            + "Close the desktop, choose Add a game (the + button) and pick this program, then start it from the library."
    }

    // MARK: Closing the desktop (night round 2026-11-11, A4 S1)

    /// Start > Shut Down: Wine's wineboot ends with 0 after `--end-session --shutdown` (user32's ExitWindowsEx), and BCD, which runs Wine's
    /// processes as threads of one app, has nothing else that ends a desktop session. 85 desktop logs started wineboot.exe only for that.
    static func isShutdown(_ e: End) -> Bool { e.fileName.lowercased() == "wineboot.exe" && e.status == 0 }

    enum CloseVerdict: Equatable { case wait, end }

    /// Seconds after BCD's Close (Alt+F4 into the desktop) before the desktop's session ends when no program of the player's runs.
    static let closeSeconds = 1.5
    /// Seconds after Shut Down's wineboot ended before the session ends when no program of the player's runs, and the seconds after which
    /// it ends although a program still runs (the programs were told by wineboot; a service of the prefix never ends by itself).
    static let shutdownSeconds = 2.0
    static let shutdownForceSeconds = 8.0

    /// When the Windows desktop's session ends because the player closed it. `asks`: how many times Close was pressed this session;
    /// `sinceAsk` / `sinceShutdown`: seconds since the last Close / since wineboot ended with 0 (nil: never); `programs`: the engine's count
    /// of programs that are not Wine's own and not helpers (madeira_live_user_processes). The first Close ends the desktop only when
    /// nothing of the player's runs (Alt+F4 went to that program first); a second Close ends it anyway (a service started by a program's
    /// installer, PunkBuster's PnkBstrA.exe, never ends by itself and would hold the desktop for good).
    static func closeVerdict(asks: Int, sinceAsk: Double?, sinceShutdown: Double?, programs: Int) -> CloseVerdict {
        if let s = sinceShutdown, s >= shutdownSeconds, programs == 0 || s >= shutdownForceSeconds { return .end }
        if let a = sinceAsk, a >= closeSeconds, programs == 0 || asks >= 2 { return .end }
        return .wait
    }

    /// The session line while the desktop closes (the first Close).
    static let closingWords = "The Windows desktop is closing."
    /// The session line when the first Close found a program of the player's still running.
    static let programOpenWords = "A program is still open on the desktop. Close it, or choose Close again to end the desktop."
    /// The in-game menu's Close row for a Windows desktop session (BCDSessionLive.swift; the preview app keeps copies).
    static let menuTitle = "Close the Windows desktop"
    static let menuDetail = "Programs on it are closed; what they haven't saved is lost."
    static let menuConfirmTitle = "Close the Windows desktop?"
    static let menuConfirmMessage = "BCD asks the programs on the desktop to close and ends this session. What you haven't saved is lost."
    static let menuAnswer = "Close desktop"
}

/// madeira-bcd (round 624, agent E1 S12-b and S13-d): an NTSTATUS exit in words that name what the log already knows. GRID 2 (26MVCW)
/// ended with c0000142 and the box said only the number, while Wine had printed `loader_init "steam_api.dll" failed to initialize`;
/// Hogwarts Legacy's Epic copy (GBQRKH) ended with c0000018 because its 451.9 MiB program did not fit the 448 MB window its settings
/// keep. Pure: the tail of the session's log goes in, words come out (tests/host/check-session-end.py).
enum ExitWords {
    /// madeira-bcd (round 630, agent G3 S19): the function of the last "... to unimplemented function NAME, aborting" line (Wine's stub
    /// end, status 0x80000100), at most 120 characters; nil when the line is not there.
    static func unimplementedFunction(inTail tail: String) -> String? {
        guard let r = tail.range(of: " to unimplemented function ", options: .backwards) else { return nil }
        let rest = tail[r.upperBound...]
        guard let c = rest.range(of: ", aborting") else { return nil }
        let name = String(rest[..<c.lowerBound])
        guard !name.isEmpty, name.count <= 120, !name.contains("\n") else { return nil }
        return name
    }

    /// Status 0x80000100: the game called a Windows function BCD does not have yet, named when the log has it.
    static func stubAbort(_ name: String?) -> String {
        "The game quit with Windows error 0x80000100: it called a Windows function that BCD does not have yet"
            + (name.map { $0.uppercased() == "COMCTL32.DLL.345" ? " (\($0): the game's own error message box)" : " (\($0))" } ?? "")
            + ". To report the problem, export the diagnostic log."
    }

    /// The library whose start failed, from the last `loader_init "NAME" failed to initialize` line.
    static func failedLibrary(inTail tail: String) -> String? {
        guard let r = tail.range(of: "loader_init \"", options: .backwards) else { return nil }
        let rest = tail[r.upperBound...]
        guard let q = rest.firstIndex(of: "\""), rest[q...].hasPrefix("\" failed to initialize") else { return nil }
        let name = String(rest[..<q])
        guard !name.isEmpty, name.count <= 120, !name.contains("\n") else { return nil }
        return name
    }

    /// The size in MiB (rounded up) of the last program mapped at the fixed address 0x140000000 (`map_image_view size=0x... base=0x140000000`).
    static func fixedProgramMiB(inTail tail: String) -> Int? {
        guard let r = tail.range(of: "map_image_view size=0x", options: .backwards) else { return nil }
        let rest = tail[r.upperBound...]
        let hex = rest.prefix { $0.isHexDigit }
        guard !hex.isEmpty, hex.count <= 12, let bytes = UInt64(hex, radix: 16), bytes > 0,
              rest.dropFirst(hex.count).hasPrefix(" base=0x140000000 ") else { return nil }
        return Int((bytes + (1 << 20) - 1) >> 20)
    }

    /// The executable window this run held at 0x140000000, in MB: the last `[0x140000000,+NMB)` (widened, or the default one).
    static func windowMB(inTail tail: String) -> Int? {
        guard let r = tail.range(of: "[0x140000000,+", options: .backwards) else { return nil }
        let rest = tail[r.upperBound...]
        let digits = rest.prefix { $0.isNumber }
        guard !digits.isEmpty, digits.count <= 5, rest.dropFirst(digits.count).hasPrefix("MB)"), let mb = Int(digits) else { return nil }
        return mb
    }

    /// Status 0xC0000142: a program library failed to start, named when the log has it.
    static func libraryStart(_ name: String?) -> String {
        "The game quit with Windows error 0xC0000142 (a program library failed to start)."
            + (name.map { " Windows could not start \($0)." } ?? "") + " To report the problem, export the diagnostic log."
    }

    /// Status 0xC0000018 when the program is larger than the window the game's settings keep (nil when it is not): the number to set is
    /// the program plus 16 MB, up to a multiple of 64 (Hogwarts Legacy's 452 MB: 512; Dead Space (2023)'s 419 MB: 448).
    static func windowTooSmall(programMiB: Int, windowMB: Int) -> String? {
        guard programMiB > windowMB, programMiB < 4096 else { return nil }
        let want = (programMiB + 16 + 63) / 64 * 64
        return "The game quit with Windows error 0xC0000018 (conflicting addresses). The game's program is \(programMiB) MB and needs that much "
            + "room at its fixed address, but its settings keep \(windowMB) MB for it. Set exe-window-mb to \(want) in the game's settings, or tap "
            + "Reset to Recommended after updating BCD."
    }
}

/// madeira-bcd (round 579): a Steam game started with "Start with: The game's own program" that says Steam is missing
/// and ends by itself (Trails in the Sky 1st Chapter W3D1CP and 5JMRWZ: "SteamAPI_Init() failed.", exit code 1 after 1 s;
/// Katana ZERO DVTCGN and X7YKSJ: "Steam must be running to play this game", then an access violation in its own failure
/// branch). Without Valve's client such a game cannot start; BCD Dock can. Only text: nothing about how the session starts or
/// ends changes (LibraryModel.finish asks, once, after the session ended). Pure and Foundation-only
/// (tests/host/check-session-end.py).
enum SteamStartHint {
    /// A start that failed at once ends in seconds; a longer session is a game that ran (and printed a Steam failure on
    /// the way, which many DRM-free games do).
    static let maxSeconds = 120.0
    /// What the user reads.
    static let text = "The game could not find Steam and closed. It needs Steam: open its page, set Start with to "
        + "BCD Dock (Steam's client), then play it again."
    /// What a log line says when the game, Valve's steam_api or BCD's own diagnostic found no Steam client.
    /// madeira-bcd (round 626, Slay the Spire 2 9W1M7B): SteamAPI_InitEx's result as a game prints it ("Steamworks initialization failed!
    /// Result: k_ESteamAPIInitResult_NoSteamClient, message: Cannot create IPC pipe to Steam client process."), through [guest-log].
    static let needles = ["SteamAPI_Init() failed", "did not locate a running instance of Steam",
                          "steam_api found no running Steam", "Steam must be running to play this game",
                          "k_ESteamAPIInitResult_NoSteamClient"]
    /// The line the library writes when a Steam game starts without Dock (ContentView.launchLibraryEntry).
    static let startMarker = "[steam-start] app="
    static let startMode = " direct source="
    /// madeira-bcd (round 624, agent C S8, Mafia: Definitive Edition 49T3ST): what the user reads when a program added by hand (no Steam app,
    /// no Dock) said Steam is missing and ended by itself.
    static let localText = "The program looked for Steam, found none and closed. If this copy needs Steam, add the game from your Steam "
        + "library in BCD (the Steam tab) and start it from there."
    /// The line every library start writes ("[bcd] library launch <program>:", LibraryBCD.swift); a program added by hand has no
    /// [steam-start] line, so its scan starts at the last of these.
    static let localMarker = "[bcd] library launch "

    /// Whether the session's log is worth reading: a direct Steam start, or (round 624) a program added by hand, that ended by itself, soon.
    static func applies(directSteamStart: Bool, localProgram: Bool = false, quitRequested: Bool, seconds: Double) -> Bool {
        (directSteamStart || localProgram) && !quitRequested && seconds >= 0 && seconds <= maxSeconds
    }

    /// The log read line by line, in chunks of any size with fixed state: `said` is true when a needle line comes after
    /// the LAST direct-start line (an earlier session of the same app run does not count). With `local`, the last library launch
    /// line starts the scan as well (a program added by hand writes no direct-start line).
    struct LogScan {
        private(set) var started = false
        private(set) var said = false
        private let local: Bool
        private var carry: [UInt8] = []
        private static let maxLine = 16384
        private static let start = Array(SteamStartHint.startMarker.utf8)
        private static let mode = Array(SteamStartHint.startMode.utf8)
        private static let localStart = Array(SteamStartHint.localMarker.utf8)
        private static let words = SteamStartHint.needles.map { Array($0.utf8) }
        /// In a program added by hand a crash after the Steam line is the likelier end (Hello Neighbor TAW359, Half-Life 2 E28ZQ5,
        /// KINGDOM HEARTS 5NR8BF in the archive), and an Epic start's Rockstar launcher probes Steam itself: neither is "this copy needs
        /// Steam" (round 624: 19 archive logs of programs added by hand carry a Steam line; Mafia 49T3ST and Turnip Boy 730H9J end with it).
        private static let crashWords = ["Unhandled exception", "Unhandled page fault", "[x86-fault] #"].map { Array($0.utf8) }
        private static let epicStart = Array("[epic-launch]".utf8)

        init(local: Bool = false) { self.local = local }

        mutating func feed(_ data: [UInt8]) {
            data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
                guard let base = raw.baseAddress else { return }
                var from = 0
                while from < raw.count {
                    if let nl = memchr(base + from, 0x0A, raw.count - from) {
                        let end = from + (UnsafeRawPointer(nl) - (base + from))
                        let piece = UnsafeRawBufferPointer(start: base + from, count: end - from)
                        if carry.isEmpty { line(piece) }
                        else {
                            append(piece)
                            let whole = carry
                            carry.removeAll(keepingCapacity: true)
                            whole.withUnsafeBytes { line($0) }
                        }
                        from = end + 1
                    } else {
                        append(UnsafeRawBufferPointer(start: base + from, count: raw.count - from))
                        break
                    }
                }
            }
        }
        mutating func finish() {
            guard !carry.isEmpty else { return }
            let whole = carry
            carry.removeAll()
            whole.withUnsafeBytes { line($0) }
        }
        private mutating func append(_ piece: UnsafeRawBufferPointer) {
            let room = Self.maxLine - carry.count
            if room > 0 { carry.append(contentsOf: piece.prefix(room)) }
        }
        private static func has(_ hay: UnsafeRawBufferPointer, _ needle: [UInt8]) -> Bool {
            guard let base = hay.baseAddress, hay.count >= needle.count else { return false }
            return needle.withUnsafeBytes { memmem(base, hay.count, $0.baseAddress, $0.count) != nil }
        }
        private mutating func line(_ text: UnsafeRawBufferPointer) {
            if Self.has(text, Self.start) && Self.has(text, Self.mode) { started = true; said = false; return }
            if local {
                if Self.has(text, Self.localStart) { started = true; said = false; return }
                if started && Self.has(text, Self.epicStart) { started = false; said = false; return }
                if said && Self.crashWords.contains(where: { Self.has(text, $0) }) { said = false; return }
            }
            if started && !said && Self.words.contains(where: { Self.has(text, $0) }) { said = true }
        }
    }

    /// Reads the whole log once, 64 KB at a time. Not for the main thread.
    static func logSaysNoSteam(_ url: URL, local: Bool = false) -> Bool {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return false }
        defer { try? handle.close() }
        var scan = LogScan(local: local)
        while let data = try? handle.read(upToCount: 65536), !data.isEmpty { scan.feed([UInt8](data)) }
        scan.finish()
        return scan.said
    }
}

enum LibraryError: LocalizedError {
    case message(String)
    var errorDescription: String? { if case let .message(text) = self { return text }; return nil }
}

// Serialized off the main actor. Cancellation follows the card's SwiftUI task,
// so entering a session stops directory work instead of competing with it.
private actor LibraryMetadataScanner {
    static let shared = LibraryMetadataScanner()
    // Dynamic imports do not appear in the PE import table. Look only for
    // terminated DLL names in bounded reads; these indicate supported APIs,
    // not which backend an application selects at runtime.
    private func dynamicAPIs(_ file: URL, budget: inout Int) -> Set<String> {
        guard budget > 0, let handle = try? FileHandle(forReadingFrom: file) else { return [] }
        defer { try? handle.close() }
        guard let signature = try? handle.read(upToCount: 2), signature == Data([0x4d, 0x5a]) else { return [] }
        let length = (try? handle.seekToEnd()) ?? 0
        let window = min(budget, 4 * 1024 * 1024)
        var result = Set<String>()
        let names = ["ddraw.dll", "d3d8.dll", "d3d9.dll", "d3d10.dll", "d3d10_1.dll", "d3d11.dll", "d3d12.dll", "opengl32.dll", "vulkan-1.dll"]
        for offset in [UInt64(0), length > UInt64(window) ? length - UInt64(window) : 0] {
            guard budget > 0, !Task.isCancelled else { break }
            try? handle.seek(toOffset: offset)
            guard let bytes = try? handle.read(upToCount: min(window, budget)) else { break }
            budget -= bytes.count
            let folded = Data(bytes.map { $0 >= 65 && $0 <= 90 ? $0 + 32 : $0 })
            for name in names {
                let ascii = Data((name + "\0").utf8)
                let wide = Data((name + "\0").utf16.flatMap { [UInt8($0 & 255), UInt8($0 >> 8)] })
                if folded.range(of: ascii) != nil || folded.range(of: wide) != nil {
                    result.formUnion(LibraryModel.apiNames([name]))
                }
            }
            if length <= UInt64(window) { break }
        }
        return result
    }
    /// `countBytes: false` skips the size walk (a Steam game's size is its install record's).
    func scan(_ executable: URL, drive: URL, countBytes: Bool = true) -> (bytes: Int64?, api: String?) {
        let folder = executable.deletingLastPathComponent()
        guard folder.path.hasPrefix(drive.path + "/") || LibraryModel.relativeToDrive(folder) != nil, !Task.isCancelled else { return (nil, nil) }
        let manager = FileManager.default
        // Executables commonly live below the installation root. Only ascend
        // conventional binary directories, never an arbitrary library parent.
        var installation = folder
        let binaryFolders: Set<String> = ["bin", "binaries", "win32", "win64", "x86", "x64", "release"]
        for _ in 0..<4 {
            guard binaryFolders.contains(installation.lastPathComponent.lowercased()) else { break }
            let parent = installation.deletingLastPathComponent()
            // An external drive itself (C:\External\<name>) is never an installation: a game's size is not the drive's.
            guard parent.path.hasPrefix(drive.path + "/") || LibraryModel.relativeToDrive(parent) != nil,
                  !ExternalDrives.isDriveRoot(LibraryModel.relativeToDrive(parent)),
                  !["program files", "program files (x86)", "games", "common", "steamapps"].contains(parent.lastPathComponent.lowercased()) else { break }
            installation = parent
        }
        var complete = true
        let keys: Set<URLResourceKey> = [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]
        // A game whose program sits directly on an external drive has the whole drive as its installation: not counted.
        let walker = countBytes && !ExternalDrives.isDriveRoot(LibraryModel.relativeToDrive(installation)) ? manager.enumerator(at: installation, includingPropertiesForKeys: Array(keys), options: [], errorHandler: { _, _ in complete = false; return true }) : nil
        var bytes: Int64 = 0
        var files = 0
        while let file = walker?.nextObject() as? URL {
            if Task.isCancelled { return (nil, nil) }
            files += 1
            if files > 200_000 { complete = false; break }
            guard let values = try? file.resourceValues(forKeys: keys) else { complete = false; continue }
            if values.isSymbolicLink == true { walker?.skipDescendants(); continue }
            if values.isRegularFile == true { bytes += Int64(values.fileSize ?? 0) }
        }
        // Engines often import graphics through a local DLL. Follow only their
        // actual import graph, case-insensitively, never every DLL in drive_c.
        let siblings = (try? manager.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
        var local: [String: URL] = [:]
        for file in siblings where file.pathExtension.lowercased() == "dll" {
            if file.resolvingSymlinksInPath().path.hasPrefix(drive.path + "/") || LibraryModel.relativeToDrive(file) != nil { local[file.lastPathComponent.lowercased()] = file }
        }
        var budget = 32 * 1024 * 1024
        var pending = [executable], visited = Set<String>(), apis = Set<String>()
        // A launcher may start a sibling executable rather than import its engine.
        // Restrict fallback to the same installation directory and a small count.
        if LibraryModel.graphicsImports(executable) == nil {
            pending.insert(contentsOf: siblings.filter {
                $0.pathExtension.lowercased() == "exe" && $0 != executable &&
                ($0.resolvingSymlinksInPath().path.hasPrefix(drive.path + "/") || LibraryModel.relativeToDrive($0) != nil)
            }.sorted { $0.path < $1.path }.prefix(8), at: 0)
        }
        while let file = pending.popLast(), visited.count < 64, !Task.isCancelled {
            if !visited.insert(file.path).inserted { continue }
            let imports = LibraryModel.importNames(file)
            apis.formUnion(LibraryModel.apiNames(imports))
            apis.formUnion(dynamicAPIs(file, budget: &budget))
            for name in imports { if let dependency = local[name], !visited.contains(dependency.path) { pending.append(dependency) } }
        }
        return (complete && walker != nil ? bytes : nil, apis.isEmpty ? nil : apis.sorted().joined(separator: "/"))
    }
}

/// Whether JIT is available (the debugger is attached), checked every 2 s.
/// Shared by BCD's JIT chip and the Enable JIT buttons, which are disabled once it is.
final class LibraryJITState: ObservableObject {
    static let shared = LibraryJITState()
    @Published private(set) var enabled = StikJITHelper.ready
    private var timer: Timer?
    private init() {
        let timer = Timer(timeInterval: 2, repeats: true) { [weak self] _ in self?.refresh() }
        RunLoop.main.add(timer, forMode: .common)   // keeps ticking while a list scrolls
        self.timer = timer
    }
    func refresh() {
        let now = StikJITHelper.ready
        guard now != enabled else { return }
        withAnimation(UIAccessibility.isReduceMotionEnabled ? nil : .default) { enabled = now }
    }
}

struct SteamMatch: Decodable, Identifiable {
    let id: Int
    let name: String
    let tiny_image: String?
}

/// The public Steam store: title search and store artwork for an app ID. No
/// account, credentials, or private library access.
enum SteamCatalog {
    static func search(_ text: String) async throws -> [SteamMatch] {
        var url = URLComponents(string: "https://store.steampowered.com/api/storesearch/")!
        url.queryItems = [URLQueryItem(name: "term", value: text), URLQueryItem(name: "l", value: "english"), URLQueryItem(name: "cc", value: "US")]
        var request = URLRequest(url: url.url!); request.timeoutInterval = 15
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, data.count < 2_000_000 else {
            throw LibraryError.message("Steam search is not available right now. You can still set the title and artwork yourself.")
        }
        struct Results: Decodable { var items: [SteamMatch] }
        return Array(try JSONDecoder().decode(Results.self, from: data).items.prefix(30))
    }
    static func cover(_ id: Int) -> URL? { URL(string: "https://cdn.cloudflare.steamstatic.com/steam/apps/\(id)/library_600x900.jpg") }
    static func hero(_ id: Int) -> URL? { URL(string: "https://cdn.cloudflare.steamstatic.com/steam/apps/\(id)/library_hero.jpg") }
}

/// Settings › Credits, first row: BCD, a fork of Madeira, with the attribution line of
/// LICENSE-BCD.md section 4(b) exactly as written there.
struct BCDCredit: View {
    static let attribution = "Includes work from BCD by thebcd69 (https://github.com/thebcd69/bcd-games)"
    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text("BCD").font(.body.weight(.semibold))
            Text("A fork of Madeira by Will Faust and its contributors, below.")
                .font(.subheadline).foregroundStyle(.secondary)
            if let url = URL(string: "https://github.com/thebcd69/bcd-games") {
                Link(Self.attribution, destination: url).font(.subheadline)
            }
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .combine)
    }
}

/// One row of Settings › Credits: a person, their GitHub account and what they did.
struct MadeiraCredit: View {
    let name: String
    let handle: String
    let role: String
    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Text(name).font(.body.weight(.semibold))
                if let url = URL(string: "https://github.com/\(handle)") {
                    Link("@\(handle)", destination: url).font(.subheadline)
                }
            }
            Text(role).font(.subheadline).foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .combine)
    }
}

/// The in-process synchronisation engine, one per session. Fastsync is the default:
/// bcd.cfg with neither inproc-sync nor env.MADEIRA_FASTSYNC, for which the app
/// exports MADEIRA_FASTSYNC=auto (WineProcessBridge.m). Madsync is inproc-sync = 1;
/// Wine standard sync is inproc-sync = 0 without a fastsync value, as it was written
/// while madsync was the default. Mirrors madeira_cfg_sync_engine (build/madeira_cfg.h).
/// Wine reads both once per app run, and never runs fastsync while madsync is on.
enum SyncEngine: String, CaseIterable, Identifiable {
    case madsync, fastsync, wine
    var id: String { rawValue }
    var label: String {
        switch self {
        case .madsync: return "Madsync"
        case .fastsync: return "Fastsync (default)"
        case .wine: return "Wine standard sync"
        }
    }
    /// The MADEIRA_FASTSYNC values Wine treats as "fastsync on" (sync.c, event.c).
    static let fastsyncValues: Set<String> = ["1", "on", "yes", "auto", "cells"]
    static var current: SyncEngine {
        let inproc = MadeiraConfig.get("inproc-sync")
        if inproc != nil && MadeiraConfig.bool("inproc-sync", default: false) { return .madsync }
        if let fast = MadeiraConfig.get("env.MADEIRA_FASTSYNC") { return fastsyncValues.contains(fast) ? .fastsync : .wine }
        return inproc == nil ? .fastsync : .wine
    }
    static func apply(_ engine: SyncEngine) {
        switch engine {
        case .madsync: MadeiraConfig.set("inproc-sync", "1"); MadeiraConfig.set("env.MADEIRA_FASTSYNC", nil)
        case .fastsync: MadeiraConfig.set("inproc-sync", nil); MadeiraConfig.set("env.MADEIRA_FASTSYNC", nil)
        case .wine: MadeiraConfig.set("inproc-sync", "0"); MadeiraConfig.set("env.MADEIRA_FASTSYNC", nil)
        }
    }
}

/// The memory and sync options BCD's Settings › Memory & performance offers (BCDSettingsLive.swift):
/// the JIT pool (bcd.cfg pool), the video memory budget (vram-mb), the file-backed swap tier (swap-mb,
/// off by default, and env.MADEIRA_SWAP_COVERAGE, which allocations it backs), the memory pool and the
/// in-process sync engine (SyncEngine). All are read when Madeira starts, so changes apply after a restart.
/// MADEIRA_RUNTIME_SETTINGS=0 hides them. Wave 3 (2026-10-19): the classic form's rows are gone; these are
/// the tables and readers BCD's Settings uses.
enum RuntimeMemorySyncSettings {
    /// env.MADEIRA_RUNTIME_SETTINGS = 0 (bcd.cfg or the environment) hides the memory and display switches:
    /// a build can ship without them. Read here, with a literal key, so that All settings keeps listing it.
    static var shown: Bool { MadeiraConfig.flag("MADEIRA_RUNTIME_SETTINGS") }
    /// The keys Memory owns; All settings leaves them out.
    static let featuredKeys: Set<String> = ["pool", "vram-mb", "swap-mb", "env.MADEIRA_SWAP_COVERAGE", "mempool-mb",
                                            "inproc-sync", "env.MADEIRA_FASTSYNC", "eco"]
    // ml1241: 256 (the launch's lower bound) for the pool, 512 and 1024 for video memory
    // (winemetal accepts vram-mb >= 256), at the user's request.
    static let poolChoices = [0, 256, 512, 640, 768, 1024, 1152]          // 0 = the standard 896 MB
    static let vramChoices = [0, 512, 1024, 1536, 2048, 3072, 4096, 4352, 4608, 5120, 6144]   // 0 = automatic
    static let swapChoices = [0, 1024, 2048, 3072, 4096]
    static let memPoolChoices = [0, 2048, 4096, 6144]
    /// The stored value "" (no key) and "classic" are the same rules, unless
    /// bcd.cfg has swap-mode = 2 (then no key means broad, ml1257).
    static let coverageChoices: [(String, String)] = [
        ("", "Large allocations (8 MB+)"), ("blocks", "All allocations of 1 MB+"), ("wide", "1 MB+ and overflow"),
        ("broad", "Whole reservations 4 MB+ (broad)"),
    ]

    static func currentCoverage() -> String {
        let v = (MadeiraConfig.get("env.MADEIRA_SWAP_COVERAGE") ?? "").lowercased()
        if v.isEmpty { return swapModeBroad ? "broad" : "" }
        return v == "classic" ? "" : v
    }
    /// ml1257: bcd.cfg swap-mode = 2 selects broad coverage when
    /// env.MADEIRA_SWAP_COVERAGE is unset (virtual_ios.c ios_swap_config).
    static var swapModeBroad: Bool { (Int(MadeiraConfig.get("swap-mode") ?? "") ?? 1) >= 2 }
}

/// ml1174: CPU load for the performance overlay, from the process's thread
/// times. `total` is the CPU time since the previous sample as a share of all
/// cores; `top` is the busiest thread's share of one core, which shows a game
/// held back by one thread while the total stays low.
final class CPUMeter {
    private var last: [UInt64: Double] = [:]
    private var lastWall = 0.0
    private let cores = Double(max(1, ProcessInfo.processInfo.activeProcessorCount))

    /// nil on the first call, and when the threads cannot be read.
    func sample() -> (total: Double, top: Double)? {
        var list: thread_act_array_t?
        var count: mach_msg_type_number_t = 0
        guard task_threads(mach_task_self_, &list, &count) == KERN_SUCCESS, let list else { return nil }
        defer {
            vm_deallocate(mach_task_self_, vm_address_t(UInt(bitPattern: list)),
                          vm_size_t(Int(count) * MemoryLayout<thread_t>.stride))
        }
        let wall = CACurrentMediaTime()
        var now: [UInt64: Double] = [:]
        var sum = 0.0, top = 0.0
        for i in 0..<Int(count) {
            let thread = list[i]
            defer { mach_port_deallocate(mach_task_self_, thread) }
            var ident = thread_identifier_info_data_t()
            var identCount = mach_msg_type_number_t(MemoryLayout<thread_identifier_info_data_t>.size / MemoryLayout<natural_t>.size)
            var basic = thread_basic_info_data_t()
            var basicCount = mach_msg_type_number_t(MemoryLayout<thread_basic_info_data_t>.size / MemoryLayout<natural_t>.size)
            let identResult = withUnsafeMutablePointer(to: &ident) {
                $0.withMemoryRebound(to: integer_t.self, capacity: Int(identCount)) {
                    thread_info(thread, thread_flavor_t(THREAD_IDENTIFIER_INFO), $0, &identCount)
                }
            }
            let basicResult = withUnsafeMutablePointer(to: &basic) {
                $0.withMemoryRebound(to: integer_t.self, capacity: Int(basicCount)) {
                    thread_info(thread, thread_flavor_t(THREAD_BASIC_INFO), $0, &basicCount)
                }
            }
            guard identResult == KERN_SUCCESS, basicResult == KERN_SUCCESS else { continue }
            let seconds = Double(basic.user_time.seconds + basic.system_time.seconds)
                + Double(basic.user_time.microseconds + basic.system_time.microseconds) / 1e6
            now[ident.thread_id] = seconds
            if let before = last[ident.thread_id] {
                let used = max(0, seconds - before)
                sum += used; top = max(top, used)
            }
        }
        let interval = wall - lastWall
        let first = last.isEmpty
        last = now; lastWall = wall
        guard !first, interval > 0 else { return nil }
        return (min(100, sum / interval / cores * 100), min(100, top / interval * 100))
    }
}

// A key window is required for UIKit text input; the rendering placeholder lives
// beneath separate presentation and control windows and cannot reliably own it.
enum LibraryKeyboard {
    static var window: UIWindow?
    static weak var previous: UIWindow?
    static var input: LibraryKeyInput?
    static func show() {
        // MADEIRA_FRONTEND_KEYBOARD=0: the game view's own keyboard instead.
        if !MadeiraConfig.flag("MADEIRA_FRONTEND_KEYBOARD") { MetalBackedView.toggleKeyboard(); return }
        guard window == nil, let scene = UIApplication.shared.bcdAppScenes.first(where: { $0.activationState == .foregroundActive }) else { return }
        previous = scene.windows.first(where: { $0.isKeyWindow })
        let w = LibraryKeyboardWindow(windowScene: scene)
        w.windowLevel = .normal + 102; w.backgroundColor = .clear
        let controller = UIViewController(); controller.view.backgroundColor = .clear
        w.rootViewController = controller
        let v = LibraryKeyInput(frame: CGRect(x: 0, y: 0, width: 1, height: 1))
        controller.view.addSubview(v); input = v; window = w
        w.makeKeyAndVisible(); v.becomeFirstResponder()
        fputs("[frontend-keyboard] key-window input activated\n", stderr)
    }
    static func hide() {
        HardwareInput.shared.cancelPaste()
        if window != nil { fputs("[frontend-keyboard] key-window input deactivated\n", stderr) }
        input?.releaseModifiers(); input?.resignFirstResponder(); window?.isHidden = true
        window = nil; input = nil; previous?.makeKey(); previous = nil
    }
}
final class LibraryKeyboardWindow: UIWindow {
    override func hitTest(_ point: CGPoint, with event: UIEvent?) -> UIView? { nil }
}
final class LibraryKeyInput: UIView, UIKeyInput {
    /// Command-V is this view's paste command only with env.MADEIRA_PASTE_SHORTCUT = 1 (HardwareInput.pasteShortcut); the key bar's Paste
    /// button does not need it.
    override var keyCommands: [UIKeyCommand]? {
        guard HardwareInput.pasteShortcut else { return super.keyCommands }
        let command = UIKeyCommand(input: "v", modifierFlags: .command, action: #selector(paste(_:)))
        command.wantsPriorityOverSystemBehavior = true
        return [command]
    }
    override func canPerformAction(_ action: Selector, withSender sender: Any?) -> Bool {
        if action == #selector(paste(_:)) { return HardwareInput.pasteShortcut && HardwareInput.shared.canPaste && UIPasteboard.general.hasStrings }
        return super.canPerformAction(action, withSender: sender)
    }
    override func paste(_ sender: Any?) {
        HardwareInput.shared.pasteClipboard()
    }

    var hasText: Bool { true }
    override var canBecomeFirstResponder: Bool { true }
    /// Ctrl, Shift and Alt held down by the key bar (BCDKeyboardAccessory).
    var held = Set<Int32>()
    var keyboardType: UIKeyboardType { get { .asciiCapable } set {} }
    var autocorrectionType: UITextAutocorrectionType { get { .no } set {} }
    var autocapitalizationType: UITextAutocapitalizationType { get { .none } set {} }
    /// BCD's key bar over the keyboard (BCDSessionLive.swift): Paste, Esc, Ctrl, Shift, Alt, Tab, Enter,
    /// the arrows and Done, posted as before.
    private lazy var keyBar: UIView = BCDKeyboardAccessory.view(for: self)
    override var inputAccessoryView: UIView? { keyBar }
    func press(_ vk: Int32) { winios_post_key(vk, 1); winios_post_key(vk, 0) }
    func insertText(_ text: String) {
        HardwareInput.shared.cancelPaste()   // typing by hand ends a paste still being delivered
        for ch in text {
            guard let (vk, shift) = MetalBackedView.vkForChar(ch) else { continue }
            let temporary = shift && !held.contains(0x10)
            if temporary { winios_post_key(0x10, 1) }; press(vk); if temporary { winios_post_key(0x10, 0) }
        }
    }
    func deleteBackward() { HardwareInput.shared.cancelPaste(); press(0x08) }
    func releaseModifiers() { for key in held { winios_post_key(key, 0) }; held.removeAll() }
}

/// A desktop session (the Desktop entry) draws through Winios's compositor view,
/// a plain UIView the native side adds straight onto the app window, above the
/// SwiftUI root view, and never hides. The game view (MetalHostView) is hidden
/// when a session ends; the compositor was not, so the ended session's frozen
/// desktop covered the library. The library hides that view when the session
/// ends and shows it again when the next one begins. [library-surface] logs
/// both. MADEIRA_LIBRARY_HIDE_ENDED_DESKTOP=0 leaves it alone.
enum EndedSessionSurface {
    private static var watch: AnyCancellable?
    private static var hiddenByUs = false

    @MainActor static func install() {
        guard watch == nil else { return }
        watch = LibraryModel.shared.$current.receive(on: DispatchQueue.main).sink { current in
            MainActor.assumeIsolated {
                if current == nil { hide(reason: "session-ended") } else { show() }
            }
        }
    }

    @MainActor static func hide(reason: String) {
        guard MadeiraConfig.flag("MADEIRA_LIBRARY_HIDE_ENDED_DESKTOP"),
              LibraryModel.shared.current == nil, wine_process_is_running() == 0 else { return }
        guard winios_compositor_set_hidden(1) != 0 else { return }
        hiddenByUs = true
        LogStore.shared.log("[library-surface] hid ended desktop reason=\(reason)")
    }

    @MainActor static func show() {
        guard hiddenByUs else { return }
        hiddenByUs = false
        _ = winios_compositor_set_hidden(0)
        LogStore.shared.log("[library-surface] desktop shown for the new session")
    }
}

// MARK: - Launch arguments are command lines, not prose

/// madeira-bcd (round 632; the idea is Madeira's, #365): iOS Smart Punctuation turns `--` into an em dash and straight double quotes
/// into curly ones, which breaks flags such as `--windowed` and quoted paths in a launch argument. `plain` puts back what no command
/// line has ever meant: an em dash, an en dash or a minus sign where an argument STARTS becomes `--` or `-`, and a curly double quote
/// becomes `"`. Everything else is kept as it is: a dash inside a value, a curly single quote (a literal on a Windows command line, and
/// part of some folder names), and any text that is plain ASCII (the identity: it never changes a line that works).
enum LaunchArgumentText {
    static func plain(_ text: String) -> String {
        var out = ""
        out.reserveCapacity(text.utf8.count)
        var startsArgument = true
        for character in text {
            switch character {
            case "\u{2014}", "\u{2013}": out += startsArgument ? "--" : String(character)
            case "\u{2212}": out += startsArgument ? "-" : String(character)
            case "\u{201C}", "\u{201D}", "\u{201E}": out += "\""
            default: out.append(character)
            }
            startsArgument = character == " " || character == "\t"
        }
        return out
    }
}
