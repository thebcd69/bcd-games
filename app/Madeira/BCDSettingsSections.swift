// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Portions copyright 2026 sky9662: touch acceleration from bcd-games #72, GPL-3.0-only, adapted by BCD on 2026-12-02.
// Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
// under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 Paulo Eduardo Correa (pauloec): the native iPhone Duo interface (Liquid Glass, system tabs, controller navigation, Windows desktop on Home), from thebcd69/bcd-games pull request #43; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 SeeTheBridges: the UIKit folder picker of Settings › Storage › External drives (BCDFolderPicker and
// chooseExternalFolder), from https://github.com/SeeTheBridges/bcd-games commit d20e8e28 (GPL-3.0); modified for BCD in November 2026.
// See THIRD-PARTY-NOTICES.md.

import SwiftUI
import UIKit
import UniformTypeIdentifiers

// Settings' sections (BCDSettings.swift draws the frame around them). Each section reads and
// changes the engine only through its backend protocol: BCDSettingsLive.swift implements them
// with the engine's own settings and functions, the preview app with sample data. The words
// on screen are all here, so the preview shows exactly what the app shows.

private func gigabytes(_ megabytes: Int) -> String { String(format: "%g GB", Double(megabytes) / 1024) }
private func memoryText(_ bytes: Int64) -> String { ByteCountFormatter.string(fromByteCount: bytes, countStyle: .memory) }

/// Graphics' frame caps, Controls' opacity and speed steps (frames a second, fractions, multiples).
private let frameCaps = [20, 24, 25, 30, 40, 60]   // round 707 (A2 F12, 140WHX): 20 and 25, which frame generation doubles to 40 and 50
private let opacitySteps = [0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]
private let speedSteps = [0.1, 0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 3.5, 4, 5, 6, 7, 8]

/// Storage's words for the engine's items, by id.
private let storageWords: [String: (String, String)] = [
    "capture": ("Captured frames", "Pictures saved by the performance overlay's capture button."),
    "logs": ("Older session logs", "Earlier games' logs. BCD keeps the newest 40 by itself."),
    "sc12": ("Direct3D 12 shader cache", "Shaders already converted for Metal. After a clear, games convert them again and start slower once."),
    "sc11": ("Direct3D 11 shader cache", "Compiled shaders of Direct3D 9, 10 and 11 games."),
    "drive": ("Drive C: (Windows)", "Your games, their saves and Windows' own files."),
    "mono": ("Wine Mono", "The .NET runtime. Remove it under .NET Framework."),
]

// MARK: - Memory & performance

/// The memory switches Settings shows (the engine's JIT pool, video memory, swap file...).
enum BCDMemoryKey: String, CaseIterable {
    case pool, videoMemory, swap, swapCoverage, memoryPool, syncEngine
}

struct BCDMemoryStatus: Hashable {
    /// What iOS lets BCD use, measured now (what it uses plus what is still free to it).
    var limitBytes: Int64?
    var deviceBytes: Int64
    var increasedLimit: Bool
    var extendedAddressing: Bool
    /// The end of the address space games can reserve in.
    var addressSpaceBytes: Int64?
}

@MainActor protocol BCDMemoryBackend: ObservableObject {
    var status: BCDMemoryStatus { get }
    /// The build can hide the switches; the status stays.
    var switchesShown: Bool { get }
    /// The values a switch offers, in order. "" is the engine's own default.
    func choices(_ key: BCDMemoryKey) -> [String]
    func value(_ key: BCDMemoryKey) -> String
    func set(_ key: BCDMemoryKey, _ value: String)
    var eco: Bool { get }
    func setEco(_ on: Bool)
    /// bcd.cfg's sched-hints (BCDSchedHints.swift): "" off, "watch" log only, "1" on. It is read when a game starts.
    var schedHints: String { get }
    func setSchedHints(_ value: String)
    /// In the background (BackgroundRun.swift): minutes a running game, and a download, keep going after BCD leaves the screen. "" is off, the
    /// default: iOS pauses them within seconds, as it always did. The effect starts the next time BCD is left, so it never asks for a restart.
    var backgroundGame: String { get }
    func setBackgroundGame(_ minutes: String)
    var backgroundDownload: String { get }
    func setBackgroundDownload(_ minutes: String)
    /// Whether the game's sound plays meanwhile (muted unless this is on).
    var backgroundSound: Bool { get }
    func setBackgroundSound(_ on: Bool)
    /// bcd.cfg's background-cpu (BCDBackgroundCPU.swift): "" is the standard, 50% of one core, no line; the effect starts the next time BCD is left.
    var backgroundCPU: String { get }
    func setBackgroundCPU(_ percent: String)
    /// A switch changed this run: it applies from BCD's next start.
    var restartNeeded: Bool { get }
    var extensionTestAvailable: Bool { get }
    var extensionTestRunning: Bool { get }
    var extensionTestLine: String? { get }
    func runExtensionTest()
    func refresh()
}

extension BCDMemoryBackend {
    var schedHints: String { "" }
    func setSchedHints(_ value: String) {}
    var backgroundCPU: String { "" }
    func setBackgroundCPU(_ percent: String) {}
}

/// The minutes Memory & performance's In the background rows offer ("" is off, the engine's own default). Outside the generic view: Swift
/// keeps no stored statics in a generic type.
enum BCDBackgroundRows {
    static let gameSteps = ["5", "10", "20", "30"]
    static let downloadSteps = ["30", "60", "120"]

    static func choices(current: String, steps: [String]) -> [BCDSettingsChoice] {
        var list = [BCDSettingsChoice(value: "", label: "Off")] + steps.map { BCDSettingsChoice(value: $0, label: label($0)) }
        if !current.isEmpty, !steps.contains(current) { list.append(BCDSettingsChoice(value: current, label: label(current))) }   // a value set by hand stays reachable
        return list
    }

    static func label(_ minutes: String) -> String {
        guard let m = Int(minutes) else { return minutes }
        if m >= 60, m % 60 == 0 { return m == 60 ? "1 hour" : "\(m / 60) hours" }
        return "\(m) min"
    }
}

struct BCDMemorySettings<Backend: BCDMemoryBackend>: View {
    @ObservedObject var backend: Backend

    var body: some View {
        let status = backend.status
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "This device") {
                BCDSettingsInfoRow(title: "BCD can use",
                                   note: "Measured now. Past this, iOS closes BCD and the game with it.",
                                   value: status.limitBytes.map(memoryText) ?? "Not measured")
                // madeira-bcd (round 630): helper memory never raises iOS's limit above; it holds game data outside it.
                if let poolMB = Int64(backend.value(.memoryPool)), poolMB > 0 {
                    BCDSettingsInfoRow(title: "Helper memory adds",
                                       note: "A game's data can also sit outside the limit above, up to this much, while the device has memory to spare. Graphics memory always counts against the limit.",
                                       value: "Up to " + memoryText(poolMB << 20))
                }
                BCDSettingsInfoRow(title: "Increased memory limit",
                                   note: status.increasedLimit
                                       ? "This copy of BCD carries Apple's increased-memory entitlement."
                                       : "Missing: iOS closes large games early. Sign BCD with a profile that grants the increased-memory entitlement.",
                                   value: status.increasedLimit ? "On" : "Off",
                                   valueColor: status.increasedLimit ? BCDStyle.mint : BCDSettingsColor.amber)
                BCDSettingsInfoRow(title: "Extended address space",
                                   note: status.extendedAddressing
                                       ? "Games can reserve up to \(status.addressSpaceBytes.map(memoryText) ?? "512 GB") of addresses."
                                       : "The standard space of about 64 GB. A few large games need the extended-virtual-addressing entitlement.",
                                   value: status.extendedAddressing ? "On" : "Off",
                                   valueColor: status.extendedAddressing ? BCDStyle.mint : BCDSettingsColor.amber)
                BCDSettingsInfoRow(title: "Memory in this device", value: memoryText(status.deviceBytes))
            }
            if backend.switchesShown {
                BCDSettingsGroup(title: "Memory for games") {
                    row(.pool, "JIT pool",
                        "Set aside when a game starts, for the x86 code BCD has translated. Below 512 MB, big games can run out of room.")
                    row(.videoMemory, "Video memory",
                        "The graphics memory games are told they have. Automatic decides from what is free at the start. Too much and iOS may close BCD; too little and games keep reloading textures.")
                    row(.swap, "Swap file",
                        "When memory runs short, game data moves into a file on this device, up to this size. It costs some speed.")
                    row(.swapCoverage, "What can move",
                        "Which of a game's allocations may move into helper memory or the swap file. The wider, the more memory it saves and the more it can slow a game.",
                        enabled: backend.value(.swap) != "" || backend.value(.memoryPool) != "")
                    row(.memoryPool, "Helper memory",
                        "Memory from BCD's helper extension, outside BCD's own limit, used first while the device has some to spare. Works without the swap file. On a device with 8 GB or less, keep it to a quarter of its memory. Inside LiveContainer only with its Helper Process Support and the setting \"Helper memory inside LiveContainer\" on. Experimental.")
                }
                BCDSettingsGroup(title: "Speed and power") {
                    row(.syncEngine, "Thread sync",
                        "How a game's threads wait for each other. Fastsync, the standard, does it inside the game; Madsync is the earlier engine of that kind; Wine's own uses neither.")
                    BCDSettingsToggleRow(id: BCDSettingsID.control(.memory, "eco"), title: "Eco mode",
                                         note: "Every game starts with its threads at low priority: cooler and longer on battery, but slower. Handy for loading screens.",
                                         isOn: backend.eco) { backend.setEco($0) }
                    // madeira-bcd (Porthole port, item 5): scheduler hints for a running game, an experiment; off unless chosen.
                    BCDSettingsValueRow(id: BCDSettingsID.control(.memory, "sched-hints"), title: BCDSchedHints.title, note: BCDSchedHints.note,
                                        choices: BCDSchedHints.choices.map { BCDSettingsChoice(value: $0.0, label: $0.1) },
                                        value: backend.schedHints) { backend.setSchedHints($0) }
                }
                if backend.restartNeeded { BCDSettingsNotice(text: bcdSettingsRestartNote) }
            }
            BCDSettingsGroup(title: "In the background",
                             footer: "Off, BCD behaves as it always has: iOS pauses a game and a download within seconds of leaving BCD. On, BCD stays running with a silent audio session, so the phone may run warmer and use more battery meanwhile; it holds its own CPU use down so iOS does not end it (the CPU limit sets how far), and a game or a download goes slower than in front. iOS can still close BCD in the background when another app needs the memory.") {
                BCDSettingsValueRow(id: BCDSettingsID.control(.memory, "background-game"), title: "Keep a game running",
                                    note: "When you switch apps or lock the screen, a running game keeps loading for this long instead of being paused. It draws nothing until you are back, and its sound is muted. Then it pauses, and a notification says so if you allowed them. Applies the next time you leave BCD.",
                                    choices: BCDBackgroundRows.choices(current: backend.backgroundGame, steps: BCDBackgroundRows.gameSteps),
                                    value: backend.backgroundGame) { backend.setBackgroundGame($0) }
                BCDSettingsValueRow(id: BCDSettingsID.control(.memory, "background-download"), title: "Keep downloads running",
                                    note: "A Steam, Epic, GOG, EA or itch.io download goes on for this long after you leave BCD, where iOS would otherwise stop it. iOS 26 and later often keeps a download going by itself.",
                                    choices: BCDBackgroundRows.choices(current: backend.backgroundDownload, steps: BCDBackgroundRows.downloadSteps),
                                    value: backend.backgroundDownload) { backend.setBackgroundDownload($0) }
                BCDSettingsValueRow(id: BCDSettingsID.control(.memory, "background-cpu"), title: BCDBackgroundCPU.title, note: BCDBackgroundCPU.note,
                                    choices: BCDBackgroundCPU.choices(current: backend.backgroundCPU).map { BCDSettingsChoice(value: $0.value, label: $0.label) },
                                    value: backend.backgroundCPU) { backend.setBackgroundCPU($0) }
                BCDSettingsToggleRow(id: BCDSettingsID.control(.memory, "background-sound"), title: "Hear the game meanwhile",
                                     note: "Off: the game's sound is muted while BCD is in the background, and other apps' audio plays normally. On: you keep hearing the game.",
                                     isOn: backend.backgroundSound, enabled: backend.backgroundGame != "") { backend.setBackgroundSound($0) }
            }
            if backend.extensionTestAvailable {
                BCDSettingsGroup(title: "Experiments") {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.memory, "extension-test"),
                                         title: backend.extensionTestRunning ? "Testing the helper's memory…" : "Test the helper's memory",
                                         note: backend.extensionTestLine ?? "Checks whether memory made by BCD's helper extension stays outside BCD's own limit. The result goes to the log.",
                                         symbol: "memorychip", enabled: !backend.extensionTestRunning) { backend.runExtensionTest() }
                }
            }
        }
        .onAppear { backend.refresh() }
    }

    private func row(_ key: BCDMemoryKey, _ title: String, _ note: String, enabled: Bool = true) -> some View {
        BCDSettingsValueRow(id: BCDSettingsID.control(.memory, key.rawValue), title: title, note: note,
                            choices: backend.choices(key).map { BCDSettingsChoice(value: $0, label: Self.label(key, $0)) },
                            value: backend.value(key), enabled: enabled) { backend.set(key, $0) }
    }

    static func label(_ key: BCDMemoryKey, _ value: String) -> String {
        let megabytes = Int(value)
        switch key {
        case .pool: return value.isEmpty ? "Standard (896 MB)" : megabytes.map { "\($0) MB" } ?? value
        case .videoMemory: return value.isEmpty ? "Automatic" : megabytes.map(gigabytes) ?? value
        case .swap, .memoryPool: return value.isEmpty ? "Off" : megabytes.map(gigabytes) ?? value
        case .swapCoverage:
            switch value {
            case "": return "Large blocks (8 MB and up)"
            case "blocks": return "Blocks of 1 MB and up"
            case "wide": return "1 MB and up, and overflow"
            case "broad": return "Whole reservations (4 MB and up)"
            default: return value
            }
        case .syncEngine:
            switch value {
            case "fastsync": return "Fastsync (standard)"
            case "madsync": return "Madsync"
            case "wine": return "Wine's own"
            default: return value
            }
        }
    }
}

