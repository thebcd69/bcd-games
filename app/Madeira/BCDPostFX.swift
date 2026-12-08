// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

// Native Metal Post-FX + Adobe .cube 3D LUT configuration, presets, parser and in-game menu model.
// Pure Foundation only (no engine types): compiled into both the preview app and host checks.

enum BCDPostFXPreset: String, CaseIterable, Sendable {
    case off = ""
    case crisp
    case vivid
    case cinema
    case crt
    case noir
    case custom

    var title: String {
        switch self {
        case .off: return "Off"
        case .crisp: return "Crisp"
        case .vivid: return "Vivid"
        case .cinema: return "Cinema"
        case .crt: return "CRT Retro"
        case .noir: return "Noir"
        case .custom: return "Custom"
        }
    }

    init(setting: String?) {
        let s = (setting ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        self = Self.allCases.first(where: { $0.rawValue == s }) ?? .off
    }
}

struct BCDPostFXConfig: Equatable, Sendable {
    var preset: BCDPostFXPreset = .off
    /// 0...100
    var sharpen: Int = 0
    /// -100...100
    var vibrance: Int = 0
    /// -50...50
    var contrast: Int = 0
    /// -50...50
    var brightness: Int = 0
    /// 50...250 (100 = 1.0 neutral)
    var gamma: Int = 100
    /// 0...100
    var vignette: Int = 0
    /// 0...100
    var bloom: Int = 0
    /// 0...100
    var crt: Int = 0
    var fxaa: Bool = false
    var lut: String = ""
    /// 0...100
    var lutStrength: Int = 100

    var isActive: Bool {
        sharpen > 0 || vibrance != 0 || contrast != 0 || brightness != 0
            || gamma != 100 || vignette > 0 || bloom > 0 || crt > 0
            || fxaa || (!lut.isEmpty && lutStrength > 0)
    }

    static func forPreset(_ preset: BCDPostFXPreset) -> BCDPostFXConfig {
        switch preset {
        case .off, .custom:
            return BCDPostFXConfig(preset: preset)
        case .crisp:
            return BCDPostFXConfig(preset: .crisp, sharpen: 55, fxaa: true)
        case .vivid:
            return BCDPostFXConfig(preset: .vivid, sharpen: 30, vibrance: 45, contrast: 12)
        case .cinema:
            return BCDPostFXConfig(preset: .cinema, vibrance: 15, contrast: 18, vignette: 35, bloom: 25)
        case .crt:
            return BCDPostFXConfig(preset: .crt, sharpen: 20, vignette: 30, crt: 65)
        case .noir:
            return BCDPostFXConfig(preset: .noir, vibrance: -100, contrast: 25, vignette: 40)
        }
    }
}

enum BCDCubeLUTError: LocalizedError, Equatable {
    case emptyOrTooLarge
    case unsupported1D
    case invalidSize
    case invalidDomain
    case badTripletCount(expected: Int, got: Int)
    case malformedLine

    var errorDescription: String? {
        switch self {
        case .emptyOrTooLarge: return "Choose a .cube LUT file under 8 MiB."
        case .unsupported1D: return "1D .cube LUTs are not supported; choose a 3D .cube LUT."
        case .invalidSize: return "This .cube file has a missing or unsupported LUT_3D_SIZE (2 to 65)."
        case .invalidDomain: return "This .cube file has an invalid color domain."
        case .badTripletCount(let e, let g): return "This .cube file has \(g) RGB entries; expected \(e)."
        case .malformedLine: return "This .cube file could not be read."
        }
    }
}

struct BCDCubeLUT: Equatable, Sendable {
    let title: String
    let size: Int
    let domainMin: (Float, Float, Float)
    let domainMax: (Float, Float, Float)
    let rgba: [UInt8]

    static func == (lhs: BCDCubeLUT, rhs: BCDCubeLUT) -> Bool {
        lhs.title == rhs.title && lhs.size == rhs.size
            && lhs.domainMin == rhs.domainMin && lhs.domainMax == rhs.domainMax
            && lhs.rgba == rhs.rgba
    }

