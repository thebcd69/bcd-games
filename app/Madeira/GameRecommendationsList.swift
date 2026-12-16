// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
//
// Portions copyright 2026 Russell Barton: code taken from https://github.com/thebcd69/bcd-games (pull request #46 by rbarton124)
// under GPL-3.0-or-later with the Madeira Converter Exception and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
//  GameRecommendationsList.swift
//  Madeira
//
//  BCD: the recommended settings as data (owner's decision, 2026-10-18). The lists live in
//  recommended/recommendations.json. Every build bundles that file; BCD's public repository
//  serves the newest one with an Ed25519 signature, and GameRecommendationsSource.swift fetches
//  it, checks it and keeps it. This file reads the format, checks it and turns it into the
//  GameRecommendation values GameRecommendationsApply.swift writes into a game's settings.
//  Foundation only: tests/host/check-remote-recommendations.py, check-game-recommendations.py
//  and tools/publish-recommendations.py compile it.
//
//  The file (format 1):
//
//    "format": 1                 the layout below; an app reads only the formats it knows
//    "version": 7                the whole list's version, raised with every change; an app
//                                uses the newer of its built-in list and the last good download
//    "generated": "2026-10-18"   the day it was made
//    "rules": [ ... ]            in order: the first rule that matches a game is its list
//
//  A rule:
//
//    "id": "rdr2-steam"          stable: the record of what was applied keys on it
//    "title": "..."              shown under Reset to Recommended
//    "version": 10               raised whenever its lines, switches or match change
//    "minBuild": 575             optional: builds before 575 do not know the rule
//    "match": {                  how the game is recognised; every rule but "standard" has one
//      "steamAppIDs": [1174180]              a library Steam game's App ID
//      "steamFolders": ["red dead redemption 2"]
//                                            its folder right under steamapps\common, lowercased
//      "programs": [{"name": "rdr2.exe", "steam": true, "beside": "X.exe", "notBeside": "Y.exe"}]
//                                            a program by its lowercased file name, wherever it is;
//                                            "steam" true: only inside a Steam library (or with an
//                                            App ID), false: only outside one, left out: anywhere;
//                                            "beside" / "notBeside": a file that must / must not be
//                                            in the program's folder
//    }
//    "config": ["# comment", "key = value", {"line": "key = value", "minBuild": 575, "maxBuild": 590}]
//                                the game's config file, line by line; a line as an object goes
//                                only to the builds it names (both ends included)
//    "smallRAMConfig": [...]     optional: lines after config on a device with less than 12 GB
//    "switches": {"avx", "nvidia", "wineVCRT", "fastSync", "semaphoreFastPath": true/false,
//                 "fpsMode": 0-4, "resolution": "WxH" or "screen@720", "display": "fit"...}
//    "notes": ["..."]            why, from which build and log; never shown, never applied
//
//  The rule "standard" has no match: every game without a rule of its own gets it (the
//  Desktop none). An unknown field anywhere makes the whole file invalid: a field this build
//  does not understand is never half-applied. A downloaded file may set only the keys
//  RecommendationsPolicy allows (the settings catalog's game settings and the environment
//  names below); the built-in file is checked against the same policy by the host checks.
//

import Foundation

// MARK: - The format

/// One line of a game's config file as a list writes it, and the builds that get it.
struct RecommendationLine: Equatable {
    var text: String
    var minBuild: Int? = nil
    var maxBuild: Int? = nil

    var isComment: Bool { text.hasPrefix("#") }

    /// "key" of "key = value" ("env.NAME" for an environment line); nil for a comment.
    var key: String? {
        guard !isComment, let range = text.range(of: " = ") else { return nil }
        return String(text[..<range.lowerBound])
    }

    var value: String? {
        guard !isComment, let range = text.range(of: " = ") else { return nil }
        return String(text[range.upperBound...])
    }

    /// Whether a build gets the line. A line limited to some builds goes to none when the
    /// app's own build number is unknown.
    func applies(build: Int?) -> Bool {
        guard minBuild != nil || maxBuild != nil else { return true }
        guard let build else { return false }
        if let lower = minBuild, build < lower { return false }
        if let upper = maxBuild, build > upper { return false }
        return true
    }
}

/// How a rule recognises its game (GameRecommendations.swift, GameRecommendationList.match).
struct GameRecommendationMatch: Equatable {
    struct Program: Equatable {
        var name: String
        var steam: Bool? = nil
        var beside: String? = nil
        var notBeside: String? = nil
    }
    var steamAppIDs: [Int] = []
    var steamFolders: [String] = []
    var programs: [Program] = []
}

/// The switches a game's settings keep outside its config file (GameRecommendation).
struct GameRecommendationSwitches: Equatable {
    var avx: Bool? = nil
    var nvidia: Bool? = nil
    var wineVCRT: Bool? = nil
    var fastSync: Bool? = nil
    var semaphoreFastPath: Bool? = nil
    var fpsMode: Int? = nil
    var resolution: String? = nil
    var display: String? = nil
}

/// A rule as the file writes it.
struct RecommendationRule: Equatable {
    var id: String
    var title: String
    var version: Int
    var minBuild: Int? = nil
    var match: GameRecommendationMatch? = nil
    var config: [RecommendationLine]
    var smallRAMConfig: [RecommendationLine]? = nil
    var switches = GameRecommendationSwitches()
    var notes: [String] = []

    /// Builds before `minBuild` (or of an unknown number) do not know the rule.
    func applies(build: Int?) -> Bool {
        guard let minBuild else { return true }
        guard let build else { return false }
        return build >= minBuild
    }

    /// What the app applies on `build`: the lines that build gets, in the file's order.
    func recommendation(build: Int?) -> GameRecommendation {
        let small = smallRAMConfig?.filter { $0.applies(build: build) }.map(\.text)
        return GameRecommendation(
            id: id, title: title, version: version,
            config: config.filter { $0.applies(build: build) }.map(\.text).joined(separator: "\n"),
            avx: switches.avx, nvidia: switches.nvidia, wineVCRT: switches.wineVCRT, fastSync: switches.fastSync,
            semaphoreFastPath: switches.semaphoreFastPath, fpsMode: switches.fpsMode,
            resolution: switches.resolution, display: switches.display,
            smallRAMConfig: (small?.isEmpty ?? true) ? nil : small!.joined(separator: "\n"))
    }
}

enum RecommendationsError: Error, Equatable, CustomStringConvertible {
    /// Not JSON, or not this layout.
    case format(String)
    /// A key or value a downloaded list may not set.
    case policy(String)
    /// The list would take a game's rule away or lower its version.
    case regression(String)
    /// A download whose signature is missing or not BCD's.
    case signature(String)

    var description: String {
        switch self {
        case .format(let why): return "not a valid list: \(why)"
        case .policy(let why): return "a line BCD does not take from a download: \(why)"
        case .regression(let why): return "older than the list in use: \(why)"
        case .signature(let why): return why
        }
    }
}

struct RecommendationsFile: Equatable {
    static let supportedFormat = 1
    var format: Int
    var version: Int
    var generated: String
    var rules: [RecommendationRule]

    /// Reads the file. Throws `.format` for anything that is not exactly this layout.
    static func parse(_ data: Data) throws -> RecommendationsFile {
        let root: Any
        do {
            root = try JSONSerialization.jsonObject(with: data, options: [])
        } catch {
            throw RecommendationsError.format("not JSON")
        }
        let top = try JSONRead.object(root, "the file", required: ["format", "version", "generated", "rules"])
        let format = try JSONRead.int(top["format"], "format")
        guard format == supportedFormat else {
            throw RecommendationsError.format("format \(format) (this build reads format \(supportedFormat))")
        }
        let rules = try JSONRead.array(top["rules"], "rules").enumerated().map { i, value in
            try rule(value, "rules[\(i)]")
        }
        let file = RecommendationsFile(format: format, version: try JSONRead.int(top["version"], "version"),
                                       generated: try JSONRead.string(top["generated"], "generated"), rules: rules)
        try file.checkLayout()
        return file
    }

    private static func rule(_ value: Any, _ path: String) throws -> RecommendationRule {
        let o = try JSONRead.object(value, path, required: ["id", "title", "version", "config"],
                                    optional: ["minBuild", "match", "smallRAMConfig", "switches", "notes"])
        var rule = RecommendationRule(id: try JSONRead.string(o["id"], path + ".id"),
                                      title: try JSONRead.string(o["title"], path + ".title"),
                                      version: try JSONRead.int(o["version"], path + ".version"),
                                      config: try lines(o["config"], path + ".config"))
        if o["minBuild"] != nil { rule.minBuild = try JSONRead.int(o["minBuild"], path + ".minBuild") }
        if o["smallRAMConfig"] != nil { rule.smallRAMConfig = try lines(o["smallRAMConfig"], path + ".smallRAMConfig") }
        if let m = o["match"] {
            let mo = try JSONRead.object(m, path + ".match", optional: ["steamAppIDs", "steamFolders", "programs"])
            var match = GameRecommendationMatch()
            if mo["steamAppIDs"] != nil {
                match.steamAppIDs = try JSONRead.array(mo["steamAppIDs"], path + ".match.steamAppIDs").enumerated().map {
                    try JSONRead.int($1, path + ".match.steamAppIDs[\($0)]")
                }
            }
            if mo["steamFolders"] != nil {
                match.steamFolders = try JSONRead.array(mo["steamFolders"], path + ".match.steamFolders").enumerated().map {
                    try JSONRead.string($1, path + ".match.steamFolders[\($0)]")
                }
            }
            if mo["programs"] != nil {
                match.programs = try JSONRead.array(mo["programs"], path + ".match.programs").enumerated().map { i, p in
                    let pp = path + ".match.programs[\(i)]"
                    let po = try JSONRead.object(p, pp, required: ["name"], optional: ["steam", "beside", "notBeside"])
                    var program = GameRecommendationMatch.Program(name: try JSONRead.string(po["name"], pp + ".name"))
                    if po["steam"] != nil { program.steam = try JSONRead.bool(po["steam"], pp + ".steam") }
                    if po["beside"] != nil { program.beside = try JSONRead.string(po["beside"], pp + ".beside") }
                    if po["notBeside"] != nil { program.notBeside = try JSONRead.string(po["notBeside"], pp + ".notBeside") }
                    return program
                }
            }
            rule.match = match
        }
        if let s = o["switches"] {
            let sp = path + ".switches"
            let so = try JSONRead.object(s, sp, optional: ["avx", "nvidia", "wineVCRT", "fastSync", "semaphoreFastPath",
                                                          "fpsMode", "resolution", "display"])
            var sw = GameRecommendationSwitches()
            if so["avx"] != nil { sw.avx = try JSONRead.bool(so["avx"], sp + ".avx") }
            if so["nvidia"] != nil { sw.nvidia = try JSONRead.bool(so["nvidia"], sp + ".nvidia") }
            if so["wineVCRT"] != nil { sw.wineVCRT = try JSONRead.bool(so["wineVCRT"], sp + ".wineVCRT") }
            if so["fastSync"] != nil { sw.fastSync = try JSONRead.bool(so["fastSync"], sp + ".fastSync") }
            if so["semaphoreFastPath"] != nil { sw.semaphoreFastPath = try JSONRead.bool(so["semaphoreFastPath"], sp + ".semaphoreFastPath") }
            if so["fpsMode"] != nil { sw.fpsMode = try JSONRead.int(so["fpsMode"], sp + ".fpsMode") }
            if so["resolution"] != nil { sw.resolution = try JSONRead.string(so["resolution"], sp + ".resolution") }
            if so["display"] != nil { sw.display = try JSONRead.string(so["display"], sp + ".display") }
            rule.switches = sw
        }
        if o["notes"] != nil {
            rule.notes = try JSONRead.array(o["notes"], path + ".notes").enumerated().map {
                try JSONRead.string($1, path + ".notes[\($0)]")
            }
        }
        return rule
    }

    private static func lines(_ value: Any?, _ path: String) throws -> [RecommendationLine] {
        try JSONRead.array(value, path).enumerated().map { i, item in
            let lp = "\(path)[\(i)]"
            if let text = item as? String { return RecommendationLine(text: text) }
            let o = try JSONRead.object(item, lp, required: ["line"], optional: ["minBuild", "maxBuild"])
            var line = RecommendationLine(text: try JSONRead.string(o["line"], lp + ".line"))
            if o["minBuild"] != nil { line.minBuild = try JSONRead.int(o["minBuild"], lp + ".minBuild") }
            if o["maxBuild"] != nil { line.maxBuild = try JSONRead.int(o["maxBuild"], lp + ".maxBuild") }
            guard line.minBuild != nil || line.maxBuild != nil else {
                throw RecommendationsError.format("\(lp): a line object names no build (write the line as a plain string)")
            }
            return line
        }
    }

    // MARK: Checks