// MARK: - Graphics

/// A size the Windows desktop can have on this screen.
struct BCDResolution: Hashable {
    enum Shape: Hashable { case screen, wide, classic, native }
    var width: Int
    var height: Int
    var shape: Shape
    var value: String { "\(width)x\(height)" }
}

@MainActor protocol BCDGraphicsBackend: ObservableObject {
    /// This screen's sizes, in order.
    var resolutions: [BCDResolution] { get }
    /// The size used while none is chosen ("WxH").
    var defaultResolution: String { get }
    /// The chosen size, "" for the default.
    var resolution: String { get }
    func setResolution(_ value: String)
    /// A cap for every game, frames a second; nil is none.
    var frameCap: Int? { get }
    func setFrameCap(_ fps: Int?)
    /// The screen's highest refresh rate.
    var displayRate: Int { get }
    var holdMaximumRate: Bool { get }
    func setHoldMaximumRate(_ on: Bool)
    /// MetalFX upscaling for games that choose none: "", "1.5" or "2".
    var metalFX: String { get }
    func setMetalFX(_ value: String)
    /// 32-bit Direct3D 9 games: "" (emulated, the standard) or "native".
    var direct3D9: String { get }
    func setDirect3D9(_ value: String)
    /// What the screen does while a game runs (BCDOrientation.swift): "" follows the device, else one of the
    /// BCDOrientationChoice words ("landscape", ...). A game's own page can choose for that game.
    var orientation: String { get }
    func setOrientation(_ value: String)
    /// The build can hide the display switch.
    var displaySwitchesShown: Bool { get }
    var restartNeeded: Bool { get }
    /// The performance HUD every game takes that has none of its own (BCDHUDCore.swift): "" for none, else "1" to "4".
    var hudEveryGame: String { get }
    func setHUDEveryGame(_ value: String)
    /// env.MADEIRA_PRESENT_FX for every game that has no line of its own: frame generation is switched while the game runs.
    var presentFX: Bool { get }
    func setPresentFX(_ on: Bool)
    /// Lossless Scaling's setup on this device, for its frame generation (BCDLossless.swift): the state, and the three things to do.
    var lossless: BCDLossless.Setup { get }
    func losslessCheck()
    func losslessDownload()
    func losslessRemove()
    /// The device test of Apple frame interpolation (BCDVTInterp.swift): its state and text, whether it can run now (iOS 26, no game
    /// running), and the button.
    var vtProbe: BCDVTInterp.Probe { get }
    var vtProbeBlocked: String? { get }
    func vtProbeRun()
    var postFXPreset: String { get }
    func setPostFXPreset(_ value: String)
    var postFXLUT: String { get }
    func setPostFXLUT(_ value: String)
    var postFXLUTs: [String] { get }
    var postFXLive: Bool { get }
    func setPostFXLive(_ on: Bool)
    var postFXMessage: String? { get }
    func importPostFXLUT(from url: URL)
    func removePostFXLUT(named name: String)
}

extension BCDGraphicsBackend {
    var hudEveryGame: String { "" }
    func setHUDEveryGame(_ value: String) {}
    var presentFX: Bool { false }
    func setPresentFX(_ on: Bool) {}
    var lossless: BCDLossless.Setup { BCDLossless.Setup() }
    func losslessCheck() {}
    func losslessDownload() {}
    func losslessRemove() {}
    var vtProbe: BCDVTInterp.Probe { BCDVTInterp.Probe() }
    var vtProbeBlocked: String? { nil }
    func vtProbeRun() {}
    var postFXPreset: String { "" }
    func setPostFXPreset(_ value: String) {}
    var postFXLUT: String { "" }
    func setPostFXLUT(_ value: String) {}
    var postFXLUTs: [String] { [] }
    var postFXLive: Bool { false }
    func setPostFXLive(_ on: Bool) {}
    var postFXMessage: String? { nil }
    func importPostFXLUT(from url: URL) {}
    func removePostFXLUT(named name: String) {}
}

struct BCDGraphicsSettings<Backend: BCDGraphicsBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var model: BCDSettingsModel

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "For every game",
                             footer: "A game's own choices, on its page, come first: its resolution, its FPS limit (60 unless you change it), its MetalFX, its screen orientation.") {
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "resolution"), title: "Resolution",
                                    note: "The size of the Windows desktop, and of Steam games started through BCD Dock that have none of their own.",
                                    choices: resolutionChoices, value: backend.resolution) { backend.setResolution($0) }
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "frame-cap"), title: "Frame cap",
                                    note: "The most frames a second any game draws, below its own FPS limit. Saves heat and battery.",
                                    choices: capChoices, value: backend.frameCap.map(String.init) ?? "") { value in
                    backend.setFrameCap(Int(value))
                }
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "metalfx"), title: "MetalFX upscaling",
                                    note: "Apple's MetalFX draws each frame smaller and scales it up: faster, a little softer.",
                                    choices: [BCDSettingsChoice(value: "", label: "Off"), BCDSettingsChoice(value: BCDUpscale.fit, label: "To the screen"),
                                              BCDSettingsChoice(value: "1.5", label: "1.5×"), BCDSettingsChoice(value: "2", label: "2×")],
                                    value: backend.metalFX) { backend.setMetalFX($0) }
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "d3d9"), title: "Direct3D 9 (32-bit games)",
                                    note: "How 32-bit Direct3D 9 games draw: through the emulated frontend, the standard, or a native ARM64 one.",
                                    choices: [BCDSettingsChoice(value: "", label: "Emulated (standard)"),
                                              BCDSettingsChoice(value: "native", label: "Native ARM64")],
                                    value: backend.direct3D9) { backend.setDirect3D9($0) }
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "orientation"), title: "Screen orientation",
                                    note: "How the screen turns while a game runs. Landscape keeps it in landscape however you hold the device, lying down, say; it goes back to following the device when the game ends.",
                                    choices: BCDOrientationChoice.offered.map { BCDSettingsChoice(value: $0.setting ?? "", label: $0.label) },
                                    value: backend.orientation) { backend.setOrientation($0) }
            }
            BCDSettingsGroup(title: "Performance HUD",
                             footer: "1 is the frame rate alone, 2 one line, 3 adds the load and a graph, 4 is everything for a bug report (including battery %). A game's own choice, made in its in-game menu under Display, comes first, and so does an overlay a game already had on. Custom is built there too.") {
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "hud"), title: "For every game",
                                    note: "It stays out of the way of the touch controls and the picture. Off unless you choose.",
                                    choices: [BCDSettingsChoice(value: "", label: "Off"), BCDSettingsChoice(value: "1", label: "1"), BCDSettingsChoice(value: "2", label: "2"),
                                              BCDSettingsChoice(value: "3", label: "3"), BCDSettingsChoice(value: "4", label: "4")],
                                    value: backend.hudEveryGame) { backend.setHUDEveryGame($0) }
            }
            BCDSettingsGroup(title: "Experimental", footer: "A game's own switch, on its page under Display, comes first.") {
                BCDSettingsToggleRow(id: BCDSettingsID.control(.graphics, "present-fx"),
                                     title: "Live upscaling and frame generation",
                                     note: BCDFrameGenMenu.switchNote,
                                     isOn: backend.presentFX) { backend.setPresentFX($0) }
                // madeira-bcd (Porthole port, item 3): what iOS's own frame interpolation does on this device, without a game. iOS 26
                // has it; below that the page is as it was.
                if #available(iOS 26.0, *) {
                    let probe = backend.vtProbe
                    BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "vt-probe"), title: BCDVTInterp.Probe.title,
                                         note: backend.vtProbeBlocked ?? BCDVTInterp.Probe.detail,
                                         symbol: "film.stack", enabled: !probe.running && backend.vtProbeBlocked == nil) { backend.vtProbeRun() }
                    if probe.running || !probe.text.isEmpty {
                        BCDSettingsInfoRow(title: "Apple frame interpolation on this device", note: probe.words, value: probe.value)
                    }
                }
                // Wine Linux: Obelisk's Linux engine from Madeira 0.2.181-eac (ObeliskLinuxBCD.swift).
                // Shown only in builds that carry ObeliskCore.framework and its guest files.
                // The view names no engine type (the preview builds it): the app fills BCDEngineHooks at launch.
                if let openWineLinux = BCDEngineHooks.wineLinux {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "wine-linux"), title: "Wine Linux (Obelisk engine)",
                                         note: "Tests Obelisk's Linux engine, the one that runs anti-cheat games: Wine's version, then Notepad. Close and reopen BCD after a test.",
                                         symbol: "terminal") { openWineLinux() }
                }
            }
            BCDSettingsGroup(title: "Visual effects (Post-FX)",
                             footer: "Native single-pass Metal shaders (FXAA, CAS sharpening, vibrance, bloom, CRT and Adobe .cube 3D LUTs). Zero GPU cost when Off. A game's own choice on its page comes first.") {
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "postfx-preset"), title: "Default preset",
                                    note: "Applied to every game unless its own page picks another preset or Off.",
                                    choices: BCDPostFX.presetChoices.map { BCDSettingsChoice(value: $0.rawValue, label: $0.title) },
                                    value: backend.postFXPreset) { backend.setPostFXPreset($0) }
                BCDSettingsToggleRow(id: BCDSettingsID.control(.graphics, "postfx-live"),
                                     title: "Allow live tuning while a game runs",
                                     note: "Arms the single-pass Metal presenter when a game starts even if effects start Off, so you can tune sliders and LUTs from the in-game menu.",
                                     isOn: backend.postFXLive) { backend.setPostFXLive($0) }
                let lutChoices = [BCDSettingsChoice(value: "", label: "None")]
                    + backend.postFXLUTs.map { BCDSettingsChoice(value: $0, label: $0) }
                BCDSettingsValueRow(id: BCDSettingsID.control(.graphics, "postfx-lut"), title: "Default 3D LUT (.cube)",
                                    note: "Optional Adobe .cube color grading file imported below.",
                                    choices: lutChoices, value: backend.postFXLUT) { backend.setPostFXLUT($0) }
                BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "postfx-lut-import"), title: "Import .cube LUT",
                                     note: backend.postFXMessage, symbol: "cube.transparent") {
                    _ = BCDFilePicker.present(types: [.data, .item]) { url in
                        backend.importPostFXLUT(from: url)
                    }
                }
                ForEach(backend.postFXLUTs, id: \.self) { lut in
                    BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "postfx-lut-remove-\(lut)"),
                                         title: "Remove \(lut)", note: "Delete this imported .cube LUT file.",
                                         symbol: "trash", destructive: true) {
                        backend.removePostFXLUT(named: lut)
                    }
                }
            }
            BCDSettingsGroup(title: "Lossless Scaling", footer: BCDLossless.setupFooter) {
                let setup = backend.lossless
                BCDSettingsInfoRow(title: "Frame generation with your copy",
                                   note: [setup.words + (setup.progress.map { " \(Int(($0 * 100).rounded()))%" } ?? ""), setup.message].compactMap { $0 }.joined(separator: " "),
                                   value: setup.usable ? "Ready" : setup.installed ? "Check needed" : "Not set up")
                if setup.installed {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "lossless-check"), title: "Check my Steam purchase again",
                                         note: "Asks Steam whether this account still owns Lossless Scaling, and renews the week.",
                                         symbol: "checkmark.seal", enabled: setup.signedIn && setup.busy == nil) { backend.losslessCheck() }
                    BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "lossless-remove"), title: "Remove it from this device",
                                         note: "Deletes the sealed file and the record of the check. Games go back to running without it.",
                                         symbol: "trash", destructive: true, enabled: setup.busy == nil) { backend.losslessRemove() }
                } else {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "lossless-download"), title: "Check my purchase and download from Steam",
                                         note: "A few megabytes, with your own Steam account. Only its Lossless.dll is kept, sealed for this device and account.",
                                         symbol: "arrow.down.circle", enabled: setup.signedIn && setup.busy == nil) { backend.losslessDownload() }
                }
            }
            if backend.displaySwitchesShown && backend.displayRate > 60 {
                BCDSettingsGroup(title: "Display") {
                    BCDSettingsToggleRow(id: BCDSettingsID.control(.graphics, "hold-rate"),
                                         title: "Keep the screen at \(backend.displayRate) Hz",
                                         note: "While a game runs at 60 FPS, the screen stays at its highest rate, so a late frame waits \(1000 / backend.displayRate) ms instead of 17. Uses more power.",
                                         isOn: backend.holdMaximumRate) { backend.setHoldMaximumRate($0) }
                }
            }
            if BCDFoldableDevice.isThisDevice {   // madeira-bcd foldable (experimental, BCDFoldable.swift): the foldable iPhone's Settings only; every other device's Graphics page is unchanged
                BCDSettingsGroup(title: "Foldable iPhone") {
                    BCDDuoEnhancementsSettingsRow()
                    BCDFoldableSettingsRow()
                    BCDTabletopTouchpadSettingsRow()
                }
            }
            if backend.restartNeeded { BCDSettingsNotice(text: bcdSettingsRestartNote) }
            // OpenGL is a game's choice (its page, Options, Direct3D): this says so, once, where graphics are chosen for every game.
            BCDSettingsGroup(title: "OpenGL") {
                BCDSettingsInfoRow(title: BCDOpenGL.settingsTitle, note: BCDOpenGL.settingsNote, value: BCDOpenGL.settingsValue)
            }
            BCDSettingsGroup {
                BCDSettingsActionRow(id: BCDSettingsID.control(.graphics, "more"), title: "More graphics options",
                                     note: "Direct3D, DXMT and MetalFX in All settings.", symbol: "slider.horizontal.3") {
                    model.openAll("Direct3D")
                }
            }
        }
    }

    private var resolutionChoices: [BCDSettingsChoice] {
        var list = [BCDSettingsChoice(value: "", label: "Standard · " + Self.size(backend.defaultResolution))]
        list += backend.resolutions.filter { $0.value != backend.defaultResolution }.map { r in
            let shape: String
            switch r.shape {
            case .screen: shape = ""
            case .wide: shape = " · 16:9"
            case .classic: shape = " · 4:3"
            case .native: shape = " · native"
            }
            return BCDSettingsChoice(value: r.value, label: "\(r.width) × \(r.height)\(shape)")
        }
        if !backend.resolution.isEmpty, !list.contains(where: { $0.value == backend.resolution }) {
            list.append(BCDSettingsChoice(value: backend.resolution, label: Self.size(backend.resolution) + " · yours"))
        }
        return list
    }

    private var capChoices: [BCDSettingsChoice] {
        var list = [BCDSettingsChoice(value: "", label: "Off")] + frameCaps.map { BCDSettingsChoice(value: String($0), label: "\($0) FPS") }
        if let cap = backend.frameCap, !frameCaps.contains(cap) { list.append(BCDSettingsChoice(value: String(cap), label: "\(cap) FPS")) }
        return list
    }

    private static func size(_ value: String) -> String { value.replacingOccurrences(of: "x", with: " × ") }
}

