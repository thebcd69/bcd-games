// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Portions copyright 2026 Paulo Eduardo Correa (pauloec): the native iPhone Duo interface (Liquid Glass, system tabs, controller navigation, Windows desktop on Home), from thebcd69/bcd-games pull request #43; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 creeper4004: colour profiles and Settings > Appearance, from thebcd69/bcd-games pull request #27; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.

import SwiftUI
// Modified by BCD on 2026-12-03 for Edition typography and control surfaces.


/// Native interactive glass for controls, with an opaque accessibility fallback.
private struct BCDGlassSurface<S: Shape, Flat: View>: ViewModifier {
    let shape: S
    let tint: Color?
    let interactive: Bool
    let arcadeOnly: Bool
    @ViewBuilder let flat: () -> Flat
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.isEnabled) private var enabled

    @ViewBuilder func body(content: Content) -> some View {
        if #available(iOS 26.0, *), !reduceTransparency, contrast != .increased,
           !arcadeOnly || BCDInterfaceDesign.isEdition {
            content.glassEffect(.regular.tint(tint).interactive(interactive && enabled), in: shape)
                .background {
                    // Carry the selected hue through the material as the surrounding page changes.
                    if arcadeOnly, let tint { shape.fill(tint.opacity(0.65)) }
                }
        } else {
            content.background(content: flat)
        }
    }
}

extension View {
    /// The same silhouette for the library tools, Play and the actions on a game's page.
    func bcdArcadeActionSurface(primary: Bool = false) -> some View {
        bcdArcadeGlass(in: BCDEdition.controlShape, tint: primary ? BCDEdition.blue : nil) {
            BCDEdition.controlShape.fill(primary ? BCDEdition.blue : BCDStyle.surfaceRaised)
                .overlay(BCDEdition.controlShape.strokeBorder(primary ? BCDEdition.blue : BCDEdition.rule))
        }
        .contentShape(BCDEdition.controlShape)
    }

    func bcdGlass<S: Shape>(in shape: S, tint: Color? = nil, interactive: Bool = false) -> some View {
        modifier(BCDGlassSurface(shape: shape, tint: tint, interactive: interactive, arcadeOnly: false) {
            shape.fill(BCDInterfaceDesign.isEdition ? (tint ?? BCDStyle.surfaceRaised) : BCDStyle.surfaceRaised)
                .overlay(shape.stroke(BCDStyle.textSoft.opacity(0.5), lineWidth: 1))
        })
    }

    func bcdArcadeGlass<S: Shape, Flat: View>(in shape: S, tint: Color? = nil, interactive: Bool = true,
                                              @ViewBuilder flat: @escaping () -> Flat) -> some View {
        modifier(BCDGlassSurface(shape: shape, tint: tint, interactive: interactive, arcadeOnly: true, flat: flat))
    }

    @ViewBuilder func bcdArcadeGlassGroup() -> some View {
        if #available(iOS 26.0, *), BCDInterfaceDesign.isEdition {
            GlassEffectContainer(spacing: 0) { self }
        } else { self }
    }
}

/// Ink and stock for the Arcade library. Independently presented game controls use the session palette.
enum BCDEdition {
    static let controlRadius: CGFloat = 18
    static var controlShape: RoundedRectangle { RoundedRectangle(cornerRadius: controlRadius, style: .continuous) }
    private static var profile: BCDThemeProfile { BCDThemeStore.shared.displayed }
    static var paper: Color { profile.rgb("ground").color }
    static var paperTint: Color { profile.arcadeBackdropTint.color }
    static var ink: Color { profile.rgb("text").color }
    static var secondaryInk: Color { profile.rgb("textSoft").color }
    static var rule: Color { profile.rgb("stroke").color }
    private static var usesArcadeInk: Bool { profile.id == BCDThemeProfile.edition.id && BCDInterfaceDesign.shared.dark }
    static var blue: Color { profile.rgb(usesArcadeInk ? "accentSoft" : "accent").color }
    static var onBlue: Color { profile.rgb(usesArcadeInk ? "ground" : "onAccent").color }
    static var rail: Color { BCDThemeStore.shared.railColor.color }
    static var onRail: Color { BCDThemeStore.shared.railInk.color }
    static var printGround: Color {
        colorScheme == .dark ? Color(red: 0.12, green: 0.16, blue: 0.27) : Color(red: 0.84, green: 0.88, blue: 0.98)
    }
    static var onSidebarSelection: Color {
        let fill = profile.rgb("accentSoft")
        let white = BCDThemeRGB(red: 1, green: 1, blue: 1), black = BCDThemeRGB(red: 0, green: 0, blue: 0)
        return fill.contrast(with: white) >= fill.contrast(with: black) ? .white : .black
    }
    static var orange: Color { Color(red: 1, green: 0.34, blue: 0.12) }
    static var colorScheme: ColorScheme { BCDThemeStore.shared.isDark ? .dark : .light }
    static func display(_ size: CGFloat) -> Font { .system(size: size, weight: .black).width(.condensed) }
    static func caption(_ size: CGFloat = 11) -> Font { .system(size: size, weight: .semibold, design: .monospaced) }
}