    static func parse(_ data: Data) throws -> BCDCubeLUT {
        guard !data.isEmpty, data.count <= (8 << 20) else { throw BCDCubeLUTError.emptyOrTooLarge }
        guard let text = String(data: data, encoding: .utf8) ?? String(data: data, encoding: .isoLatin1) else {
            throw BCDCubeLUTError.malformedLine
        }
        var title = ""
        var size3D: Int?
        var saw1D = false
        var dmin: (Float, Float, Float) = (0, 0, 0)
        var dmax: (Float, Float, Float) = (1, 1, 1)
        var rgba: [UInt8] = []

        for rawLine in text.split(whereSeparator: \.isNewline) {
            let stripped = rawLine.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false).first ?? ""
            let line = stripped.trimmingCharacters(in: .whitespacesAndNewlines)
            if line.isEmpty { continue }
            let parts = line.split(whereSeparator: \.isWhitespace)
            guard let head = parts.first else { continue }
            let keyword = String(head).uppercased()
            if keyword == "TITLE" {
                let rest = line.dropFirst(head.count).trimmingCharacters(in: .whitespaces)
                title = rest.trimmingCharacters(in: CharacterSet(charactersIn: "\""))
            } else if keyword == "LUT_3D_SIZE" {
                guard parts.count == 2, let n = Int(parts[1]), (2...65).contains(n) else {
                    throw BCDCubeLUTError.invalidSize
                }
                size3D = n
                rgba.reserveCapacity(n * n * n * 4)
            } else if keyword == "LUT_1D_SIZE" {
                saw1D = true
            } else if keyword == "DOMAIN_MIN" {
                guard parts.count == 4,
                      let r = Float(parts[1]), let g = Float(parts[2]), let b = Float(parts[3]),
                      r.isFinite, g.isFinite, b.isFinite else { throw BCDCubeLUTError.invalidDomain }
                dmin = (r, g, b)
            } else if keyword == "DOMAIN_MAX" {
                guard parts.count == 4,
                      let r = Float(parts[1]), let g = Float(parts[2]), let b = Float(parts[3]),
                      r.isFinite, g.isFinite, b.isFinite else { throw BCDCubeLUTError.invalidDomain }
                dmax = (r, g, b)
            } else if keyword == "LUT_3D_INPUT_RANGE" || keyword == "LUT_1D_INPUT_RANGE" {
                continue
            } else if parts.count == 3,
                      let r = Float(parts[0]), let g = Float(parts[1]), let b = Float(parts[2]),
                      r.isFinite, g.isFinite, b.isFinite {
                @inline(__always) func byte(_ x: Float) -> UInt8 {
                    let c = max(0, min(1, x))
                    return UInt8((c * 255.0).rounded())
                }
                rgba.append(byte(r))
                rgba.append(byte(g))
                rgba.append(byte(b))
                rgba.append(255)
            } else {
                throw BCDCubeLUTError.malformedLine
            }
        }
        if size3D == nil && saw1D { throw BCDCubeLUTError.unsupported1D }
        guard let size = size3D else { throw BCDCubeLUTError.invalidSize }
        guard dmax.0 > dmin.0, dmax.1 > dmin.1, dmax.2 > dmin.2 else { throw BCDCubeLUTError.invalidDomain }
        let expected = size * size * size
        let got = rgba.count / 4
        guard got == expected else { throw BCDCubeLUTError.badTripletCount(expected: expected, got: got) }
        return BCDCubeLUT(title: title, size: size, domainMin: dmin, domainMax: dmax, rgba: rgba)
    }
}

enum BCDPostFX {
    static let enableKey = "env.MADEIRA_POSTFX"
    static let presetKey = "postfx-preset"
    static let sharpenKey = "postfx-sharpen"
    static let vibranceKey = "postfx-vibrance"
    static let contrastKey = "postfx-contrast"
    static let brightnessKey = "postfx-brightness"
    static let gammaKey = "postfx-gamma"
    static let vignetteKey = "postfx-vignette"
    static let bloomKey = "postfx-bloom"
    static let crtKey = "postfx-crt"
    static let fxaaKey = "postfx-fxaa"
    static let lutKey = "postfx-lut"
    static let lutStrengthKey = "postfx-lut-strength"

    static let presetChoices = BCDPostFXPreset.allCases.filter { $0 != .custom }