// MARK: - Controls

enum BCDPointerMode: String, CaseIterable {
    case absolute, touch, relative
    var title: String {
        switch self {
        case .absolute: return "Trackpad"
        case .touch: return "Touch"
        case .relative: return "Mouse-look"
        }
    }
}

struct BCDControlLayout: Identifiable, Hashable {
    var id: String
    var name: String
    var builtIn: Bool
}

/// A controller input and what it does in keyboard-and-mouse mode.
struct BCDSettingsBinding: Hashable {
    var input: String
    var action: String
}

@MainActor protocol BCDControlsBackend: ObservableObject {
    var touchControls: Bool { get }
    func setTouchControls(_ on: Bool)
    var opacity: Double { get }
    func setOpacity(_ value: Double)
    /// Named layouts: the build can switch them off.
    var layoutsShown: Bool { get }
    var layouts: [BCDControlLayout] { get }
    var activeLayout: String? { get }
    /// Controls on screen that no layout holds: switching away loses them unless kept.
    var unsavedControls: Bool { get }
    var canSaveLayouts: Bool { get }
    var nextLayoutName: String { get }
    func useLayout(_ id: String, keepCurrentFirst: Bool)
    /// A new empty layout; true when it was made (the editor opens on it).
    func newLayout() -> Bool
    func deleteLayout(_ id: String)
    /// Round 604: a custom layout as a small file to send to someone, and a layout from such a file added to the list (BCDControlShareLive.swift).
    var canShareLayouts: Bool { get }
    func shareLayout(_ id: String)
    func importLayoutFromFile()
    /// The on-screen layout editor, full screen; nil where there is none (the preview app).
    func editor(close: @escaping () -> Void) -> AnyView?
    var pointer: BCDPointerMode { get }
    func setPointer(_ mode: BCDPointerMode)
    var touchSpeed: Double { get }
    func setTouchSpeed(_ value: Double)
    var lookSpeed: Double { get }
    func setLookSpeed(_ value: Double)
    var trackpadAcceleration: Bool { get }
    func setTrackpadAcceleration(_ on: Bool)
    var lookAcceleration: Bool { get }
    func setLookAcceleration(_ on: Bool)
    var relativeCursor: String { get }
    func setRelativeCursor(_ mode: String)
    var disableLookScroll: Bool { get }
    func setDisableLookScroll(_ on: Bool)
    var mouseSpeed: Double { get }
    func setMouseSpeed(_ value: Double)
    var rightStickMouse: Bool { get }
    func setRightStickMouse(_ on: Bool)
    /// Physical controllers reach games.
    var controllers: Bool { get }
    func setControllers(_ on: Bool)
    var controllerAPI: String { get }
    var controllerAPIChoices: [BCDSettingsChoice] { get }
    func setControllerAPI(_ value: String)
    var controllerOutput: String { get }
    var controllerOutputChoices: [BCDSettingsChoice] { get }
    func setControllerOutput(_ value: String)
    /// What a controller presses in keyboard-and-mouse mode, out of the box.
    var keyboardMouseTemplate: [BCDSettingsBinding] { get }
    /// Keys and the mouse from the controller too, for every game (a fixed mapping).
    var controllerKeys: Bool { get }
    func setControllerKeys(_ on: Bool)
    /// A mouse or trackpad connected to this device.
    var mouseConnected: Bool { get }
    /// iPad: the pointer can be captured for a game (an iPhone has no pointer to capture).
    var pointerLockAvailable: Bool { get }
    var pointerLocked: Bool { get }
    /// Capturing works on the mouse's raw path only.
    var pointerLockUsable: Bool { get }
    func togglePointerLock()
    /// iPhone: a mouse is connected but nothing arrives from it (AssistiveTouch is off).
    var mouseNeedsAssistiveTouch: Bool { get }
    func dismissMouseHint()
    var restartNeeded: Bool { get }
}

extension BCDControlsBackend {
    var canShareLayouts: Bool { false }
    func shareLayout(_ id: String) {}
    func importLayoutFromFile() {}
}

