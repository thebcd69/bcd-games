// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 creeper4004
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Modified by BCD (thebcd69), 2026-11-11: BCDThemeTint (the app's tint only while a profile other than BCD Violet is selected).

import Foundation
import Observation

// Modified by BCD on 2026-12-03. This independent preference only selects a presentation.
@Observable final class BCDInterfaceDesign {
    enum RailPosition: String {
        case right, left, top, bottom, system

        var isHorizontal: Bool { self == .top || self == .bottom }
    }
    enum LibraryLayout: String { case list, gallery }
    static let shared = BCDInterfaceDesign()
    static var isEdition: Bool { shared.edition }
    private static let key = "bcd.interface.edition"
    private static let darkKey = "bcd.interface.arcade.dark"
    private static let positionKey = "bcd.interface.arcade.rail.position"
    private static let libraryKey = "bcd.interface.arcade.library.layout"
    private static let lightRailKey = "bcd.interface.arcade.rail.light"
    private static let darkRailKey = "bcd.interface.arcade.rail.dark"
    @ObservationIgnored private let defaults: UserDefaults
    var edition: Bool {
        didSet { defaults.set(edition, forKey: Self.key) }
    }
    private var explicitDark: Bool? {
        didSet {
            if let explicitDark { defaults.set(explicitDark, forKey: Self.darkKey) }
            else { defaults.removeObject(forKey: Self.darkKey) }
        }
    }
    var systemDark: Bool
    var dark: Bool {
        get { explicitDark ?? systemDark }
        set { explicitDark = newValue }
    }
    var railPosition: RailPosition {
        didSet { defaults.set(railPosition.rawValue, forKey: Self.positionKey) }
    }
    var libraryLayout: LibraryLayout {
        didSet { defaults.set(libraryLayout.rawValue, forKey: Self.libraryKey) }
    }
    private(set) var lightRail: BCDThemeRGB?
    private(set) var darkRail: BCDThemeRGB?

    func setRail(_ color: BCDThemeRGB?, dark: Bool) {
        let rgb = color.flatMap { BCDThemeRGB(hex: $0.hex) }
        guard rgb != (dark ? darkRail : lightRail) else { return }
        if dark { darkRail = rgb } else { lightRail = rgb }
        defaults.set(rgb?.hex, forKey: dark ? Self.darkRailKey : Self.lightRailKey)
    }

    init(defaults: UserDefaults = .standard, systemDark: Bool? = nil) {
        self.defaults = defaults
        edition = defaults.object(forKey: Self.key) == nil || defaults.bool(forKey: Self.key)
        explicitDark = defaults.object(forKey: Self.darkKey) != nil ? defaults.bool(forKey: Self.darkKey) : nil
        self.systemDark = systemDark ?? Self.initialSystemDark(defaults: defaults)
        railPosition = defaults.string(forKey: Self.positionKey).flatMap(RailPosition.init(rawValue:)) ?? .right
        libraryLayout = defaults.string(forKey: Self.libraryKey).flatMap(LibraryLayout.init(rawValue:)) ?? .list
        lightRail = defaults.string(forKey: Self.lightRailKey).flatMap(BCDThemeRGB.init(hex:))
        darkRail = defaults.string(forKey: Self.darkRailKey).flatMap(BCDThemeRGB.init(hex:))
    }

    private static func initialSystemDark(defaults: UserDefaults) -> Bool {
#if canImport(UIKit)
        if defaults === UserDefaults.standard {
            return UITraitCollection.current.userInterfaceStyle == .dark
        }
#endif
        return false
    }
}

/// Observation follows reads through BCDStyle's computed properties, including independently
/// hosted in-game panels. A palette switch never replaces a screen or resets navigation state.
@Observable final class BCDThemeStore {
    static let shared = BCDThemeStore()
    private(set) var presets: [BCDThemeProfile]
    private(set) var saved: [BCDThemeProfile] = []
    private(set) var current = BCDThemeProfile.original
    private(set) var draft: BCDThemeProfile?
    var storageError: String?
    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private var pendingSave: DispatchWorkItem?
    @ObservationIgnored private let design: BCDInterfaceDesign
    private static let storageKey = "bcd.appearance.v1"
    private static let editionPaletteKey = "bcd.appearance.useEditionPalette"
    private var usePaper: Bool
    private struct State: Codable { var version = 1; var selected: String; var saved: [BCDThemeProfile]; var draft: BCDThemeProfile? }

    init(defaults: UserDefaults = .standard, presets: [BCDThemeProfile]? = nil, design: BCDInterfaceDesign = .shared) {
        self.defaults = defaults
        self.design = design
        usePaper = defaults.object(forKey: Self.editionPaletteKey) == nil || defaults.bool(forKey: Self.editionPaletteKey)
        let bundled = Bundle.main.url(forResource: "BCDThemes", withExtension: "json")
            .flatMap { try? Data(contentsOf: $0) }.flatMap { try? JSONDecoder().decode([BCDThemeProfile].self, from: $0) }
        self.presets = (presets ?? bundled ?? [.original]).compactMap { try? $0.validated() }
        if self.presets.isEmpty { self.presets = [.original] }
        if let data = defaults.data(forKey: Self.storageKey), let state = try? JSONDecoder().decode(State.self, from: data), state.version == 1 {
            var ids = Set(self.presets.map(\.id) + ["custom"])
            saved = state.saved.compactMap { profile in
                guard let valid = try? profile.validated(), ids.insert(valid.id).inserted else { return nil }
                return valid
            }
            draft = state.draft.flatMap { try? $0.validated() }
            current = profiles.first { $0.id == state.selected } ?? self.presets[0]
        }
    }

    var profiles: [BCDThemeProfile] { presets + saved + (draft.map { [$0] } ?? []) }
    private var stock: BCDThemeProfile { design.dark ? .editionDark : .edition }
    var displayed: BCDThemeProfile { design.edition && usePaper ? stock : current }
    var isDark: Bool {
        let ground = displayed.rgb("ground")
        return !design.edition || ground.red + ground.green + ground.blue <= 1.5
    }
    var railOverride: BCDThemeRGB? { isDark ? design.darkRail : design.lightRail }
    var railColor: BCDThemeRGB {
        railOverride ?? (isDark ? BCDThemeRGB(red: 35/255, green: 37/255, blue: 42/255) : displayed.rgb("accent"))
    }
    var railInk: BCDThemeRGB {
        let white = BCDThemeRGB(red: 1, green: 1, blue: 1), black = BCDThemeRGB(red: 0, green: 0, blue: 0)
        return railColor.contrast(with: white) >= railColor.contrast(with: black) ? white : black
    }
    /// Midtones can cross the black/white contrast boundary when system glass refracts them.
    /// Keep a small, opaque patch under each glyph while the rest of the bar stays glass.
    var railIconBacking: BCDThemeRGB? {
        let fill = railColor, ink = railInk
        guard fill.contrast(with: ink) < 7 else { return nil }
        let opposite = 1 - ink.red // rail ink is always pure black or pure white
        let target = BCDThemeRGB(red: opposite, green: opposite, blue: opposite)
        var backing = fill
        while backing.contrast(with: ink) < 6.2 { backing = backing.mixed(with: target, amount: 0.08) }
        return backing
    }
    var displayedProfiles: [BCDThemeProfile] { design.edition ? [stock] + profiles : profiles }
    func setArcadeDark(_ dark: Bool) {
        design.dark = dark
        useEditionPalette(true)
    }
    private func useEditionPalette(_ enabled: Bool) {
        guard design.edition else { return }
        usePaper = enabled
        defaults.set(enabled, forKey: Self.editionPaletteKey)
    }
    var canDelete: Bool { saved.contains { $0.id == current.id } || current.id == "custom" }
    func select(_ id: String) {
        if id == BCDThemeProfile.edition.id { useEditionPalette(true); return }
        guard let profile = profiles.first(where: { $0.id == id }) else { return }
        useEditionPalette(false)
        current = profile
        persist()
    }

    func setMainColor(_ main: BCDThemeRGB) {
        if (displayed.seed ?? displayed.colors["accent"]) == main.hex { return }
        useEditionPalette(false)
        let profile = BCDThemeProfile.generated(main: main)
        draft = profile
        current = profile
        // A color wheel sends many changes; apply every one, coalesce writes to disk.
        pendingSave?.cancel()
        let work = DispatchWorkItem { [weak self] in self?.persist() }
        pendingSave = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: work)
    }

    func saveAs(_ name: String) throws {
        var profile = displayed
        profile.id = UUID().uuidString.lowercased()
        profile.name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        saved.append(try profile.validated())
        useEditionPalette(false)
        current = profile
        persist()
    }

    func importProfile(_ url: URL) throws {
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        // Limit reads before decoding, including providers that do not supply a file size.
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        let data = try handle.read(upToCount: 65_537) ?? Data()
        var profile = try BCDThemeProfile.decode(data)
        // An imported file can never overwrite a built-in, saved profile or the working draft.
        profile.id = UUID().uuidString.lowercased()
        useEditionPalette(false)
        saved.append(profile)
        current = profile
        persist()
    }

    func deleteCurrent() {
        guard canDelete else { return }
        if current.id == "custom" { draft = nil } else { saved.removeAll { $0.id == current.id } }
        current = presets.first { $0.id == "bcd-violet" } ?? presets[0]
        persist()
    }

    private func persist() {
        pendingSave?.cancel()
        do {
            let state = State(selected: current.id, saved: saved, draft: draft)
            defaults.set(try JSONEncoder().encode(state), forKey: Self.storageKey)
            storageError = nil
        } catch { storageError = "Your colors could not be saved. Try selecting the profile again." }
    }
}