    /// The layout's own rules, whoever wrote the file (the built-in one too).
    func checkLayout() throws {
        func fail(_ why: String) -> RecommendationsError { .format(why) }
        guard version >= 1 else { throw fail("version \(version)") }
        guard generated.range(of: #"^\d{4}-\d{2}-\d{2}$"#, options: .regularExpression) != nil else {
            throw fail("generated \"\(generated)\" is not a date (YYYY-MM-DD)")
        }
        guard !rules.isEmpty else { throw fail("no rules") }
        var ids = Set<String>()
        for (i, rule) in rules.enumerated() {
            let path = "rules[\(i)] (\(rule.id))"
            guard rule.id.range(of: #"^[a-z0-9][a-z0-9-]{0,63}$"#, options: .regularExpression) != nil else {
                throw fail("\(path): the id is not lowercase letters, digits and dashes")
            }
            guard ids.insert(rule.id).inserted else { throw fail("\(path): the id comes twice") }
            guard !rule.title.isEmpty, rule.title.count <= 120, JSONRead.printable(rule.title) else {
                throw fail("\(path): the title is empty, too long or has control characters")
            }
            guard rule.version >= 1 else { throw fail("\(path): version \(rule.version)") }
            if let minBuild = rule.minBuild, minBuild < 0 { throw fail("\(path): minBuild \(minBuild)") }
            if rule.id == GameRecommendations.standardID {
                guard rule.match == nil, rule.minBuild == nil else {
                    throw fail("\(path): the standard rule has no match and no minBuild (every game without a rule gets it)")
                }
            } else {
                guard let match = rule.match else { throw fail("\(path): no match") }
                try Self.checkMatch(match, path)
            }
            guard !rule.config.isEmpty else { throw fail("\(path): config is empty") }
            try Self.checkLines(rule.config, path + ".config")
            if let small = rule.smallRAMConfig {
                guard !small.isEmpty else { throw fail("\(path): smallRAMConfig is empty (leave it out)") }
                try Self.checkLines(small, path + ".smallRAMConfig")
            }
            try Self.checkSwitches(rule.switches, path + ".switches")
            guard rule.notes.allSatisfy({ JSONRead.printable($0) }) else { throw fail("\(path): a note has control characters") }
        }
        guard ids.contains(GameRecommendations.standardID) else { throw fail("no rule \"\(GameRecommendations.standardID)\"") }
    }

    private static func checkMatch(_ match: GameRecommendationMatch, _ path: String) throws {
        func fail(_ why: String) -> RecommendationsError { .format("\(path).match: \(why)") }
        guard !match.steamAppIDs.isEmpty || !match.steamFolders.isEmpty || !match.programs.isEmpty else {
            throw fail("matches nothing")
        }
        guard match.steamAppIDs.allSatisfy({ $0 > 0 }), Set(match.steamAppIDs).count == match.steamAppIDs.count else {
            throw fail("a Steam App ID is not a positive number, or comes twice")
        }
        for folder in match.steamFolders {
            guard isName(folder), folder == folder.lowercased() else {
                throw fail("the Steam folder \"\(folder)\" is not one lowercased folder name")
            }
        }
        for program in match.programs {
            guard isName(program.name), program.name == program.name.lowercased(), program.name.hasSuffix(".exe") else {
                throw fail("the program \"\(program.name)\" is not a lowercased .exe file name")
            }
            for file in [program.beside, program.notBeside].compactMap({ $0 }) where !isName(file) {
                throw fail("\"\(file)\" is not a file name")
            }
        }
    }

    /// One name, no folder: no separators, not "." or "..", no control characters.
    private static func isName(_ s: String) -> Bool {
        !s.isEmpty && s.count <= 260 && !s.contains("\\") && !s.contains("/") && s != "." && s != ".."
            && s.trimmingCharacters(in: .whitespaces) == s && JSONRead.printable(s)
    }

    private static func checkLines(_ lines: [RecommendationLine], _ path: String) throws {
        for (i, line) in lines.enumerated() {
            let lp = "\(path)[\(i)]"
            let text = line.text
            guard !text.isEmpty, text.count <= 1024, text.trimmingCharacters(in: .whitespaces) == text,
                  JSONRead.printable(text) else {
                throw RecommendationsError.format("\(lp): an empty line, spaces at an end, or a control character")
            }
            if let lower = line.minBuild, lower < 0 { throw RecommendationsError.format("\(lp): minBuild \(lower)") }
            if let upper = line.maxBuild, upper < (line.minBuild ?? 0) {
                throw RecommendationsError.format("\(lp): maxBuild below minBuild")
            }
            if line.isComment { continue }
            // "key = value": the first "=" is the one in " = ", as GameProfile.parse reads it.
            guard let key = line.key, let value = line.value, !value.isEmpty, !key.contains("="),
                  key.range(of: #"^(env\.[A-Za-z_][A-Za-z0-9_]*|[a-z0-9][a-z0-9.-]*)$"#, options: .regularExpression) != nil else {
                throw RecommendationsError.format("\(lp): \"\(text)\" is not a comment or \"key = value\"")
            }
        }
        // A key twice would leave the earlier line dead (the last one wins): only where the two
        // lines go to different builds.
        for (i, a) in lines.enumerated() {
            guard let key = a.key else { continue }
            for b in lines[(i + 1)...] where b.key == key {
                let aLower = a.minBuild ?? Int.min, aUpper = a.maxBuild ?? Int.max
                let bLower = b.minBuild ?? Int.min, bUpper = b.maxBuild ?? Int.max
                if aLower <= bUpper && bLower <= aUpper {
                    throw RecommendationsError.format("\(path): \(key) twice for the same builds")
                }
            }
        }
    }

    /// DisplayMode's raw values (GuestDisplay.swift).
    static let displayModes: Set<String> = ["fit", "fill", "stretch", "aspect"]

    private static func checkSwitches(_ s: GameRecommendationSwitches, _ path: String) throws {
        if let mode = s.fpsMode, !(0...4).contains(mode) { throw RecommendationsError.format("\(path).fpsMode \(mode)") }
        if let size = s.resolution, size != GameRecommendation.screen720,
           size.range(of: #"^[1-9][0-9]{2,3}x[1-9][0-9]{2,3}$"#, options: .regularExpression) == nil {
            throw RecommendationsError.format("\(path).resolution \"\(size)\"")
        }
        if let mode = s.display, !displayModes.contains(mode) {
            throw RecommendationsError.format("\(path).display \"\(mode)\"")
        }
    }

    /// The lines a downloaded list may set (RecommendationsPolicy). `build`: only the lines and
    /// rules that build gets are checked (a line for a later build may use a key this build
    /// does not know); `everyLine`: all of them (tools/publish-recommendations.py).
    func checkPolicy(_ policy: RecommendationsPolicy, build: Int?, everyLine: Bool = false) throws {
        for (i, rule) in rules.enumerated() where everyLine || rule.applies(build: build) {
            for (name, lines) in [("config", rule.config), ("smallRAMConfig", rule.smallRAMConfig ?? [])] {
                for (j, line) in lines.enumerated() where everyLine || line.applies(build: build) {
                    try policy.check(line, at: "rules[\(i)] (\(rule.id)).\(name)[\(j)]")
                }
            }
        }
    }

    /// The list a build applies.
    func list(build: Int?, origin: GameRecommendationList.Origin) -> GameRecommendationList {
        GameRecommendationList(version: version, generated: generated, origin: origin,
                               rules: rules.filter { $0.applies(build: build) }.map {
                                   GameRecommendationList.Rule(recommendation: $0.recommendation(build: build), match: $0.match)
                               })
    }
}

// MARK: - What a downloaded list may set

struct RecommendationsPolicy {
    /// Plain keys: the settings catalog's (ConfigCatalog.generated.swift), but not its app-level
    /// category, which holds the app's own experiments and switches (a remote Metal host, launch
    /// arguments, fault injection); of those, only the two game settings below.
    static let appLevelCategory = "App & front end"
    /// Build 634 (the owner's RDR2 test B2, 2026-11-06): mempool-mb, helper memory, which a game's own file sets like swap-mb.
    static let appLevelGameKeys: Set<String> = ["dxmt", "swap-min-kb", "mempool-mb"]