struct BCDControlsSettings<Backend: BCDControlsBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var model: BCDSettingsModel
    @State private var editing = false

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "Touch controls",
                             footer: "For games without a choice of their own; a game in your library keeps its own on its page. Touch controls show with the device on its side.") {
                BCDSettingsToggleRow(id: id("touch"), title: "Touch controls", note: "Buttons and sticks drawn over the game.",
                                     isOn: backend.touchControls) { backend.setTouchControls($0) }
                BCDSettingsValueRow(id: id("opacity"), title: "Opacity", choices: opacitySteps.map(percent),
                                    value: Self.snap(backend.opacity, opacitySteps)) { backend.setOpacity(Double($0) ?? 1) }
                if backend.layoutsShown {
                    BCDSettingsValueRow(id: id("layout"), title: "Layout",
                                        note: backend.unsavedControls ? "What is on screen now is in no layout yet." : nil,
                                        choices: layoutChoices, value: backend.activeLayout ?? "", enabled: !backend.layouts.isEmpty) { chosen in
                        useLayout(chosen)
                    }
                    if backend.canSaveLayouts {
                        BCDSettingsActionRow(id: id("new-layout"), title: "New layout",
                                             note: "Starts \u{201C}\(backend.nextLayoutName)\u{201D} empty and opens the editor.", symbol: "plus") {
                            if backend.newLayout() { openEditor() }
                        }
                    }
                    if let active = backend.layouts.first(where: { $0.id == backend.activeLayout && !$0.builtIn }), backend.canSaveLayouts {
                        BCDSettingsActionRow(id: id("delete-layout"), title: "Delete \u{201C}\(active.name)\u{201D}", symbol: "trash",
                                             destructive: true) { confirmDelete(active) }
                    }
                    if backend.canShareLayouts {
                        if let active = backend.layouts.first(where: { $0.id == backend.activeLayout && !$0.builtIn }) {
                            BCDSettingsActionRow(id: id("share-layout"), title: "Share \u{201C}\(active.name)\u{201D}",
                                                 note: "Saves it as a small file to send to a friend.", symbol: "square.and.arrow.up") { backend.shareLayout(active.id) }
                        }
                        if backend.canSaveLayouts {
                            BCDSettingsActionRow(id: id("import-layout"), title: "Add a layout from a file",
                                                 note: "A layout someone shared with you, a .json file from Files. BCD checks it first and adds it as a new layout; yours stay as they are.",
                                                 symbol: "square.and.arrow.down") { backend.importLayoutFromFile() }
                        }
                    }
                }
                BCDSettingsActionRow(id: id("edit"), title: "Edit the on-screen layout",
                                     note: "Move, resize and map the controls. Turn the device on its side to edit.",
                                     symbol: "slider.horizontal.below.rectangle") { openEditor() }
            }
            BCDSettingsGroup(title: "Pointer", footer: pointerNote) {
                BCDSettingsValueRow(id: id("pointer"), title: "How touch moves the pointer",
                                    choices: BCDPointerMode.allCases.map { BCDSettingsChoice(value: $0.rawValue, label: $0.title) },
                                    value: backend.pointer.rawValue) { backend.setPointer(BCDPointerMode(rawValue: $0) ?? .absolute) }
                speedRow("touch-speed", "Touch speed", backend.touchSpeed) { backend.setTouchSpeed($0) }
                BCDSettingsToggleRow(id: id("trackpad-accel"), title: "Trackpad acceleration",
                                     note: "Faster finger swipes move farther, including on the Duo lower touchpad.",
                                     isOn: backend.trackpadAcceleration) { backend.setTrackpadAcceleration($0) }
                speedRow("look-speed", "Mouse-look speed", backend.lookSpeed) { backend.setLookSpeed($0) }
                BCDSettingsToggleRow(id: id("look-accel"), title: "Mouse-look acceleration",
                                     note: "Faster finger swipes turn the camera farther.",
                                     isOn: backend.lookAcceleration) { backend.setLookAcceleration($0) }
                BCDSettingsValueRow(id: id("rel-cursor"), title: "Mouse-look cursor",
                                    note: "Off hides the cursor in Mouse-look (default). Auto shows the cursor in menus or when a game uses the default arrow. Always keeps a cursor visible.",
                                    choices: [
                                        BCDSettingsChoice(value: "off", label: "Off"),
                                        BCDSettingsChoice(value: "auto", label: "Auto"),
                                        BCDSettingsChoice(value: "always", label: "Always"),
                                    ],
                                    value: backend.relativeCursor) { backend.setRelativeCursor($0) }
                BCDSettingsToggleRow(id: id("look-no-scroll"), title: "Disable two-finger scroll in Mouse-look",
                                     note: "Prevents accidental scroll-wheel switching when a second finger touches the screen while aiming.",
                                     isOn: backend.disableLookScroll) { backend.setDisableLookScroll($0) }
                speedRow("mouse-speed", "Mouse speed", backend.mouseSpeed, note: "A mouse or trackpad connected to this device.") {
                    backend.setMouseSpeed($0)
                }
            }
            BCDSettingsGroup(title: "Mouse", footer: UIDevice.current.userInterfaceIdiom == .phone
                             ? "On an iPhone a mouse reaches apps only through AssistiveTouch: Settings › Accessibility › Touch › AssistiveTouch, then Devices."
                             : "A captured pointer is hidden and every movement goes to the game. Ctrl+Alt+P captures or frees it at any time.") {
                BCDSettingsInfoRow(title: "Mouse or trackpad", value: backend.mouseConnected ? "Connected" : "None",
                                   valueColor: backend.mouseConnected ? BCDStyle.mint : BCDStyle.textSoft)
                if backend.mouseNeedsAssistiveTouch {
                    BCDSettingsActionRow(id: id("mouse-hint"), title: "Nothing arrives from the mouse yet",
                                         note: "Turn AssistiveTouch on as described below. Choose this to hide this line.",
                                         symbol: "xmark") { backend.dismissMouseHint() }
                }
                if backend.pointerLockAvailable {
                    BCDSettingsToggleRow(id: id("pointer-lock"), title: "Capture the pointer",
                                         note: backend.pointerLocked ? "Captured. Tap here or press Ctrl+Alt+P to free it."
                                             : backend.mouseConnected && !backend.pointerLockUsable
                                             ? "This mouse comes through the system's pointer, which capturing would stop."
                                             : "For mouse-look in games.",
                                         isOn: backend.pointerLocked,
                                         enabled: backend.mouseConnected && backend.pointerLockUsable) { _ in backend.togglePointerLock() }
                }
            }
            BCDSettingsGroup(title: "Controllers") {
                BCDSettingsActionRow(id: id("controller-screen"), title: "Controllers",
                                     note: "The controllers connected, a test of every button, and the controller as keyboard and mouse.") {
                    model.showControllers()
                }
                BCDSettingsToggleRow(id: id("controllers"), title: "Controllers in games",
                                     note: "A paired controller reaches games as an Xbox controller.",
                                     isOn: backend.controllers) { backend.setControllers($0) }
                BCDSettingsValueRow(id: id("controller-api"), title: "Player 1 as",
                                    note: "Xbox (XInput) suits most games. HID makes player 1 a DualSense or a plain gamepad for games that read those.",
                                    choices: backend.controllerAPIChoices.map { Self.words($0, Self.apiWords) }, value: backend.controllerAPI,
                                    enabled: backend.controllers) { backend.setControllerAPI($0) }
                BCDSettingsValueRow(id: id("controller-output"), title: "Rumble and lights",
                                    note: "What a game may send back to the controller: rumble, a DualSense's triggers and light bar.",
                                    choices: backend.controllerOutputChoices.map { Self.words($0, Self.outputWords) }, value: backend.controllerOutput,
                                    enabled: backend.controllers) { backend.setControllerOutput($0) }
                BCDSettingsToggleRow(id: id("right-stick-mouse"), title: "Right stick moves the mouse",
                                     note: "For games that do not read the controller.",
                                     isOn: backend.rightStickMouse) { backend.setRightStickMouse($0) }
                BCDSettingsToggleRow(id: id("controller-keys"), title: "Keys from the controller, in every game",
                                     note: "The controller presses keys and the mouse as well: A Space, B Esc, X E, Y R, the sticks WASD and the arrows, the triggers the mouse buttons. A game that reads the controller then gets each press twice, so keep it for games without controller support.",
                                     isOn: backend.controllerKeys) { backend.setControllerKeys($0) }
            }
            if backend.restartNeeded { BCDSettingsNotice(text: bcdSettingsRestartNote) }
            BCDSettingsGroup(title: "Keyboard and mouse mode",
                             footer: "A game without controller support can take the controller as keyboard and mouse: choose it on the game's page, where each button can also be changed for that game. Out of the box the buttons do this.") {
                let template = backend.keyboardMouseTemplate
                ForEach(0..<((template.count + 1) / 2), id: \.self) { line in
                    HStack(spacing: 0) {
                        binding(template[line * 2])
                        if line * 2 + 1 < template.count { binding(template[line * 2 + 1]) } else { Spacer().frame(maxWidth: .infinity) }
                    }
                }
            }
        }
        .fullScreenCover(isPresented: $editing) { editorCover }
        .onChange(of: editing) { _, open in model.cover(open ? { editing = false } : nil) }
    }

    private func id(_ name: String) -> String { BCDSettingsID.control(.controls, name) }

    /// Settings' own words for the engine's controller choices, by value (the engine's label
    /// stays for a value Settings does not know).
    private static var apiWords: [String: String] {
        ["": "Xbox controller (standard)", "xbox360": "Xbox 360, also as a device", "hid": "HID: DualSense or plain pad",
         "dualsense": "Always a DualSense", "generic": "Always a plain gamepad"]
    }
    private static var outputWords: [String: String] {
        ["": "All of it (standard)", "hid": "DualSense effects only", "xinput": "Rumble only", "0": "Nothing"]
    }
    private static func words(_ choice: BCDSettingsChoice, _ table: [String: String]) -> BCDSettingsChoice {
        BCDSettingsChoice(value: choice.value, label: table[choice.value] ?? choice.label)
    }

    private func percent(_ value: Double) -> BCDSettingsChoice {
        BCDSettingsChoice(value: String(value), label: "\(Int((value * 100).rounded()))%")
    }

    /// The stored value as one of the choices, so the row shows the nearest step.
    private static func snap(_ value: Double, _ steps: [Double]) -> String {
        String(steps.min { abs($0 - value) < abs($1 - value) } ?? value)
    }

    private func speedRow(_ name: String, _ title: String, _ value: Double, note: String? = nil,
                          set: @escaping (Double) -> Void) -> some View {
        BCDSettingsValueRow(id: id(name), title: title, note: note,
                            choices: speedSteps.map { BCDSettingsChoice(value: String($0), label: String(format: "%g×", $0)) },
                            value: Self.snap(value, speedSteps)) { set(Double($0) ?? value) }
    }

    private var pointerNote: String {
        switch backend.pointer {
        case .absolute: return "Trackpad: drag to move the pointer, tap to click, hold then drag to drag, two fingers to scroll or right-click."
        case .touch: return "Touch: the pointer jumps to your finger and a tap clicks there; hold, then move, to drag."
        case .relative: return "Mouse-look: dragging turns the camera; click with on-screen buttons."
        }
    }

    private var layoutChoices: [BCDSettingsChoice] {
        var list = backend.layouts.map { BCDSettingsChoice(value: $0.id, label: $0.name) }
        if backend.activeLayout == nil || !list.contains(where: { $0.value == backend.activeLayout }) {
            list.insert(BCDSettingsChoice(value: backend.activeLayout ?? "", label: "Not saved"), at: 0)
        }
        return list
    }

    private func binding(_ item: BCDSettingsBinding) -> some View {
        HStack(spacing: 8) {
            Text(item.input).font(BCDStyle.label(13)).foregroundStyle(BCDStyle.ground)
                .padding(.horizontal, 7).frame(minWidth: 30, minHeight: 22)
                .background(BCDStyle.text, in: Capsule())
            Text(item.action).font(BCDStyle.body(14)).lineLimit(1).minimumScaleFactor(0.8)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14).padding(.vertical, 9)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }

    private func useLayout(_ id: String) {
        guard !id.isEmpty, id != backend.activeLayout else { return }
        guard backend.unsavedControls else { backend.useLayout(id, keepCurrentFirst: false); return }
        var choices: [BCDSettingsConfirm.Choice] = []
        if backend.canSaveLayouts {
            choices.append(.init(title: "Keep them as \u{201C}\(backend.nextLayoutName)\u{201D}") { backend.useLayout(id, keepCurrentFirst: true) })
        }
        choices.append(.init(title: "Replace them", destructive: true) { backend.useLayout(id, keepCurrentFirst: false) })
        model.ask(BCDSettingsConfirm(title: "Keep the controls on screen?",
                                     message: "They are in no layout yet, so switching would lose them.", choices: choices))
    }

    private func confirmDelete(_ layout: BCDControlLayout) {
        model.ask(BCDSettingsConfirm(title: "Delete \u{201C}\(layout.name)\u{201D}?", message: "The layout goes; games that used it keep their own copy.",
                                     choices: [.init(title: "Delete", destructive: true) { backend.deleteLayout(layout.id) }]))
    }

    private func openEditor() { editing = true }

    @ViewBuilder private var editorCover: some View {
        if let editor = backend.editor(close: { editing = false }) {
            editor
        } else {
            VStack(spacing: 16) {
                Text("The layout editor opens here in the app.").font(BCDStyle.heading(18))
                Button("Close") { editing = false }.buttonStyle(BCDOutlineButtonStyle()).frame(maxWidth: 240)
                    .bcdFocusable("settings.editor.close", cornerRadius: 25) { editing = false }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(BCDStyle.ground.ignoresSafeArea())
            .foregroundStyle(BCDStyle.text)
        }
    }
}

// MARK: - Storage

/// Something BCD keeps on the device besides the games: a cache, logs, a runtime.
struct BCDStorageItem: Identifiable, Hashable {
    var id: String
    /// The engine's own name, for an item Settings has no words of its own for.
    var name: String
    var bytes: Int64?
    var clearable: Bool
}

@MainActor protocol BCDStorageBackend: ObservableObject {
    var deviceFree: Int64? { get }
    var deviceTotal: Int64? { get }
    var items: [BCDStorageItem] { get }
    var measuring: Bool { get }
    func refresh()
    func clear(_ id: String)
    /// Saves: one zip of every Windows user's saves, and putting one back.
    var savesBusy: Bool { get }
    var savesMessage: String? { get }
    /// Makes the zip; `done` gets it for the share sheet (nil when it failed).
    func backupSaves(_ done: @escaping (URL?) -> Void)
    /// The zip was shared (or not): it goes.
    func discardBackup(_ url: URL)
    func restoreSaves(from url: URL)
    /// Every game found on drive C:, added to the library at once.
    var addingGames: Bool { get }
    var addGamesMessage: String? { get }
    func addEveryGame()
    /// External drives (USB-C SSDs and drives; ExternalDrives.swift, from Madeira #464): each folder chosen in Files is a drive
    /// letter and C:\External\<name>. Only the live backend has them.
    var supportsExternalGames: Bool { get }
    var externalDrives: [BCDExternalDrive] { get }
    /// What the last drive action said (a refusal, how many games were added); nil: nothing to say.
    var externalGamesMessage: String? { get }
    /// No game runs and no game is being moved: drives can be added, reopened and removed (a removal also waits for downloads).
    var canChangeExternalDrives: Bool { get }
    /// The drive Steam installs go to by default (its id), or "" for this device.
    var steamInstallDrive: String { get }
    func addExternalDrive(_ url: URL)
    /// Opens a drive again without the picker; `chooseAgain` runs when iOS no longer opens it (the picker, to pick it again).
    func reconnectExternalDrive(_ id: String, chooseAgain: @escaping () -> Void)
    func findGames(onDrive id: String)
    /// How fast the drive is as BCD uses it (BCDDriveSpeed.swift); the answer is the drives' message.
    func testSpeed(ofDrive id: String)
    func removeExternalDrive(_ id: String)
    func setSteamInstallDrive(_ id: String)
    /// What the folder picker did ("opened", "answered", "failed: ...", "closed"), for the log.
    func noteExternalPicker(_ what: String)
    var prefixToolsView: AnyView? { get }
    var driveFolders: [BCDDriveFolderEntry] { get }
    var scanningDriveFolders: Bool { get }
    var deletingDriveFolder: Bool { get }
    var driveFoldersMessage: String? { get }
    func deleteDriveFolder(_ relativePath: String)
}

/// One user-copied folder inside `wine/drive_c` offered for permanent fast deletion in Settings › Storage.
struct BCDDriveFolderEntry: Identifiable, Hashable {
    var id: String
    var name: String
    var relativePath: String
    var windowsPath: String
    var bytes: Int64
    var fileCount: Int
    var linkedGames: [String]
}

/// One external drive of Settings › Storage › External drives.
struct BCDExternalDrive: Identifiable, Hashable {
    var id: String
    /// Its Windows drive letter, upper case ("E").
    var letter: String
    var name: String
    var connected: Bool
    var free: Int64?
    var total: Int64?
}

extension BCDStorageBackend {
    /// Round 604: copies, export, import and a fresh registry for the Windows prefix (BCDPrefixTools.swift); nil: the group is left out.
    var prefixToolsView: AnyView? { nil }
    var supportsExternalGames: Bool { false }
    var externalDrives: [BCDExternalDrive] { [] }
    var externalGamesMessage: String? { nil }
    var canChangeExternalDrives: Bool { false }
    var steamInstallDrive: String { "" }
    func addExternalDrive(_ url: URL) {}
    func reconnectExternalDrive(_ id: String, chooseAgain: @escaping () -> Void) {}
    func findGames(onDrive id: String) {}
    func testSpeed(ofDrive id: String) {}
    func removeExternalDrive(_ id: String) {}
    func setSteamInstallDrive(_ id: String) {}
    func noteExternalPicker(_ what: String) {}
    var driveFolders: [BCDDriveFolderEntry] { [] }
    var scanningDriveFolders: Bool { false }
    var deletingDriveFolder: Bool { false }
    var driveFoldersMessage: String? { nil }
    func deleteDriveFolder(_ relativePath: String) {}
}

