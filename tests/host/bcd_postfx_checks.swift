// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

@main enum CheckBCDPostFX {
    static func expect(_ cond: @autoclosure () -> Bool, _ msg: String) {
        if !cond() {
            print("FAIL: \(msg)")
            exit(1)
        }
        print("PASS: \(msg)")
    }

    static func main() {
        // Default config is completely inert.
        let off = BCDPostFX.resolve { _ in nil }
        expect(!off.isActive && off.preset == .off && off.gamma == 100, "default Post-FX config is inert")

        // Named preset resolution.
        let crisp = BCDPostFX.resolve { $0 == BCDPostFX.presetKey ? "crisp" : nil }
        expect(crisp.preset == .crisp && crisp.isActive && crisp.sharpen == 55 && crisp.fxaa, "Crisp preset resolves cleanly")

        let noir = BCDPostFX.resolve { $0 == BCDPostFX.presetKey ? "noir" : nil }
        expect(noir.preset == .noir && noir.vibrance == -100 && noir.vignette == 40, "Noir preset supports monochrome vibrance")

        // Explicit "off" preset overrides to off unless sliders are set.
        let explicitOff = BCDPostFX.resolve { $0 == BCDPostFX.presetKey ? "off" : nil }
        expect(!explicitOff.isActive && explicitOff.preset == .off, "explicit off stays inert")

        // Custom slider without preset promotes to custom and clamps ranges.
        let custom = BCDPostFX.resolve { k in k == BCDPostFX.sharpenKey ? "150" : nil }
        expect(custom.preset == .custom && custom.sharpen == 100 && custom.isActive, "out-of-range sharpen clamps to 100 and marks custom")

        // Safe LUT filenames.
        expect(BCDPostFX.isSafeLUTName("WarmFilm.cube"), "valid .cube LUT filename allowed")
        expect(!BCDPostFX.isSafeLUTName("../evil.cube") && !BCDPostFX.isSafeLUTName("sub/lut.cube") && !BCDPostFX.isSafeLUTName("notlut.png"),
               "traversal and non-.cube names rejected")

        // Valid 2x2x2 .cube LUT parse.
        let validCube = """
        # Test LUT
        TITLE "Neutral 2x2x2"
        DOMAIN_MIN 0.0 0.0 0.0
        DOMAIN_MAX 1.0 1.0 1.0
        LUT_3D_SIZE 2
        0.0 0.0 0.0
        1.0 0.0 0.0
        0.0 1.0 0.0
        1.0 1.0 0.0
        0.0 0.0 1.0
        1.0 0.0 1.0
        0.0 1.0 1.0
        1.0 1.0 1.0
        """
        let lut = try! BCDCubeLUT.parse(Data(validCube.utf8))
        expect(lut.size == 2 && lut.title == "Neutral 2x2x2" && lut.rgba.count == 32
               && lut.rgba[0] == 0 && lut.rgba[4] == 255 && lut.rgba[31] == 255, "valid 2x2x2 .cube LUT parses to RGBA8")

        // 1D LUT rejection.
        let lut1d = "LUT_1D_SIZE 2\n0.0 0.0 0.0\n1.0 1.0 1.0\n"
        var threw1D = false
        do { _ = try BCDCubeLUT.parse(Data(lut1d.utf8)) } catch BCDCubeLUTError.unsupported1D { threw1D = true } catch {}
        expect(threw1D, "1D .cube LUT rejected explicitly")

        // Triplet count mismatch rejection.
        let badCount = "LUT_3D_SIZE 2\n0.0 0.0 0.0\n"
        var threwCount = false
        do { _ = try BCDCubeLUT.parse(Data(badCount.utf8)) } catch BCDCubeLUTError.badTripletCount { threwCount = true } catch {}
        expect(threwCount, "incomplete .cube LUT rejected")

        // In-game menu model builds clean rows.
        let sec = BCDPostFX.menuSection(config: crisp, luts: ["WarmFilm.cube"], live: true)
        expect(sec.id == "mm.postfx" && sec.rows.contains(where: { $0.id == "mm.postfx.fxaa" })
               && sec.rows.contains(where: { $0.id == "mm.postfx.lut" }), "in-game menu section has expected Post-FX rows")

        print("ALL PASS")
    }
}