    /// Environment lines: the names the built-in lists use and auto-tune's known fixes add
    /// (build/tools/autotune_rules.py), nothing else. A new name joins this list in the build
    /// that reads it; a downloaded line that uses it carries that build as its minBuild.
    static let allowedEnvNames: Set<String> = [
        "BCD_EPIC_HOST_START",
        "_JAVA_OPTIONS", "DOTNET_EnableWriteXorExecute", "DOTNET_GCRegionRange",
        "DXMT_SMALL_RINGS", "DXMT_WSI_MODE_TABLE", "DXMT_WSI_MONITOR_IDENTITY", "FEX_MEMCPYSETTSOENABLED", "FEX_TSOENABLED", "FEX_VECTORTSOENABLED", "FEX_X87REDUCEDPRECISION", "FEX_MULTIBLOCK", "FEX_SMCCHECKS", "LC_ALL",
        "MADEIRA_ALIAS_RELEASE", "MADEIRA_ANON_CAS_FLUSH", "MADEIRA_ANON_LDADDAL32", "MADEIRA_ANON_STORE_FLUSH", "MADEIRA_APP_DLL_SHADOW", "MADEIRA_BAND_CENSUS", "MADEIRA_CAGE_RELEASE",
        "MADEIRA_CHILD_ARGS", "MADEIRA_CTX_FRAME", "MADEIRA_D3D11_SRC", "MADEIRA_DXMT_FRESH", "MADEIRA_D3D9", "MADEIRA_D3D9_LAST", "MADEIRA_D3D9_X64", "MADEIRA_DEVICE_STATS", "MADEIRA_STEAM_IDENTITY", "MADEIRA_DOCK_GAME_SCM",
        "MADEIRA_DOCK_KEEP_ALIVE", "MADEIRA_DOCK_SCRIPT_REGISTRY", "MADEIRA_DXGI_BUDGET_EVENTS", "MADEIRA_DXGI_SRC", "MADEIRA_EC_HOOK_TRACE", "MADEIRA_ECO_NATIVE",
        "MADEIRA_EXECREQ_LEAVE", "MADEIRA_FASTSYNC_SEM", "MADEIRA_FAULT_GUARD_GUEST_RIP", "MADEIRA_FAULT_GUARD_RATE", "MADEIRA_FEX_AVX", "MADEIRA_FEX_BAND_KEEP_MB",
        "MADEIRA_FILE_TRACE", "MADEIRA_FILE_TRACE_LIMIT", "MADEIRA_FREE_DELAY_MS", "MADEIRA_GUEST_LOG", "MADEIRA_GUEST_LOG_LIMIT",
        "DXMT_MAX_VRAM_MB",   // round 668 (K1 S6; FINAL FANTASY XIII 2F8QNW): the 32-bit Direct3D 9 layer's texture-memory report caps at 1024 MB without it
        "MADEIRA_FEX_ARENA_REAP",   // round 668 (G2 S9; Far Cry 3 D6J99X): the emulator's 16 GB area full of views left by ended programs
        "MADEIRA_HLSL_FAIL_DUMP",   // round 668 (G4 S2; S.T.A.L.K.E.R. Clear Sky J9T2CM): the source of a shader the HLSL compiler refused (build 652)
        "MADEIRA_WOW_JUMBO_INSIDE",   // round 668 (K1 S7; The Binding of Isaac): a 32-bit program's 1 GB reserve inside its window (build 666, issue #53)
        "MADEIRA_INPUT_FOREGROUND", "MADEIRA_JUMBO_HALF", "MADEIRA_KMT_ADAPTER", "MADEIRA_LD_BOUNDS",
        "MADEIRA_OPTIN_DLLS", "MADEIRA_WINTYPES",
        "MADEIRA_IMPORT_APPDIR",   // round 669 (B S7; Doki Doki Literature Club): a missing import looked for in the program's folder (build 669)
        "MADEIRA_LEAN_DIAG", "MADEIRA_LOCK_ORPHAN", "MADEIRA_METAL_HUD_MAIN", "MADEIRA_MFC_DOCK", "MADEIRA_NLS_EXTRA", "MADEIRA_PAD_MODE",
        "MADEIRA_PIN_GRAPHICS_DLLS", "MADEIRA_POOL_HEAD_RESERVE_MB", "MADEIRA_POOL_LOW_IMAGES",
        "MADEIRA_POOL_RECYCLE_IMAGES", "MADEIRA_PRELOAD_DLLS", "MADEIRA_RDR2_VA_HOLD", "MADEIRA_RECOVERY_LOG_SAMPLE", "MADEIRA_SC_PA_POOLS",
        "MADEIRA_SMALL_STACK_EXES", "MADEIRA_SPAWN_BLOCK", "MADEIRA_SPAWN_SWAP", "MADEIRA_SRV_FGETPATH", "MADEIRA_SWAP_HEAT", "MADEIRA_SWAP_MIN_KB",
        "MADEIRA_SWAP_RESERVE_MAX_MB", "MADEIRA_THREAD_STACK_SPILL", "MADEIRA_TINY_WINDOW_FIX", "MADEIRA_TLS_CLEAR_OWN_PROCESS",
        "MADEIRA_TOUCH_MOUSE",
        "MADEIRA_FEX_EXEC_RECHECK",  // Turing Complete, sky9662 (bcd-games #73, adapted 2026-12-02).
        // build 665 (owner 2026-11-15): netheritenee's RDR2 lines (rdr2-steam v16, rdr2-other v7, each with minBuild 665)
        "MADEIRA_BG_QOS_DELAY_S", "MADEIRA_PROBES", "MADEIRA_FEX_CALLRET_LEAN", "MADEIRA_POOL_MARGIN_MB", "MADEIRA_POOL_MORE",
        "MADEIRA_POOL_FEX", "MADEIRA_POOL_MIN_KB", "MADEIRA_D3D12_ONEPASS",
        // build 666: Trackmania (pull request #55 by bogsen; trackmania row v1, minBuild 666)
        "MADEIRA_OVERLAPPED_SYSTEM_APC", "MADEIRA_THREAD_REAP_CHECKED", "MADEIRA_SELF_WRITE_PRIVATE",
        "MADEIRA_USER_VA_GB", "MADEIRA_VA_PRESSURE_GAP_OK", "MADEIRA_VCRT_ARM64_KEY", "MADEIRA_VDCFG_PATH", "MADEIRA_WGI_HOST_PADS", "MADEIRA_WG_64BIT",
        "MADEIRA_WG_VIDEO",
        "MADEIRA_WOW_MIN_FREE_GB",
        "MADEIRA_WOW_RWX_PLAIN",
        "DXMT_DUMP_D9_SHADER", "MADEIRA_FRAME_STATS", "MADEIRA_GPU_TRACE",   // diagnostics read since build 592: LEGO Batman, Silent Hunter 3, Just Cause 3 (build 598 lists)
        "MADEIRA_GPU_STALL_MS",   // build 624 (agent D2 S15, Just Cause 3): a command buffer unfinished that many ms is named; 100 to 60000 (checked below)
        "DXMT_QUERY_TS_WATCHDOG",   // build 624 (agent D2 S11, WRC 9): a timestamp query pending 2 s is answered as complete; 1 only (checked below)
        "MADEIRA_AUDIO_IO_MS",   // build 625 (Dead Rising's crackle, agent D1 S3-b): the audio IO buffer iOS is asked for; 1 to 100 ms (checked below)
        "MADEIRA_AUDIO_SPATIAL",   // round 668 (G1; Days Gone 4N2KES): 0 refuses Wine's spatial audio, the game renders a plain stream (checked below)
        "MADEIRA_KK_OPAQUE_FD",   // build 669 (X-Plane 12): KosmicKrisp shares memory and semaphores through in-process opaque fds; 1 only (checked below)
        "MADEIRA_KK_SNORM_BLEND",   // build 673 (X-Plane 12): KosmicKrisp reports blending for SNORM color formats (nir_lower_blend blends them); 1 only (checked below)
        "MADEIRA_KK_MS_STORE_DROP",   // build 675 (X-Plane 12): KosmicKrisp binds multisampled storage images read-only and leaves stores to them out (Metal cannot write one); 1 only (checked below)
        "MADEIRA_ZINK_VULKAN",   // build 669 (X-Plane 12): Zink runs on the session's KosmicKrisp; kosmickrisp only (checked below)
        "MADEIRA_CEF_POOL_IMAGES",   // round 670 (X-Plane 12, MX3R0X): the program that hosts Chromium and its helpers, run in one process (virtual_ios.c, process_ios.c; with env.MADEIRA_SC_PA_POOLS = 2); 1 to 4 .exe names (checked below)
        "MADEIRA_AUDIO_LEAD_MS",   // build 652 lists (Far Cry 3, Far Cry 4): the audio lead kept in the ring, read since before 600; 0 or 10 to 500 ms (checked below)
        "MADEIRA_MIP_CLAMP_AUTO",   // build 625 (Outlast 2, agent L4 2.6): DXMT's memory-pressure BC texture clamp (read since ml2000); 0, 1 or 2 (2: build 680; checked below)
        "MADEIRA_MFC32",   // build 625 (the owner's item 26): Microsoft's 32-bit MFC, downloaded in Settings, in a 32-bit game's syswow64; 0 or 1 (checked below)
        "MADEIRA_X86_FAULT_DUMP",
        "MADEIRA_WIN_TEXT",   // build 624 (FINAL FANTASY VII's launcher MMJZ8K): an error box's read-only details pane in the log; a diagnostic
        "MADEIRA_D2R_PROBE_RECOVERY", "MADEIRA_FAULT_LOOP_GUEST_PROGRESS", "MADEIRA_NTDLL_DATA_SYNC_RANGE", "MADEIRA_NTDLL_XSEC", "MADEIRA_SHARED_SECTION_EXEC",   // Diablo II: Resurrected's executable-section switches (build 598; thebcd69/bcd-games#4)
        "MADEIRA_WIN64_FRESH",   // round 2026-11-15: the rebuilt 64-bit Wine set (tools/build-wine-fresh-dlls.sh), off unless a game's own line turns it on; 0 or 1 (checked below)
        "MADEIRA_X64_GRAPHICS_ENTRY", "MADEIRA_X64_IMAGE_NOCOPY", "MADEIRA_X64_MACHINE", "SteamDeck", "SteamTenfoot", "WINEDEBUG",
        "MADEIRA_FEX_ALIAS_MAX",   // build 624 (agent A S7, Borderlands GOTY Enhanced): FEX's alias table limit, 256 to 1024 (checked below)
        "MADEIRA_FEX_CALLRET_RESERVE_KB",   // build 631 (round 630 agent R S8, the Rockstar Launcher chain): KB per thread's call-ret region, 64 to 8191 (checked below)
        "MADEIRA_DXGI_COMPOSITION",   // build 624 (agent E2 S2b, Slay the Spire 2): dxgi-src.dll serves a composition swap chain on the game's window; 0 or 1
        "MADEIRA_ZERO_MITIGATION_POLICY",   // build 600 (Glyphica: Typing Survival, ChakraCore's fail-fast over an unwritten policy buffer)
        "MADEIRA_KUSER_KEEP_REGS",   // build 602 (The Adventures of Elliot: registers that only hold a KUSER-looking value stay as the guest set them)
        "MADEIRA_DLL_LOCAL",
        "WINEDLLOVERRIDES",
        "WINE_D3D_CONFIG",
        "MADEIRA_D3D8", "MADEIRA_DDRAW",   // build 602: d3d8to9 as a 32-bit game's d3d8.dll and cnc-ddraw as its ddraw.dll (BCDGraphicsRoutes.c); one value each
        "MADEIRA_REAL_SUSPEND",   // build 620: SuspendThread really stops the thread (wineserver mach_ios.c, opt-in): Unity IL2CPP games whose GC marks objects while it believes the world is stopped (thebcd69/bcd-games#18: Big Walk, Megabonk, BALL x PIT)
        "MADEIRA_BUFFER_RTV_EMPTY",   // build 620: a render target view on a buffer gets S_OK and no view (DXMT, opt-in; Frostbite 2: Need for Speed: The Run)
        "MADEIRA_PAUSE_IN_BACKGROUND",   // build 623: commits and presents wait while BCD is not active (auto-tune's gpu-work-refused-in-background; F1 2020)
        "MADEIRA_MZ_VIEW_CHECK",   // build 624: a Mono code chunk behind a plain-mapped assembly is not that file's image tail (R.E.P.O., ios_mz_view.h)
        "MADEIRA_JUMBO_CODE_DUMP",   // build 634: the program's code, registers and stack around the first two reservations of 64 GB or more, as hex (The Last of Us Part I; log only, checked below)
        "MADEIRA_DONOR_BROWSERS",   // build 634 (read since 632): 0 keeps helper memory for the game, Chromium browsers' memory goes to the swap file (RDR2 rows; checked below)
        "MADEIRA_DIALOG_CODE_DUMP",   // build 641: the program's stack and the code before its return addresses when a message box is shown, as hex (The Last of Us Part I; log only, checked below)
        "MADEIRA_NVAPI_DEVICE_ID",   // build 640: NVAPI's GetPCIIdentifiers reports this hex PCI device id, as DXGI does with the NVIDIA switch (The Last of Us Part I; dxmt nvapi.cpp)
        "MADEIRA_BIG_HINT_EXACT",   // build 634: a reservation of 256 GB or more that cannot fit is answered with its own address (The Last of Us Part I; ios_big_hint.h, an experiment, checked below)
        "MADEIRA_KEYED_EVENT_PER_PROCESS",   // build 624 (read since 598): every pseudo-process its own keyed event (Control: RtlRunOnceComplete)
        "MADEIRA_SRV_GETDESC_RESOLVE",   // build 624: an SRV's GetDesc reports the real mip count (Dark Souls III; tools/patch-dxmt-srv-getdesc-mips.py)
        "MADEIRA_FEX_SHA",   // build 624: 0 tells the guest the processor has no SHA extension (Gal*Gun 2, Hello Neighbor: OpenSSL 1.0.2's SHA-NI routine)
        "DXMT_D9_IB_RANGE",   // build 624: an indexed Direct3D 9 draw refreshes only the index bytes it reads, on by default; 0 turns it off (tools/patch-dxmt-d9-ib-range.py)
        "DXMT_D9_VB_RANGE",   // a non-indexed Direct3D 9 draw refreshes only the vertex bytes it reads; off unless 1 (Resident Evil 4: 788 MB of copying a frame; tools/patch-dxmt-d9-vb-range.py)
        "MADEIRA_REG_TRACE",   // build 624: the wineserver logs each failed registry request ([reg-miss], 400 at most; Far Cry 3's updater)
        "MADEIRA_WOW_UNITY_PLAIN",   // build 624: a 32-bit Unity game's own Mono makes its window's RWX memory plain (From the Darkness)
        "MADEIRA_GDI_SHARED_SECTION",   // read since build 580; lists from 626 (BioShock Remastered from Epic, VV1JGH: a 32-bit game under BCD Host); 0 or 1 (checked below)
        "MADEIRA_WG_VPROC",   // build 626 (Unity cutscenes, agent V): BCD's raw video converter wg_transform; 0 or 1 (checked below)
        "MADEIRA_FEX_CPUID_CLASSIC",   // build 626 (Burnout Paradise, agent G1 S7): CPUID leaf 1 reports DE and PSE; build 660: 2 adds 1 GB pages; 0, 1 or 2 (checked below)
        "MADEIRA_FEX_MOFFS_RIP",   // build 630 (Unreal Gold, agent O3 S9): MOV moffs records its guest RIP in the 32-bit emulator; 0 or 1 (checked below)
        "MADEIRA_USD_OSVERSION",   // build 630 (SHINOBI and the protected family, agent U S10): the shared page's Windows version block as wineboot writes it; 0 or 1 (checked below)
        "MADEIRA_PAD_EARLY_SLOT",   // build 630 (Dokimon Quest, agent T1 S1): player 1 connected from the session start, read from the game's file; 0 or 1 (checked below)
        "MADEIRA_POOL_LAZY_WINDOWS",   // build 630 (RDR2 Social Club, agent T2 S1): helper memory keeps no windows in BCD's address space; 0 or 1 (checked below)
        "MADEIRA_POOL_CLAMP_SECTIONS",   // build 646 (Hitman: Absolution CEG .cegm, 94D9EF/Q6A84F): clamp PE section mprotect to module pool copy; 0 or 1 (checked below)
        "MADEIRA_SC_ALIGN1G",   // build 631 (agent R1 S2, GTA IV MCYQ0H/FM66KY): Social Club's 1 GB on a 4 GB boundary from a held slot; 0 or 1 (checked below)
        "MADEIRA_THREAD_FAULT_ISOLATE",   // build 630 (TEKKEN 7, agent G3 S4): a listed DLL's dying thread ends only itself; 1-4 DLL names (checked below)
        "MADEIRA_REPORT_HZ",   // build 626 (Silksong, agent H S2): Windows programs are told the rate the session holds; 0 or 1 (checked below)
        "MADEIRA_X64_NOCOPY_DATAIMP",   // build 626 (Poppy Playtime, agent A2 S7): a no-copy x64 program's data imports bound live; 0 or 1 (checked below)
        "MADEIRA_HINT_STORM_N",   // build 626 (Spelunky 2, agent U2 S5): serve impossible hinted reservations after N refusals; 0 or 256..65536 (below)
        "MADEIRA_SRV_POLLOUT_GUARD",   // build 626 (the Rockstar launcher, agent R S1): no connect completion without a peer; 0 or 1 (checked below)
        "MADEIRA_DOCK_INSTALL_SKIP",   // build 626 (six games' DirectX setup, agent A1 S7): one-time installs BCD provides; names (checked below)
        "MADEIRA_MESSAGE_CLASS",   // build 630 (FINAL FANTASY VII's launcher, Discord/agent D S3): the Message window class in every program; 0 or 1 (checked below)
        "MADEIRA_WOW_PLACEHOLDER_SLOTS",   // build 630 (GTA IV through BCD Dock, agent R S4): 32-bit windows reserved at the start; 0, 1 or 2 (checked below)
        "MADEIRA_WOW_HOLD_FOR_GAME",   // build 632 (round 669, agent E; GTA IV through BCD Dock): the held 32-bit window is for the game's own folder; 0 or 1 (checked below)
        "MADEIRA_DOCK_DIRECTX_FIRST",   // build 630 (Dock one-time installs, agent A2 S14): DirectX's setup provided at the first start; 0 or 1 (checked below)
        "MADEIRA_SWP_LSE2",   // build 632 (Unity Mono games that die of a refused misaligned swap, upstream Madeira ml2190): the swap is completed on LSE2 devices; 0 or 1 (checked below)
        "MADEIRA_ALIAS_HONOR_PROT",   // build 632 (Stardew Valley and other .NET games, upstream Madeira 0db1b82): executable aliases keep their write protection; 0 or 1 (checked below)
        "MADEIRA_DIRCACHE",   // build 632 (Wine fork commit 11f6aa3a9; Source-engine rows): case-insensitive lookups answered from cached directory listings, off unless 1; 0 or 1 (checked below)
        "SDL_JOYSTICK_RAWINPUT",   // build 1013 (Issue #100, Hades): 0 disables SDL2 RAWINPUT so XInput-only pads are picked up; 0 only (checked below)
        "MADEIRA_FEX_APPLE_FEATURES",   // build 1013 (PR #95, Ascension1634): opt-in CSSC/FRINTTS/RPRES from sysctl probe; 0 or 1 (checked below)
        "MADEIRA_FEX_SMC_HOST_GRANULE",   // build 1013 (PR #95, Ascension1634; Persona 5 Royal): opt-in 16 KB host-page SMC trap; 0 or 1 (checked below)
        "MADEIRA_FEX_PARK_RIP",   // build 1013 (PR #95, Ascension1634; Persona 5 Royal): opt-in background-park hex RIP list (checked below)
        "MADEIRA_APC_DEFER_ISSUER",   // build 660 (Wine fork commit 7f9dbec02f1, upstream Madeira's 243c626d56f behind a switch): the completion of a synchronous request stays with the thread that issued it, off unless 1; 0 or 1 (checked below)
        "MADEIRA_D3D9_DIRECT_MAP",   // build 632 (dxmt 880241a, TF2 42.8 -> 83.7 fps upstream): a 64-bit Direct3D 9 game locks its dynamic buffers in place, off unless 1; 0 or 1 (checked below)
        "MADEIRA_D3D9_FORCE_MT",     // build 1006 (Grim Dawn WBK361): keep D3DCREATE_MULTITHREADED on native D3D9 device, off unless 1; 0 or 1 (checked below)
        "MADEIRA_D3D9_LUMINANCE_RT",   // build 660 (dxmt e82c8646 of Madeira #575; a mod's L8 targets, CZ4R49): Direct3D 9 L8 / A8L8 / L16 render targets, off unless 1; 0 or 1 (checked below)
        "MADEIRA_FX_WRITER",   // build 660 (Wine fork: Madeira #575's fx_2_0 writer + BCD's compile-state reset): 0 restores the effect writer of the builds before 660, on unless 0; 0 or 1 (checked below)
        "MADEIRA_JAPANESE",   // build 660 (Madeira #567, BCDJapanese.c): the game's Japanese locale (code page 932) and font, off unless 1; 0 or 1 (checked below)
        "MADEIRA_FEX_SPLIT_LOCK",   // build 652 (Far Cry 3/4, Ubisoft Connect): an x86 atomic across a 16-byte boundary is done inline instead of trapping; 0 or 1 (checked below)
        "MADEIRA_FEX_X87_EXACT_INT64",   // build 660 (Batman: Arkham City's 64-bit list head): FILD m64 / FISTP m64 exact in the fast x87 mode, off unless 1; 0 or 1 (checked below)
        "MADEIRA_SELF_WRITE",   // build 652 (Ubisoft Connect, Far Cry 4's FC64.dll): a program's WriteProcessMemory into itself is done in ntdll; 0 or 1 (checked below)
        "MADEIRA_X64_HOOK_ZONE",   // build 652 (Far Cry 4's FC64.dll): 16 MB free above each 64-bit program's ntdll for hook code; 0 or 1 (checked below)
        "MADEIRA_SLEEP_KERNEL_APC",   // build 652 (Far Cry 3 behind Ubisoft Connect): a non-alertable sleep runs I/O completions; 0 or 1 (checked below)
        "MADEIRA_WOA_RECHECK",   // build 652 (Ubisoft Connect's 32-bit browser): an infinite wait on an address re-checks every second; 0 or 1 (checked below)
        "MADEIRA_KILL_REAP",   // build 652 (Ubisoft Connect's game starter): a process ended by another one releases its code buffers and window as an exit; 0 or 1 (checked below)
        "MADEIRA_POOL_CARVE_MERGE",   // build 652 (Far Cry 3/4 behind Ubisoft Connect): free code buffers merge and are cut to the size asked; 0 or 1 (checked below)
        "MADEIRA_POOL_CODE_FOREGROUND",   // build 652 (Far Cry 3/4 behind Ubisoft Connect): the session's other programs get code buffers of at most 16 MB; 0 or 1 (checked below)
        "MADEIRA_GL_EMPTY_EXTENSIONS",   // build 652 (Far Cry 4's hardware detection): a 64-bit glGetString(GL_EXTENSIONS) gets "" without OpenGL; 0 or 1 (checked below)
        "MADEIRA_GL_EXTENSIONS_MAX",   // build 660 in lists (round 660, DOOM 3: BFG Edition MSSWB4): the longest GL_EXTENSIONS text a 32-bit game gets (unix_wgl.c, build 632; 0 = no cut); 0 to 65536 (checked below)
        "MADEIRA_THIN_RESERVE", "MADEIRA_THIN_RESERVE_MB",   // build 652 (round 2026-11-11, Mewgenics, agent G7 S4): thin 1-2 GB reservations (virtual_ios.c ios_thin_config), off unless 1; the slot size 16 to 512 MB (checked below)
        "MADEIRA_UNITY_SMALL_VA", "MADEIRA_UNITY_SMALL_VA_HEAD_MB",   // build 669 (round 2026-11-17, K2/N112, Unity on 4-5 GB installs): Unity's 511 MB pieces as windows in the emulator's 4 GB arena (virtual_ios.c, ios_unity_va.h), off unless 1; the head 16 to 128 MB (checked below). A list line needs minBuild 669; auto-tune sets it (unity-reserve-loop-4gb-arena-windows)
        "MADEIRA_D3D12_CAPS_BY_FAMILY",   // build 652 in lists (round 2026-11-11, REANIMAL, agent G8 S2): D3D12's 64-bit atomics and wave operations follow the GPU family, off unless 1; 0 or 1 (checked below)
        "DXMT_DISPLAY_MODE_STATS",   // build 652 in lists (round 2026-11-11, Crash Bandicoot, agent A1 S6): DXMT logs the display-mode list queries ([dxgi-modes] ml1190), a diagnostic; 0 or 1 (checked below)
        "MADEIRA_SPIN_DUMP_REGS",   // build 652 in lists (round 2026-11-11, Control, agent T1 S9): the [spin] report prints guest memory at the busy registers, a diagnostic; 0 or 1 (checked below)
        "MESA_GL_VERSION_OVERRIDE", "MESA_GLSL_VERSION_OVERRIDE",   // build 652 (round 2026-11-11, THE KING OF FIGHTERS XIV, agent G10 S7): the OpenGL version zink advertises (opengl_ios.c sets 4.1 only when unset); 4.2 to 4.6 and 420 to 460 (checked below)
        // build 660 (upstream merge 2026-11-14, the dxmt fork's commits): DXMT's new switches, each off by default (the Vulkan swap chain: on), so
        // that a list can turn one on for a game once testers' logs show it helps, without a build; values checked below
        "DXMT_CMDLIST_KEEP_BLOCK", "DXMT_DYN_KEEP", "DXMT_DYN_KEEP_KB", "DXMT_D9_LATE_READBACK", "MADEIRA_D3D11_LOCAL_SHARE", "DXMT_TYPELESS_COMPRESSION", "DXMT_TYPELESS_PFV", "MADEIRA_DXGI_VK_SWAPCHAIN",
        // build 708 in lists (round 707, owner 2026-11-22): three switches the engine reads for years, now for a game's row
        "MADEIRA_DINPUT_PAD",   // M2-S13 (NARUTO SHIPPUDEN: Ultimate Ninja STORM): the host gamepad as a DirectInput joystick (joystick_ios.c); 0 or 1 (checked below)
        "MADEIRA_WER",   // S1 (TEKKEN 7): Wine's wer.dll for the game that imports it (wer-optin.dll, WineProcessBridge.m); 0 or 1 (checked below)
        "MADEIRA_HLSL_LOOP_FALLBACK",   // M4-S5 (S.T.A.L.K.E.R. CoP 13CYSY): a Shader Model 1-3 loop vkd3d cannot unroll as N guarded copies (tools/patch-wine-vkd3d-loop-fallback.py, new in 708); 0, 1 or 8 to 256 (checked below)
        "MADEIRA_CODESIGN_ROOTS",   // M3-S18 (METAL GEAR SOLID V E4QKPA): one pinned code-signing root for wintrust's own chains, never the root store (tools/patch-wine-wintrust-root-pin.py, new in 708); 0 or 1 (checked below)
        "MADEIRA_WOW_ALLOC_INSIDE",   // G2-S15 (The Binding of Isaac 12PA5Y): a 32-bit program's placement outside its window asked again inside, or refused (virtual_ios.c, new in 708); 0 or 1 (checked below)
        "MADEIRA_GUARD_NEIGHBOUR_PASS",   // M4-S7 (Half-Life 2 J17QEB): a store beside a committed guard page in the same 16 KB host page passes (virtual_ios.c, new in 708); 0 or 1 (checked below)
        "MADEIRA_TOTAL_PHYS_MB",   // A1-S13 (Dark Souls Remastered CR9EAN): the physical memory a game is told, cut to the device's own (virtual_ios.c ml992); 0 or 2048 to 65536 (checked below)
        "MADEIRA_PRECISE_MINMAX",   // build 660 in lists (read since 2026-10-01, tools/patch-airconv-float-experiments.py): DXBC min/max ignore a NaN operand as Direct3D does, with its own shader cache table; 1 only (checked below)
    ]