/// The folder picker for Settings › Storage › External drives, presented from UIKit like Controls' "Add a layout from a file"
/// (BCDControlShareLive.swift). In place, like the importer's: asCopy is false, so the folder is the real one, never a copy, and its
/// security scope is the one the importer's result had (ExternalDrives.add opens it). Adapted from BCDExternalFolderPicker of
/// SeeTheBridges/bcd-games (commit d20e8e28, ExternalGamesPicker.swift); BCD added the check that leaves a picker already up alone.
@MainActor enum BCDFolderPicker {
    /// Keeps the picker's delegate alive while the picker is up.
    private static var pending: Delegate?

    /// `answered` gets the chosen folder; `closed` runs once when the picker is gone (an answer, Cancel or a swipe down).
    /// False when there was no screen to present from. A picker that is already up is left alone (true, nothing more happens).
    static func present(answered: @escaping (URL) -> Void, closed: @escaping () -> Void) -> Bool {
        if let earlier = pending?.picker, earlier.presentingViewController != nil || earlier.isBeingPresented { return true }
        guard var top = keyRoot() else { return false }
        while let next = top.presentedViewController, !next.isBeingDismissed { top = next }
        let picker = UIDocumentPickerViewController(forOpeningContentTypes: [.folder], asCopy: false)
        picker.allowsMultipleSelection = false
        let delegate = Delegate(answered: answered, closed: closed)
        delegate.picker = picker
        picker.delegate = delegate
        picker.presentationController?.delegate = delegate
        pending = delegate
        top.present(picker, animated: true)
        return true
    }

    private static func keyRoot() -> UIViewController? {
        let scenes = UIApplication.shared.bcdAppScenes
        let scene = scenes.first { $0.activationState == .foregroundActive } ?? scenes.first
        return scene?.keyWindow?.rootViewController
    }

    private final class Delegate: NSObject, UIDocumentPickerDelegate, UIAdaptivePresentationControllerDelegate {
        weak var picker: UIDocumentPickerViewController?
        private var answered: ((URL) -> Void)?
        private var closed: (() -> Void)?
        init(answered: @escaping (URL) -> Void, closed: @escaping () -> Void) { self.answered = answered; self.closed = closed }

        private func finish() {
            let done = closed
            answered = nil; closed = nil
            DispatchQueue.main.async { MainActor.assumeIsolated {
                BCDFolderPicker.pending = nil
                done?()
            } }
        }
        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
            if let url = urls.first, let answered { answered(url) }
            finish()
        }
        func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) { finish() }
        func presentationControllerDidDismiss(_ presentationController: UIPresentationController) { if closed != nil { finish() } }
    }
}

struct BCDStorageSettings<Backend: BCDStorageBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var store: BCDStore
    @EnvironmentObject private var model: BCDSettingsModel
    @Environment(\.bcdLayout) private var layout
    @State private var backup: BCDShareItems?
    @State private var choosingBackup = false

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            room
            if backend.supportsExternalGames { externalGames }
            BCDSettingsGroup(title: "Games", footer: games.isEmpty ? nil : "Largest first.") {
                if games.isEmpty {
                    BCDSettingsInfoRow(title: "No games installed yet", value: "")
                }
                ForEach(games) { game in gameRow(game) }
                BCDSettingsActionRow(id: BCDSettingsID.control(.storage, "add-every-game"),
                                     title: backend.addingGames ? "Looking for games…" : "Add every game on drive C:",
                                     note: backend.addGamesMessage ?? "Looks through drive C: and adds each game's main program to your library.",
                                     symbol: "square.and.arrow.down.on.square", enabled: !backend.addingGames) { backend.addEveryGame() }
            }
            driveCFolders
            BCDSettingsGroup(title: "Saves",
                             footer: "One zip of every Windows user's saves: their Documents, Saved Games and AppData folders, without caches. Keep it somewhere safe, in Files or iCloud Drive. Restoring puts its files back and overwrites saves of the same name.") {
                BCDSettingsActionRow(id: BCDSettingsID.control(.storage, "backup"),
                                     title: backend.savesBusy ? "Working…" : "Back up every save",
                                     note: backend.savesMessage, symbol: "externaldrive.badge.icloud", enabled: !backend.savesBusy) {
                    backend.backupSaves { url in if let url { backup = BCDShareItems(urls: [url]) } }
                }
                BCDSettingsActionRow(id: BCDSettingsID.control(.storage, "restore"), title: "Restore from a backup",
                                     symbol: "arrow.uturn.backward.circle", enabled: !backend.savesBusy) { choosingBackup = true }
            }
            // The share sheet and the restore importer are attached to this group, not to the page: SwiftUI does not present a
            // .fileImporter that sits below another .fileImporter (the Windows prefix group's, below the page, never opened),
            // so none of the page's importers may be an ancestor of another.
            .sheet(item: $backup, onDismiss: { backup.map { $0.urls.forEach(backend.discardBackup) } }) {
                BCDShareSheet(items: $0.urls)
            }
            .fileImporter(isPresented: $choosingBackup, allowedContentTypes: [.zip]) { result in
                guard case .success(let url) = result else { return }
                model.ask(BCDSettingsConfirm(title: "Restore the saves in \(url.lastPathComponent)?",
                                             message: "Every file in C:\\users with the same name is replaced.",
                                             choices: [.init(title: "Restore", destructive: true) { backend.restoreSaves(from: url) }]))
            }
            if let tools = backend.prefixToolsView { tools }   // round 604: BCDPrefixTools.swift
            BCDSettingsGroup(title: "Shared files",
                             footer: "What each takes on this device" + (backend.measuring ? ", measuring now." : ".")
                                + " Clearing never touches your games or their saves.") {
                ForEach(backend.items) { item in itemRow(item) }
            }
        }
        .onAppear { backend.refresh() }
    }

    private var room: some View {
        VStack(alignment: .leading, spacing: 10) {
            BCDEyebrow(text: "This device")
            if let free = backend.deviceFree ?? store.system.freeDeviceBytes {
                let total = backend.deviceTotal ?? store.system.totalDeviceBytes
                HStack(alignment: .firstTextBaseline) {
                    Text("\(BCDFormat.bytes(free)) free").font(BCDStyle.heading(layout == .pad ? 22 : 19))
                    Spacer()
                    if let total { Text("of \(BCDFormat.bytes(total))").font(BCDStyle.body(14)).foregroundStyle(BCDStyle.textSoft) }
                }
                if let total, total > 0 { BCDProgressBar(fraction: 1 - Double(free) / Double(total)) }
            } else {
                Text("Free space unknown").font(BCDStyle.body(15)).foregroundStyle(BCDStyle.textSoft)
            }
            if let external = store.system.freeExternalBytes {
                Label("External drive: \(BCDFormat.bytes(external)) free", systemImage: "externaldrive.fill")
                    .font(BCDStyle.label(14)).foregroundStyle(BCDStyle.lavender)
            }
        }
        .bcdCard(padding: 16)
    }

    /// Settings › Storage › External drives (from Madeira #464, Settings › External drives): every drive or folder added from
    /// Files, its letter, whether it is connected and its free room; a tap offers Find games, Reconnect and Remove; Steam
    /// installs picks where a Steam game's Install goes by default. The folder picker is the system's, presented from UIKit by
    /// `chooseExternalFolder` below (a SwiftUI .fileImporter on this group never opened for a tester: only `picker opened` in the log).
    private var externalGames: some View {
        let drives = backend.externalDrives
        return BCDSettingsGroup(title: "External drives",
                                footer: "Choose a folder on a USB-C SSD or drive in Files, or the whole drive. Windows sees it as its own drive letter and as C:\\External\\<name>. Steam libraries on it (steamapps or SteamLibrary) appear in your library and start through BCD Dock; Find games adds its other games. A Steam game's page can install it on the drive (in <name>\\SteamLibrary), and Options › Location moves a game between this device and a drive. Use an exFAT or APFS drive; NTFS is read-only on iPhone and iPad. Keep the drive connected while playing. After you plug it in again BCD opens it by itself; if it does not, tap the drive and choose Reconnect.") {
            ForEach(drives) { drive in driveRow(drive) }
            BCDSettingsActionRow(id: BCDSettingsID.control(.storage, "external-add"),
                                 title: drives.isEmpty ? "Add a drive or folder" : "Add another drive or folder",
                                 note: drives.isEmpty ? backend.externalGamesMessage : nil, symbol: "externaldrive.badge.plus",
                                 enabled: backend.canChangeExternalDrives) {
                chooseExternalFolder("opened")
            }
            if !drives.isEmpty {
                BCDSettingsValueRow(id: BCDSettingsID.control(.storage, "external-steam"), title: "Steam installs",
                                    note: "Where a Steam game's Install goes first; the other place is the choice beside it.",
                                    choices: [BCDSettingsChoice(value: "", label: "This device")]
                                        + drives.map { BCDSettingsChoice(value: $0.id, label: $0.name) },
                                    value: backend.steamInstallDrive, enabled: backend.canChangeExternalDrives) {
                    backend.setSteamInstallDrive($0)
                }
                if let message = backend.externalGamesMessage {
                    BCDSettingsInfoRow(title: message, value: "")
                }
            }
        }
    }

    /// Opens the folder picker (Add, and Reconnect when iOS no longer opens the saved folder). It is presented from UIKit, not by a
    /// SwiftUI .fileImporter: SwiftUI did not present the importer that sat on this group, so a folder could not be chosen. The
    /// log lines are the importer's: opened, answered, closed.
    private func chooseExternalFolder(_ reason: String) {
        backend.noteExternalPicker(reason)   // "opened": arms the in-place host-identity fix before iOS builds the picker
        let shown = BCDFolderPicker.present(
            answered: { url in
                backend.noteExternalPicker("answered")
                backend.addExternalDrive(url)
            },
            closed: { backend.noteExternalPicker("closed") })
        if !shown {
            backend.noteExternalPicker("failed: no screen to present from")
            backend.noteExternalPicker("closed")
        }
    }

    private func driveRow(_ drive: BCDExternalDrive) -> some View {
        var note = drive.connected ? "Connected" : "Not connected"
        if drive.connected, let free = drive.free {
            note += " · \(BCDFormat.bytes(free)) free" + (drive.total.map { " of \(BCDFormat.bytes($0))" } ?? "")
        }
        return BCDSettingsActionRow(id: BCDSettingsID.control(.storage, "external-drive.\(drive.id)"),
                                    title: "\(drive.letter): \(drive.name)", note: note,
                                    symbol: drive.connected ? "externaldrive.fill.badge.checkmark" : "externaldrive.badge.xmark",
                                    enabled: backend.canChangeExternalDrives) {
            var choices: [BCDSettingsConfirm.Choice] = []
            if drive.connected {
                choices.append(.init(title: "Find games") { backend.findGames(onDrive: drive.id) })
                choices.append(.init(title: "Test speed") { backend.testSpeed(ofDrive: drive.id) })   // madeira-bcd (Porthole port, item 6)
            } else {
                choices.append(.init(title: "Reconnect") {
                    backend.reconnectExternalDrive(drive.id) {
                        chooseExternalFolder("opened (after reconnect)")
                    }
                })
            }
            choices.append(.init(title: "Remove", destructive: true) {
                // A second question, after the first has closed and given the focus back to the drive's row.
                DispatchQueue.main.async {
                    model.ask(BCDSettingsConfirm(title: "Remove \(drive.name)?",
                                                 message: "BCD forgets this drive and removes its games from the library. The files on the drive are kept.",
                                                 choices: [.init(title: "Remove", destructive: true) { backend.removeExternalDrive(drive.id) }]))
                }
            })
            model.ask(BCDSettingsConfirm(title: "\(drive.letter): \(drive.name)",
                                         message: drive.connected
                                            ? "Find games adds the games on it to your library (its Steam libraries are already there). Test speed writes and reads about 70 MB on it and says how fast it is."
                                            : "Plug the drive in, then tap Reconnect. If iOS no longer opens it, Files opens: choose the same folder again, and its games stay in your library.",
                                         choices: choices))
        }
    }

    private var games: [BCDGame] {
        store.games.filter { $0.state.isInstalled }.sorted { ($0.size ?? 0) > ($1.size ?? 0) }
    }

    private var driveCFolders: some View {
        let folders = backend.driveFolders
        let baseFooter = "Manually copied folders in drive_c. Permanently deletes a folder and its files without moving them to Files Trash. Windows, user saves, External drives, and store-managed folders stay protected."
        let footer = [backend.driveFoldersMessage, baseFooter].compactMap { $0 }.joined(separator: "\n")
        return BCDSettingsGroup(title: "drive_c folders", footer: footer) {
            if folders.isEmpty {
                BCDSettingsInfoRow(title: backend.scanningDriveFolders ? "Scanning drive_c…" : "No manually copied folders in drive_c", value: "")
            } else {
                ForEach(folders) { folder in
                    let linkText = folder.linkedGames.isEmpty
                        ? "\(folder.relativePath) · Not in Library"
                        : "\(folder.relativePath) · In Library: \(folder.linkedGames.joined(separator: ", "))"
                    let linkedWarning = folder.linkedGames.isEmpty
                        ? ""
                        : "\n\nRemoves from your library: \(folder.linkedGames.joined(separator: ", "))."
                    BCDSettingsActionRow(id: BCDSettingsID.control(.storage, "drive-folder.\(folder.id)"),
                                         title: folder.name,
                                         note: linkText,
                                         detail: BCDFormat.bytes(folder.bytes),
                                         symbol: "trash",
                                         enabled: backend.canChangeExternalDrives && !backend.deletingDriveFolder) {
                        model.ask(BCDSettingsConfirm(
                            title: "Delete \(folder.name) permanently?",
                            message: "Path: \(folder.windowsPath)\n(\(folder.relativePath))\nSize: \(BCDFormat.bytes(folder.bytes)) (\(folder.fileCount) files)\n\n"
                                + "Permanently deletes this folder and all its files from your device without moving them to Trash. This cannot be undone."
                                + linkedWarning,
                            choices: [.init(title: "Delete permanently", destructive: true) {
                                backend.deleteDriveFolder(folder.relativePath)
                            }],
                            focusCancel: true
                        ))
                    }
                }
            }
        }
    }

    private func gameRow(_ game: BCDGame) -> some View {
        let open = model.backends.openGame
        let place = game.place == .externalDrive ? "On the external drive" : "On this device"
        return BCDSettingsActionRow(id: BCDSettingsID.control(.storage, "game.\(game.id)"), title: game.title,
                                    note: game.store == .local ? place : "\(game.store.title) · \(place)",
                                    detail: game.size.map(BCDFormat.bytes) ?? "—",
                                    symbol: open == nil ? nil : "chevron.right") {
            open?(game)
        }
    }

    private func itemRow(_ item: BCDStorageItem) -> some View {
        let words = storageWords[item.id] ?? (BCDSettingsText.scrub(item.name), "")
        let size = item.bytes.map(BCDFormat.bytes) ?? "…"
        return Group {
            if item.clearable {
                BCDSettingsActionRow(id: BCDSettingsID.control(.storage, item.id), title: words.0, note: words.1,
                                     detail: size, symbol: "trash", enabled: (item.bytes ?? 0) > 0) {
                    model.ask(BCDSettingsConfirm(title: "Clear \(words.0.lowercased())?", message: words.1,
                                                 choices: [.init(title: "Clear", destructive: true) { backend.clear(item.id) }]))
                }
            } else {
                BCDSettingsInfoRow(title: words.0, note: words.1, value: size)
            }
        }
    }
}

