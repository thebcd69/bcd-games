#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 creeper4004
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Modified by BCD on 2026-12-03 to cover in-place design switches and existing 727 profiles.
"""Exercise the real palette and profile store on the host without the game engine."""
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DRIVER = r'''
import Foundation
import Observation
func require(_ value: @autoclosure () -> Bool, _ message: String) { if !value() { fatalError(message) } }
let data = try Data(contentsOf: URL(fileURLWithPath: "app/Madeira/BCDThemes.json"))
let presets = try JSONDecoder().decode([BCDThemeProfile].self, from: data)
for p in presets { let decoded = try BCDThemeProfile.decode(p.encoded()); require(decoded == p, "round trip \(p.name)") }
let suite = "bcd-theme-test-" + UUID().uuidString
let defaults = UserDefaults(suiteName: suite)!
defer { defaults.removePersistentDomain(forName: suite) }
let design = BCDInterfaceDesign(defaults: defaults)
let store = BCDThemeStore(defaults: defaults, presets: presets, design: design)
require(store.current == .original, "existing look on first start")
require(design.edition && store.displayed == .edition, "fresh Arcade uses Paper")
_ = try BCDThemeProfile.edition.validated()
require(BCDThemeProfile.edition.rgb("ground").contrast(with: BCDThemeProfile.edition.rgb("accentSoft")) >= 7, "highlight text contrast")
require(defaults.persistentDomain(forName: suite)?.isEmpty != false, "first display writes no preferences")
require(design.railPosition == .right && store.railColor.hex == "#234AE3" && design.libraryLayout == .list, "first Arcade bar is on the right and the library starts in list view")
for position in [BCDInterfaceDesign.RailPosition.top, .bottom, .system] {
    design.railPosition = position
    let saved = BCDInterfaceDesign(defaults: defaults).railPosition
    require(saved == position && saved.isHorizontal == (position != .system), "new positions preserve their layout on restart")
}
for profile in [.edition, .editionDark] as [BCDThemeProfile] {
    require(profile.arcadeBackdropTint != profile.rgb("ground"), "Arcade stock has a visible gradient")
}
for profile in presets + [.edition, .editionDark] {
    for amount in stride(from: 0.0, through: 1.0, by: 0.05) {
        let background = profile.rgb("ground").mixed(with: profile.arcadeBackdropTint, amount: amount)
        for role in ["text", "textSoft", "accentSoft"] {
            require(background.contrast(with: profile.rgb(role)) >= 4.5, "contrast across the \(profile.name) backdrop for \(role)")
        }
    }
}
design.libraryLayout = .gallery
design.railPosition = .right
let existing = BCDInterfaceDesign(defaults: defaults)
require(existing.libraryLayout == .gallery && existing.railPosition == .right, "gallery and an explicitly selected right bar survive relaunch")
design.railPosition = .left
design.setRail(BCDThemeRGB(hex: "#F9E95E"), dark: false)
require(BCDInterfaceDesign(defaults: defaults).railPosition == .left && store.railInk.hex == "#000000", "physical left persists and light fills get dark icons")
store.setArcadeDark(true)
require(store.railOverride == nil && store.railColor.hex == "#23252A" && store.railInk.hex == "#FFFFFF", "dark defaults to graphite")
require(store.railIconBacking == nil, "graphite needs no icon backing")
design.setRail(BCDThemeRGB(hex: "#777777"), dark: true)
require(store.railIconBacking!.contrast(with: store.railInk) >= 6, "middle gray glass keeps legible ink")
design.setRail(BCDThemeRGB(hex: "#530B48"), dark: true)
store.setArcadeDark(false)
require(store.railColor.hex == "#F9E95E", "changing Dark leaves the Light override intact")
design.setRail(nil, dark: false)
require(store.railColor.hex == "#234AE3" && BCDInterfaceDesign(defaults: defaults).darkRail?.hex == "#530B48", "reset only the current rail color")
defaults.set("bad", forKey: "bcd.interface.arcade.rail.light")
defaults.set("unknown", forKey: "bcd.interface.arcade.rail.position")
defaults.set("unknown", forKey: "bcd.interface.arcade.library.layout")
let repaired = BCDInterfaceDesign(defaults: defaults)
require(repaired.railPosition == .right && repaired.lightRail == nil && repaired.libraryLayout == .list, "invalid preferences use the defaults")
design.setRail(nil, dark: true)
var designUpdates = 0
withObservationTracking { _ = store.displayed } onChange: { designUpdates += 1 }
design.edition = false
require(designUpdates == 1 && store.displayed == .original, "classic restores and redraws 727")
require(!BCDInterfaceDesign(defaults: defaults).edition, "classic restored after restart")
require(defaults.data(forKey:"bcd.appearance.v1") == nil, "switching writes no 727 theme data")
design.edition = true
var updates = 0
withObservationTracking { _ = store.current.rgb("accent").hex } onChange: { updates += 1 }
store.select("ocean")
require(store.isDark && store.railColor.hex == "#23252A", "rail uses the active profile brightness")
require(updates == 1, "nested palette reads notify SwiftUI")
require(BCDThemeStore(defaults: defaults, presets: presets).current.id == "ocean", "selection persisted")
let originalState = defaults.data(forKey: "bcd.appearance.v1")
defaults.removeObject(forKey: "bcd.appearance.useEditionPalette") // an explicit palette saved by 727
let upgraded = BCDThemeStore(defaults: defaults, presets: presets, design: design)
require(upgraded.current.id == "ocean" && upgraded.displayed == .edition, "paper presentation retains the saved 727 profile")
upgraded.select("bcd-arcade")
require(upgraded.displayed == .edition, "Edition palette can be restored")
design.edition = false
require(upgraded.displayed.id == "ocean" && defaults.data(forKey: "bcd.appearance.v1") == originalState, "exact previous colors after rollback")
design.edition = true
upgraded.setArcadeDark(true)
require(upgraded.displayed == .editionDark && BCDInterfaceDesign(defaults: defaults).dark, "Arcade dark mode persists")
_ = try BCDThemeProfile.editionDark.validated()
require(BCDThemeProfile.editionDark.rgb("ground").contrast(with: BCDThemeProfile.editionDark.rgb("accentSoft")) >= 7, "dark action contrast")
let reloadedDesign = BCDInterfaceDesign(defaults: defaults)
require(BCDThemeStore(defaults: defaults, presets: presets, design: reloadedDesign).displayed == .editionDark, "dark after a cold start")
design.edition = false
require(upgraded.displayed.id == "ocean" && defaults.data(forKey: "bcd.appearance.v1") == originalState, "classic retains its original 727 profile in dark mode")
design.edition = true
require(upgraded.displayed == .editionDark, "returning to Arcade restores dark")
upgraded.setArcadeDark(false)
require(upgraded.displayed == .edition && !BCDInterfaceDesign(defaults: defaults).dark, "Light restores paper")
for r in [0.0, 0.25, 0.5, 0.75, 1.0] {
 for g in [0.0, 0.25, 0.5, 0.75, 1.0] {
  for b in [0.0, 0.25, 0.5, 0.75, 1.0] {
   _ = try BCDThemeProfile.generated(main: BCDThemeRGB(red:r,green:g,blue:b)).validated()
   design.setRail(BCDThemeRGB(red:r,green:g,blue:b), dark: store.isDark)
   require(store.railColor.contrast(with: store.railInk) >= 4.5, "readable icons for arbitrary fills")
   if let backing = store.railIconBacking { require(backing.contrast(with: store.railInk) >= 5.5, "midtones protect the area under the glyph") }
  }
 }
}
store.setMainColor(BCDThemeRGB(hex: "#FFFF00")!)
RunLoop.current.run(until: Date().addingTimeInterval(0.3))
require(BCDThemeStore(defaults: defaults, presets: presets).current.seed == "#FFFF00", "custom draft persisted")
try store.saveAs("My yellow")
let savedID = store.current.id
store.select("forest"); store.select(savedID)
require(store.current.name == "My yellow", "saved custom profile selectable")
let temp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString+".json")
defer { try? FileManager.default.removeItem(at: temp) }
try presets[0].encoded().write(to: temp)
try store.importProfile(temp)
require(store.current.id != presets[0].id && store.current.name == presets[0].name, "import does not overwrite bundled ID")
store.deleteCurrent()
require(store.current == .original && store.saved.count == 1, "delete preserves other profiles")
let old = store.current
for invalid in [Data("{}".utf8), Data(repeating: 32,count:65_537), Data("not json".utf8)] {
 do { _ = try BCDThemeProfile.decode(invalid); fatalError("bad input accepted") } catch {}
}
for field in ["accent", "surface", "text"] {
 var p = presets[0]; p.colors[field] = "#GG0000"
 do { _ = try p.validated(); fatalError("bad hex accepted") } catch {}
}
var unsupported = old; unsupported.version = 2
do { _ = try unsupported.validated(); fatalError("future format accepted") } catch {}
var invisible = old; invisible.colors["text"] = invisible.colors["surface"]
do { _ = try invisible.validated(); fatalError("invisible text accepted") } catch {}
try Data("{}".utf8).write(to:temp)
do { try store.importProfile(temp); fatalError("invalid import accepted") } catch {}
require(store.current == old, "failed import leaves current palette intact")
defaults.set(Data("corrupted".utf8),forKey:"bcd.appearance.v1")
require(BCDThemeStore(defaults:defaults,presets:presets).current == .original, "corrupt preferences recover")

// First launch follows systemDark without persisting an override until the player chooses explicitly.
let sysSuite = "bcd-theme-sys-" + UUID().uuidString
let sysDefaults = UserDefaults(suiteName: sysSuite)!
defer { sysDefaults.removePersistentDomain(forName: sysSuite) }
let sysDesign = BCDInterfaceDesign(defaults: sysDefaults, systemDark: true)
let sysStore = BCDThemeStore(defaults: sysDefaults, presets: presets, design: sysDesign)
require(sysStore.displayed == .editionDark && sysStore.isDark && sysStore.railColor.hex == "#23252A",
        "first launch in system dark uses Arcade Dark with graphite rail")
require(sysDefaults.object(forKey: "bcd.interface.arcade.dark") == nil,
        "system dark inference does not persist an explicit user choice")
var sysUpdates = 0
withObservationTracking { _ = sysStore.displayed } onChange: { sysUpdates += 1 }
sysDesign.systemDark = false
require(sysUpdates == 1 && sysStore.displayed == .edition && !sysStore.isDark && sysStore.railColor.hex == "#234AE3",
        "toggling system appearance live switches unset Arcade to Paper")
sysDesign.systemDark = true
require(sysStore.displayed == .editionDark && sysStore.isDark,
        "toggling system appearance back returns to Dark")
sysStore.setArcadeDark(false)
require(sysDefaults.object(forKey: "bcd.interface.arcade.dark") as? Bool == false && sysStore.displayed == .edition,
        "explicit Light persists and locks in")
sysDesign.systemDark = true
require(sysStore.displayed == .edition && !BCDInterfaceDesign(defaults: sysDefaults, systemDark: true).dark,
        "explicit Light stays locked even when system enters Dark")
sysDesign.edition = false
require(sysStore.displayed == .original && sysStore.isDark, "Classic ignores system appearance")

print("PASS: presets, 125 generated palettes, observation, persistence, import isolation and invalid input")
'''
with tempfile.TemporaryDirectory(prefix="bcd-themes-") as directory:
    path = Path(directory)
    (path / "main.swift").write_text(DRIVER)
    subprocess.run(["xcrun", "swiftc", str(ROOT / "app/Madeira/BCDThemeCore.swift"),
                    str(ROOT / "app/Madeira/BCDTheme.swift"), str(path / "main.swift"),
                    "-o", str(path / "check")], check=True, cwd=ROOT)
    subprocess.run([str(path / "check")], check=True, cwd=ROOT)