    var configKeys: Set<String>
    var envNames: Set<String>

    /// `catalog`: the settings catalog's keys and categories.
    init(catalog: [(key: String, category: String)], envNames: Set<String> = RecommendationsPolicy.allowedEnvNames) {
        configKeys = Set(catalog.filter {
            !$0.key.hasPrefix("env.") && ($0.category != Self.appLevelCategory || Self.appLevelGameKeys.contains($0.key))
        }.map(\.key))
        self.envNames = envNames
    }

    func check(_ line: RecommendationLine, at path: String) throws {
        guard let key = line.key, let value = line.value else { return }   // a comment
        if key.hasPrefix("env.") {
            let name = String(key.dropFirst(4))
            guard envNames.contains(name) else {
                throw RecommendationsError.policy("\(path): \(key) is not on the list of environment lines a download may set")
            }
            switch name {
            case "MADEIRA_OPTIN_DLLS":
                // Only DLLs BCD ships as <name>-optin.dll (tools/build-wine-extra-dlls.sh: OPTIN_WANT, and setupapi,
                // the shipped setupapi.dll with a lock round its device node table). mfasfsrcsnk, wmvdecod and
                // wmadmod: Wine's ASF byte stream handler and the WMV and WMA decoder MFTs (Resident Evil 2).
                // oledlg, fwpuclnt and sensapi: small system DLLs a program imports (2026-10-23). ddraw: Dying Light's renderer (same day).
                // msi, mspatcha, odbccp32, sxs and rstrtmgr: what the EA app's 64-bit EABackgroundService.exe imports (same day).
                // gamingtcui: what Forza Horizon 4's exe imports as api-ms-win-gaming-tcui-l1-1-0.dll (round 620).
                // qwave: what the Discord Social SDK plugin of Bloons TD 6 imports (round 623).
                // kernelbase (round 624, Glyphica: Typing Survival): the Wine fork's own kernelbase, built from the tree as kernelbase-optin.dll
                // (the shipped kernelbase.dll is a prebuilt file without the fork's changes).
                // dcomp (round 624, Slay the Spire 2): a DirectComposition device that draws nothing (dcomp-optin.dll).
                // msvproc (round 626, Unity cutscenes): Wine's Video Processor MFT for a 64-bit game (msvproc-optin.dll, from build 626).
                // xinputuap (round 630, Dead or Alive 6): the program imports XInputUap.dll (xinputuap-optin.dll, from build 630).
                // httpapi (round 630, GrandChase): cpprest_2_10.dll imports HTTPAPI.dll (httpapi-optin.dll, from build 630).
                // dbgcore (round 630, UE games' bundled dbghelp forwards MiniDumpWriteDump to it): a link to the shipped dbghelp.dll (build 630).
                // dxdiagn (Far Cry 4): Wine's DxDiag provider for 64-bit programs, listed with ddraw, which it imports (dxdiagn-optin.dll, from build 652).
                // Round 2026-11-11 (build 652): msvcp_win (DRAGON BALL FighterZ's GameChat2.dll), bluetoothapis (Dolphin's bthprops.cpl), gameinput
                // (Assassin's Creed Black Flag Resynced), ntdsapi (Sony's PsPcSdk.dll, Ghost of Tsushima Director's Cut), mfplay (Unreal's WmfMedia),
                // avicap32 (Football Manager 2020's fm.exe), coremessaging (Momo Game): each a library a 64-bit program imports (<name>-optin.dll, from build 652). combase
                // (Meccha Chameleon, Hubert): the shipped combase.dll with an implicit MTA for a thread that never started COM (combase-optin.dll).
                // dxcompiler (round 663, skate. 2 PC port): not one of Wine's: Microsoft's open-source DirectX Shader Compiler for 64-bit programs, built
                // by BCD (tools/build-dxcompiler.sh, dxcompiler-optin.dll); a wgpu game then compiles its Direct3D 12 shaders with it instead of FXC.
                // mscms (round 668, Brawlhalla): Adobe AIR.dll imports Windows' colour management with msi.dll (mscms-optin.dll, from build 668).
                // icuuc, icuin (M1-S10, Bloodborne's launcher): ICU, which a Qt 6 program's Qt6Core.dll imports from Windows; built by BCD (tools/build-icu-optin.sh,
                // icuuc-optin.dll and icuin-optin.dll, from build 708).
                let names = value.lowercased().split(whereSeparator: { ",; ".contains($0) })
                guard !names.isEmpty, names.allSatisfy({ ["dxva2", "evr", "xpsprint", "sfc", "sfc_os", "tbs", "twinapi.appcore", "setupapi"].contains($0)
                        || ["mfasfsrcsnk", "wmvdecod", "wmadmod", "msmpeg2vdec", "msauddecmft"].contains($0) || ["oledlg", "fwpuclnt", "sensapi", "ddraw"].contains($0) || $0 == "dxdiagn"
                        || ["msi", "mspatcha", "odbccp32", "sxs", "rstrtmgr"].contains($0) || ["glu32", "tdh", "gamingtcui", "qwave"].contains($0)
                        || ["msvcp_win", "bluetoothapis", "gameinput", "ntdsapi", "mfplay", "avicap32", "coremessaging", "combase"].contains($0) || $0 == "dxcompiler" || $0 == "mscms" || ["icuuc", "icuin"].contains($0)
                        || $0 == "kernelbase" || $0 == "dcomp" || $0 == "msvproc" || $0 == "xinputuap" || $0 == "httpapi" || $0 == "dbgcore" || $0 == "sapi" || $0 == "windows.gaming.ui.gamebar" }) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_OPTIN_DLLS may only name dxva2, evr, xpsprint, sfc, sfc_os, tbs, twinapi.appcore or setupapi, or mfasfsrcsnk, wmvdecod, wmadmod, or oledlg, fwpuclnt, sensapi, ddraw, dxdiagn, or msi, mspatcha, odbccp32, sxs, rstrtmgr, or icuuc, icuin, or glu32, tdh, gamingtcui, qwave, or kernelbase, dcomp, msvproc, xinputuap, httpapi, dbgcore, or msvcp_win, bluetoothapis, gameinput, ntdsapi, mfplay, avicap32, coremessaging, combase, or dxcompiler, mscms, or sapi, or windows.gaming.ui.gamebar")
                }
            case "MADEIRA_CEF_POOL_IMAGES":
                // Round 670 (X-Plane 12, send log MX3R0X): 1 to 4 program file names, comma separated, blanks around a name ignored, each 5 to 64
                // ASCII letters, digits, . _ - ending in .exe, the whole value at most 511 characters (build/ntdll-unix/ios_cef_images.h,
                // ios_cef_list_parse): the first program hosts
                // Chromium (it runs --single-process and takes its four PartitionAlloc pools from the address band), the others are its
                // Chromium helpers, whose --type= starts are refused. A list never names the EA app's own programs (the engine leaves them to the EA app's own switch).
                let blanks = CharacterSet(charactersIn: " \t")
                let names = value.split(separator: ",", omittingEmptySubsequences: false).map { $0.trimmingCharacters(in: blanks) }
                guard value.utf8.count <= 511, (1...4).contains(names.count), names.allSatisfy({ name in
                    name.count >= 5 && name.count <= 64 && name.lowercased().hasSuffix(".exe")
                        && name.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "." || $0 == "_" || $0 == "-") }
                }) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_CEF_POOL_IMAGES is 1 to 4 program names ending in .exe")
                }
            case "MADEIRA_WG_VPROC":
                // build 626 (Unity cutscenes): BCD's raw video converter (winegstreamer_vproc_ios.c); off unless a game's list says 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WG_VPROC is 0 or 1")
                }
            // build 717 (round 714, agent D1 S2): MADEIRA_DXMT_FRESH, the 64-bit DXMT set built from the pin (the engine reads only "1").
            case "MADEIRA_DINPUT_PAD", "MADEIRA_WER", "MADEIRA_GUARD_NEIGHBOUR_PASS", "MADEIRA_WOW_ALLOC_INSIDE", "MADEIRA_CODESIGN_ROOTS", "MADEIRA_DXMT_FRESH":
                // build 708 (round 707): joystick_ios.c turns the DirectInput view on for a value starting with 1; WineProcessBridge.m links
                // wer-optin.dll as wer.dll for 1; virtual_ios.c's guard neighbour pass is on for exactly 1. A list says 1 for the game that needs it
                // (0 is the default, written out).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_HLSL_LOOP_FALLBACK":
                // build 708 (round 707, M4 S5): the patched vkd3d-shader reads 1 as 64 copies, a plain whole number from 8 to 256 as that
                // many, anything else as off.
                guard value == "0" || value == "1" || (Int(value).map { (8...256).contains($0) && String($0) == value } ?? false) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_HLSL_LOOP_FALLBACK is 0, 1 or a whole number from 8 to 256")
                }
            case "MADEIRA_TOTAL_PHYS_MB":
                // build 708 (round 707, Dark Souls Remastered): virtual_ios.c's ml992 reports that many MB as the machine's physical memory
                // instead of the app's measured limit, and only ever lowers the report (a smaller device keeps its own); 0 is the measured limit.
                guard value == "0" || (Int(value).map { (2048...65536).contains($0) && String($0) == value } ?? false) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_TOTAL_PHYS_MB is 0 or a whole number of MB from 2048 to 65536")
                }
            case "MADEIRA_HINT_STORM_N":
                // build 626: virtual_ios.c's NtAllocateVirtualMemory (0 = off; the parser takes 256..65536, anything else is off).
                guard value == "0" || (Int(value).map { (256...65536).contains($0) && String($0) == value } ?? false) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_HINT_STORM_N is 0 or a whole number from 256 to 65536")
                }
            case "MADEIRA_DOCK_DIRECTX_FIRST":
                // build 630: DockInstallers.swift reads it with SteamSignIn.flag (default off).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DOCK_DIRECTX_FIRST is 0 or 1")
                }
            case "MADEIRA_DOCK_INSTALL_SKIP":
                // build 626: install-script entry names as the [dock-installers] lines print them, separated by commas or semicolons.
                let names = value.lowercased().split(whereSeparator: { ",; ".contains($0) })
                guard !names.isEmpty, names.count <= 8,
                      names.allSatisfy({ $0.count <= 64 && $0.allSatisfy { $0.isLetter || $0.isNumber || "._-".contains($0) } }) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DOCK_INSTALL_SKIP names up to eight install programs (letters, digits, . _ -)")
                }
            case "MADEIRA_SWP_LSE2":
                // build 632: signal_arm64_ios.c completes a misaligned SWPAL inside one 16-byte block on an LSE2 device; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_SWP_LSE2 is 0 or 1")
                }
            case "MADEIRA_ALIAS_HONOR_PROT":
                // build 632: the [wr-strip] heal in signal_arm64_ios.c leaves an executable alias alone, so FEX sees the write; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_ALIAS_HONOR_PROT is 0 or 1")
                }
            case "MADEIRA_SRV_POLLOUT_GUARD":
                // build 626: the wineserver's poll loop withholds POLLOUT for a TCP socket without a peer (fd_ios.c); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_SRV_POLLOUT_GUARD is 0 or 1")
                }
            case "MADEIRA_X64_NOCOPY_DATAIMP":
                // build 626: virtual_ios.c binds a no-copy x64 importer's data imports of ARM64EC DLLs; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_X64_NOCOPY_DATAIMP is 0 or 1")
                }
            case "MADEIRA_MESSAGE_CLASS":
                // build 630: the built-in Message window class in every pseudo-process (class_ios.c); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_MESSAGE_CLASS is 0 or 1")
                }
            case "MADEIRA_THIN_RESERVE", "MADEIRA_D3D12_CAPS_BY_FAMILY", "DXMT_DISPLAY_MODE_STATS", "MADEIRA_SPIN_DUMP_REGS":
                // build 652 in lists (round 2026-11-11): thin 1-2 GB reservations (virtual_ios.c ios_thin_config), D3D12 caps by GPU family, DXMT's display-mode
                // statistics (ml1190, log only), the spin report's register dump (server_ios.c, log only); each off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_UNITY_SMALL_VA":
                // build 669 (round 2026-11-17, K2/N112): Unity's 511 MB pieces as windows in the emulator's 4 GB arena (virtual_ios.c, ios_unity_va.h); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_UNITY_SMALL_VA is 0 or 1")
                }
            case "MADEIRA_UNITY_SMALL_VA_HEAD_MB":
                // build 669: the head of each window in MB; ios_usva_head_mb clamps it to 16..128 and rounds it down to a multiple of 16.
                guard value.range(of: #"^[0-9]{2,3}$"#, options: .regularExpression) != nil, let n = Int(value), n >= 16, n <= 128 else {
                    throw RecommendationsError.policy("\(path): MADEIRA_UNITY_SMALL_VA_HEAD_MB is a whole number of MB from 16 to 128")
                }
            case "MADEIRA_THIN_RESERVE_MB":
                // build 652 (Mewgenics): the slot (head) size of a thin reservation in MB; ios_thin_config clamps it to 16..512.
                guard value.range(of: #"^[0-9]{2,3}$"#, options: .regularExpression) != nil, let n = Int(value), n >= 16, n <= 512 else {
                    throw RecommendationsError.policy("\(path): MADEIRA_THIN_RESERVE_MB is a whole number of MB from 16 to 512")
                }
            case "MESA_GL_VERSION_OVERRIDE":
                // build 652 (THE KING OF FIGHTERS XIV): the version zink advertises to a game's OpenGL context, 4.2 to 4.6 (build/win32u-unix/opengl_ios.c
                // sets 4.1 itself when this is unset; only a higher version makes sense in a list).
                guard value.range(of: #"^4\.[2-6]$"#, options: .regularExpression) != nil else {
                    throw RecommendationsError.policy("\(path): MESA_GL_VERSION_OVERRIDE is 4.2 to 4.6")
                }
            case "MESA_GLSL_VERSION_OVERRIDE":
                // build 652: the GLSL version that goes with it, 420 to 460.
                guard ["420", "430", "440", "450", "460"].contains(value) else {
                    throw RecommendationsError.policy("\(path): MESA_GLSL_VERSION_OVERRIDE is 420, 430, 440, 450 or 460")
                }
            case "DXMT_CMDLIST_KEEP_BLOCK", "DXMT_D9_LATE_READBACK", "MADEIRA_D3D11_LOCAL_SHARE", "DXMT_TYPELESS_COMPRESSION", "DXMT_TYPELESS_PFV", "MADEIRA_DXGI_VK_SWAPCHAIN":
                // build 660 (dxmt fork, upstream merge 2026-11-14): a recycled command list keeps its first block (d3d11_context_impl.cpp), tiny Direct3D 9
                // readbacks one frame late (d3d9_device.cpp), shared texture handles inside the process (d3d11_texture_device.cpp), colour typeless textures
                // without pixelFormatView and its undo (d3d11_resource_helper.cpp), DXGI swap chains through a Vulkan factory (dxgi_swapchain_vk.cpp).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "DXMT_DYN_KEEP":
                // build 660 (dxmt_dynamic.cpp dynKeepFor): retired names kept per dynamic buffer; 0 (off) or 65 to 65536 (the code keeps 64 at least and reads no more).
                guard let n = Int(value), String(n) == value, n == 0 || (65...65536).contains(n) else {
                    throw RecommendationsError.policy("\(path): DXMT_DYN_KEEP is 0 or 65 to 65536")
                }
            case "DXMT_DYN_KEEP_KB":
                // build 660 (dxmt_dynamic.cpp dynKeepFor): the kept names' bound per buffer in KB, 64 to 65536 (the code's own default is 4096).
                guard let n = Int(value), String(n) == value, (64...65536).contains(n) else {
                    throw RecommendationsError.policy("\(path): DXMT_DYN_KEEP_KB is 64 to 65536")
                }
            case "MADEIRA_PRECISE_MINMAX":
                // airconv's NaN-ignoring min/max (tools/patch-airconv-float-experiments.py): on (1) or absent.
                guard value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_PRECISE_MINMAX is 1")
                }
            case "MADEIRA_D3D9_DIRECT_MAP":
                // build 632: the 64-bit Direct3D 9 frontend (d3d9-dxmt.dll) locks DEFAULT + DYNAMIC buffers in place (d3d9_buffer.cpp); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_D3D9_DIRECT_MAP is 0 or 1")
                }
            case "MADEIRA_D3D9_FORCE_MT":
                // build 1006: keep D3DCREATE_MULTITHREADED on native DXMT D3D9 devices; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_D3D9_FORCE_MT is 0 or 1")
                }
            case "MADEIRA_D3D9_LUMINANCE_RT":
                // build 660: DXMT's Direct3D 9 accepts L8, A8L8 and L16 render targets (d3d9_format.cpp isColorRTFormat); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_D3D9_LUMINANCE_RT is 0 or 1")
                }
            case "MADEIRA_FX_WRITER":
                // build 660: vkd3d-shader's effect writer (fx.c fx_writer_enabled, the i386 farm's wined3d.dll); 0 = the writer before 660 and its refusals.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FX_WRITER is 0 or 1")
                }
            case "MADEIRA_JAPANESE":
                // build 660: the bridge runs the game with a Japanese locale and links BCD's Japanese font (BCDJapanese.c); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_JAPANESE is 0 or 1")
                }
            case "MADEIRA_REPORT_HZ":
                // build 626: the virtual monitor reports the session's rate (sysparams_ios.c ios_report_hz); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_REPORT_HZ is 0 or 1")
                }
            case "FEX_MULTIBLOCK":
                // build 630 (Resident Evil 5, agent O2 S9): FEX's own switch, 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): FEX_MULTIBLOCK is 0 or 1")
                }
            case "FEX_SMCCHECKS":
                // build 715 (Hitman: Blood Money, round 714 M2 S1): FEX's own self-modifying-code switch, none | mtrack (FEX's default) | full.
                guard value == "none" || value == "mtrack" || value == "full" else {
                    throw RecommendationsError.policy("\(path): FEX_SMCCHECKS is none, mtrack or full")
                }
            case "MADEIRA_FEX_EXEC_RECHECK":
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_EXEC_RECHECK is 0 or 1")
                }
            case "MADEIRA_FEX_CPUID_CLASSIC":
                // build 626 (Burnout Paradise): the emulator reports CPUID.1:EDX DE and PSE (tools/patch-fex-ios-cpuid-classic.py); off unless 1.
                // build 660: 2 also reports 1 GB pages in CPUID.80000001h:EDX (a build before 660 takes 2 as off: a line with it carries minBuild 660).
                guard value == "0" || value == "1" || value == "2" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_CPUID_CLASSIC is 0, 1 or 2")
                }
            case "MADEIRA_POOL_CLAMP_SECTIONS":
                // build 646 (Hitman: Absolution CEG .cegm, virtual_ios.c ios_pool_clamp_sections_on): clamp PE section mprotect to module pool copy; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_POOL_CLAMP_SECTIONS is 0 or 1")
                }
            case "MADEIRA_FEX_MOFFS_RIP":
                // build 630 (Unreal Gold): MOV moffs gets a guest-RIP entry in the 32-bit emulator (tools/patch-fex-ios-moffs-rip.py); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_MOFFS_RIP is 0 or 1")
                }
            case "MADEIRA_GL_EXTENSIONS_MAX":
                // round 660 (DOOM 3: BFG Edition): the byte limit of a 32-bit game's GL_EXTENSIONS text (opengl32 unix_wgl.c max_extensions_length,
                // default 3072 for an id Tech 2/3 copy into a stack buffer); 0 = no cut. A whole number from 0 to 65536.
                guard value.range(of: #"^[0-9]{1,5}$"#, options: .regularExpression) != nil, let n = Int(value), n <= 65536 else {
                    throw RecommendationsError.policy("\(path): MADEIRA_GL_EXTENSIONS_MAX is a whole number from 0 to 65536")
                }
            case "MADEIRA_GL_EMPTY_EXTENSIONS":
                // build 652: Far Cry 4's hardware detection (virtual_ios.c gl-empty-extensions); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_GL_EMPTY_EXTENSIONS is 0 or 1")
                }
            case "MADEIRA_POOL_CODE_FOREGROUND":
                // build 652: code buffers for the program being played (virtual_ios.c pool-fg); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_POOL_CODE_FOREGROUND is 0 or 1")
                }
            case "MADEIRA_POOL_CARVE_MERGE":
                // build 652: free code buffers merge and are cut to the size asked (virtual_ios.c pool-merge); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_POOL_CARVE_MERGE is 0 or 1")
                }
            case "MADEIRA_KILL_REAP":
                // build 652 (Ubisoft Connect): a killed process's resources are released as an exit's (process_ios.c kill-reap); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_KILL_REAP is 0 or 1")
                }
            case "MADEIRA_WOA_RECHECK":
                // build 652 (Ubisoft Connect): a 32-bit infinite RtlWaitOnAddress re-checks its entry every second (tools/patch-wine-woa-recheck.py); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WOA_RECHECK is 0 or 1")
                }
            case "MADEIRA_SLEEP_KERNEL_APC":
                // build 652 (Far Cry 3): a non-alertable sleep waits in the server (tools/patch-wine-sleep-kernel-apc.py); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_SLEEP_KERNEL_APC is 0 or 1")
                }
            case "MADEIRA_FEX_SPLIT_LOCK":
                // build 652: a guest atomic across a 16-byte boundary is done inline (tools/patch-fex-ios-split-lock.py); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_SPLIT_LOCK is 0 or 1")
                }
            case "MADEIRA_FEX_X87_EXACT_INT64":
                // build 660: the fast x87 mode keeps the 64-bit integer of FILD m64 for FISTP m64 (FEX fork, FPState::X87ExactInt64); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_X87_EXACT_INT64 is 0 or 1")
                }
            case "MADEIRA_SELF_WRITE":
                // build 652: a program's write into its own memory is done in ntdll (virtual_ios.c self-write); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_SELF_WRITE is 0 or 1")
                }
            case "MADEIRA_SELF_WRITE_PRIVATE", "MADEIRA_OVERLAPPED_SYSTEM_APC", "MADEIRA_THREAD_REAP_CHECKED":
                // build 666 (Trackmania, pull request #55): the write into the program's own allocations (virtual_ios.c), the nonblocking
                // overlapped poll (patch-wine-overlapped-system-apc.py) and the checked thread reaping (thread_ios.c); each off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_X64_HOOK_ZONE":
                // build 652 (Far Cry 4): a 16 MB hook zone above each 64-bit program's ntdll (virtual_ios.c x64-hook-zone); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_X64_HOOK_ZONE is 0 or 1")
                }
            case "MADEIRA_THREAD_FAULT_ISOLATE":
                // build 630 (TEKKEN 7, agent G3 S4): 1 to 4 DLL file names, comma separated (thread_ios.c ios_thr_isolate_parse).
                let names = value.split(separator: ",", omittingEmptySubsequences: false)
                guard (1...4).contains(names.count), names.allSatisfy({ name in
                    name.count >= 5 && name.count <= 64 && name.lowercased().hasSuffix(".dll")
                        && name.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "." || $0 == "_" || $0 == "-") }
                }) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_THREAD_FAULT_ISOLATE is 1 to 4 DLL names")
                }
            case "MADEIRA_POOL_LAZY_WINDOWS":
                // build 630 (agent T2 S1): virtual_ios.c madeira_pool_set_lazy_windows through WineProcessBridge.m; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_POOL_LAZY_WINDOWS is 0 or 1")
                }
            case "MADEIRA_SC_ALIGN1G":
                // build 631 (agent R1 S2): virtual_ios.c ios_sc2_align1g_key, read with Social Club's layout 2; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_SC_ALIGN1G is 0 or 1")
                }
            case "MADEIRA_PAD_EARLY_SLOT":
                // build 630 (Dokimon Quest): GamepadInput.reserveSessionSlot reads it from the game's own file; off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_PAD_EARLY_SLOT is 0 or 1")
                }
            case "MADEIRA_USD_OSVERSION":
                // build 630 (agent U S10): the shared data page's Windows version block as upstream Wine's wineboot writes it (virtual_ios.c); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_USD_OSVERSION is 0 or 1")
                }
            case "MADEIRA_DXGI_COMPOSITION":
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DXGI_COMPOSITION is 0 or 1")
                }
            case "DXMT_QUERY_TS_WATCHDOG":
                // The Direct3D 11 timestamp-query watchdog (build 624, tools/patch-dxmt-d11-query-stuck.py): on (1) or absent.
                guard value == "1" else {
                    throw RecommendationsError.policy("\(path): DXMT_QUERY_TS_WATCHDOG is 1")
                }
            case "MADEIRA_MFC32":
                // The downloaded 32-bit MFC in the game's syswow64 (WineProcessBridge.m madeira_mfc32; build 625 in lists): 1 on, 0 off.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_MFC32 is 0 or 1")
                }
            case "MADEIRA_MIP_CLAMP_AUTO":
                // DXMT's memory-pressure clamp (d3d11_texture_device.cpp GetMipClampAutoConfig; build 625 in lists): 1 on, 0 off. A list gives
                // it this way, not as a dxmt line, so the game's dxmt key stays free for auto-tune's blanket clamp (Outlast 2).
                // 2 (build 680, round 677 G3 S1; tools/patch-dxmt-bc-half.py, d3d11-src.dll only): the clamp from 256 px and single-level
                // BC textures at half size; builds before 680 check only the lines they get, so a "2" line carries minBuild 680. From
                // build 681 the app links d3d11-src.dll for it only on a GPU that cannot sample BC (WineProcessBridge.m); the committed
                // d3d11.dll reads 2 as 1, so the rows give "2" from 681 and no MADEIRA_D3D11_SRC line (2026-11-20).
                guard value == "0" || value == "1" || value == "2" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_MIP_CLAMP_AUTO is 0, 1 or 2")
                }
            case "MADEIRA_AUDIO_LEAD_MS":
                // The audio lead (build/ntdll-unix/audio_null_ios.c; build 652 in lists): 0 for the plain 10 ms beat, or a whole number of
                // milliseconds from 10 to 500.
                guard let ms = Int(value), String(ms) == value, ms == 0 || (10...500).contains(ms) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_AUDIO_LEAD_MS is 0 or a whole number of milliseconds from 10 to 500")
                }
            case "MADEIRA_KK_OPAQUE_FD":
                // Build 669 (X-Plane 12; build/mesa-ios/playport-patches/0032, build/win32u-unix/vulkan_surface_ios.c): only 1 does anything.
                guard value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_KK_OPAQUE_FD is 1")
                }
            case "MADEIRA_KK_SNORM_BLEND":
                // Build 673 (X-Plane 12; build/mesa-ios/playport-patches/0033): only 1 does anything.
                guard value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_KK_SNORM_BLEND is 1")
                }
            case "MADEIRA_KK_MS_STORE_DROP":
                // Build 675 (X-Plane 12; build/mesa-ios/playport-patches/0035): only 1 does anything.
                guard value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_KK_MS_STORE_DROP is 1")
                }
            case "MADEIRA_ZINK_VULKAN":
                // Build 669 (X-Plane 12; build/win32u-unix/opengl_ios.c zink_init): Zink on the session's KosmicKrisp; the only other driver is
                // MoltenVK, which needs no line.
                guard value == "kosmickrisp" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_ZINK_VULKAN is kosmickrisp")
                }
            case "MADEIRA_AUDIO_SPATIAL":
                // Round 668 (G1, Days Gone): read since 2026-10-14, before build 576 (audio_null_ios.c ios_audio_spatial_off); only 0 does anything.
                guard value == "0" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_AUDIO_SPATIAL is 0")
                }
            case "MADEIRA_AUDIO_IO_MS":
                // The audio IO buffer (WineProcessBridge.m madeira_audio_io_slice, build 625 in lists): a whole number of milliseconds, 1 to 100.
                guard let ms = Int(value), (1...100).contains(ms) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_AUDIO_IO_MS is a whole number of milliseconds from 1 to 100")
                }
            case "MADEIRA_GPU_STALL_MS":
                // The GPU stall watch (build 624, tools/patch-winemetal-gpu-stall.py): a whole number of milliseconds from 100 to 60000.
                guard let n = Int(value), (100...60000).contains(n), String(n) == value else {
                    throw RecommendationsError.policy("\(path): MADEIRA_GPU_STALL_MS is a whole number from 100 to 60000")
                }
            case "MADEIRA_FEX_ALIAS_MAX":
                // FEX's alias table limit (build 624, tools/patch-fex-ios-alias-capacity.py): a whole number from 256 to 1024.
                guard let n = Int(value), (256...1024).contains(n), String(n) == value else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_ALIAS_MAX is a whole number from 256 to 1024")
                }
            case "MADEIRA_FEX_CALLRET_RESERVE_KB":
                // Each 64-bit thread's call-ret region (build 631, tools/patch-fex-ios-callret-small.py): a whole number of KB from 64 to 8191.
                guard let n = Int(value), (64...8191).contains(n), String(n) == value else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_CALLRET_RESERVE_KB is a whole number from 64 to 8191")
                }
            case "MADEIRA_STEAM_IDENTITY":
                // No Steam game identity for this session (build 598, Rockstar's launcher of the Epic GTA V / RDR2): the one value, none.
                guard value == "none" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_STEAM_IDENTITY may only be none")
                }
            case "MADEIRA_D3D9":
                // The 32-bit Direct3D 9 frontend (build 598): the one value, emulated, the standard frontend. A game whose native frontend
                // crashes (Resident Evil 6, Resident Evil Revelations 2: a call of address 0) gets the standard one over the app's global
                // Settings > Graphics choice; "native" is the player's own switch and no list sets it.
                guard value == "emulated" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_D3D9 may only be emulated")
                }
            case "MADEIRA_D3D9_X64":
                // DXMT's Direct3D 9 for a 64-bit game (build 595): dxmt; Wine's d3d9.dll stays for everything else. Build 602: BCD picks dxmt
                // by itself for a game whose folder shows no Direct3D 11, DXGI or Direct3D 12 (BCDGraphicsDefaults.swift), and "wined3d" is the
                // game's way to keep Wine's whatever the folder shows (a list line for a game the default must leave alone).
                guard value == "dxmt" || value == "wined3d" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_D3D9_X64 may only be dxmt or wined3d")
                }
            case "MADEIRA_D3D8":
                // crosire's d3d8to9 as a 32-bit game's d3d8.dll (build 602): the one value, d3d9; Wine's d3d8.dll (OpenGL, which BCD lacks) stays for everything else.
                guard value == "d3d9" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_D3D8 may only be d3d9")
                }
            case "MADEIRA_DDRAW":
                // cnc-ddraw as a 32-bit game's ddraw.dll (build 602): cnc selects cnc-ddraw; wine (build 1006, SimCity 4 TQP4M7)
                // opts a single game back into Wine's ddraw.dll when the player set cnc globally in bcd.cfg.
                guard value == "cnc" || value == "wine" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DDRAW may only be cnc or wine")
                }
            case "MADEIRA_WINTYPES", "MADEIRA_X64_MACHINE", "MADEIRA_TINY_WINDOW_FIX", "BCD_EPIC_HOST_START", "MADEIRA_ZERO_MITIGATION_POLICY":
                // MADEIRA_ZERO_MITIGATION_POLICY (build 600): Wine's GetProcessMitigationPolicy writes zeros into the caller's buffer, as it
                // should (it wrote nothing); only the exact value 1 turns it on, and only Glyphica's list line does.
                // BCD_EPIC_HOST_START (build 598): an Epic game's signed-in start keeps BCD Host as its first program; off unless a game's list says 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_IMPORT_APPDIR":
                // Round 669 (B S7): a missing import looked for in the program's own folder (build 669); Doki Doki Literature Club's list line.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_KUSER_KEEP_REGS":
                // The exception handler's KUSER register rebase skips what the sub-floor service handled (build 602, The Adventures of
                // Elliot): only the exact value 1 turns it on, and only that game's list line does.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_D3D9_LAST", "MADEIRA_FILE_TRACE":
                // Diagnostics (build 597, Darksiders II's crash after its intro video): DXMT's last-Direct3D-9-calls ring and the 64-bit
                // fault report of d3d9-dxmt.dll; Wine's file open trace. They only add log lines; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_GUEST_LOG":
                // Diagnostics (build 598, BioShock Infinite's silent exit): the mirror of the game's own text log files into BCD's log, every line
                // ("all") instead of the error/GPU/display lines; only log lines are added.
                guard value == "all" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_GUEST_LOG may only be all")
                }
            case "MADEIRA_GUEST_LOG_LIMIT":
                // How many lines the mirror may write: a whole number from 100 to 4000 (the mirror caps itself there).
                guard value.range(of: #"^[0-9]{3,4}$"#, options: .regularExpression) != nil, let n = Int(value), n >= 100, n <= 4000 else {
                    throw RecommendationsError.policy("\(path): MADEIRA_GUEST_LOG_LIMIT is a whole number from 100 to 4000")
                }
            case "MADEIRA_X86_FAULT_DUMP":
                // A diagnostic (build 598, Need for Speed Most Wanted and Underground 2): the report of a 32-bit program's access violation or
                // int3 (the code, the stack, the modules and the objects the registers point at). It only adds log lines; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_X86_FAULT_DUMP is 0 or 1")
                }
            case "MADEIRA_FILE_TRACE_LIMIT":
                // How many lines the file trace may write: a whole number from 1000 to 100000 (the trace caps itself there).
                guard value.range(of: #"^[0-9]{4,6}$"#, options: .regularExpression) != nil, let n = Int(value), n >= 1000, n <= 100000 else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FILE_TRACE_LIMIT is a whole number from 1000 to 100000")
                }
            case "FEX_X87REDUCEDPRECISION", "MADEIRA_TLS_CLEAR_OWN_PROCESS", "MADEIRA_VDCFG_PATH":
                // Three engine switches that are 0 or 1 (build 580 reads these names from a list: Batman: Arkham City GOTY's exact
                // x87 math and per-program TlsFree, Trails in the Sky 1st Chapter's display path).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_WOW_PLACEHOLDER_SLOTS":
                // build 630: ios_wow_session_start reserves that many 32-bit windows at the session start (virtual_ios.c); at most 2.
                guard value == "0" || value == "1" || value == "2" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WOW_PLACEHOLDER_SLOTS is 0, 1 or 2")
                }
            case "MADEIRA_WOW_HOLD_FOR_GAME":
                // build 632: ios_wow_session_start keeps the held window for the game's folder (MADEIRA_STEAM_HOST_EXPECTED_INSTALL); off unless 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WOW_HOLD_FOR_GAME is 0 or 1")
                }
            case "MADEIRA_WG_64BIT":
                // BCD's own media decoders for a 64-bit game (Resident Evil 2 and 7); only 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WG_64BIT is 0 or 1")
                }
            case "MADEIRA_RECOVERY_LOG_SAMPLE":
                // Build 598 (thebcd69/bcd-games#16 by le0-VV, Minecraft Dungeons II): samples FEX's routine invalid-instruction recovery records; log output only; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_RECOVERY_LOG_SAMPLE is 0 or 1")
                }
            case "MADEIRA_FAULT_GUARD_GUEST_RIP":
                // Build 598 (thebcd69/bcd-games#16 by le0-VV, Minecraft Dungeons II): the fault guards tell FEX's shared invalid-instruction
                // thunk apart by the guest instruction, and the 50-fault page breaker counts memory faults only. Off unless a game's list says 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FAULT_GUARD_GUEST_RIP is 0 or 1")
                }
            case "MADEIRA_KEYED_EVENT_PER_PROCESS", "MADEIRA_SRV_GETDESC_RESOLVE":
                // build 624: switches, off unless a game's list says 1 (Control; Dark Souls III).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_FEX_SHA":
                // build 624: on unless a game's list says 0 (Gal*Gun 2, Hello Neighbor: OpenSSL 1.0.2's SHA-extension routine).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_SHA is 0 or 1")
                }
            case "MADEIRA_WOW_UNITY_PLAIN":
                // build 624 (32-bit Unity games, From the Darkness PA7PQB): off unless a game's list says 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WOW_UNITY_PLAIN is 0 or 1")
                }
            case "MADEIRA_APC_DEFER_ISSUER":
                // build 660: off unless a game's list says 1 (no list row sets it yet: no log shows a failure it cures).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_APC_DEFER_ISSUER is 0 or 1")
                }
            case "MADEIRA_DIRCACHE":
                // build 632: off unless a game's list says 1 (Counter-Strike: Source, No More Room in Hell: their lookups of absent paths).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DIRCACHE is 0 or 1")
                }
            case "MADEIRA_GDI_SHARED_SECTION":
                // build 626 lists (read since 580): 1 gives a 32-bit program started from a 64-bit one the shared GDI table, 0 keeps it private.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_GDI_SHARED_SECTION is 0 or 1")
                }
            case "MADEIRA_WIN_TEXT":
                // build 624 (agent B S6): asks a visible read-only multi-line Edit control for its text once (a diagnostic); 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WIN_TEXT is 0 or 1")
                }
            case "MADEIRA_REG_TRACE":
                // build 624 (Far Cry 3's updater, "Cannot find essential information in the registry"): a diagnostic, log only; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_REG_TRACE is 0 or 1")
                }
            case "DXMT_D9_IB_RANGE":
                // build 624: on by default (the owner's decision, 2026-10-30); a game's list may say 0 to turn it off.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): DXMT_D9_IB_RANGE is 0 or 1")
                }
            case "DXMT_D9_VB_RANGE":
                // Resident Evil 4: off unless 1; a game's list may say 1 to turn it on (the log says "[vb-range] madeira-bcd on").
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): DXMT_D9_VB_RANGE is 0 or 1")
                }
            case "MADEIRA_MZ_VIEW_CHECK":
                // Build 624 (round 624, R.E.P.O. and other Unity games on Mono): an executable request outside the Wine view of its
                // nearest MZ page is handled as anonymous RWX instead of that image's tail (virtual_ios.c, ios_mz_view.h); 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_MZ_VIEW_CHECK is 0 or 1")
                }
            case "MADEIRA_DONOR_BROWSERS":
                // Build 634 (the owner's RDR2 test B2): 0 gives helper memory to the game alone, Social Club's browser goes to the swap file
                // (virtual_ios.c, ios_swap_browser_file_only); 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DONOR_BROWSERS is 0 or 1")
                }
            case "MADEIRA_JUMBO_CODE_DUMP":
                // Build 634 (The Last of Us Part I): at the first two reservations of 64 GB or more the log gets the code around the caller and
                // its return address, the saved registers and the stack as hex ([jumbo-code], virtual_ios.c); log only; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_JUMBO_CODE_DUMP is 0 or 1")
                }
            case "MADEIRA_DIALOG_CODE_DUMP":
                // Build 641 (The Last of Us Part I): when a message box's text is first shown the log gets the program's stack, its return
                // addresses and the code before them as hex ([dlg-code], virtual_ios.c, driver_ios.c); log only; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DIALOG_CODE_DUMP is 0 or 1")
                }
            case "MADEIRA_BIG_HINT_EXACT":
                // Build 634 (The Last of Us Part I): a reservation of 256 GB or more at a named address whose range ends above the address
                // space is answered with that address and nothing behind it (virtual_ios.c, ios_big_hint.h); an experiment; 0 or 1.
                // Build 635: 2 also moves that game's area base into BCD's part of the map (a list line with 2 carries minBuild 635).
                // Build 646: 3 is mode 2 with that game's address slots made 64 MB (a list line with 3 carries minBuild 646).
                guard value == "0" || value == "1" || value == "2" || value == "3" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_BIG_HINT_EXACT is 0, 1, 2 or 3")
                }
            case "MADEIRA_ANON_LDADDAL32":
                // Build 608: default off; only a matching game's auto-tune opts into the runtime code-write workaround.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_ANON_LDADDAL32 is 0 or 1")
                }
            case "MADEIRA_FAULT_GUARD_RATE", "MADEIRA_MFC_DOCK", "MADEIRA_DOCK_SCRIPT_REGISTRY", "MADEIRA_ANON_CAS_FLUSH", "MADEIRA_NLS_EXTRA", "MADEIRA_WG_VIDEO":
                // Six engine and app switches that are 0 or 1 (build 591 reads the first five from a list: the fault-storm guards that count a
                // real storm only, the MFC DLLs in a Dock session, a Steam install script's Registry values before a Dock start, FEX's
                // translation dropped after an emulated CAS, the extra code-page tables; MADEIRA_WG_VIDEO is older: 0 limits the media
                // parser to MP3 and WAV, Albino Lullaby's intro).
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_ANON_STORE_FLUSH", "SteamTenfoot":
                // Build 1002 (Atomfall, issue #87): opt-in anonymous RWX alias store flush to FEX and Steam Tenfoot launcher skip; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_CTX_FRAME":
                // Build 598 (round 2026-10-24, the Unity IL2CPP crash that follows a garbage collection): the Wine server reports a thread parked
                // in a system call by its saved call frame, not by the Mach-O registers it happens to be executing (build/wineserver/mach_ios.c,
                // ml716). The garbage collector reads that report to find a stopped thread's registers and stack; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_CTX_FRAME is 0 or 1")
                }
            case "MADEIRA_WIN64_FRESH":
                // Round 2026-11-15: the rebuilt 64-bit Wine set (tools/build-wine-fresh-dlls.sh; app/Madeira/WineProcessBridge.m links it, build/ntdll-unix/
                // loader_ios.c maps ntdll-fresh.dll). Read as the exact value 1 and off otherwise; a game's own line turns it on after the owner's device test.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WIN64_FRESH is 0 or 1")
                }
            case "MADEIRA_NTDLL_XSEC", "MADEIRA_SHARED_SECTION_EXEC", "MADEIRA_NTDLL_DATA_SYNC_RANGE", "MADEIRA_FAULT_LOOP_GUEST_PROGRESS", "MADEIRA_D2R_PROBE_RECOVERY":
                // Build 598 (round 2026-10-24, thebcd69/bcd-games#4 by mckenna654, Diablo II: Resurrected): five engine switches for a program
                // whose loader maps one section twice (a write view and a run view) and runs the second. Each reads the value 1 only and is off
                // otherwise; only that game's list line turns them on: the executable section view keeps its shared backing
                // (MADEIRA_SHARED_SECTION_EXEC), the emulator is told about it by the ntdll-xsec.dll variant (MADEIRA_NTDLL_XSEC) whose
                // unreadable-target recovery of the emulator's own probe is MADEIRA_D2R_PROBE_RECOVERY, ntdll's .data syncs only the requested
                // bytes (MADEIRA_NTDLL_DATA_SYNC_RANGE) and a run of breakpoints at different guest addresses is not a stuck thread
                // (MADEIRA_FAULT_LOOP_GUEST_PROGRESS); 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_USER_VA_GB":
                // The address space advertised to the game, in whole GiB (FINAL FANTASY TACTICS asks for half of what is advertised).
                // BCD's map has at most 512 GiB and its largest free hole is 32 GiB, so a cap under 8 would starve a game of address
                // space and one over 512 does nothing.
                guard value.range(of: #"^[0-9]{1,3}$"#, options: .regularExpression) != nil, let gib = Int(value), gib >= 8, gib <= 512 else {
                    throw RecommendationsError.policy("\(path): MADEIRA_USER_VA_GB is a whole number of GiB from 8 to 512")
                }
            case "_JAVA_OPTIONS":
                // The JVM's own variable, read after the command line: only the one value that turns ZGC off (Project Zomboid's JVM
                // reserves its ZGC heap at 4 TiB, which BCD's map does not have). Never another option: it would reach every JVM.
                guard value == "-XX:-UseZGC" else {
                    throw RecommendationsError.policy("\(path): _JAVA_OPTIONS may only be -XX:-UseZGC")
                }
            case "DOTNET_EnableWriteXorExecute":
                // The .NET runtime's own switch; only turning it off is ever listed.
                guard value == "0" else {
                    throw RecommendationsError.policy("\(path): DOTNET_EnableWriteXorExecute may only be 0")
                }
            case "SDL_JOYSTICK_RAWINPUT":
                // SDL2's own switch (Issue #100): 0 disables RAWINPUT so SDL uses XInput on BCD.
                guard value == "0" else {
                    throw RecommendationsError.policy("\(path): SDL_JOYSTICK_RAWINPUT may only be 0")
                }
            case "MADEIRA_FEX_APPLE_FEATURES", "MADEIRA_FEX_SMC_HOST_GRANULE":
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): \(name) is 0 or 1")
                }
            case "MADEIRA_FEX_PARK_RIP":
                let parts = value.split(whereSeparator: { $0 == "," || $0 == ";" }).map(String.init)
                guard (1...8).contains(parts.count), parts.allSatisfy({ $0.range(of: #"^(0[xX])?[0-9A-Fa-f]{1,16}$"#, options: .regularExpression) != nil }) else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_PARK_RIP takes 1 to 8 hex addresses")
                }
            case "DOTNET_GCRegionRange":
                // The .NET runtime's own switch (hexadecimal bytes, with or without 0x; .NET 7 and later): the address range
                // its garbage collector reserves for the heap, 256 GB by default. Only a range of 1 to 64 GB: the largest
                // free gap of BCD's address map is 32 GB.
                let digits = value.lowercased().hasPrefix("0x") ? String(value.dropFirst(2)) : value
                guard digits.range(of: #"^[0-9A-Fa-f]{1,11}$"#, options: .regularExpression) != nil,
                      let bytes = UInt64(digits, radix: 16), bytes >= 0x4000_0000, bytes <= 0x10_0000_0000 else {
                    throw RecommendationsError.policy("\(path): DOTNET_GCRegionRange is a hexadecimal size from 1 GB to 64 GB")
                }
            case "WINEDLLOVERRIDES":
                // Switching a DLL off, to Wine's own, or (for rdr2-other from build 616) socialclub/version to native,builtin.
                let entry = #"([A-Za-z0-9_.,-]+=b?|(socialclub|version)=n,b)"#
                guard value.range(of: "^" + entry + "(;" + entry + ")*$", options: .regularExpression) != nil else {
                    throw RecommendationsError.policy("\(path): WINEDLLOVERRIDES may only switch DLLs off, to Wine's own, or socialclub/version=n,b")
                }
            case "MADEIRA_DLL_LOCAL":
                let dll = #"[A-Za-z0-9_.-]+\.[Dd][Ll][Ll]"#
                guard value.range(of: "^" + dll + "=" + dll + "(;" + dll + "=" + dll + ")*$", options: .regularExpression) != nil else {
                    throw RecommendationsError.policy("\(path): MADEIRA_DLL_LOCAL is <target.dll>=<local.dll>")
                }
            case "MADEIRA_SPAWN_SWAP":
                // Build 598 (Fallout 4, Steam 377160): a program that is about to start is replaced by another program of the same folder,
                // <from.exe>=<to.exe>, several separated by ';'. Plain file names only (ASCII letters, digits, blanks inside, . _ - ( ) + ,
                // and ~), both ending in .exe, no folder: the replacement is always a file next to the program Valve's client asked for.
                let program = #"[A-Za-z0-9_.()+,~-]([A-Za-z0-9_.()+,~ -]{0,253}[A-Za-z0-9_.()+,~-])?\.[Ee][Xx][Ee]"#
                guard value.range(of: "^" + program + "=" + program + "(;" + program + "=" + program + ")*$", options: .regularExpression) != nil else {
                    throw RecommendationsError.policy("\(path): MADEIRA_SPAWN_SWAP is <from.exe>=<to.exe>, program names of one folder")
                }
            case "MADEIRA_WOW_JUMBO_INSIDE":
                // Round 668 (K1 S7): build 666's 1 = refuse an outside reserve, 2 = ask again inside the window; 0 off.
                guard value == "0" || value == "1" || value == "2" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_WOW_JUMBO_INSIDE is 0, 1 or 2")
                }
            case "MADEIRA_HLSL_FAIL_DUMP":
                // Round 668 (G4 S2): log only (tools/patch-wine-vkd3d-hlsl-fail-dump.py, build 652); 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_HLSL_FAIL_DUMP is 0 or 1")
                }
            case "MADEIRA_FEX_ARENA_REAP":
                // Round 668 (G2 S9): build 652's release of the emulator views a program left behind when it ended; 0 or 1.
                guard value == "0" || value == "1" else {
                    throw RecommendationsError.policy("\(path): MADEIRA_FEX_ARENA_REAP is 0 or 1")
                }
            case "DXMT_MAX_VRAM_MB":
                // Round 668 (K1 S6): the ceiling DXMT's Direct3D 9 reports as available texture memory (d3d9_device.cpp; 1024 MB on the
                // 32-bit build without it). A whole number from 512 to 3072: FINAL FANTASY XIII refused to start with less than it wanted.
                guard value.range(of: #"^[0-9]{3,4}$"#, options: .regularExpression) != nil, let n = Int(value), n >= 512, n <= 3072 else {
                    throw RecommendationsError.policy("\(path): DXMT_MAX_VRAM_MB is a whole number from 512 to 3072")
                }
            case "MADEIRA_PRELOAD_DLLS", "MADEIRA_APP_DLL_SHADOW":
                guard value.range(of: #"^[A-Za-z0-9_.-]+(;[A-Za-z0-9_.-]+)*$"#, options: .regularExpression) != nil else {
                    throw RecommendationsError.policy("\(path): \(name) takes DLL names only")
                }
            default:
                break
            }
        } else {
            guard configKeys.contains(key) else {
                throw RecommendationsError.policy("\(path): \(key) is not a game setting in the settings catalog")
            }
            if key == "gl-backend" {
                // OpenGL (build 632, BCDOpenGL.swift): a list turns the game's OpenGL driver on, never off, and only with one of the two backends it knows.
                guard value == "zink" || value == "gles" else {
                    throw RecommendationsError.policy("\(path): \(key) is zink or gles")
                }
            }
            if key == "vulkan" {
                // Windows Vulkan (build 646, WineProcessBridge.m bcd_vulkan_session_setup): a list turns Vulkan on, never off, and only on MoltenVK,
                // the library every build bundles (kosmickrisp only where the build made it and the device has iOS 26 and a Metal 4 GPU, so it
                // stays the player's own choice; a library path is never a list's to choose).
                // Round 668 (G2 S1; Enshrouded 7Q88YK, PNJPSK): kosmickrisp too, for a game MoltenVK cannot run (no drawIndirectCount).
                // Where KosmicKrisp cannot run (bcd_kosmickrisp_unusable: not iOS 26, no Metal 4 GPU, not bundled) Vulkan stays off and the
                // log says why; MoltenVK is not taken instead, so the line is a no-op there.
                // Build 669 (bcd-games #57): moltenvk-patched too, the second, patched MoltenVK (gl/libMoltenVK_patched.dylib, build/moltenvk-ios/
                // build-patched.sh). Its list lines carry minBuild 669, so an older build, whose policy refuses the word, never reads them. Where
                // the build did not make that library Vulkan stays off and the log says why (WineProcessBridge.m); no other MoltenVK is taken.
                guard value == "moltenvk" || value == "moltenvk-patched" || value == "kosmickrisp" else {
                    throw RecommendationsError.policy("\(path): \(key) is moltenvk, moltenvk-patched or kosmickrisp")
                }
            }
        }
        guard value.count <= 512 else { throw RecommendationsError.policy("\(path): the value is longer than 512 characters") }
    }
}