// MARK: - .NET Framework

enum BCDMonoState: Hashable {
    case missing
    case builtIn
    case installed(version: String)
    case downloading(Double)
    case installing(Double)
}

@MainActor protocol BCDDotNetBackend: ObservableObject {
    var state: BCDMonoState { get }
    var error: String? { get }
    /// The version BCD downloads, and its download and installed sizes.
    var version: String { get }
    var downloadBytes: Int64 { get }
    var installedBytes: Int64? { get }
    func install()
    func remove()
    func refresh()
}

struct BCDDotNetSettings<Backend: BCDDotNetBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var model: BCDSettingsModel

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "Wine Mono",
                             footer: "Games written for Microsoft's .NET Framework run on Wine Mono, the Wine project's open-source take on it. BCD downloads it from WineHQ: about \(BCDFormat.bytes(backend.downloadBytes)), about 130 MB once installed. Most games do not need it.") {
                BCDSettingsInfoRow(title: "On this device", value: stateText, valueColor: stateColor)
                switch backend.state {
                case .downloading(let fraction), .installing(let fraction):
                    BCDProgressBar(fraction: fraction).padding(.horizontal, 14).padding(.bottom, 14)
                case .missing:
                    BCDSettingsActionRow(id: BCDSettingsID.control(.dotnet, "download"),
                                         title: backend.error == nil ? "Download Wine Mono" : "Try again",
                                         note: backend.error, detail: BCDFormat.bytes(backend.downloadBytes),
                                         symbol: "arrow.down.circle.fill") { backend.install() }
                case .installed:
                    BCDSettingsActionRow(id: BCDSettingsID.control(.dotnet, "remove"), title: "Remove Wine Mono",
                                         note: backend.error, detail: backend.installedBytes.map(BCDFormat.bytes),
                                         symbol: "trash", destructive: true) {
                        model.ask(BCDSettingsConfirm(title: "Remove Wine Mono?",
                                                     message: ".NET games will not start until you download it again.",
                                                     choices: [.init(title: "Remove", destructive: true) { backend.remove() }]))
                    }
                case .builtIn:
                    EmptyView()
                }
            }
        }
        .onAppear { backend.refresh() }
    }

    private var stateText: String {
        switch backend.state {
        case .missing: return "Not downloaded"
        case .builtIn: return "Built into this copy"
        case .installed(let version): return "Version \(version)" + (backend.installedBytes.map { " · \(BCDFormat.bytes($0))" } ?? "")
        case .downloading(let f):
            let done = Int64(Double(backend.downloadBytes) * f)
            return "Downloading · \(BCDFormat.bytes(done)) of \(BCDFormat.bytes(backend.downloadBytes))"
        case .installing(let f): return "Installing · \(Int((f * 100).rounded()))%"
        }
    }

    private var stateColor: Color {
        switch backend.state {
        case .installed, .builtIn: return BCDStyle.mint
        case .downloading, .installing: return BCDStyle.lavender
        case .missing: return BCDStyle.textSoft
        }
    }
}

// MARK: - Visual C++ runtime

enum BCDVCRuntimeState: Hashable {
    case missing
    case downloading(received: Int64, expected: Int64)
    case installing(Double)
    case installed(version: String)
}

/// What the next game links: the copy this build carries, the downloaded one, or none.
enum BCDVCRuntimeSource: Hashable { case bundled, downloaded, none }

@MainActor protocol BCDVCRuntimeBackend: ObservableObject {
    var state: BCDVCRuntimeState { get }
    var source: BCDVCRuntimeSource { get }
    /// Why the last install or removal failed.
    var lastError: String? { get }
    /// Downloads from Microsoft, checks and installs (also a reinstall).
    func install()
    func cancel()
    func remove()
    func refresh()
}

/// Microsoft's Visual C++ runtime: what this device has, and getting it from Microsoft once
/// the person accepts Microsoft's licence (VCRuntime, VCRuntimeDownload.swift).
struct BCDVCRuntimeSettings<Backend: BCDVCRuntimeBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var model: BCDSettingsModel
    @Environment(\.openURL) private var openURL
    static var licence: URL { URL(string: "https://visualstudio.microsoft.com/license-terms/vs2022-cruntime/")! }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "Visual C++ 2015–2022, 64-bit",
                             footer: "Most Windows games are built with Microsoft's tools and need this runtime to start. BCD fetches it straight from Microsoft, about 25 MB, keeps only its DLLs exactly as Microsoft ships them, and runs nothing from the download.") {
                BCDSettingsInfoRow(title: "On this device", note: versionNote, value: sourceText,
                                   valueColor: backend.source == .none ? BCDStyle.textSoft : BCDStyle.mint)
                switch backend.state {
                case .downloading(let received, let expected):
                    progress(expected > 0 ? Double(received) / Double(expected) : 0,
                             expected > 0 ? "\(BCDFormat.bytes(received)) of \(BCDFormat.bytes(expected))" : "Starting the download…")
                    BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "cancel"), title: "Cancel the download", symbol: "xmark") {
                        backend.cancel()
                    }
                case .installing(let fraction):
                    progress(fraction, "Unpacking and checking the files…")
                case .missing, .installed:
                    if backend.source == .none {
                        BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "download"),
                                             title: backend.lastError == nil ? "Accept and download" : "Try again",
                                             note: "Downloading means you accept Microsoft's license terms for the runtime.",
                                             symbol: "arrow.down.circle.fill") { backend.install() }
                    }
                    if backend.source == .downloaded {
                        BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "reinstall"), title: "Download it again",
                                             note: "Replaces this copy only once the new one has passed every check.",
                                             symbol: "arrow.clockwise") { backend.install() }
                    }
                    if case .installed = backend.state {
                        BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "remove"), title: "Remove the downloaded copy",
                                             symbol: "trash", destructive: true) {
                            model.ask(BCDSettingsConfirm(title: "Remove the downloaded runtime?",
                                                         message: backend.source == .bundled
                                                             ? "This build carries its own copy, which games keep using."
                                                             : "Games that need it will not start until it is downloaded again.",
                                                         choices: [.init(title: "Remove", destructive: true) { backend.remove() }]))
                        }
                    }
                }
                if let error = backend.lastError {
                    Text(error).font(BCDStyle.body(13.5)).foregroundStyle(BCDStyle.alert)
                        .padding(.horizontal, 14).padding(.vertical, 11)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
                BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "licence"), title: "Microsoft's license terms",
                                     symbol: "doc.text") { openURL(Self.licence) }
            }
        }
        .onAppear { backend.refresh() }
    }

    private var sourceText: String {
        switch backend.source {
        case .bundled: return "Included in this build"
        case .downloaded: return "Downloaded"
        case .none: return "Not installed"
        }
    }

    /// The downloaded copy's version (the copy this build carries has none to show).
    private var versionNote: String? {
        guard backend.source == .downloaded, case .installed(let version) = backend.state, !version.isEmpty else { return nil }
        return "Version \(version), from Microsoft."
    }

    private func progress(_ fraction: Double, _ line: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            BCDProgressBar(fraction: fraction)
            Text(line).font(BCDStyle.body(13.5)).foregroundStyle(BCDStyle.textSoft).monospacedDigit()
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
    }
}

/// Round 625 (the owner's item 26): Microsoft's 32-bit MFC (VCRuntime.x86), under the 64-bit runtime on the Visual C++ page. A 32-bit
/// game gets it only when its config says env.MADEIRA_MFC32 = 1 (auto-tune adds that after the start it fails; WineProcessBridge.m
/// madeira_mfc32), so a game that runs today without it is not touched.
struct BCDMFC32Settings<Backend: BCDVCRuntimeBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var model: BCDSettingsModel

    var body: some View {
        BCDSettingsGroup(title: "MFC, 32-bit",
                         footer: "A few 32-bit games and their plug-ins need Microsoft's MFC (mfc140u.dll). BCD fetches Microsoft's 32-bit package, about 14 MB, keeps only its four MFC DLLs exactly as Microsoft ships them, and gives them to a game whose config says env.MADEIRA_MFC32 = 1 (auto-tune adds it after a start that fails for it).") {
            BCDSettingsInfoRow(title: "On this device", note: versionNote, value: backend.source == .none ? "Not installed" : "Downloaded",
                               valueColor: backend.source == .none ? BCDStyle.textSoft : BCDStyle.mint)
            switch backend.state {
            case .downloading(let received, let expected):
                progress(expected > 0 ? Double(received) / Double(expected) : 0,
                         expected > 0 ? "\(BCDFormat.bytes(received)) of \(BCDFormat.bytes(expected))" : "Starting the download…")
                BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "mfc32-cancel"), title: "Cancel the download", symbol: "xmark") {
                    backend.cancel()
                }
            case .installing(let fraction):
                progress(fraction, "Unpacking and checking the files…")
            case .missing, .installed:
                if backend.source == .none {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "mfc32-download"),
                                         title: backend.lastError == nil ? "Accept and download" : "Try again",
                                         note: "Downloading means you accept Microsoft's license terms for the runtime (above).",
                                         symbol: "arrow.down.circle.fill") { backend.install() }
                } else {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "mfc32-reinstall"), title: "Download it again",
                                         note: "Replaces this copy only once the new one has passed every check.",
                                         symbol: "arrow.clockwise") { backend.install() }
                }
                if case .installed = backend.state {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.vcruntime, "mfc32-remove"), title: "Remove the 32-bit MFC",
                                         symbol: "trash", destructive: true) {
                        model.ask(BCDSettingsConfirm(title: "Remove the 32-bit MFC?",
                                                     message: "32-bit games that need it will not start until it is downloaded again.",
                                                     choices: [.init(title: "Remove", destructive: true) { backend.remove() }]))
                    }
                }
            }
            if let error = backend.lastError {
                Text(error).font(BCDStyle.body(13.5)).foregroundStyle(BCDStyle.alert)
                    .padding(.horizontal, 14).padding(.vertical, 11)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .onAppear { backend.refresh() }
    }

    private var versionNote: String? {
        guard case .installed(let version) = backend.state, !version.isEmpty else { return nil }
        return "Version \(version), from Microsoft."
    }

    private func progress(_ fraction: Double, _ line: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            BCDProgressBar(fraction: fraction)
            Text(line).font(BCDStyle.body(13.5)).foregroundStyle(BCDStyle.textSoft).monospacedDigit()
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
    }
}