#if canImport(UIKit)
import SwiftUI
import UIKit

extension BCDThemeStore {
    func color(_ role: String) -> Color {
        guard displayed.id == BCDThemeProfile.edition.id else { return current.rgb(role).color }
        if design.dark { return displayed.rgb(role).color }
        // Session overlays request dark appearance in their own windows. Keep the player's original
        // in-game colors there while the front end uses paper. Resolve observation before UIKit's callback.
        let printColor = displayed.rgb(role).uiColor, sessionColor = current.rgb(role).uiColor
        return Color(uiColor: UIColor { traits in traits.userInterfaceStyle == .dark ? sessionColor : printColor })
    }
    func setMainColor(_ color: Color) {
        if let rgb = BCDThemeRGB(color) { setMainColor(rgb) }
    }
}

extension BCDThemeRGB {
    init?(_ color: Color) {
        var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
        guard UIColor(color).getRed(&r, green: &g, blue: &b, alpha: &a) else { return nil }
        self.init(red: Double(r), green: Double(g), blue: Double(b))
    }
    var uiColor: UIColor { UIColor(red: red, green: green, blue: blue, alpha: 1) }
    var color: Color { Color(.sRGB, red: red, green: green, blue: blue, opacity: 1) }
}

/// The app's tint (MadeiraApp): the profile's soft accent while a profile other than BCD Violet is selected. With BCD Violet there is
/// no override, so system alerts, pickers and controls keep the tint they have always had (modified by BCD, 2026-11-11: the pull request
/// tinted the whole app with BCD Violet's lavender, which changed the default look).
struct BCDThemeTint: ViewModifier {
    func body(content: Content) -> some View {
        let store = BCDThemeStore.shared
        content.tint(store.current.id == BCDThemeProfile.original.id ? nil : store.color("accentSoft"))
    }
}

/// Keeps Arcade Dark/Light synchronized with iOS system appearance until the player explicitly selects a scheme in Settings.
struct BCDSystemColorSchemeWatcher: ViewModifier {
    @Environment(\.colorScheme) private var colorScheme
    func body(content: Content) -> some View {
        content.onChange(of: colorScheme, initial: true) { _, scheme in
            BCDInterfaceDesign.shared.systemDark = (scheme == .dark)
        }
    }
}
#endif