// MARK: - The list in use

/// The rules a build applies, in order (GameRecommendations.active).
struct GameRecommendationList {
    enum Origin: String { case builtIn = "built-in", downloaded }
    struct Rule: Equatable {
        var recommendation: GameRecommendation
        var match: GameRecommendationMatch?
    }

    var version: Int
    var generated: String
    var origin: Origin
    var rules: [Rule]

    /// No list at all (a build without its file, which the host checks rule out): nothing matches
    /// and nothing is written.
    static let empty = GameRecommendationList(version: 0, generated: "", origin: .builtIn, rules: [])

    var recommendations: [GameRecommendation] { rules.map(\.recommendation) }
    var standard: GameRecommendation? { rules.first { $0.recommendation.id == GameRecommendations.standardID }?.recommendation }

    /// Why this list may not replace `old`, or nil: it must keep every rule `old` has, at the same
    /// version or a higher one. A game whose rule went away would get the standard list over its own.
    func regression(from old: GameRecommendationList) -> String? {
        let mine = Dictionary(rules.map { ($0.recommendation.id, $0.recommendation.version) }, uniquingKeysWith: { a, _ in a })
        for rule in old.rules {
            let id = rule.recommendation.id
            guard let version = mine[id] else { return "it has no rule \(id)" }
            if version < rule.recommendation.version { return "\(id) v\(version) is older than v\(rule.recommendation.version)" }
        }
        return nil
    }

