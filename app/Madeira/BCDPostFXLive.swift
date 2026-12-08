// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

// Engine-bound Post-FX controller: manages .cube 3D LUT files in Application Support/BCD/LUTs,
// exports env.MADEIRA_POSTFX at session launch only when Post-FX is active or opted-in, and pushes live changes.

@MainActor enum BCDPostFXLive {
    nonisolated static var lutsDirectory: URL {
        URL.applicationSupportDirectory.appendingPathComponent("BCD/LUTs", isDirectory: true)
    }

    nonisolated static var live: Bool {
        if getenv("MADEIRA_POSTFX").map({ String(cString: $0) == "1" }) == true { return true }
        return BCDPresentFXLive.live || isOpenGLSession
    }

    nonisolated static var isOpenGLSession: Bool {
        let gl = (MadeiraConfig.gameValue("gl-backend") ?? "").trimmingCharacters(in: .whitespaces).lowercased()
        return gl == "zink" || gl == "gles"
    }

    nonisolated static func listLUTs() -> [String] {
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: lutsDirectory.path) else { return [] }
        return names.filter { BCDPostFX.isSafeLUTName($0) }.sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }

    nonisolated static func importLUT(from source: URL) throws -> String {
        let access = source.startAccessingSecurityScopedResource()
        defer { if access { source.stopAccessingSecurityScopedResource() } }
        let attrs = try FileManager.default.attributesOfItem(atPath: source.path)
        let size = (attrs[.size] as? UInt64) ?? 0
        guard size > 0, size <= (8 << 20) else { throw BCDCubeLUTError.emptyOrTooLarge }
        let data = try Data(contentsOf: source)
        _ = try BCDCubeLUT.parse(data)
        let rawName = source.lastPathComponent
        let clean = rawName.replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "..", with: "_")
        let finalName = clean.lowercased().hasSuffix(".cube") ? clean : clean + ".cube"
        guard BCDPostFX.isSafeLUTName(finalName) else { throw BCDCubeLUTError.malformedLine }
        try FileManager.default.createDirectory(at: lutsDirectory, withIntermediateDirectories: true)
        try data.write(to: lutsDirectory.appendingPathComponent(finalName), options: .atomic)
        return finalName
    }

    nonisolated static func removeLUT(named name: String) throws {
        guard BCDPostFX.isSafeLUTName(name) else { return }
        let file = lutsDirectory.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: file.path) {
            try FileManager.default.removeItem(at: file)
        }
    }

    nonisolated static func currentConfig() -> BCDPostFXConfig {
        BCDPostFX.resolve { MadeiraConfig.gameValue($0) ?? MadeiraConfig.get($0) }
    }

    nonisolated static func config(for profile: GameProfile) -> BCDPostFXConfig {
        BCDPostFX.resolve { profile.get($0) ?? MadeiraConfig.get($0) }
    }

    nonisolated static func apply(_ config: BCDPostFXConfig) {
        if config.lut.isEmpty {
            bcd_postfx_set_lut(0, nil, 0, 0, 0, 1, 1, 1)
        } else if BCDPostFX.isSafeLUTName(config.lut),
                  let data = try? Data(contentsOf: lutsDirectory.appendingPathComponent(config.lut)),
                  let lut = try? BCDCubeLUT.parse(data) {
            lut.rgba.withUnsafeBytes { ptr in
                bcd_postfx_set_lut(Int32(lut.size),
                                   ptr.bindMemory(to: UInt8.self).baseAddress,
                                   lut.domainMin.0, lut.domainMin.1, lut.domainMin.2,
                                   lut.domainMax.0, lut.domainMax.1, lut.domainMax.2)
            }
        } else {
            bcd_postfx_set_lut(0, nil, 0, 0, 0, 1, 1, 1)
        }
        var p = BCDPostFXParams(
            enabled: config.isActive ? 1 : 0,
            sharpen: Float(config.sharpen) / 100.0,
            vibrance: Float(config.vibrance) / 100.0,
            contrast: Float(config.contrast) / 100.0,
            brightness: Float(config.brightness) / 100.0,
            gamma: Float(config.gamma) / 100.0,
            vignette: Float(config.vignette) / 100.0,
            bloom: Float(config.bloom) / 100.0,
            crt: Float(config.crt) / 100.0,
            fxaa: config.fxaa ? 1 : 0,
            lut_strength: Float(config.lutStrength) / 100.0
        )
        bcd_postfx_set_params(&p)
    }

    nonisolated static func launch() -> String? {
        let cfg = currentConfig()
        let optIn = (MadeiraConfig.gameValue(BCDPostFX.enableKey) ?? MadeiraConfig.get(BCDPostFX.enableKey)) == "1"
        guard cfg.isActive || optIn else {
            unsetenv("MADEIRA_POSTFX")
            bcd_postfx_vulkan_arm(0)
            bcd_postfx_reset()
            return nil
        }
        let vk = (MadeiraConfig.gameValue("vulkan") ?? "").trimmingCharacters(in: .whitespaces).lowercased()
        let useMVKProxy = (vk == "moltenvk" || vk == "moltenvk-patched")
        bcd_postfx_vulkan_arm(useMVKProxy ? 1 : 0)
        setenv("MADEIRA_POSTFX", "1", 1)
        apply(cfg)
        return "[postfx] Metal Post-FX ready (preset=\(cfg.preset.title), lut=\(cfg.lut.isEmpty ? "none" : cfg.lut), active=\(cfg.isActive ? 1 : 0)\(useMVKProxy ? ", vk=moltenvk-proxy" : vk == "kosmickrisp" ? ", vk=kosmickrisp" : ""))"
    }

    nonisolated static func sessionEnded() {
        unsetenv("MADEIRA_POSTFX")
        bcd_postfx_vulkan_arm(0)
        bcd_postfx_reset()
    }
}