/// Measure whole controls before assigning a row. Compact toolbars wrap without clipping.
struct BCDArcadeFlow: Layout {
    var wrap = true
    var trailing = false
    var gap: CGFloat = 6
    var rowGap: CGFloat = 4

    private struct Row {
        var items: [Int] = []
        var width: CGFloat = 0
        var height: CGFloat = 0
        mutating func append(_ index: Int, size: CGSize, gap: CGFloat) {
            width += (items.isEmpty ? 0 : gap) + size.width
            height = max(height, size.height)
            items.append(index)
        }
    }
    private func measure(_ subviews: Subviews, width: CGFloat?) -> (CGSize, [CGRect]) {
        let limit = width ?? .infinity
        let sizes = subviews.map {
            let ideal = $0.sizeThatFits(.unspecified)
            return ideal.width <= limit ? ideal : $0.sizeThatFits(ProposedViewSize(width: limit, height: nil))
        }
        let visible = sizes.indices.filter { sizes[$0].width > 0 && sizes[$0].height > 0 }
        var rows = [Row()]
        for i in visible {
            let last = rows.count - 1
            if wrap && !rows[last].items.isEmpty && rows[last].width + gap + sizes[i].width > limit {
                rows.append(Row())
            }
            rows[rows.count - 1].append(i, size: sizes[i], gap: gap)
        }
        let used = rows.map(\.width).max() ?? 0
        let actual = trailing && limit.isFinite ? limit : used
        var frames = Array(repeating: CGRect.zero, count: sizes.count)
        var y: CGFloat = 0
        for row in rows {
            var x = trailing ? max(0, actual - row.width) : 0
            for i in row.items {
                let size = sizes[i]
                frames[i] = CGRect(x: x, y: y + (row.height - size.height) / 2, width: size.width, height: size.height)
                x += size.width + gap
            }
            y += row.height + rowGap
        }
        return (CGSize(width: actual, height: max(0, y - rowGap)), frames)
    }
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        measure(subviews, width: proposal.width).0
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for (view, frame) in zip(subviews, measure(subviews, width: bounds.width).1) {
            view.place(at: CGPoint(x: bounds.minX + frame.minX, y: bounds.minY + frame.minY),
                       anchor: .topLeading, proposal: ProposedViewSize(frame.size))
        }
    }
}

/// A reading surface under artwork and text. Its gradient stays inside each visible
/// card, so a large lazy library does not need a single library-sized blur layer.
struct BCDArcadeReadingSurface: View {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let shape = BCDEdition.controlShape
        if #available(iOS 26, *), !reduceTransparency, contrast != .increased {
            shape.fill(.thinMaterial)
                .overlay(shape.fill(LinearGradient(colors: [
                    BCDStyle.surfaceRaised.opacity(0.88), BCDStyle.surface.opacity(0.66),
                    BCDEdition.blue.opacity(0.09)
                ], startPoint: .topLeading, endPoint: .bottomTrailing)))
                .overlay(shape.strokeBorder(BCDEdition.rule.opacity(0.55)))
        } else {
            shape.fill(BCDStyle.surfaceRaised).overlay(shape.strokeBorder(BCDEdition.rule))
        }
    }
}

struct BCDEditionPrint: View {
    let index: Int
    private static let prints = ["BCDSleeveOrbit", "BCDSleeveHare", "BCDSleevePeak", "BCDSleeveHelix"]