    static func resolve(_ read: (String) -> String?) -> BCDPostFXConfig {
        let preset = BCDPostFXPreset(setting: read(presetKey))
        var cfg = BCDPostFXConfig.forPreset(preset)
        if let v = Int((read(sharpenKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.sharpen = min(100, max(0, v)) }
        if let v = Int((read(vibranceKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.vibrance = min(100, max(-100, v)) }
        if let v = Int((read(contrastKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.contrast = min(50, max(-50, v)) }
        if let v = Int((read(brightnessKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.brightness = min(50, max(-50, v)) }
        if let v = Int((read(gammaKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.gamma = min(250, max(50, v)) }
        if let v = Int((read(vignetteKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.vignette = min(100, max(0, v)) }
        if let v = Int((read(bloomKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.bloom = min(100, max(0, v)) }
        if let v = Int((read(crtKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.crt = min(100, max(0, v)) }
        if let raw = read(fxaaKey)?.trimmingCharacters(in: .whitespaces), !raw.isEmpty { cfg.fxaa = raw == "1" }
        if let rawLut = read(lutKey)?.trimmingCharacters(in: .whitespacesAndNewlines), isSafeLUTName(rawLut) { cfg.lut = rawLut }
        if let v = Int((read(lutStrengthKey) ?? "").trimmingCharacters(in: .whitespaces)) { cfg.lutStrength = min(100, max(0, v)) }
        if cfg.preset == .off && cfg.isActive { cfg.preset = .custom }
        return cfg
    }

    static func isSafeLUTName(_ name: String) -> Bool {
        !name.isEmpty && name.count <= 128 && !name.contains("/") && !name.contains("\\") && !name.contains("..") && name.lowercased().hasSuffix(".cube")
    }

    static func menuSection(config: BCDPostFXConfig, luts: [String], live: Bool) -> BCDMenuSection {
        let pcts = [0, 20, 40, 60, 80, 100]
        let signed = [-50, -25, 0, 25, 50, 75, 100]
        let contrasts = [-30, -15, 0, 15, 30, 50]
        func choices(_ values: [Int], current: Int, offWord: String = "Off") -> ([BCDChoice], String) {
            var all = values
            if !all.contains(current) { all.append(current); all.sort() }
            return (all.map { BCDChoice(id: String($0), title: $0 == 0 ? offWord : "\($0)%") }, String(current))
        }
        var pChoices = presetChoices.map { BCDChoice(id: $0.rawValue, title: $0.title) }
        if config.preset == .custom { pChoices.append(BCDChoice(id: BCDPostFXPreset.custom.rawValue, title: BCDPostFXPreset.custom.title)) }
        let sh = choices(pcts, current: config.sharpen)
        let vib = choices(signed, current: config.vibrance, offWord: "Neutral")
        let con = choices(contrasts, current: config.contrast, offWord: "Neutral")
        let blm = choices(pcts, current: config.bloom)
        let vig = choices(pcts, current: config.vignette)
        let crt = choices(pcts, current: config.crt)

        var lutChoices = [BCDChoice(id: "", title: "None")] + luts.map { BCDChoice(id: $0, title: $0) }
        if !config.lut.isEmpty, !luts.contains(config.lut) { lutChoices.append(BCDChoice(id: config.lut, title: config.lut)) }

        var rows: [BCDMenuRow] = [
            BCDMenuRow(id: "mm.postfx.preset", title: "Preset",
                       detail: "Native Metal visual effects (FXAA, CAS sharpening, vibrance, bloom, CRT and .cube 3D LUT). Zero GPU cost when Off.",
                       kind: .choice(pChoices, selected: config.preset.rawValue)),
            BCDMenuRow(id: "mm.postfx.sharpen", title: "Sharpness (CAS)", kind: .choice(sh.0, selected: sh.1)),
            BCDMenuRow(id: "mm.postfx.vibrance", title: "Vibrance", kind: .choice(vib.0, selected: vib.1)),
            BCDMenuRow(id: "mm.postfx.contrast", title: "Contrast", kind: .choice(con.0, selected: con.1)),
            BCDMenuRow(id: "mm.postfx.bloom", title: "Bloom", kind: .choice(blm.0, selected: blm.1)),
            BCDMenuRow(id: "mm.postfx.vignette", title: "Vignette", kind: .choice(vig.0, selected: vig.1)),
            BCDMenuRow(id: "mm.postfx.crt", title: "CRT scanlines", kind: .choice(crt.0, selected: crt.1)),
            BCDMenuRow(id: "mm.postfx.fxaa", title: "FXAA anti-aliasing", kind: .toggle(config.fxaa)),
            BCDMenuRow(id: "mm.postfx.lut", title: "3D LUT (.cube)",
                       detail: "Import .cube color grading files in Settings › Graphics.",
                       kind: .choice(lutChoices, selected: config.lut)),
        ]
        if !live {
            rows.append(BCDMenuRow(id: "mm.postfx.note",
                                   title: "Turn on a preset here or enable Visual effects before launching so changes apply live mid-game.",
                                   kind: .note(.soft)))
        } else if config.isActive {
            rows.append(BCDMenuRow(id: "mm.postfx.note", title: "Active in this session (single-pass Metal shader).", kind: .note(.good)))
        }
        return BCDMenuSection(id: "mm.postfx", title: "Visual effects (Post-FX)", rows: rows)
    }
}
