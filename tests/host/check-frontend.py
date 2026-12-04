#!/usr/bin/env python3
# Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
# under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Modified by BCD on 2026-12-03 to exercise the shared configuration parser in the launch harness.
"""Library front end: launch profiles, controller navigation and the session
exit report.

1. Swift: compiles the production LibraryEntry and LibraryController
   (app/Madeira/Library.swift) and the display layout (app/Madeira/
   GuestDisplay.swift) with small stubs and checks the launch environment a
   profile exports (executable, arguments, virtual monitor size for every
   entry, x87 precision only when chosen, fastsync's switches only when
   Settings chose Fastsync, nothing else for the engine), the
   30 FPS fallback without DXMT's 30 FPS cap, profile validation, decoding of
   library files that carry unknown or fork-written keys (display mode,
   control opacity and size), the layout and touch-mapping math of every
   Aspect & scaling mode, the pad-to-command mapping, (ml1163) a game in
   the Wine desktop or direct, .bat/.cmd targets through cmd, the working
   folder (MADEIRA_WORKDIR, exported when it differs from the folder of what
   starts; the same variable as a Steam game's "The game"), the services batch,
   the command line the details page shows, and which of them a Steam game
   takes, and (ml1172) the Resolution choices and default built from an iPad's
   and a phone's screen and the one-time reset of 1408x648 entries.
2. C: compiles the session exit hook from app/Madeira/WineProcessBridge.m and
   checks that only an NTSTATUS error of the launched program is recorded and
   that a reset clears it.
3. Source checks: ntdll reports only the launched (initial) process's exit
   status, with no image names; the display-rate hold is opt-in and the 30 FPS
   cap is detected; the app wires the library into ContentView and
   GamepadInput; game details offer Resolution (ml1172: this device's
   choices, grouped, plus a saved size none of them has, and the screen shape
   for MetalFX 1.5× while a game uses it) for every entry, Aspect & scaling
   and control opacity/size, and the Desktop's page every setting a game's
   has (only program-specific sections left out); the in-game menu offers
   Aspect & scaling, opacity, size and the Touch pointer mode; a session
   saves those choices to the game; the starting screen's controls are one row
   of glyph-only buttons with VoiceOver labels; and Settings ends with Credits
   and no longer carries the drive_c note.

Run from anywhere; needs `swift` and `cc` on PATH.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
lib = (root / 'app/Madeira/Library.swift').read_text()
display = (root / 'app/Madeira/GuestDisplay.swift').read_text()
bridge = (root / 'app/Madeira/WineProcessBridge.m').read_text()
server = (root / 'build/ntdll-unix/server_ios.c').read_text()
content = (root / 'app/Madeira/ContentView.swift').read_text()
gamepad = (root / 'app/Madeira/GamepadInput.swift').read_text()
fps = (root / 'app/Madeira/ProMotionIntent.swift').read_text()
config = (root / 'app/Madeira/MadeiraConfig.swift').read_text()
shim = (root / 'app/Madeira/IOSDisplayShim.m').read_text()
failures = []


def check(cond, what):
    print(('PASS: ' if cond else 'FAIL: ') + what)
    if not cond:
        failures.append(what)


def block(text, header):
    p = text.index(header)
    a = text.index('{', p)
    n, b = 1, a + 1
    while n:
        n += (text[b] == '{') - (text[b] == '}')
        b += 1
    return text[p:b]


swift = r'''
import Foundation
#if canImport(CoreGraphics)
import CoreGraphics   // CGRect.width and friends: Foundation alone no longer re-exports them on macOS (Swift 6.4)
#endif
#if canImport(Combine)
import Combine
#else
// Linux hosts: just enough of Combine for LibraryController.
protocol ObservableObject: AnyObject {}
@propertyWrapper struct Published<Value> { var wrappedValue: Value; init(wrappedValue: Value) { self.wrappedValue = wrappedValue } }
final class AnyCancellable { init() {} }
final class PassthroughSubject<Output, Failure: Error> {
    private var receivers: [(Output) -> Void] = []
    func send(_ value: Output) { receivers.forEach { $0(value) } }
    func sink(receiveValue: @escaping (Output) -> Void) -> AnyCancellable { receivers.append(receiveValue); return AnyCancellable() }
}
#endif
// round 630 (agent T1 S26): the [fex-preset] line of the game's lines (BCDGameSetupTables.swift); no preset here.
enum BCDFEXPresets { static func current(_ values: [String: String]) -> String { "" } }
enum MadeiraConfig {
    static var values: [String: String] = [:]   // stands in for bcd.cfg
    static var gameValues: [String: String] = [:]
    static func flag(_ name: String, fallback: Bool = true) -> Bool { fallback }
    static func get(_ key: String) -> String? { values[key] }
    static func gameValue(_ key: String) -> String? { gameValues[key] }
''' + block(config, '    static func parse(_ text: String) -> [String: String] {') + '\n' + block(
    config, '    private static func assignment(_ raw: Substring) -> (key: String, value: String)? {') + r'''
    static func bool(_ key: String, default dflt: Bool = false) -> Bool { values[key].map { ["1", "on", "true", "yes"].contains($0) } ?? dflt }
    @discardableResult static func set(_ key: String, _ value: String?) -> Bool { values[key] = value; return true }
    static var game: String?   // stands in for the file MADEIRA_CFG_GAME names
    @discardableResult static func applyGame(_ text: String?) throws -> [String: String] { game = text; return [:] }
}
final class LogStore { static let shared = LogStore(); var lines: [String] = []; func log(_ s: String) { lines.append(s) } }
var published: (Int32, Int32) = (0, 0)
func winios_display_mode_changed(_ w: Int32, _ h: Int32) { published = (w, h) }
var vsync: Int32 = -1
func madeira_set_vsync_locked(_ mode: Int32) { vsync = mode }
enum ProMotionIntent {
    static var has30Cap = true
    static var has40Cap = true
    static var panelMaxFPS = 120   // round 626 (agent H S2): sessionHz below reads it
''' + block(fps, '    static func supportedMode(_ mode: Int) -> Int32 {') + "\n" + block(fps, '    static func sessionHz(for mode: Int32) -> Int {') + r'''
}
struct TouchControl: Codable, Equatable { var nx = 0.5 }
enum ControlAction: Codable, Equatable, Hashable { case none }   // LibraryEntry.controllerBinds
enum GamepadInput { static let keyboardMouseAvailable = true }   // LibraryEntry's per-game DirectInput choice
enum LibraryError: LocalizedError { case message(String) }
enum BCDGraphicsDefaults { @discardableResult static func applyD3D9X64(for entry: LibraryEntry) -> String? { nil } }   // round 602: the game folder's graphics default (its own host check: check-d3d9-x64-default.py)
enum BCDMenuChord: String { case backStart, holdStart, holdGuide }   // round 604 (BCDSessionFeel.swift): the in-game menu's controller chord
enum BCDChordSetting { static var mode: BCDMenuChord = .backStart }
struct BCDChordTracker { mutating func update(buttons: UInt16, now: Double, mode: BCDMenuChord) -> Bool { false }; mutating func reset() {} }
enum BCDGameSetup { static func prepare(_ entry: LibraryEntry) {} }   // round 604 (BCDGameSetup/BCDGameSetupLaunch.swift): its own checks
struct BCDHUDSetup: Codable, Equatable {}   // round 603 (BCDHUDCore.swift): LibraryEntry.hud; its own checks (check-bcd-hud)
func env(_ name: String) -> String? { getenv(name).map { String(cString: $0) } }
'''
entry = block(lib, 'struct LibraryEntry: Codable, Identifiable')
swift += entry.replace(block(entry, 'static var hostDrive: URL {'),
                       'static var hostDrive: URL { URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true) }') + '\n'
swift += block(lib, 'enum SyncEngine: String, CaseIterable, Identifiable') + '\n'
swift += '\n'.join(l for l in display.splitlines() if not l.startswith('import ')) + '\n'
swift += block(lib, 'final class LibraryController: ObservableObject, @unchecked Sendable') + '\n'
swift += block(lib, 'enum LaunchArgumentText {') + '\n'
swift += block(lib, 'enum GameConfigNotes {') + '\n'   # night round 2026-11-11 (A5 S1): configureLaunch logs a note per pasted line without a key   # round 632: configureLaunch exports MADEIRA_ARGS through it (check-launch-argument-text.py)
swift += r'''
var failed = 0
func expect(_ cond: Bool, _ what: String) { print((cond ? "PASS: " : "FAIL: ") + what); if !cond { failed += 1 } }

// Desktop entry: services in a virtual desktop of the chosen size.
var desk = LibraryEntry.desktopEntry
desk.resolution = "1280x720"
expect(desk.launchArguments == "/desktop=shell,1280x720 C:\\windows\\system32\\services.exe", "desktop arguments")
desk.configureLaunch()
expect(env("MADEIRA_EXE") == "explorer.exe" && env("MADEIRA_DESKTOP") == "1", "desktop starts explorer in desktop mode")
expect(env("BCD_GAME_FOLDER") == nil, "pool-fg: the Desktop entry publishes no game folder")
expect(env("MADEIRA_SCREEN_W") == "1280" && env("MADEIRA_SCREEN_H") == "720", "desktop size exported")
expect(published == (1280, 720), "desktop size published to the display shim")

// A direct game: its Windows path and arguments; no desktop state left over.
var game = LibraryEntry(title: "Game", relativePath: "Games/Some Game/bin/game.exe", bits: 32)
game.arguments = "-windowed \"-name=a b\""
game.configureLaunch()
expect(env("MADEIRA_EXE") == "C:\\Games\\Some Game\\bin\\game.exe", "direct executable path")
expect(env("MADEIRA_ARGS") == "-windowed \"-name=a b\"", "direct arguments verbatim")
expect(env("MADEIRA_DESKTOP") == nil, "desktop state cleared")
expect(env("BCD_GAME_FOLDER") == "C:\\Games\\Some Game\\bin", "pool-fg: the program's own folder is the game's")
// Every entry's Resolution becomes the session's virtual monitor.
expect(game.resolution == "1152x800", "ml1172: new entries default to the screen's shape at 720p's pixels (1152x800 on an 11-inch iPad)")
expect(env("MADEIRA_SCREEN_W") == "1152" && env("MADEIRA_SCREEN_H") == "800" && env("MADEIRA_SCREEN_SRC") == "knob",
       "a direct game's resolution is exported as the session default")
game.resolution = "1560x720"; game.configureLaunch()
expect(env("MADEIRA_SCREEN_W") == "1560" && env("MADEIRA_SCREEN_H") == "720" && published == (1560, 720),
       "a screen-shape resolution is exported and published")
expect((try? game.validate()) != nil, "a screen-shape resolution validates")
game.resolution = "1280x720"; game.configureLaunch()

// A Steam game: Madeira Dock sets what starts, so its profile leaves MADEIRA_EXE alone...
var steamGame = LibraryEntry(title: "Steam game", relativePath: "Program Files (x86)/Steam/steamapps/common/Some Game", bits: 0)
steamGame.steamAppID = 4242
setenv("MADEIRA_EXE", "set-by-dock", 1); setenv("MADEIRA_STEAM_APPID", "1", 1); setenv("BCD_GAME_FOLDER", "set-by-dock", 1)
steamGame.configureLaunch()
expect(env("BCD_GAME_FOLDER") == "set-by-dock", "pool-fg: a Dock start's folder is MadeiraDock.configure's")
expect(env("MADEIRA_EXE") == "set-by-dock" && env("MADEIRA_STEAM_APPID") == nil, "Madeira Dock (the default): the profile sets nothing that starts")
// ...and "Start with: The game" starts the game's own program, with the game's own Steam identity.
steamGame.steamStart = "game"; steamGame.steamProgram = "bin/game.exe"; steamGame.steamProgramArguments = "-dx11 \"-name=a b\""
steamGame.steamProgramFolder = "data"
expect((try? steamGame.validate()) != nil, "a direct Steam start validates")
steamGame.configureLaunch()
let steamFolder = "C:\\Program Files (x86)\\Steam\\steamapps\\common\\Some Game"
expect(env("MADEIRA_EXE") == steamFolder + "\\bin\\game.exe", "The game: its program")
expect(env("MADEIRA_ARGS") == "-dx11 \"-name=a b\"", "The game: Steam's arguments verbatim")
expect(env("MADEIRA_STEAM_APPID") == "4242" && env("MADEIRA_STEAM_APPPATH") == steamFolder,
       "The game: its own App ID and install folder for the bridge")
expect(env("MADEIRA_WORKDIR") == steamFolder + "\\data", "The game: Steam's working folder")
expect(env("BCD_GAME_FOLDER") == steamFolder, "pool-fg: The game's folder is its install folder, not its program's")
steamGame.steamProgramFolder = ""; steamGame.configureLaunch()
expect(env("MADEIRA_WORKDIR") == steamFolder, "working folder \"\": the install folder")
steamGame.steamProgramFolder = nil; steamGame.configureLaunch()
expect(env("MADEIRA_WORKDIR") == nil, "no working folder: the program's own (the bridge's default)")
expect(steamGame.windowsPath == steamFolder &&
       steamGame.launchRelativePath == "Program Files (x86)/Steam/steamapps/common/Some Game/bin/game.exe",
       "the entry keeps its install folder; only the launch path names the program")
steamGame.steamProgram = nil; steamGame.configureLaunch()
expect(env("MADEIRA_EXE") == steamFolder, "no program: the folder (ContentView refuses it first)")
game.configureLaunch()
expect(env("MADEIRA_STEAM_APPID") == nil && env("MADEIRA_STEAM_APPPATH") == nil && env("MADEIRA_WORKDIR") == nil,
       "any other launch clears the direct start's identity and folder")

// Engine switches: only x87 precision, and only when chosen (FEX's default otherwise).
expect(!game.reducedX87, "reduced-precision x87 is off for new entries")
setenv("FEX_X87REDUCEDPRECISION", "1", 1)
game.applyEnvironment()
expect(env("FEX_X87REDUCEDPRECISION") == nil, "x87: nothing exported unless chosen")
expect(env("MADEIRA_CPU_COUNT") == nil && env("DXMT_D9_ANISO_LIMIT") == nil, "no other engine switches are exported")
expect(env("MADEIRA_FASTSYNC") == "auto" && env("MADEIRA_FASTSYNC_SEM") == nil,
       "no sync keys (Fastsync, the default): fastsync exported, semaphore waits left to bcd.cfg")
expect(LogStore.shared.lines.last == "[display-shape] resolution=1280x720 mode=fit", "the profile's display shape is logged")
// Fastsync's per-game switches: exported only when Settings chose Fastsync.
MadeiraConfig.values = ["inproc-sync": "0"]
unsetenv("MADEIRA_FASTSYNC"); unsetenv("MADEIRA_FASTSYNC_SEM"); game.applyEnvironment()
expect(env("MADEIRA_FASTSYNC") == nil && env("MADEIRA_FASTSYNC_SEM") == nil, "Wine standard sync: no fastsync switches")
MadeiraConfig.values = ["inproc-sync": "0", "env.MADEIRA_FASTSYNC": "auto"]
game.applyEnvironment()
expect(env("MADEIRA_FASTSYNC") == "auto" && env("MADEIRA_FASTSYNC_SEM") == nil,
       "Fastsync: fast synchronization on by default (the chosen mode), semaphore waits left to bcd.cfg")
game.fastSync = false; game.semaphoreFastPath = true; game.applyEnvironment()
expect(env("MADEIRA_FASTSYNC") == "0" && env("MADEIRA_FASTSYNC_SEM") == "1", "Fastsync: the game's own switches are exported")
MadeiraConfig.values = ["inproc-sync": "1", "env.MADEIRA_FASTSYNC": "auto"]
unsetenv("MADEIRA_FASTSYNC"); unsetenv("MADEIRA_FASTSYNC_SEM"); game.applyEnvironment()
expect(env("MADEIRA_FASTSYNC") == nil && env("MADEIRA_FASTSYNC_SEM") == nil, "Madsync on: the game's fastsync switches are not exported")
MadeiraConfig.values = [:]; game.fastSync = nil; game.semaphoreFastPath = nil
game.reducedX87 = true; game.applyEnvironment()
expect(env("FEX_X87REDUCEDPRECISION") == "1", "reduced x87 exported when chosen")
game.reducedX87 = false
// This game's own config lines: handed over at every launch, nil when there are none.
game.config = "fence-chain = 6"; game.applyEnvironment()
expect(MadeiraConfig.game == "fence-chain = 6", "the game's own config is applied at launch")
game.config = nil; game.applyEnvironment()
expect(MadeiraConfig.game == nil, "a game without its own config clears the previous one")
game.metalFXUpscale = 1.5; game.config = "metalfx-upscale = 2"; game.applyEnvironment()
expect(MadeiraConfig.game == "metalfx-upscale = 1.5\nmetalfx-upscale = 2", "MetalFX upscaling comes first, so the game's own line wins")
game.metalFXUpscale = nil; game.config = nil
// FPS limit: 30 needs DXMT's 30 FPS cap; without it a saved 30 runs as 60.
game.fpsMode = 3; game.applyEnvironment()
expect(vsync == 3, "30 FPS applied when DXMT has the cap")
ProMotionIntent.has30Cap = false; game.applyEnvironment()
expect(vsync == 1, "a saved 30 FPS runs as 60 without DXMT's 30 FPS cap")
ProMotionIntent.has30Cap = true
// 40 needs DXMT's 40 FPS cap and a 120 Hz panel; without them a saved 40 runs as 60.
game.fpsMode = 4; game.applyEnvironment()
expect(vsync == 4, "40 FPS applied when it is offered")
expect((try? game.validate()) != nil, "a 40 FPS profile validates")
ProMotionIntent.has40Cap = false; game.applyEnvironment()
expect(vsync == 1, "a saved 40 FPS runs as 60 without the 40 FPS cap")
ProMotionIntent.has40Cap = true; game.fpsMode = 1; game.applyEnvironment()
expect(vsync == 1, "60 FPS applied")
// "XInput and DirectInput": MADEIRA_DINPUT_PAD for that game's launch only; the
// next launch without the choice clears it unless bcd.cfg sets it.
game.controllerMode = "dinput"; game.applyEnvironment()
expect(env("MADEIRA_DINPUT_PAD") == "1", "the DirectInput choice exports MADEIRA_DINPUT_PAD=1")
game.controllerMode = nil; game.applyEnvironment()
expect(env("MADEIRA_DINPUT_PAD") == nil, "a game without the choice does not inherit MADEIRA_DINPUT_PAD")
game.controllerMode = "keys"; game.applyEnvironment()
expect(env("MADEIRA_DINPUT_PAD") == nil, "keyboard-and-mouse mode exports no DirectInput pad")
setenv("MADEIRA_DINPUT_PAD", "1", 1); MadeiraConfig.values["env.MADEIRA_DINPUT_PAD"] = "1"
game.controllerMode = nil; game.applyEnvironment()
expect(env("MADEIRA_DINPUT_PAD") == "1", "bcd.cfg's own MADEIRA_DINPUT_PAD is left alone")
MadeiraConfig.values["env.MADEIRA_DINPUT_PAD"] = nil; unsetenv("MADEIRA_DINPUT_PAD")
// Library files written before the controller choices decode with none.
let older = #"{"id":"6F9619FF-8B86-D011-B42D-00C04FC964FF","title":"Old","relativePath":"a/b.exe","bits":64,"arguments":"","resolution":"944x656","fpsMode":1,"reducedX87":false,"liveLogs":false,"performance":false,"touchControls":false}"#
let decodedOld = try? JSONDecoder().decode(LibraryEntry.self, from: Data(older.utf8))
expect(decodedOld != nil && decodedOld?.controllerMode == nil && decodedOld?.controllerBinds == nil && decodedOld?.padMouseVertical == nil
       && decodedOld?.launchMode == nil, "an entry without controller or ml1163 keys decodes")

// Validation.
expect((try? game.validate()) != nil, "a normal profile validates")
var bad = game; bad.arguments = "\"unbalanced"
expect((try? bad.validate()) == nil, "unbalanced quotes refused")
bad = game; bad.arguments = (0..<65).map { "a\($0)" }.joined(separator: " ")
expect((try? bad.validate()) == nil, "more than 64 arguments refused")
bad = game; bad.resolution = "10x10"
expect((try? bad.validate()) == nil, "invalid size refused")
bad = game; bad.fpsMode = 7
expect((try? bad.validate()) == nil, "invalid frame limit refused")

// ml1163: a game's launch options (desktop or direct, .bat/.cmd, working
// folder, services batch).
game.configureLaunch()
expect(env("MADEIRA_WORKDIR") == nil, "a game started directly in its own folder: the bridge's default, nothing exported")
expect(game.launchMode == nil && game.servicesScript == nil, "new entries: no ml1163 options")
var inDesk = game; inDesk.launchMode = "desktop"; inDesk.arguments = "-windowed"
inDesk.configureLaunch()
expect(env("MADEIRA_EXE") == "explorer.exe" && env("MADEIRA_DESKTOP") == "1"
       && env("MADEIRA_ARGS") == "/desktop=shell,1280x720 \"C:\\Games\\Some Game\\bin\\game.exe\" -windowed",
       "desktop mode: explorer with the quoted exe and its arguments (\(env("MADEIRA_ARGS") ?? "nil"))")
inDesk.workingDirectory = "C:\\Games\\Some Game"; inDesk.configureLaunch()
expect(env("MADEIRA_WORKDIR") == "C:\\Games\\Some Game", "a chosen working folder is exported")
var bat = LibraryEntry(title: "Run", relativePath: "Games/Tool/run game.bat", bits: 0)
bat.resolution = "1280x720"; bat.arguments = "fast"
expect(bat.isBatch && LibraryEntry(title: "C", relativePath: "a/b.CMD", bits: 0).isBatch && !game.isBatch, ".bat and .cmd are batch files")
bat.configureLaunch()
expect(env("MADEIRA_EXE") == "C:\\windows\\system32\\cmd.exe" && env("MADEIRA_ARGS") == "/c \"C:\\Games\\Tool\\run game.bat\" fast"
       && env("MADEIRA_DESKTOP") == nil && env("MADEIRA_WORKDIR") == "C:\\Games\\Tool", "direct .bat: cmd.exe /c, in its folder")
bat.launchMode = "desktop"; bat.configureLaunch()
expect(env("MADEIRA_ARGS") == "/desktop=shell,1280x720 cmd /c \"C:\\Games\\Tool\\run game.bat\" fast", "desktop .bat: cmd /c inside the desktop")
// Round 630 (agent G1 S6; 4VHEPN, Q6Q7Q8): a batch path with ( ) & and the like is CALLed, or cmd.exe strips its quotes.
var batX86 = LibraryEntry(title: "MW4", relativePath: "Program Files (x86)/Steam/steamapps/common/CoD-MW4/!start_sp26.bat", bits: 0)
batX86.resolution = "1280x720"; batX86.arguments = "fast"
batX86.configureLaunch()
expect(env("MADEIRA_EXE") == "C:\\windows\\system32\\cmd.exe"
       && env("MADEIRA_ARGS") == "/c call \"C:\\Program Files (x86)\\Steam\\steamapps\\common\\CoD-MW4\\!start_sp26.bat\" fast",
       "direct .bat in a folder with parentheses: /c call \"path\" (\(env("MADEIRA_ARGS") ?? "nil"))")
batX86.launchMode = "desktop"; batX86.configureLaunch()
expect(env("MADEIRA_ARGS") == "/desktop=shell,1280x720 cmd /c call \"C:\\Program Files (x86)\\Steam\\steamapps\\common\\CoD-MW4\\!start_sp26.bat\" fast",
       "desktop .bat in a folder with parentheses: cmd /c call \"path\"")
var svc = inDesk; svc.startServices = true
let script = svc.servicesScript ?? ""
expect(script.hasPrefix("@echo off\r\n") && script.contains("start \"\" \"C:\\windows\\system32\\services.exe\"\r\n")
       && script.contains("cd /d \"C:\\Games\\Some Game\"\r\n")
       && script.hasSuffix("start \"\" \"C:\\Games\\Some Game\\bin\\game.exe\" -windowed\r\n"), "services batch: services, cd, start the game")
expect(svc.launchArguments == "/desktop=shell,1280x720 cmd /c \"C:\\bcd-games\\\(svc.id.uuidString).bat\"",
       "services: the desktop runs the batch, which carries the arguments")
// A local Rockstar batch is prepared after the effective profile is exported.
let servicesKey = "env.MADEIRA_ROCKSTAR_LOCAL_SERVICES"
var rockstar = LibraryEntry(title: "Local Rockstar", relativePath: "Games/Test/PlayGTAV.exe", bits: 64)
let batchURL = LibraryEntry.hostURL(ofWindowsPath: rockstar.servicesScriptPath)!
expect((try? rockstar.validate()) != nil && !FileManager.default.fileExists(atPath: batchURL.path),
       "initial local launch validation does not write a batch from a stale profile")
MadeiraConfig.gameValues = [servicesKey: "1"]
expect((try? rockstar.prepareServicesScript()) != nil, "a late services setting writes its batch")
rockstar.configureLaunch()
expect(env("MADEIRA_ARGS")?.contains(rockstar.servicesScriptPath) == true
       && (try? String(contentsOf: batchURL, encoding: .utf8))?.contains("services.exe") == true,
       "the effective command points to the batch that was written")
rockstar.config = servicesKey + " = 1"
MadeiraConfig.gameValues = [servicesKey: "0"]
expect(!rockstar.wantsRockstarServices, "the launch profile can explicitly turn off the entry setting")
MadeiraConfig.gameValues = [:]
expect(rockstar.wantsRockstarServices, "an entry setting applies when the launch profile has no override")
rockstar.startServices = false
expect(rockstar.servicesScript == nil, "the explicit entry switch still takes precedence")
rockstar.startServices = nil
try! FileManager.default.removeItem(at: batchURL)
try! FileManager.default.createDirectory(at: batchURL, withIntermediateDirectories: false)
expect((try? rockstar.prepareServicesScript()) == nil, "a failed batch write is reported before launch")
// Round 625 (owner's item 25): the EA app's and Battle.net's entries set Wine's PunkBuster stubs to start on demand, only when the key
// exists; a name outside [A-Za-z0-9_] is dropped; every other entry's batch is byte for byte what it was.
expect(svc.demandStartServices == nil && !script.contains("reg "), "no list: no reg line, the batch as before")
var quiet = svc; quiet.demandStartServices = ["PnkBstrA", "PnkBstrB", "bad name", "x&y"]
let quietScript = quiet.servicesScript ?? ""
let pnkA = "reg query \"HKLM\\System\\CurrentControlSet\\Services\\PnkBstrA\" >nul 2>&1 && reg add \"HKLM\\System\\CurrentControlSet\\Services\\PnkBstrA\" /v Start /t REG_DWORD /d 3 /f >nul\r\n"
let pnkB = pnkA.replacingOccurrences(of: "PnkBstrA", with: "PnkBstrB")
expect(quietScript.contains(pnkA) && quietScript.contains(pnkB) && !quietScript.contains("bad name") && !quietScript.contains("x&y")
       && quietScript.components(separatedBy: "reg add").count == 3
       && quietScript.range(of: pnkB)!.upperBound <= quietScript.range(of: "start \"\" \"C:\\windows\\system32\\services.exe\"")!.lowerBound
       && quietScript.replacingOccurrences(of: pnkA, with: "").replacingOccurrences(of: pnkB, with: "") == script,
       "the two stubs on demand before services.exe, nothing else changed (\(quietScript))")
var svcBat = bat; svcBat.startServices = true; svcBat.launchMode = nil
expect(svcBat.servicesScript?.hasSuffix("call \"C:\\Games\\Tool\\run game.bat\" fast\r\n") == true
       && svcBat.launchArguments == "/c \"C:\\bcd-games\\\(svcBat.id.uuidString).bat\"", "services + .bat: CALLed from the batch")
// cmd expands '%' in a batch file, and CALL expands its line once more.
var pct = svc; pct.title = "50%~ off"; pct.workingDirectory = "C:\\Games\\100% Juice"; pct.arguments = "-zoom=100%"
let pctScript = pct.servicesScript ?? ""
expect(pctScript.contains("rem Generated by BCD (ml1163) for 50%%~ off;") && pctScript.contains("cd /d \"C:\\Games\\100%% Juice\"\r\n")
       && pctScript.hasSuffix("start \"\" \"C:\\Games\\Some Game\\bin\\game.exe\" -zoom=100%%\r\n"), "services batch: every '%' doubled")
// The details page's command line: upstream's "<program> <arguments>" for a direct
// start, else what starts the program (explorer.exe, cmd.exe, the services batch).
var direct = game; direct.arguments = "-windowed"
expect(direct.commandPreview == "game.exe -windowed", "command line, direct: the program and its arguments (\(direct.commandPreview))")
expect(inDesk.commandPreview == "explorer.exe /desktop=shell,1280x720 \"C:\\Games\\Some Game\\bin\\game.exe\" -windowed",
       "command line, Wine desktop: explorer's whole command (\(inDesk.commandPreview))")
expect(bat.commandPreview == "explorer.exe /desktop=shell,1280x720 cmd /c \"C:\\Games\\Tool\\run game.bat\" fast"
       && svcBat.commandPreview.hasPrefix("cmd.exe /c \"C:\\bcd-games\\"), "command line: a batch file through cmd")
expect(svc.commandPreview.hasSuffix(".bat\"\n(the batch runs services.exe first, then game.exe -windowed)"),
       "command line, services batch: what the batch starts too (\(svc.commandPreview))")
var pctBat = svcBat; pctBat.arguments = "100%"
expect(pctBat.servicesScript?.hasSuffix("call \"C:\\Games\\Tool\\run game.bat\" 100%%%%\r\n") == true, "services + .bat: '%' doubled twice on the CALL line")
// Round 620 (94E642): cmd.exe decodes a batch file in the console code page, so a non-ASCII folder or program comes from
// two environment variables (Unicode in the session environment); an ASCII one is written into the batch as before.
var cjk = LibraryEntry(title: "DNF", relativePath: "DNF60A4/1\u{70B9}\u{51FB}.bat", bits: 0); cjk.startServices = true
let cjkScript = cjk.servicesScript ?? ""
expect(cjkScript.contains("cd /d \"%BCD_SERVICES_DIR%\"\r\n") && cjkScript.hasSuffix("call \"%BCD_SERVICES_TARGET%\"\r\n")
       && cjkScript.allSatisfy({ $0.isASCII }), "services + non-ASCII .bat: an all-ASCII batch that names the two variables (\(cjkScript))")
expect(cjk.servicesScriptEnvironment == ["BCD_SERVICES_DIR": "C:\\DNF60A4", "BCD_SERVICES_TARGET": "C:\\DNF60A4\\1\u{70B9}\u{51FB}.bat"],
       "services + non-ASCII: the folder and the program in the environment (\(String(describing: cjk.servicesScriptEnvironment)))")
expect(svc.servicesScriptEnvironment == nil && svcBat.servicesScriptEnvironment == nil && game.servicesScriptEnvironment == nil,
       "an ASCII folder and program, or no services batch: no variables, the batch as before")
var cjkPct = cjk; cjkPct.workingDirectory = nil; cjkPct.relativePath = "DNF60A4/100%\u{70B9}.bat"
expect(cjkPct.servicesScriptEnvironment == nil && (cjkPct.servicesScript ?? "").contains("100%%%%"),
       "a non-ASCII name with '%' keeps the written batch (a variable would expand again on CALL)")
var desktopSvc = LibraryEntry.desktopEntry; desktopSvc.startServices = true; desktopSvc.launchMode = "desktop"
expect(desktopSvc.servicesScript == nil && desktopSvc.launchArguments.hasSuffix(" C:\\windows\\system32\\services.exe"),
       "the Desktop entry ignores the game launch options")
desktopSvc.configureLaunch()
expect(env("MADEIRA_WORKDIR") == nil, "the Desktop entry keeps explorer's default directory")
inDesk.workingDirectory = nil; inDesk.configureLaunch()
expect(env("MADEIRA_WORKDIR") == "C:\\Games\\Some Game\\bin", "desktop mode: the program's own folder is exported (explorer's is elsewhere)")
// ml1163's options on Steam games: "The game" takes them; a Madeira Dock start does not.
var steamDesk = steamGame; steamDesk.steamProgram = "bin/game.exe"; steamDesk.steamProgramFolder = nil; steamDesk.launchMode = "desktop"
steamDesk.configureLaunch()
expect(env("MADEIRA_EXE") == "explorer.exe" && env("MADEIRA_DESKTOP") == "1"
       && env("MADEIRA_ARGS") == "/desktop=shell,\(steamDesk.resolution) \"" + steamFolder + "\\bin\\game.exe\" -dx11 \"-name=a b\""
       && env("MADEIRA_WORKDIR") == steamFolder + "\\bin" && env("MADEIRA_STEAM_APPID") == "4242",
       "The game in the Wine desktop: its program, Steam's arguments, its folder, its identity (\(env("MADEIRA_ARGS") ?? "nil"))")
var steamDock = steamGame; steamDock.steamStart = nil; steamDock.launchMode = "desktop"; steamDock.startServices = true
steamDock.workingDirectory = "D:\\nowhere"
expect(!steamDock.usesLaunchOptions && !steamDock.runsInDesktop && steamDock.servicesScript == nil
       && (try? steamDock.validate()) != nil, "a Madeira Dock start ignores the ml1163 launch options")
bad = game; bad.launchMode = "sideways"
expect((try? bad.validate()) == nil, "an unknown launch mode is refused")
bad = game; bad.workingDirectory = "D:\\Games"
expect((try? bad.validate()) == nil, "a working folder off drive C: is refused")
bad = game; bad.workingDirectory = "C:\\madeira-no-such-folder-\(UUID().uuidString)"
expect((try? bad.validate()) == nil, "a missing working folder is refused")

// Library files: unknown keys (fields a newer or older build wrote) are ignored.
let json = """
{"id":"AF046C35-C32A-497B-92BC-0BBD14F8CB62","title":"T","relativePath":"a/b.exe","bits":64,"arguments":"",
 "resolution":"1024x768","fpsMode":3,"reducedX87":true,"fastSync":true,"liveLogs":false,"performance":false,
 "touchControls":true,"someNewerKey":42,"display":"fit","cpuCount":2}