    var body: some View {
        Color.clear.overlay {
            Image(Self.prints[index % Self.prints.count]).resizable().scaledToFill()
        }.clipped().accessibilityHidden(true)
    }
}

struct BCDEditionCover: View {
    let game: BCDGame
    var body: some View {
        BCDArtImage(urls: game.coverArt + game.headerArt, shape: 2.0 / 3.0) {
            // Stable across launches; a newly added local game gets a jacket before it has any art.
            BCDEditionPrint(index: Int(game.id.utf8.reduce(UInt32(2166136261)) { ($0 ^ UInt32($1)) &* 16777619 } % 4))
        }
        .clipped().accessibilityHidden(true)
    }
}


/// Shared semantic palette. The historical color names remain as aliases so every BCD
/// screen follows the selected profile, including panels hosted in their own windows.
enum BCDStyle {
    static var ground: Color { BCDThemeStore.shared.color("ground") }
    static var groundTop: Color { BCDThemeStore.shared.color("groundTop") }
    static var surface: Color { BCDThemeStore.shared.color("surface") }
    static var surfaceRaised: Color { BCDThemeStore.shared.color("surfaceRaised") }
    static var stroke: Color { BCDThemeStore.shared.color("stroke") }
    static var text: Color { BCDThemeStore.shared.color("text") }
    static var textSoft: Color { BCDThemeStore.shared.color("textSoft") }
    static var violet: Color { BCDThemeStore.shared.color("accent") }
    static var fuchsia: Color { BCDThemeStore.shared.color("accentSecondary") }
    static var lavender: Color { BCDThemeStore.shared.color("accentSoft") }
    static var mint: Color { BCDThemeStore.shared.color("success") }
    static var alert: Color { BCDThemeStore.shared.color("danger") }
    static var amber: Color { BCDThemeStore.shared.color("warning") }
    static var panel: Color { BCDThemeStore.shared.color("panel") }
    static var onAccent: Color { BCDThemeStore.shared.color("onAccent") }
    static var highlight: Color { violet }
    static var onHighlight: Color { onAccent }

    static var glow: LinearGradient { LinearGradient(colors: [violet, fuchsia], startPoint: .leading, endPoint: .trailing) }
    static var backdrop: LinearGradient { LinearGradient(colors: [groundTop, ground, ground], startPoint: .top, endPoint: .bottom) }

    static func title(_ size: CGFloat = 32) -> Font {
        BCDInterfaceDesign.isEdition ? .system(size: size, weight: .black).width(.condensed) : .system(size: size, weight: .heavy, design: .rounded)
    }
    static func heading(_ size: CGFloat = 19) -> Font {
        BCDInterfaceDesign.isEdition ? .system(size: size, weight: .bold) : .system(size: size, weight: .bold, design: .rounded)
    }
    static func body(_ size: CGFloat = 16) -> Font {
        .system(size: size, weight: .regular, design: BCDInterfaceDesign.isEdition || BCDDuoFeatures.active ? .default : .rounded)
    }
    static func label(_ size: CGFloat = 15) -> Font {
        .system(size: size, weight: .semibold, design: BCDInterfaceDesign.isEdition || BCDDuoFeatures.active ? .default : .rounded)
    }
}

/// The full-screen ground behind BCD's own screens, with the logo's glow at the top.
struct BCDBackdrop: View {
    var body: some View {
        // The light is an overlay, so it never sizes the backdrop: a fixed 420-point light
        // in the layout made screens shorter than that (a phone on its side) taller than the
        // screen, pushing their top and bottom bars off it.
        BCDStyle.backdrop
            .overlay(alignment: .top) {
                if !BCDInterfaceDesign.isEdition {
                    RadialGradient(colors: [BCDStyle.violet.opacity(0.35), .clear], center: .top, startRadius: 0, endRadius: 420)
                    .frame(height: 420)
                }
            }
            .clipped()
            .ignoresSafeArea()
    }
}

/// The Arcade Playroom and Library share the same static, opaque page background.
struct BCDArcadePageBackdrop: View {
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        Group {
            if contrast == .increased {
                BCDEdition.paper
            } else {
                LinearGradient(stops: [
                    .init(color: BCDEdition.paperTint, location: 0),
                    .init(color: BCDEdition.paper, location: 0.85)
                ], startPoint: .topLeading, endPoint: .bottomTrailing)
            }
        }
        .ignoresSafeArea()
    }
}