// MARK: - Logs

struct BCDLogFile: Identifiable, Hashable {
    var id: String            // its path
    var name: String          // its file name
    var date: Date
    var bytes: Int64
    var hasGame = true        // round 624 (agent N S6): a game's session is in it (LogUpload.hasGame); false: BCD's own start-up only
}

struct BCDSentLog: Identifiable, Hashable {
    var id: String { code }
    var code: String
    var name: String
    var date: Date
}

/// The diagnostics switches beside extended logging (each an engine option; the live
/// backend knows which).
enum BCDDiagnostic: String, CaseIterable, Identifiable {
    case deviceLoad, power, lean, sessionTools
    var id: String { rawValue }
    var title: String {
        switch self {
        case .deviceLoad: return "Device load in the log"
        case .power: return "Power readings"
        case .lean: return "Lean diagnostics"
        case .sessionTools: return "Tools in the in-game menu"
        }
    }
    var note: String {
        switch self {
        case .deviceLoad: return "Heat, Low Power Mode, battery and brightness every 10 seconds while a game runs."
        case .power: return "The GPU's and the device's power every 5 seconds."
        case .lean: return "Stops the samplers that pause a game's threads to look at them."
        case .sessionTools: return "Frame capture and GPU sync, for testing."
        }
    }
}

struct BCDLiveLogPreferences {
    static let defaultPort: UInt16 = 8766
    static let historyRange = 1...5
    var port = defaultPort
    var historyMB = historyRange.lowerBound
    var keepKeyAcrossRestarts = false
    var historyBytes: UInt64 { UInt64(historyMB) * 1_000_000 }
}

enum BCDLiveLogState {
    case off, starting, waitingForWiFi, sharing(URL), failed(String)

    var isOn: Bool {
        switch self {
        case .starting, .waitingForWiFi, .sharing, .failed: return true
        case .off: return false
        }
    }
}

@MainActor protocol BCDLogsBackend: ObservableObject {
    /// Said before a log is sent (an install without the increased memory limit); nil: nothing.
    var sendLogAdvice: String? { get }
    /// The newest logs, newest first: only these can be sent.
    var recent: [BCDLogFile] { get }
    var sent: [BCDSentLog] { get }
    var sending: Bool { get }
    var sendStatus: String? { get }
    /// `comment`: the sender's words for the top of the log (BCDLogComment), empty for none.
    func send(_ log: BCDLogFile, comment: String)
    func copy(_ code: String)
    /// BCD's own logs, ready for the share sheet.
    func exportable() -> [URL]
    var liveLogState: BCDLiveLogState { get }
    var liveLogPreferences: BCDLiveLogPreferences { get }
    func setLiveLogAccess(_ on: Bool)
    func setLiveLogPort(_ port: UInt16)
    func setLiveLogHistoryMB(_ count: Int)
    func setLiveLogKeepKey(_ keep: Bool)
    func resetLiveLogKey()
    var extendedLogging: Bool { get }
    func setExtendedLogging(_ on: Bool)
    func diagnostic(_ item: BCDDiagnostic) -> Bool
    func setDiagnostic(_ item: BCDDiagnostic, _ on: Bool)
    var crashTuning: Bool { get }
    /// Whether auto-tune runs in this session: the switch applies from the next start.
    var crashTuningRunning: Bool { get }
    func setCrashTuning(_ on: Bool)
    var restartNeeded: Bool { get }
    func refresh()
    /// After a session that closed unexpectedly, BCD asks once whether to send its log (BCDSessionRecorderLive.swift).
    var asksAfterUnexpectedClose: Bool { get }
    func setAsksAfterUnexpectedClose(_ on: Bool)
    /// A screenshot from the in-game menu is also added to Photos (BCDScreenshotLive.swift).
    var screenshotsToPhotos: Bool { get }
    func setScreenshotsToPhotos(_ on: Bool)
    /// A line a second (frame rate, CPU, memory, heat) kept for the session and sent with its log (BCDPerfTraceLive.swift). Off unless turned on.
    var perfTrace: Bool { get }
    func setPerfTrace(_ on: Bool)
    /// madeira-bcd (Porthole port, item 10): auto-tune asks before it tries a fix. Off unless turned on.
    var asksBeforeFix: Bool { get }
    func setAsksBeforeFix(_ on: Bool)
    /// madeira-bcd (Porthole port, item 11): a big log is sent without most of its repeated diagnostics. Off unless turned on.
    var thinsLogs: Bool { get }
    func setThinsLogs(_ on: Bool)
}

extension BCDLogsBackend {
    var sendLogAdvice: String? { nil }
    func setLiveLogKeepKey(_ keep: Bool) {}
    func resetLiveLogKey() {}
    var asksAfterUnexpectedClose: Bool { true }
    func setAsksAfterUnexpectedClose(_ on: Bool) {}
    var screenshotsToPhotos: Bool { true }
    func setScreenshotsToPhotos(_ on: Bool) {}
    var perfTrace: Bool { false }
    func setPerfTrace(_ on: Bool) {}
    var asksBeforeFix: Bool { false }
    func setAsksBeforeFix(_ on: Bool) {}
    var thinsLogs: Bool { false }
    func setThinsLogs(_ on: Bool) {}
}

struct BCDLogsSettings<Backend: BCDLogsBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var model: BCDSettingsModel
    @State private var sharing: BCDShareItems?
    @State private var copied: String?
    @State private var portText = ""
    @State private var invalidPort = false
    @FocusState private var editingPort: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "Live logs",
                             footer: "The log is sent over unencrypted HTTP to devices on this Wi-Fi. Only the copied URL reads it: it carries a key that changes each time access turns on or BCD starts. Share it only with your own devices. BCD shows the .local hostname when Bonjour finds it.") {
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "live"), title: "Allow live log access",
                                     note: "Stream this run's log while BCD is running. This setting stays on after a restart.",
                                     isOn: backend.liveLogState.isOn) { backend.setLiveLogAccess($0) }
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "live-keep-key"), title: "Keep the same key across restarts",
                                     note: "Reuse the same URL key after turning live logs off or restarting BCD.",
                                     isOn: backend.liveLogPreferences.keepKeyAcrossRestarts) { backend.setLiveLogKeepKey($0) }
                if backend.liveLogPreferences.keepKeyAcrossRestarts {
                    BCDSettingsActionRow(id: BCDSettingsID.control(.logs, "live-reset-key"), title: "Reset key",
                                         note: "Generate a new URL key and disconnect current readers.",
                                         symbol: "arrow.clockwise") { backend.resetLiveLogKey() }
                }
                preferredPortRow
                BCDSettingsValueRow(id: BCDSettingsID.control(.logs, "live-history"), title: "Endpoint history size",
                                    note: "Amount sent when a reader connects.",
                                    choices: BCDLiveLogPreferences.historyRange.map { BCDSettingsChoice(value: String($0), label: "\($0) MB") },
                                    value: String(backend.liveLogPreferences.historyMB), showsMenuButton: true) { value in
                    if let count = Int(value) { backend.setLiveLogHistoryMB(count) }
                }
                switch backend.liveLogState {
                case .off:
                    EmptyView()
                case .starting:
                    BCDSettingsInfoRow(title: "Starting live log access…", value: "")
                case .waitingForWiFi:
                    BCDSettingsInfoRow(title: "Waiting for Wi-Fi", note: "Live logs need a Wi-Fi connection with an IPv4 address.", value: "")
                case .sharing(let url):
                    if let port = url.port, port != Int(backend.liveLogPreferences.port) {
                        BCDSettingsInfoRow(title: "Preferred port was in use", value: "Using \(port)")
                    }
                    BCDSettingsActionRow(id: BCDSettingsID.control(.logs, "copy-live-url"), title: "Copy live log URL",
                                         note: url.absoluteString, detail: copied == url.absoluteString ? "Copied" : nil,
                                         symbol: "doc.on.doc") {
                        backend.copy(url.absoluteString)
                        copied = url.absoluteString
                    }
                case .failed(let message):
                    BCDSettingsInfoRow(title: "Live logs unavailable", note: message + " Turn access off and on to retry.", value: "")
                }
            }
            BCDSettingsGroup(title: "Send a log",
                             footer: "Choose a log to send it. On this device BCD first takes out folder paths, user names, e-mail and IP addresses, then compresses it and sends it; the compressed copy is deleted right after. You get a code: quote it when you report a problem.") {
                if backend.recent.isEmpty {
                    BCDSettingsInfoRow(title: "No logs yet", note: "A log appears once a game has run.", value: "")
                }
                ForEach(backend.recent) { log in
                    BCDSettingsActionRow(id: BCDSettingsID.control(.logs, "send.\(log.name)"), title: BCDSettingsText.logName(log.name),
                                         note: "\(BCDFormat.dateTime(log.date)) · \(BCDFormat.bytes(log.bytes))",
                                         symbol: "paperplane", enabled: !backend.sending) { confirmSend(log) }
                }
                if let status = backend.sendStatus {
                    Text(status).font(BCDStyle.label(14)).foregroundStyle(BCDStyle.lavender)
                        .padding(.horizontal, 14).padding(.vertical, 11)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            if !backend.sent.isEmpty {
                BCDSettingsGroup(title: "Sent", footer: "Choose a code to copy it.") {
                    ForEach(backend.sent.prefix(5)) { item in
                        BCDSettingsActionRow(id: BCDSettingsID.control(.logs, "sent.\(item.code)"), title: item.code,
                                             note: "\(BCDSettingsText.logName(item.name)) · \(BCDFormat.dateTime(item.date))",
                                             detail: copied == item.code ? "Copied" : nil, symbol: "doc.on.doc") {
                            backend.copy(item.code)
                            copied = item.code
                        }
                    }
                }
            }
            BCDSettingsGroup(title: "Export") {
                BCDSettingsActionRow(id: BCDSettingsID.control(.logs, "export"), title: "Export BCD's log",
                                     note: "This run's log and the one before, to save or share.", symbol: "square.and.arrow.up") {
                    let urls = backend.exportable()
                    if !urls.isEmpty { sharing = BCDShareItems(urls: urls) }
                }
            }
            BCDSettingsGroup(title: "Diagnostics") {
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "extended"), title: "Detailed logs",
                                     note: "More detail in each game's log. It slows games a little: turn it on to report a problem.",
                                     isOn: backend.extendedLogging) { backend.setExtendedLogging($0) }
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "perftrace"), title: "Performance trace",
                                     note: "While a game runs, BCD writes one line a second (frame rate, the slowest frame, CPU, memory left, heat) to a small file, an hour at most. When you send that game's log, the trace goes with it, so a slowdown can be seen in time. Costs nothing while off.",
                                     isOn: backend.perfTrace) { backend.setPerfTrace($0) }
                // madeira-bcd (Porthole port, item 11): off by default.
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "thinlogs"), title: "Make big logs smaller before sending",
                                     note: "A log of 1.5 MB or more is sent without most of its repeated diagnostics: the first 150 lines of each kind and one in 40 after that, with BCD's own lines, its measurements and the start and end of the log kept whole. It sends faster; the log on this device stays complete. Off: logs are sent whole.",
                                     isOn: backend.thinsLogs) { backend.setThinsLogs($0) }
                ForEach(BCDDiagnostic.allCases) { item in
                    BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, item.rawValue), title: item.title, note: item.note,
                                         isOn: backend.diagnostic(item)) { backend.setDiagnostic(item, $0) }
                }
                BCDSettingsActionRow(id: BCDSettingsID.control(.logs, "more"), title: "More logging options",
                                     note: "Every logging switch in All settings.", symbol: "slider.horizontal.3") {
                    model.openAll("Debugging")
                }
            }
            BCDSettingsGroup(title: "After a crash") {
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "autotune"), title: "Auto-tune",
                                     note: "On by default for every game (each game's page has its own switch). When a game crashes, freezes or is closed by iOS, BCD looks through its log afterwards and tries one known fix at its next start, and keeps it if the game gets further. Your own settings always win.",
                                     isOn: backend.crashTuning) { backend.setCrashTuning($0) }
                // madeira-bcd (Porthole port, item 10): off by default; auto-tune then waits for a yes before it tries a fix.
                if backend.crashTuning {
                    BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "askfix"), title: "Ask before trying a fix",
                                         note: "Auto-tune still reads the log after a crash, but before it adds a fix to a game it says what it would try and waits for Try it next start. Not now keeps the game as it is; the game's page keeps the suggestion. Once a fix is kept, you can undo it from the same message.",
                                         isOn: backend.asksBeforeFix) { backend.setAsksBeforeFix($0) }
                }
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "crashprompt"), title: "Ask about a session that closed unexpectedly",
                                     note: "When BCD was closed while a game was running (iOS ran out of memory, or it crashed), BCD asks once at the next start whether to send that session's log. It never asks twice about the same session.",
                                     isOn: backend.asksAfterUnexpectedClose) { backend.setAsksAfterUnexpectedClose($0) }
            }
            BCDSettingsGroup(title: "Screenshots",
                             footer: "Take one from a game's menu under Tools. They are kept in Files › BCD › Screenshots. When you send a log, you can send the screenshot taken during that session too: a small copy of it (about 100 KB) goes as it is, because BCD cannot take anything out of a picture the way it does from a log. The picture kept in Files stays full size.") {
                BCDSettingsToggleRow(id: BCDSettingsID.control(.logs, "shotphotos"), title: "Also add them to Photos",
                                     note: "BCD only adds pictures and never reads your photos. The first screenshot asks iOS for permission.",
                                     isOn: backend.screenshotsToPhotos) { backend.setScreenshotsToPhotos($0) }
            }
            if backend.restartNeeded || backend.crashTuning != backend.crashTuningRunning {
                BCDSettingsNotice(text: bcdSettingsRestartNote)
            }
        }
        .sheet(item: $sharing) { BCDShareSheet(items: $0.urls) }
        .onAppear { backend.refresh() }
    }

    private var preferredPortRow: some View {
        BCDSettingsRowLabel(title: "Preferred port", note: invalidPort ? "Enter a number from 1 to 65535." : nil) {
            TextField("Port", text: $portText)
                .font(.system(size: 14, design: .monospaced)).foregroundStyle(BCDStyle.lavender)
                .multilineTextAlignment(.trailing).frame(maxWidth: 100)
                .keyboardType(.numbersAndPunctuation).submitLabel(.done)
                .focused($editingPort)
                .onSubmit { editingPort = false }
        }
        .onAppear { portText = String(backend.liveLogPreferences.port) }
        .onChange(of: backend.liveLogPreferences.port) { _, port in
            if !editingPort { portText = String(port) }
        }
        .onChange(of: editingPort) { _, focused in
            if focused { invalidPort = false } else { savePort() }
        }
        .bcdSettingsControl(BCDSettingsID.control(.logs, "live-port"), token: portText) { editingPort = true }
    }

    private func savePort() {
        guard let port = UInt16(portText.trimmingCharacters(in: .whitespacesAndNewlines)), port != 0 else {
            invalidPort = true
            portText = String(backend.liveLogPreferences.port)
            return
        }
        portText = String(port)
        backend.setLiveLogPort(port)
    }

    private func confirmSend(_ log: BCDLogFile) {
        // Round 624 (agent N S6): the newest log of a fresh start holds no game; the game played last is in another log: offer that one first.
        let items = backend.recent.map { BCDLogChoice.Item(name: $0.name, modified: $0.date, hasGame: $0.hasGame) }
        if !log.hasGame, items.first?.name == log.name, let i = BCDLogChoice.gameLogToOffer(items, now: Date()) {
            let game = backend.recent[i]
            model.ask(BCDSettingsConfirm(title: "Send \(BCDSettingsText.logName(log.name))?",
                                         message: "This log holds only what BCD did since it was opened again; no game ran in it. The game you played "
                                            + "is in \u{201C}\(BCDSettingsText.logName(game.name))\u{201D} (\(BCDFormat.dateTime(game.date)))."
                                            + (backend.sendLogAdvice.map { "\n\n" + $0 } ?? ""),
                                         choices: [.init(title: "Send \(BCDSettingsText.logName(game.name))") {
                                                       BCDLogComment.ask(for: URL(fileURLWithPath: game.id)) { backend.send(game, comment: $0) } },
                                                   .init(title: "Send this log anyway") {
                                                       BCDLogComment.ask(for: URL(fileURLWithPath: log.id)) { backend.send(log, comment: $0) } }]))
            return
        }
        // An install without the increased memory limit: the setup is the usual cause, so say what fixes it
        // first (MemoryRights.swift, through the live backend); sending is still possible.
        model.ask(BCDSettingsConfirm(title: "Send \(BCDSettingsText.logName(log.name))?",
                                     message: "\(BCDFormat.bytes(log.bytes)), cleaned on this device before it leaves."
                                        + (backend.sendLogAdvice.map { "\n\n" + $0 } ?? ""),
                                     choices: [.init(title: "Send") { BCDLogComment.ask(for: URL(fileURLWithPath: log.id)) { backend.send(log, comment: $0) } }]))
    }
}