"""
let decoded = try? JSONDecoder().decode(LibraryEntry.self, from: Data(json.utf8))
expect(decoded?.fpsMode == 3 && decoded?.reducedX87 == true && decoded?.touchControls == true,
       "decodes a file with unknown keys (including the fork's cpuCount and fastSync)")
expect(decoded?.displayMode == .fit && decoded?.controlOpacity == nil, "older files: Fit, default controls")
expect(decoded?.launchMode == nil && decoded?.workingDirectory == nil && decoded?.startServices == nil,
       "older files: no ml1163 launch options (a direct start in the program's folder)")
// Written by the fork's app: display mode, control opacity/size (anisotropy is ignored).
let fork = """
{"id":"AF046C35-C32A-497B-92BC-0BBD14F8CB63","title":"T","relativePath":"a/b.exe","bits":32,"arguments":"",
 "resolution":"1560x720","display":"aspect","fpsMode":1,"reducedX87":true,"fastSync":true,"liveLogs":false,
 "performance":false,"touchControls":false,"controlOpacity":0.4,"controlSize":1.5,"anisotropyLimit":4,"extendedModes":false}
"""
let forked = try? JSONDecoder().decode(LibraryEntry.self, from: Data(fork.utf8))
expect(forked?.displayMode == .aspect && forked?.resolution == "1560x720", "display mode and resolution decode")
expect(forked?.controlOpacity == 0.4 && forked?.controlSize == 1.5, "control opacity and size decode")
expect(forked?.controlLayout == nil, "older files: no remembered controller layout")
var picked = forked!; picked.controlLayout = "builtin.xbox"
let pickedBack = (try? JSONEncoder().encode(picked)).flatMap { try? JSONDecoder().decode(LibraryEntry.self, from: $0) }
expect(pickedBack?.controlLayout == "builtin.xbox", "a game remembers its controller layout")
var odd = forked!; odd.display = "sideways"
expect(odd.displayMode == .fit, "an unknown display mode falls back to Fit")
let saved = try? JSONEncoder().encode(forked!)
let again = saved.flatMap { try? JSONDecoder().decode(LibraryEntry.self, from: $0) }
expect(again?.display == "aspect" && again?.controlSize == 1.5, "the profile encodes its display and control choices")

// Layout: the presented rect and the touch mapping for each mode.
let guest = CGSize(width: 1280, height: 720), view = CGRect(x: 0, y: 0, width: 844, height: 390)
func near(_ a: CGFloat, _ b: CGFloat) -> Bool { abs(a - b) < 0.5 }
let fit = GameSurfaceLayout.rect(guest: guest, bounds: view, mode: .fit)
expect(near(fit.height, 390) && near(fit.width, 693.3) && near(fit.minX, 75.3), "Fit letterboxes at the guest's shape")
let fill = GameSurfaceLayout.rect(guest: guest, bounds: view, mode: .fill)
expect(near(fill.width, 844) && near(fill.height, 474.75) && fill.minY < 0, "Fill covers the view and crops")
expect(GameSurfaceLayout.rect(guest: guest, bounds: view, mode: .stretch) == view, "Stretch is the view")
let drawn = CGSize(width: 1024, height: 768)
let aspect = GameSurfaceLayout.rect(guest: guest, aspect: drawn, bounds: view, mode: .aspect)
expect(near(aspect.width / aspect.height * 3, 4) && near(aspect.height, 390), "Aspect follows the drawn shape")
expect(GameSurfaceLayout.rect(guest: guest, bounds: view, mode: .aspect) == fit, "Aspect is Fit until a frame is drawn")
let centre = GameSurfaceLayout.map(point: CGPoint(x: 422, y: 195), guest: guest, bounds: view, mode: .fit)
expect(near(centre.x, 640) && near(centre.y, 360), "the centre maps to the guest's centre")
let bar = GameSurfaceLayout.map(point: CGPoint(x: 10, y: 10), guest: guest, bounds: view, mode: .fit)
expect(bar.x == 0 && near(bar.y, 18.5), "a touch in the letterbox clamps to the edge")
let corner = GameSurfaceLayout.map(point: CGPoint(x: 844, y: 390), guest: guest, bounds: view, mode: .stretch)
expect(corner.x == 1279 && corner.y == 719, "mapping clamps to the last guest pixel")
let phone = GuestDisplay.defaultMode(forLandscapeView: CGSize(width: 844, height: 390))
let tablet = GuestDisplay.defaultMode(forLandscapeView: CGSize(width: 1024, height: 768))
expect(phone.w == 1280 && phone.h == 720, "phone default mode is 1280x720")
expect(tablet.w == 1152 && tablet.h == 864, "4:3 default mode is 1152x864 (cheapest 4:3 of at least 0.9 MP)")
expect(DisplayMode.allCases.map { $0.label } == ["Fit", "Fill", "Stretch", "Aspect"], "the four Aspect & scaling choices")

// ml1172: Resolution choices from the device's screen (points: shape; pixels: native).
typealias RC = ResolutionChoices
func screenOf(_ pw: CGFloat, _ ph: CGFloat, _ nw: CGFloat, _ nh: CGFloat) -> RC.Screen {
    RC.Screen(points: CGSize(width: pw, height: ph), pixels: CGSize(width: nw, height: nh))
}
func sizes(_ g: RC.Group) -> [String] { g.choices.map(\.value) }
let ipad = screenOf(1180, 820, 2360, 1640)          // 11-inch iPad
let ipad13 = screenOf(1376, 1032, 2752, 2064)       // 13-inch iPad, 4:3
let phone16 = screenOf(956, 440, 2868, 1320)        // iPhone 16 Pro Max, 19.5:9
let ig = RC.groups(for: ipad)
expect(RC.defaultSize(for: ipad) == (1152, 800), "iPad 11: default 1152x800 (720p's pixels)")
expect(sizes(ig[0]) == ["944x656", "1152x800", "1728x1200", "2360x1640"], "iPad 11: screen-shaped choices, then native")
expect(ig[0].choices.map(\.label) == ["944×656 · light", "1152×800 · default", "1728×1200 · ≈1080p", "2360×1640 · native"],
       "iPad 11: labels name each level")
expect(ig.map(\.title) == ["This screen's shape", "16:9 widescreen · bars above and below", "4:3 classic · bars at the sides"],
       "iPad 11: group titles say how the PC shapes fit")
expect(sizes(ig[1]) == ["960x540", "1280x720", "1600x900", "1920x1080", "2560x1440"] && sizes(ig[2]) == ["640x480", "800x600", "1024x768", "1280x960"],
       "iPad 11: the 16:9 and 4:3 sizes")
expect(!RC.fills(1408, 648, screen: ipad) && RC.fills(1408, 648, screen: phone16), "1408x648 is a phone's shape, not an iPad's")
expect(RC.defaultSize(for: phone16) == (1408, 648) && sizes(RC.groups(for: phone16)[0]) == ["1168x536", "1408x648", "1568x720", "2120x976", "2868x1320"],
       "iPhone 16 Pro Max: its own shape; the default stays 1408x648, its ≈720p; 720 lines for games that need them")
expect(RC.groups(for: phone16)[0].choices[2].label == "1568×720 · 720 lines" && RC.screen720(for: phone16)! == (1568, 720)
       && RC.screen720(for: ipad) == nil && RC.screen720(for: screenOf(667, 375, 1334, 750)) == nil,
       "720 lines only where the default has fewer (a phone), in the screen's shape")
let g13 = RC.groups(for: ipad13)
expect(g13[2].title == "4:3 classic · fills this screen" && RC.defaultSize(for: ipad13).h > 0, "iPad 13: 4:3 fills the screen")
let seG = RC.groups(for: screenOf(667, 375, 1334, 750))
expect(sizes(seG[0]).contains("1280x720") && !sizes(seG[1]).contains("1280x720") && seG[1].title.hasSuffix("fills this screen"),
       "iPhone SE: 1280x720 listed once, in its own shape")
expect(sizes(seG[0]).last == "1334x750" && !sizes(seG[0]).contains("1920x1080"), "iPhone SE: nothing past native")
expect(RC.extra("1408x648", in: ig, note: "saved")?.label == "1408×648 · saved" && RC.extra("944x656", in: ig, note: "saved") == nil
       && RC.extra("junk", in: ig, note: "saved") == nil, "a saved size none of the choices has is listed once")
expect(RC.metalFX(for: ipad, in: ig)?.label == "688×480 · for MetalFX 1.5×" && RC.metalFX(for: ipad13, in: g13) == nil
       && RC.metalFX(for: phone16, in: RC.groups(for: phone16))?.value == "1040x480",
       "MetalFX 1.5×: the screen's shape at 480 lines, not repeated where 4:3 already has 640x480")

// Controller navigation.
let c = LibraryController.shared
var got: [String] = []
let sub = c.commands.sink { got.append($0) }
func pump() { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }
c.configure(enabled: true, ownsInput: true)
c.sample(buttons: 0x0001, lx: 0, ly: 0); c.sample(buttons: 0, lx: 0, ly: 0)
c.sample(buttons: 0, lx: 30000, ly: 0); c.sample(buttons: 0, lx: 0, ly: 0)
c.sample(buttons: 0x1000, lx: 0, ly: 0); c.sample(buttons: 0, lx: 0, ly: 0)
pump()
expect(got == ["up", "right", "accept"], "library owns input: d-pad, stick and A navigate (\(got))")
expect(c.ownsInput, "library owns input")
// The Arcade rail uses the same live sampler on either side, in both phone layouts.
// Exercise individual presses and releases so a held face button cannot fire twice.
for duo in [false, true] {
    LibraryController.duoNavigation = duo
    for owns in [true, false] {
        c.configure(enabled: true, ownsInput: owns)
        got = []
        for mask: UInt16 in [1, 2, 4, 8, 0x1000, 0x2000, 0x100, 0x200, 0x4000, 0x8000, 0x10] {
            c.sample(buttons: mask, lx: 0, ly: 0)
            c.sample(buttons: mask, lx: 0, ly: 0)
            c.sample(buttons: 0, lx: 0, ly: 0)
        }
        for (x, y): (Int16, Int16) in [(0, 28000), (0, -28000), (-28000, 0), (28000, 0)] {
            c.sample(buttons: 0, lx: x, ly: y)
            c.sample(buttons: 0, lx: 0, ly: 0)
        }
        pump()
        let expected = ["up", "down", "left", "right", "accept", "back", "tab-previous", "tab-next",
                        "x", "add", "menu", "up", "down", "left", "right"]
        expect(got == (owns ? expected : []), "pad routes in menus and gameplay, Duo=\(duo) owns=\(owns): \(got)")
    }
}
LibraryController.duoNavigation = false
got = []
c.configure(enabled: true, ownsInput: false)
c.sample(buttons: 0x0010, lx: 0, ly: 0); c.sample(buttons: 0, lx: 0, ly: 0)
c.sample(buttons: 0x0030, lx: 0, ly: 0); c.sample(buttons: 0, lx: 0, ly: 0)
pump()
expect(got == ["menu"], "in a session only Back+Start opens the menu (\(got))")
expect(!c.ownsInput, "the game owns input in a session")
got = []
c.configure(enabled: false, ownsInput: true)
c.sample(buttons: 0x1000, lx: 0, ly: 0); pump()
expect(got.isEmpty && !c.ownsInput, "developer interface: no navigation")
_ = sub
exit(failed == 0 ? 0 : 1)
'''

c_src = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
'''
start = bridge.index('static uint64_t g_launch_exit')
end = bridge.index('static char *g_prefix_path')
c_src += 'void wine_launched_process_did_exit(int status);\nvoid wine_exit_status_reset(void);\nint wine_crash_exit_status(uint32_t *status);\n'
# round 577: the hook also hands the end to wine_session_note_launch_exit (checked in check-session-end.py); a stub here
c_src += 'static int g_noted_status = -1;\nvoid wine_session_note_launch_exit(int status) { g_noted_status = status; }\n'
c_src += bridge[start:end]
c_src += r'''
static int failed;
static void expect(int cond, const char *what) { printf("%s: %s\n", cond ? "PASS" : "FAIL", what); if (!cond) failed++; }
int main(void) {
    uint32_t status = 0;
    wine_exit_status_reset();
    expect(!wine_crash_exit_status(&status), "nothing recorded at the start of a session");
    wine_launched_process_did_exit(0);
    expect(g_noted_status == 0, "round 577: every end, error or not, is also handed to the session-end bookkeeping");
    expect(!wine_crash_exit_status(&status), "clean exit: no report");
    wine_launched_process_did_exit(0x40010004);
    expect(!wine_crash_exit_status(&status), "an informational status is not an error");
    wine_launched_process_did_exit((int)0xC0000005);
    expect(wine_crash_exit_status(&status) && status == 0xC0000005u, "the launched program's error status is recorded");
    expect(wine_crash_exit_status(NULL), "a NULL status pointer is allowed");
    wine_exit_status_reset();
    expect(!wine_crash_exit_status(&status), "reset clears the status");
    return failed ? 1 : 0;
}
'''

with tempfile.TemporaryDirectory() as tmp:
    sp = Path(tmp) / 'frontend.swift'
    sp.write_text(swift)
    r = subprocess.run(['swift', str(sp), str(Path(tmp) / 'drive_c')], capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    if r.returncode:
        sys.stdout.write(r.stderr[-4000:])
        failures.append('swift harness')
    cp = Path(tmp) / 'exit.c'
    cp.write_text(c_src)
    exe = Path(tmp) / 'exit'
    r = subprocess.run(['cc', '-std=c11', '-Wall', '-Werror', '-D_DEFAULT_SOURCE', '-o', str(exe), str(cp)],
                       capture_output=True, text=True)
    if r.returncode:
        sys.stdout.write(r.stderr[-4000:])
        failures.append('C harness build')
    else:
        r = subprocess.run([str(exe)], capture_output=True, text=True)
        sys.stdout.write(r.stdout)
        if r.returncode:
            failures.append('C harness')

wrapper = block(server, 'void process_exit_wrapper( int status )')
initial = wrapper[wrapper.index('    else\n    {'):]
check('wine_launched_process_did_exit( status );' in initial and wrapper.count('wine_launched_process_did_exit( status );') == 1,
      'ntdll reports only the initial (app-launched) process exit, from the no-slot branch')
# (Scoped to the initial-process branch, which is what the hook is called from: the whole file names ImagePathName
# elsewhere since the spawn-cwd line, so the old whole-file test had been failing without anything being wrong.)
check('__attribute__((weak))' in initial and 'ImagePathName' not in initial and 'wine_process_did_' not in server,
      'the hook is weak and gets no image name')
check('madeira_exit_is_helper' not in bridge and '.exe"' not in bridge[bridge.index('static uint64_t g_launch_exit'):bridge.index('static char *g_prefix_path')],
      'no program-name list in the exit report')
check('MadeiraConfig.flag("MADEIRA_PROMOTE", fallback: false)' in fps,
      'holding the display at its maximum rate is opt-in (MADEIRA_PROMOTE)')
check('if mode == 1 { return holdMaximum ? panelMaxFPS : 0 }' in fps, 'no display link in the 60 cap by default')
check('__attribute__((weak)) void madeira_set_display_max_fps' in shim and 'static var has30Cap' in fps
      and 'ProMotionIntent.has30Cap || entry.fpsMode == 3' in (root / 'app/Madeira/BCDGamePageLive.swift').read_text(),
      'the 30 FPS cap is offered only with DXMT support (BCD\'s game page; the classic picker is deleted)')
check('__attribute__((weak)) int madeira_dxmt_has_40_cap(void) {\n    return 0;' in shim
      and 'madeira_dxmt_has_40_cap() != 0 && panelMaxFPS >= 120' in fps
      and 'ProMotionIntent.has40Cap || entry.fpsMode == 4' in (root / 'app/Madeira/BCDGamePageLive.swift').read_text(),
      'the 40 FPS cap is offered only with DXMT support and a 120 Hz panel (BCD\'s game page)')
check('BCDLiveFrontEnd(play: launchLibraryEntry' in content and 'LibraryView(' not in content,
      "ContentView shows BCD's interface (the library engine's only face since wave 3, 2026-10-19)")
check('runWineFullSequence(profile: entry)' in content and 'profile.applyEnvironment()' in content,
      'library launches use the shared launch path with the profile applied')
# (The developer interface and its Switch to the Library button are deleted in wave 3.)
loop = bridge.index('for (NSString *raw in [text componentsSeparatedByCharactersInSet:')
snap = bridge.find('game_set[i] = getenv(per_launch[i]) != NULL;')
bat_add = lib[lib.index('if ["bat", "cmd"].contains(url.pathExtension.lowercased())'):]
bat_add = bat_add[:bat_add.index('let h = try FileHandle(forReadingFrom: url)')]
check('launchMode' not in bat_add, 'an added .bat/.cmd starts directly by default, like every entry (upstream has no other mode)')
check(0 <= snap < loop and 'getenv(per_launch[i])' not in bridge[loop:bridge.index('setenv(k.UTF8String, v.UTF8String, 1);', loop)],
      "ml1184: the per-launch keys a game set are noted before bcd.cfg's env lines run, so a later cfg line still wins")
# ml1184: every switch a game's page exports is one of those keys, and is cleared when the session ends.
per_launch = set(re.findall(r'"([A-Z0-9_]+)"', block(bridge, 'static const char *const per_launch[] =')))
exported = set(re.findall(r'setenv\("([A-Z0-9_]+)"', block(lib, 'func applyEnvironment()')))
# round 577: the end work lives in wine_session_end (shared by the boot thread's tail and wine_session_abandon)
ended = bridge[bridge.index('static void wine_session_end(void)\n{'):]
ended = set(re.findall(r'unsetenv\("([A-Z0-9_]+)"\)', ended[:ended.index('stopping wineserver')]))
check(exported and exported <= per_launch and per_launch <= ended,
      "ml1184: the per-launch list holds every key applyEnvironment exports, and the session's end unsets them "
      "(missing: %s)" % sorted((exported - per_launch) | (per_launch - ended)))
check('LibraryController.shared' in gamepad and 'library.ownsInput' in gamepad,
      'player 1 pad drives the library and is neutral while the library owns input')

# The options restored from the fork's app. Wave 3 (2026-10-19): the classic Game details page (LibraryDetail), the in-game
# menu (LibraryHUD) and the Settings form are deleted; BCD's game page (BCDGamePageLive.swift) and in-game menu offer the
# same options, checked below against its code.
page = (root / 'app/Madeira/BCDGamePageLive.swift').read_text()
model = block(lib, 'final class LibraryModel: ObservableObject')
check('BCDGameSetting(id: "resolution", title: "Resolution"' in page and 'Desktop size' not in lib,
      'game page: one Resolution choice for every entry (not only the Desktop)')
check('ResolutionChoices.groups()' in page and 'ResolutionChoices.extra(entry.resolution, in: groups, note: "saved")' in page
      and 'presetResolutions' not in lib and 'MADEIRA_SCREEN_SHAPE_RESOLUTION' not in lib,
      "ml1172: the game page lists this device's Resolution choices, grouped")
check('ResolutionChoices.metalFX(in: groups)' in page and 'entry.metalFXUpscale == 1.5 || entry.resolution == shape.value' in page,
      'game page: the MetalFX 1.5× screen shape while MetalFX 1.5× is chosen (or saved), not also as "saved"')
reset = block(model, 'private func resetPhoneResolution(')
check('resetPhoneResolution()' in block(model, 'private init()') and 'ResolutionChoices.fills(1408, 648)' in reset
      and 'madeira.ml1172.resolution-reset' in reset and 'guard persist(next) else { return }' in reset,
      'ml1172: 1408x648 entries are reset once on a screen of another shape')
check('id: "scaling", title: "Scaling"' in page and 'DisplayMode.allCases' in page, 'game page: Aspect & scaling')
check('id: "opacity"' in page and 'id: "size"' in page and 'case "opacity":' in page and 'case "size":' in page,
      'game page: touch-control opacity and size')
sessionlive = (root / 'app/Madeira/BCDSessionLive.swift').read_text()
check('MADEIRA_SESSION_TOOLS' in sessionlive and 'DisplayMode' in sessionlive,
      'in-game menu: Aspect & scaling (MADEIRA_SESSION_TOOLS)')
check('kind: .custom("touch")' in sessionlive and 'BCDTouchMenuSectionLive(closeMenu:' in sessionlive,
      'in-game menu: the touch controls (opacity and size) are BCD\'s touch section')
check('case .absolute: input.mode = .absolute' in (root / 'app/Madeira/BCDSettingsLive.swift').read_text()
      and 'case .touch: input.mode = .touch' in (root / 'app/Madeira/BCDSettingsLive.swift').read_text()
      and 'case .relative: input.mode = .relative' in (root / 'app/Madeira/BCDSettingsLive.swift').read_text(),
      'pointer settings: Absolute, Relative and Touch (BCD\'s Settings › Controls)')
save = block(model, 'func saveCurrentProfile()')
check('entry.display = displayMode.rawValue' in save and 'entry.controlOpacity = opacity' in save
      and 'entry.controlSize = controls.sizeScale' in save, 'a session saves display mode, opacity and size to the game')
begin = block(model, 'func begin(_ entry: LibraryEntry')
check('displayMode = entry.displayMode' in begin and 'controls.sizeScale =' in begin and 'opacity =' in begin,
      "a session starts with the game's display mode, opacity and size")
check('GuestDisplay.configureSessionDefault(' in block(lib, 'func configureLaunch('),
      'every launch sets the virtual monitor from the Resolution')
# ml1163: a game's launch options in its page.
check('id: "start"' in page and 'case "start": change(game) { $0.launchMode = value == "desktop" ? "desktop" : nil }' in page
      and 'entry.workingDirectory = ' in page.replace('$0.workingDirectory = ', 'entry.workingDirectory = ') and 'Self.toggle("services", "Start Windows services first"' in page,
      'game page: start mode, working folder and services')
check('settings.append(BCDGameSetting(id: "command", title: "What starts", kind: .info,\n'
      '                                       value: dock ? "Steam starts the game (BCD Dock)" + (entry.arguments.isEmpty ? "" : " with " + entry.arguments) : entry.commandPreview))' in page,
      'game page: the command line shows what the next start runs, launch mode included (2026-11-20: a Dock start says Steam starts it, with its arguments)')
check('programExtensions: Set<String> = ["exe", "bat", "cmd"]' in model and 'programExtensions.contains(url.pathExtension.lowercased())' in lib,
      'the launch check accepts .bat and .cmd')
check('GameSurfaceLayout.rect(' in content and 'GameSurfaceLayout.map(' in content and 'effectiveDisplayMode()' in content
      and '* 1024 / r.width' not in content, 'the game view lays out and maps touches through GameSurfaceLayout')
check('if touchPointerMode && !pad && !onTV { touchModeBegan(touches); return }' in content,   # 2026-11-20: but for iPhone Duo's touchpad below the fold (BCDTabletopTouchpad); 2026-11-26: and TV mode's trackpad (BCDTVOutputLive)
      'the game view handles the Touch pointer mode')
check('static func diameter(' in content and 'library.opacity' in (root / 'app/Madeira/BCDTouchLive.swift').read_text(),
      "touch controls follow the session's size and opacity (BCD's controls, BCDTouchLive.swift)")

# Owner requests: Settings credits last, no drive_c note. Wave 3 (2026-10-19): the classic starting screen's glyph row
# (LibraryHUD) is deleted (BCD's starting screen is checked in check-bcd-session.py); the classic Settings form's Credits
# section is kept as a frozen reference (tests/fixtures/classic-credits.swift.txt, verbatim from the form at 0b287c31) and
# BCD's Settings › About (BCDSettingsLive.swift) must carry every word of it (check-bcd-settings.py compares them in order).
live_settings = (root / 'app/Madeira/BCDSettingsLive.swift').read_text()
last = (root / 'tests/fixtures/classic-credits.swift.txt').read_text()
check('header: { Text("Credits") }' in last, 'the classic Credits section (frozen) has its header')
for who in ('name: "Will Faust", handle: "willfaust"', 'name: "Nick", handle: "125hz"',
            'name: "Jfishin", handle: "Jfishin"', 'name: "Jesse", handle: "JesseLovelace"',
            'name: "Dan Perks", handle: "danperks"',
            'name: "spitefulowl", handle: "spitefulowl"',
            'name: "meshoklv", handle: "meshoklv"',
            'name: "TheHadesc", handle: "TheHadesc"'):
    check('MadeiraCredit(' + who in last and 'MadeiraCredit(' + who in live_settings, 'Settings credits (About): ' + who)
# The app is BCD, a fork (owner, 2026-10-18). Its credits start with the attribution
# LICENSE-BCD.md section 4(b) requires, word for word; the owner's real name never.
bcd = block(lib, 'struct BCDCredit: View')
lic = (root / 'LICENSE-BCD.md').read_text()
line = 'Includes work from BCD by thebcd69 (https://github.com/thebcd69/bcd-games)'
about = block(live_settings, 'struct BCDAboutCreditsLive: View')
check(line in lic and f'static let attribution = "{line}"' in bcd and 'Link(Self.attribution' in bcd
      and about.index('BCDCredit()') < about.index('MadeiraCredit('),
      'Settings credits: BCD first, with the LICENSE-BCD.md 4(b) attribution word for word')
# The owner's private names (the list stays out of the repository, read only where it exists)
# never appear in the credits.
needles_file = Path.home() / 'madeira-local' / 'state' / 'alpha-needles.txt'
private = ([l.strip().lower() for l in needles_file.read_text().splitlines() if l.strip() and not l.startswith('#')]
           if needles_file.exists() else [])
check(not any(n in about.lower() for n in private) and 'NO WARRANTY' in about and 'gnu.org/licenses/gpl-3.0' in about,
      'Settings credits: no private name; the GPL notice says there is no warranty and where the licence is')
# Credit where it is due, never renamed by a BCD sweep (legal audit, 2026-10-18): Madeira is
# Will Faust's, Madeira Dock is 125hz's, and the app says it is a fork of Madeira.
for words in ('role: "Created Madeira"', 'the game library and Madeira Dock (BCD Dock in this app)',
              'Madeira Dock starts for games whose Steam launch entries', 'BCD and Madeira are built on Wine',
              'A fork of Madeira by Will Faust and its contributors'):
    check(words in lib + live_settings, 'Settings credits keep the original names: ' + words)
check('Created BCD' not in lib + live_settings and 'BCD and BCD' not in lib + live_settings and 'fork of BCD' not in lib + live_settings,
      'Settings credits: no original work credited to BCD')
check('https://github.com/\\(handle)' in block(lib, 'struct MadeiraCredit: View'),
      'a credit links the GitHub account')
check('complete application folders' not in lib + live_settings, 'Settings: the drive_c note is removed')

print('check-frontend:', 'FAIL' if failures else 'PASS')
sys.exit(1 if failures else 0)