/// The BCD logo (the app icon's artwork, 256 px: enough for 84 pt at 3x) with the platform's corner and a soft glow.
struct BCDLogoMark: View {
    var size: CGFloat = 76
    var body: some View {
        Image("BCDLogo")
            .resizable()
            .interpolation(.high)
            .frame(width: size, height: size)
            .clipShape(RoundedRectangle(cornerRadius: size * 0.2237, style: .continuous))
            .shadow(color: BCDStyle.fuchsia.opacity(0.45), radius: size * 0.25)
            .accessibilityLabel("BCD")
    }
}

/// The main action: a glowing violet-to-fuchsia capsule.
struct BCDPrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    @ViewBuilder func makeBody(configuration: Configuration) -> some View {
        if BCDDuoFeatures.active {
        configuration.label
            .font(BCDStyle.label(17))
            .foregroundStyle(BCDInterfaceDesign.isEdition ? BCDStyle.onAccent : .white)
            .frame(maxWidth: .infinity, minHeight: 54)
            .bcdGlass(in: Capsule(), tint: BCDStyle.violet, interactive: true)
            .opacity(enabled ? 1 : 0.45)
        } else if BCDInterfaceDesign.isEdition {
            configuration.label
                .font(BCDStyle.label(17)).foregroundStyle(BCDStyle.onHighlight)
                .frame(maxWidth: .infinity, minHeight: 54)
                .background(BCDStyle.highlight, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .opacity(!enabled ? 0.45 : configuration.isPressed ? 0.8 : 1)
        } else {
        configuration.label
            .font(BCDStyle.label(17))
            .foregroundStyle(BCDStyle.onAccent)
            .frame(maxWidth: .infinity, minHeight: 54)
            .background(BCDStyle.glow, in: Capsule())
            .shadow(color: BCDStyle.fuchsia.opacity(configuration.isPressed ? 0.15 : 0.35), radius: 14, y: 4)
            .opacity(enabled ? 1 : 0.45)
            .scaleEffect(configuration.isPressed ? 0.98 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
        }
    }
}

/// A quiet second choice: lavender text, full width so it is easy to reach.
struct BCDSecondaryButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(BCDStyle.label(16))
            .foregroundStyle(BCDStyle.lavender.opacity(configuration.isPressed ? 0.6 : 1))
            .frame(maxWidth: .infinity, minHeight: 46)
            .contentShape(Rectangle())
    }
}

/// An outlined alternative to the primary action.
struct BCDOutlineButtonStyle: ButtonStyle {
    @ViewBuilder func makeBody(configuration: Configuration) -> some View {
        if BCDDuoFeatures.active {
        configuration.label
            .font(BCDStyle.label(16))
            .foregroundStyle(BCDStyle.text)
            .frame(maxWidth: .infinity, minHeight: 50)
            .bcdGlass(in: Capsule(), interactive: true)
        } else if BCDInterfaceDesign.isEdition {
            configuration.label
                .font(BCDStyle.label(16)).foregroundStyle(BCDStyle.text)
                .frame(maxWidth: .infinity, minHeight: 50)
                .background(BCDStyle.surfaceRaised, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(BCDStyle.stroke))
                .opacity(configuration.isPressed ? 0.8 : 1)
        } else {
        configuration.label
            .font(BCDStyle.label(16))
            .foregroundStyle(BCDStyle.text)
            .frame(maxWidth: .infinity, minHeight: 50)
            .background(BCDStyle.surface.opacity(configuration.isPressed ? 0.6 : 1), in: Capsule())
            .overlay(Capsule().strokeBorder(BCDStyle.glow, lineWidth: 1.5))
        }
    }
}

extension View {
    /// A BCD card: raised surface, hairline border, rounded corners.
    func bcdCard(padding: CGFloat = 16) -> some View {
        let shape = RoundedRectangle(cornerRadius: BCDInterfaceDesign.isEdition ? 12 : 20, style: .continuous)
        return self.padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(BCDStyle.surface, in: shape)
            .overlay(shape.strokeBorder(BCDStyle.stroke, lineWidth: 1))
    }
}