struct BCDShareItems: Identifiable {
    let id = UUID()
    var urls: [URL]
}

/// The system's share sheet.
struct BCDShareSheet: UIViewControllerRepresentable {
    let items: [URL]
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }
    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

// MARK: - Updates

/// Updates: this copy's version, what GitHub names as the newest release, Check for updates and
/// Check automatically. The checker (BCDUpdates.swift) touches no engine, so the section uses it
/// straight away; it opens a release's page and never downloads anything itself.
struct BCDUpdatesSettings: View {
    @ObservedObject private var checker = BCDUpdateChecker.shared
    @Environment(\.bcdLayout) private var layout

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 12) {
                BCDEyebrow(text: "This copy")
                Text("BCD \(checker.version) (\(checker.build))").font(BCDStyle.heading(layout == .pad ? 24 : 20)).monospacedDigit()
                status
                if checker.state == .updateAvailable, let latest = checker.latest {
                    Button { checker.openReleasePage() } label: {
                        Label("Go to update", systemImage: "arrow.up.forward.app")
                    }
                    .buttonStyle(BCDPrimaryButtonStyle())
                    .frame(maxWidth: 360)
                    .bcdSettingsControl(BCDSettingsID.control(.updates, "open"), token: latest.version, cornerRadius: 27) {
                        checker.openReleasePage()
                    }
                }
            }
            .bcdCard(padding: 18)
            BCDSettingsGroup(footer: "BCD asks GitHub which release is the newest. It never downloads or installs anything by itself: an update is yours to install.") {
                BCDSettingsActionRow(id: BCDSettingsID.control(.updates, "check"),
                                     title: checker.state == .checking ? "Checking…" : "Check for updates",
                                     symbol: "arrow.clockwise", enabled: checker.state != .checking) { checker.checkNow() }
                BCDSettingsToggleRow(id: BCDSettingsID.control(.updates, "auto"), title: "Check automatically",
                                     note: "Once each time BCD starts. When a newer BCD is out, the home screen says so.",
                                     isOn: checker.autoCheck) { checker.autoCheck = $0 }
            }
        }
    }

    @ViewBuilder private var status: some View {
        switch checker.state {
        case .idle:
            Text("Not checked yet.").font(BCDStyle.body(15)).foregroundStyle(BCDStyle.textSoft)
        case .checking:
            Text("Checking…").font(BCDStyle.body(15)).foregroundStyle(BCDStyle.lavender)
        case .upToDate:
            Label("You have the newest BCD.", systemImage: "checkmark.circle.fill")
                .font(BCDStyle.label(15)).foregroundStyle(BCDStyle.mint)
        case .updateAvailable:
            Label("BCD \(checker.latest?.version ?? "") is out.", systemImage: "sparkles")
                .font(BCDStyle.label(16)).foregroundStyle(BCDStyle.text)
        case .failed(let line):
            Text(line).font(BCDStyle.body(14)).foregroundStyle(BCDStyle.textSoft)
        }
    }
}

// MARK: - Developer

@MainActor protocol BCDDeveloperBackend: ObservableObject {
    /// Starts the Windows desktop, as a game starts (Settings has closed by then).
    func startDesktop()
    /// build 1006 (Discord #ideas #3): opt-in movable Windows desktop icons (env.MADEIRA_DESKTOP_MOVABLE_ICONS = 1).
    var movableDesktopIcons: Bool { get }
    func setMovableDesktopIcons(_ on: Bool)
    /// The end of this run's log, to read in place.
    func logTail() -> String
    func clearLog()
    /// The controller BCD sees, and what it reports right now (lines; empty without one).
    var controllerName: String? { get }
    var controllerInput: [String] { get }
}

/// Developer (About › Developer options): the Windows desktop, BCD's log read in place or
/// cleared, and a live check of the controller. The logging switches are under Logs.
struct BCDDeveloperSettings<Backend: BCDDeveloperBackend>: View {
    @ObservedObject var backend: Backend
    @EnvironmentObject private var model: BCDSettingsModel
    @Environment(\.bcdLayout) private var layout

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "Windows") {
                BCDSettingsActionRow(id: BCDSettingsID.control(.developer, "desktop"), title: "Start the Windows desktop",
                                     note: "Explorer and Windows' own tools, full screen. Your library has it too.",
                                     symbol: "desktopcomputer") { model.startDesktop() }
                BCDSettingsToggleRow(id: BCDSettingsID.control(.developer, "desktop-movable-icons"),
                                     title: "Movable desktop icons",
                                     note: "Drag Windows desktop shortcuts to rearrange them and save their positions across sessions. Takes effect on the next Desktop launch.",
                                     isOn: backend.movableDesktopIcons) { backend.setMovableDesktopIcons($0) }
            }
            BCDSettingsGroup(title: "BCD's log") {
                BCDSettingsActionRow(id: BCDSettingsID.control(.developer, "read-log"), title: "Read the log",
                                     note: "The last lines of this run's log.", symbol: "text.alignleft") {
                    model.read("BCD's log", text: backend.logTail())
                }
                BCDSettingsActionRow(id: BCDSettingsID.control(.developer, "clear-log"), title: "Clear the log",
                                     symbol: "trash", destructive: true) {
                    model.ask(BCDSettingsConfirm(title: "Clear this run's log?", message: "Earlier games' logs stay.",
                                                 choices: [.init(title: "Clear", destructive: true) { backend.clearLog() }]))
                }
                BCDSettingsActionRow(id: BCDSettingsID.control(.developer, "logs"), title: "Send, export, logging switches",
                                     symbol: "doc.text") { model.go(to: .logs) }
            }
            BCDSettingsGroup(title: "Controller check", footer: "Press a button or move a stick: the lines follow it.") {
                BCDSettingsInfoRow(title: backend.controllerName ?? "No controller connected", value: "")
                if !backend.controllerInput.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(backend.controllerInput, id: \.self) { line in
                            Text(line).font(.system(size: layout == .pad ? 14 : 12.5, design: .monospaced))
                                .foregroundStyle(BCDStyle.textSoft)
                        }
                    }
                    .padding(.horizontal, 14).padding(.vertical, 11)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
    }
}

// MARK: - Sections still to come

/// A section another part of the interface builds: what it will hold, row by row.
struct BCDSettingsPlaceholder: View {
    let section: BCDSettingsSection

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            BCDSettingsGroup(title: "Coming here", footer: footer) {
                ForEach(rows, id: \.0) { row in
                    BCDSettingsRowLabel(title: row.0, note: row.1) {
                        Text("Soon").font(BCDStyle.label(12)).foregroundStyle(BCDStyle.lavender)
                            .padding(.horizontal, 9).padding(.vertical, 4)
                            .overlay(Capsule().strokeBorder(BCDStyle.stroke, lineWidth: 1))
                    }
                }
            }
        }
    }

    var rows: [(String, String)] {
        switch section {
        case .accounts:
            return [("Steam", "Sign in, switch account or sign out. Your Steam library and downloads use this account."),
                    ("Epic Games", "Sign in to list your Epic games and install them."),
                    ("GOG", "Sign in to list your GOG games and install them.")]
        case .jit:
            return [("How JIT turns on", "Built-in pairing, a pairing file made on a computer, or StikDebug."),
                    ("Pairing", "Pair this device again, or import a pairing file."),
                    ("LocalDevVPN", "Whether it is installed, and how to get it."),
                    ("JIT shortcut", "Lets Enable JIT connect the network by itself (iOS 27)."),
                    ("Enable JIT now", "Turns JIT on for the next game."),
                    ("Setup again", "Runs the first-start setup once more.")]
        case .dock:
            return [("Steam client files", "Download Valve's client files, check them, or start them over."),
                    ("Your Steam games", "The installed Steam games BCD Dock starts, and how each starts."),
                    ("Offline play", "Whether Steam can start your games without a connection.")]
        default:
            return []
        }
    }

    private var footer: String {
        switch section {
        default: return "This section is being built."
        }
    }
}

/// Wine Linux: entry points the app fills at launch, so Settings' views name no engine type.
/// wineLinux opens the Wine Linux page; it stays nil in a build without Obelisk's engine, and in the preview.
enum BCDEngineHooks {
    static var wineLinux: (() -> Void)?
}