    /// The rules that are new or different from `old`'s.
    func changes(from old: GameRecommendationList) -> [GameRecommendation] {
        let before = Dictionary(old.rules.map { ($0.recommendation.id, $0) }, uniquingKeysWith: { a, _ in a })
        return rules.filter { before[$0.recommendation.id] != $0 }.map(\.recommendation)
    }
}

// MARK: - Reading JSON exactly

/// JSONSerialization's values, read without Foundation's lenient bridging: true is not 1, 4.0
/// is not 4, and a field nobody asked for is an error.
enum JSONRead {
    static func object(_ value: Any?, _ path: String, required: Set<String> = [], optional: Set<String> = []) throws -> [String: Any] {
        guard let object = value as? [String: Any] else { throw RecommendationsError.format("\(path) is not an object") }
        if let unknown = Set(object.keys).subtracting(required).subtracting(optional).sorted().first {
            throw RecommendationsError.format("\(path): unknown field \"\(unknown)\"")
        }
        if let missing = required.subtracting(object.keys).sorted().first {
            throw RecommendationsError.format("\(path): no \"\(missing)\"")
        }
        return object
    }

    static func array(_ value: Any?, _ path: String) throws -> [Any] {
        guard let array = value as? [Any] else { throw RecommendationsError.format("\(path) is not a list") }
        return array
    }

    static func string(_ value: Any?, _ path: String) throws -> String {
        guard let string = value as? String else { throw RecommendationsError.format("\(path) is not text") }
        return string
    }

    static func bool(_ value: Any?, _ path: String) throws -> Bool {
        guard let value, CFGetTypeID(value as CFTypeRef) == CFBooleanGetTypeID(), let flag = value as? Bool else {
            throw RecommendationsError.format("\(path) is not true or false")
        }
        return flag
    }

    static func int(_ value: Any?, _ path: String) throws -> Int {
        guard let value, CFGetTypeID(value as CFTypeRef) == CFNumberGetTypeID() else {
            throw RecommendationsError.format("\(path) is not a whole number")
        }
        let number = value as! CFNumber
        var result: Int64 = 0
        guard !CFNumberIsFloatType(number), CFNumberGetValue(number, .sInt64Type, &result),
              result >= Int64(Int32.min), result <= Int64(Int32.max) else {
            throw RecommendationsError.format("\(path) is not a whole number")
        }
        return Int(result)
    }

    /// No control characters (a tab included).
    static func printable(_ s: String) -> Bool {
        !s.unicodeScalars.contains { $0.value < 0x20 || $0.value == 0x7f || (0x80..<0xa0).contains($0.value) }
    }
}
