// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Portions copyright 2026 sky9662: multiselect and alignment guides in the touch-control editor, from thebcd69/bcd-games pull request #69
// Portions copyright 2026 creeper4004: colour profiles and Settings > Appearance, from thebcd69/bcd-games pull request #27; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.

import SwiftUI
import UIKit

// BCD's on-screen touch controls over a running game (docs/BCD-UI-ARCHITECTURE.md).
//
// Drawn to cost the game nothing: plain fills and strokes with their opacity in the colour (no
// blur, no shadow, no material, no group opacity), and nothing moves unless a finger does. A
// press only changes colour; a stick's knob follows the thumb. No animation at all: SwiftUI
// animations over a running game have crashed the app before.
//
// Touches: a controller control (A, LS, LT, ...) hands its touches to the touch gamepad's own
// surface (BCDTouchInput.padSurface), the same one the game always got its input through. Every
// other control has a BCDTouchKeySurface: one finger, from touch-down to lift, through
// BCDTouchPress (BCDTouchCore.swift). Both cover exactly the area they always covered. A control
// the player gave a shape of its own (BCD's editor, Look) is drawn, and takes touches, in that
// shape, and the player's words on a control are drawn as large as they fit (BCDTouchTextFit).

// MARK: - Where touches and edits go

@MainActor protocol BCDTouchInput: AnyObject {
    /// An event for the game.
    func send(_ event: BCDTouchEvent)
    /// The surface that turns touches on a controller control into player 1's input. It fills
    /// the control's frame; `changed` reports the thumb's deflection (x right, y down, within
    /// the unit circle) and whether the control is held.
    func padSurface(control: UUID, name: String, changed: @escaping (CGSize, Bool) -> Void) -> AnyView
    /// madeira-bcd (Porthole port, item 9): the same for a floating stick. The surface fills the stick's zone; `diameter` is the stick's,
    /// and `landed` says where its ring is drawn while a thumb is on it (from the zone's centre; nil at rest).
    func floatingPadSurface(control: UUID, name: String, diameter: CGFloat, changed: @escaping (CGSize, Bool) -> Void,
                            landed: @escaping (CGSize?) -> Void) -> AnyView
}

extension BCDTouchInput {
    /// madeira-bcd (build 666, issue #45): a controller button that holds from one press to the next (BCDTouchItem.holds);
    /// a stand-in without the engine (the preview) gives the ordinary surface.
    func padSurface(control: UUID, name: String, latches: Bool, changed: @escaping (CGSize, Bool) -> Void) -> AnyView {
        padSurface(control: control, name: name, changed: changed)
    }

    /// A stand-in without the engine (the preview): the stick's own surface over the zone.
    func floatingPadSurface(control: UUID, name: String, diameter: CGFloat, changed: @escaping (CGSize, Bool) -> Void,
                            landed: @escaping (CGSize?) -> Void) -> AnyView {
        padSurface(control: control, name: name, changed: changed)
    }

    /// build 1006 (Discord #ideas #1): floating stick surface with optional Roblox-style center follow.
    func floatingPadSurface(control: UUID, name: String, diameter: CGFloat, follow: Bool,
                            changed: @escaping (CGSize, Bool) -> Void, landed: @escaping (CGSize?) -> Void) -> AnyView {
        floatingPadSurface(control: control, name: name, diameter: diameter, changed: changed, landed: landed)
    }
}

/// The editor's hands on the layout.
@MainActor protocol BCDTouchArranging: AnyObject {
    func select(_ id: UUID?)
    func selectMany(_ ids: Set<UUID>)
    func beginDrag(_ id: UUID)
    func drag(_ id: UUID, delta: CGSize, screen: CGSize)
    func endDrag(_ id: UUID, moved: Bool)
    func move(_ id: UUID, x: Double, y: Double)
}

extension BCDTouchArranging {
    /// Keeps third-party and preview adapters compatible with single selection.
    func selectMany(_ ids: Set<UUID>) { select(ids.count == 1 ? ids.first : nil) }
    func beginDrag(_ id: UUID) { select(id) }
    func drag(_ id: UUID, delta: CGSize, screen: CGSize) {}
    func endDrag(_ id: UUID, moved: Bool) { if !moved { select(id) } }
}

// MARK: - Colours

/// BCD's palette for drawing over a game: the night-violet ground, kept see-through, with the
/// logo's violet-to-fuchsia light for a pressed control.
enum BCDTouchPalette {
    static var fill: Color { BCDStyle.ground }
    /// The player's colour for the rims and labels (BCDTouchFeel.tint, set from the in-game menu), else BCD's own.
    static var rim: Color { BCDTouchFeel.tint.map { Color(red: $0.r, green: $0.g, blue: $0.b) } ?? BCDStyle.lavender }
    static var label: Color { BCDTouchFeel.tint.map { Color(red: $0.r, green: $0.g, blue: $0.b) } ?? BCDStyle.text }
    static var selected: Color { BCDStyle.fuchsia }
    static func pressed(_ opacity: Double) -> LinearGradient {
        LinearGradient(colors: [BCDStyle.violet.opacity(0.92 * opacity), BCDStyle.fuchsia.opacity(0.92 * opacity)],
                       startPoint: .topLeading, endPoint: .bottomTrailing)
    }
    /// The four face buttons keep their colours, so a layout reads at a glance.
    static func face(_ name: String?) -> Color? {
        switch name {
        case "A": return BCDStyle.mint
        case "B": return BCDStyle.alert
        case "X": return Color(red: 0.376, green: 0.647, blue: 0.980)   // #60A5FA
        case "Y": return Color(red: 0.984, green: 0.749, blue: 0.141)   // #FBBF24
        default: return nil
        }
    }
}

// MARK: - The layer

/// Every control of the layout, at its place on the screen.
struct BCDTouchLayer: View {
    let items: [BCDTouchItem]
    let screen: CGSize
    /// The whole layout's size (the game's Control size).
    var layoutScale = 1.0
    /// Baked into each control's colours (a game's Control opacity); 1 while editing.
    var opacity = 1.0
    var editing = false
    var selected: UUID? = nil
    var selectedIDs: Set<UUID> = []
    var alignmentX: CGFloat? = nil
    var alignmentY: CGFloat? = nil
    let input: BCDTouchInput
    var arranging: BCDTouchArranging? = nil
    /// How the controls look (round 604, BCDTouchLook.swift); BCD's own unless the player chose another.
    var look = BCDTouchLook()
    /// madeira-bcd (Porthole port, item 9): floating sticks (BCDTouchFeel.floatingSticks, the in-game menu's touch settings; off by default).
    var floatingSticks = false
    @State private var marquee: CGRect?

    private func controlFrame(_ item: BCDTouchItem) -> CGRect {
        let diameter = BCDTouchGeometry.diameter(scale: item.scale, layoutScale: layoutScale)
        let size = BCDTouchGeometry.size(item.shape, diameter: diameter)
        return CGRect(x: CGFloat(item.x) * screen.width - size.width / 2,
                      y: CGFloat(item.y) * screen.height - size.height / 2,
                      width: size.width, height: size.height)
    }

    private var emptySpaceSelection: some Gesture {
        DragGesture(minimumDistance: 0)
            .onChanged { value in
                guard editing else { return }
                let a = value.startLocation, b = value.location
                guard hypot(b.x - a.x, b.y - a.y) > 5 else { return }
                marquee = CGRect(x: min(a.x, b.x), y: min(a.y, b.y),
                                 width: abs(b.x - a.x), height: abs(b.y - a.y))
            }
            .onEnded { _ in
                guard editing, let arranging else { marquee = nil; return }
                if let rect = marquee {
                    arranging.selectMany(Set(items.filter { controlFrame($0).intersects(rect) }.map(\.id)))
                } else { arranging.select(nil) }
                marquee = nil
            }
    }

    var body: some View {
        ZStack(alignment: .topLeading) {
            if editing, let arranging {
                // Drag from empty canvas to marquee-select, tap empty space to deselect.
                Color.clear
                    .contentShape(Rectangle())
                    .gesture(emptySpaceSelection)
            }
            if floatingSticks && !editing {
                // The controller sticks first, under every other control: a control in a stick's zone keeps its own touches.
                ForEach(items.filter { $0.action.isControllerStick || $0.ownZone != nil }) { item in
                    BCDTouchFloatingStick(item: item, screen: screen, layoutScale: layoutScale, opacity: opacity, input: input, look: look)
                        .equatable()
                }
                ForEach(items.filter { !$0.action.isControllerStick }.filter { $0.ownZone == nil }) { item in
                    BCDTouchControl(item: item, screen: screen, layoutScale: layoutScale, opacity: opacity,
                                    editing: editing, selected: false, input: input, arranging: arranging, look: look)
                        .equatable()
                }
            } else if !editing && items.contains(where: { $0.ownZone != nil }) {
                ForEach(items.filter { $0.ownZone != nil }) { item in
                    BCDTouchFloatingStick(item: item, screen: screen, layoutScale: layoutScale, opacity: opacity, input: input, look: look)
                        .equatable()
                }
                ForEach(items.filter { $0.ownZone == nil }) { item in
                    BCDTouchControl(item: item, screen: screen, layoutScale: layoutScale, opacity: opacity,
                                    editing: editing, selected: false, input: input, arranging: arranging, look: look)
                        .equatable()
                }
            } else {
                if editing {
                    ForEach(items.filter { $0.ownZone != nil }) { item in
                        if let z = item.ownZone {
                            let home = CGPoint(x: CGFloat(item.x) * screen.width, y: CGFloat(item.y) * screen.height)
                            let rect = BCDFloatingStick.customZone(center: home, w: CGFloat(z.w), h: CGFloat(z.h),
                                                                   ox: CGFloat(z.ox), oy: CGFloat(z.oy), screen: screen)
                            let isSel = selected == item.id || selectedIDs.contains(item.id)
                            RoundedRectangle(cornerRadius: 16, style: .continuous)
                                .fill((isSel ? BCDTouchPalette.selected : BCDTouchPalette.rim).opacity(isSel ? 0.10 : 0.05))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 16, style: .continuous)
                                        .stroke((isSel ? BCDTouchPalette.selected : BCDTouchPalette.rim).opacity(isSel ? 0.85 : 0.45),
                                                style: StrokeStyle(lineWidth: isSel ? 1.5 : 1, dash: [6, 4]))
                                )
                                .frame(width: rect.width, height: rect.height)
                                .position(x: rect.midX, y: rect.midY)
                                .allowsHitTesting(false)
                        }
                    }
                }
                ForEach(items) { item in
                    BCDTouchControl(item: item, screen: screen, layoutScale: layoutScale, opacity: opacity,
                                    editing: editing, selected: editing && (selected == item.id || selectedIDs.contains(item.id)),
                                    input: input, arranging: arranging, look: look)
                        .equatable()
                }
            }
            if editing, let x = alignmentX {
                Rectangle().fill(BCDTouchPalette.selected.opacity(0.7))
                    .frame(width: 1, height: screen.height)
                    .position(x: x, y: screen.height / 2)
                    .allowsHitTesting(false)
            }
            if editing, let y = alignmentY {
                Rectangle().fill(BCDTouchPalette.selected.opacity(0.7))
                    .frame(width: screen.width, height: 1)
                    .position(x: screen.width / 2, y: y)
                    .allowsHitTesting(false)
            }
            if editing, let rect = marquee {
                Rectangle()
                    .fill(BCDTouchPalette.selected.opacity(0.1))
                    .overlay(Rectangle().stroke(BCDTouchPalette.selected.opacity(0.9), lineWidth: 1))
                    .frame(width: rect.width, height: rect.height)
                    .position(x: rect.midX, y: rect.midY)
                    .allowsHitTesting(false)
            }
        }
        .frame(width: screen.width, height: screen.height, alignment: .topLeading)
        .onChange(of: editing) { _, isEditing in if !isEditing { marquee = nil } }
        .transaction { $0.animation = nil }
    }
}

/// One control: its face, and either its touch surface (play) or the editor's drag (editing).
struct BCDTouchControl: View, Equatable {
    let item: BCDTouchItem
    let screen: CGSize
    let layoutScale: Double
    let opacity: Double
    let editing: Bool
    let selected: Bool
    let input: BCDTouchInput
    let arranging: BCDTouchArranging?
    let look: BCDTouchLook

    @State private var down = false
    @State private var direction = -1
    @State private var vector = CGSize.zero
    @State private var dragStarted = false
    @State private var dragMoved = false

    nonisolated static func == (a: BCDTouchControl, b: BCDTouchControl) -> Bool {
        a.item == b.item && a.screen == b.screen && a.layoutScale == b.layoutScale && a.opacity == b.opacity
            && a.editing == b.editing && a.selected == b.selected && a.input === b.input && a.arranging === b.arranging && a.look == b.look
    }

    private var diameter: CGFloat { CGFloat(BCDTouchGeometry.diameter(scale: item.scale, layoutScale: layoutScale)) }
    /// The player's own shape when it has one (BCD's editor, Look), else its action's.
    private var size: CGSize { BCDTouchGeometry.size(item.shape, diameter: Double(diameter)) }

    var body: some View {
        BCDTouchFace(action: item.action, diameter: diameter, down: down, direction: direction, vector: vector,
                     opacity: opacity, selected: selected, custom: item.customShape, words: item.words)
            .environment(\.bcdTouchLook, look)
            .frame(width: size.width, height: size.height)
            .overlay { if !editing { surface } }
            .position(x: CGFloat(item.x) * screen.width, y: CGFloat(item.y) * screen.height)
            .gesture(editDrag, including: editing ? .all : .subviews)
            .onChange(of: editing) { _, _ in rest() }
            .onChange(of: screen) { old, new in if old != new { rest() } }
            .onChange(of: item.action) { _, _ in rest() }
            .onDisappear { rest() }
            .accessibilityElement()
            .accessibilityLabel(item.words.map { $0 + ", " + BCDTouchNames.title(item.action) } ?? BCDTouchNames.title(item.action))
    }

    @ViewBuilder private var surface: some View {
        if let name = item.action.padName {
            input.padSurface(control: item.id, name: name, latches: item.holds) { deflection, held in
                vector = deflection
                down = held
            }
        } else {
            BCDTouchKeySurface(action: item.action, diameter: Double(diameter), own: item.ownShape, input: input,
                               latches: item.holds) { held, toward in
                down = held
                direction = toward
            }
        }
    }

    private func rest() {
        down = false
        direction = -1
        vector = .zero
    }

    /// A tap selects only this control. Dragging a member keeps its group selected.
    private var editDrag: some Gesture {
        DragGesture(minimumDistance: 0)
            .onChanged { value in
                guard editing, let arranging else { return }
                if !dragStarted {
                    dragStarted = true
                    arranging.beginDrag(item.id)
                }
                if item.locked { return }  // A locked control cannot move its group.
                guard hypot(value.translation.width, value.translation.height) > 4 else { return }
                dragMoved = true
                arranging.drag(item.id, delta: value.translation, screen: screen)
            }
            .onEnded { _ in
                if editing { arranging?.endDrag(item.id, moved: dragMoved) }
                dragStarted = false
                dragMoved = false
            }
    }
}

/// madeira-bcd (Porthole port, item 9): a controller stick that floats. Its surface covers the stick's zone (BCDFloatingStick.zone), under
/// every other control; its ring is drawn at its place and, while a thumb is on it, where the thumb landed. Only while the sticks float and
/// nothing is being edited (BCDTouchLayer).
struct BCDTouchFloatingStick: View, Equatable {
    let item: BCDTouchItem
    let screen: CGSize
    let layoutScale: Double
    let opacity: Double
    let input: BCDTouchInput
    let look: BCDTouchLook

    @State private var down = false
    @State private var direction = -1
    @State private var vector = CGSize.zero
    @State private var landed: CGSize?

    nonisolated static func == (a: BCDTouchFloatingStick, b: BCDTouchFloatingStick) -> Bool {
        // The input is the layer's one object for the session (BCDTouchLive.shared), so it is not compared.
        a.item == b.item && a.screen == b.screen && a.layoutScale == b.layoutScale && a.opacity == b.opacity && a.look == b.look
    }

    private var diameter: CGFloat { CGFloat(BCDTouchGeometry.diameter(scale: item.scale, layoutScale: layoutScale)) }

    var body: some View {
        let size = BCDTouchGeometry.size(item.shape, diameter: Double(diameter))
        let home = CGPoint(x: CGFloat(item.x) * screen.width, y: CGFloat(item.y) * screen.height)
        let custom = item.ownZone
        let zone: CGRect = if let z = custom {
            BCDFloatingStick.customZone(center: home, w: CGFloat(z.w), h: CGFloat(z.h),
                                        ox: CGFloat(z.ox), oy: CGFloat(z.oy), screen: screen)
        } else {
            BCDFloatingStick.zone(of: CGRect(x: home.x - size.width / 2, y: home.y - size.height / 2, width: size.width, height: size.height))
        }
        let follow = custom?.follow == true
        let hideIdle = custom?.hideIdle == true
        let faceCenter = landed.map { CGPoint(x: zone.midX + $0.width, y: zone.midY + $0.height) } ?? home
        ZStack(alignment: .topLeading) {
            if let name = item.action.padName {
                input.floatingPadSurface(control: item.id, name: name, diameter: diameter, follow: follow, changed: { deflection, held in
                    vector = deflection
                    down = held
                }, landed: { landed = $0 })
                .frame(width: zone.width, height: zone.height)
                .position(x: zone.midX, y: zone.midY)
            } else if item.action.keyStick != nil {
                BCDTouchKeySurface(action: item.action, diameter: Double(diameter), own: nil, input: input,
                                   latches: false, floatDiameter: diameter, floatFollow: follow,
                                   landed: { landed = $0 }) { held, toward in
                    down = held
                    direction = toward
                }
                .frame(width: zone.width, height: zone.height)
                .position(x: zone.midX, y: zone.midY)
            }
            BCDTouchFace(action: item.action, diameter: diameter, down: down, direction: direction, vector: vector,
                         opacity: (hideIdle && !down) ? 0 : opacity)
                .environment(\.bcdTouchLook, look)
                .frame(width: size.width, height: size.height)
                .position(x: faceCenter.x, y: faceCenter.y)
                .allowsHitTesting(false)
        }
        .onChange(of: screen) { _, _ in rest() }
        .onDisappear { rest() }
        .accessibilityElement()
        .accessibilityLabel(BCDTouchNames.title(item.action))
    }

    private func rest() {
        down = false
        direction = -1
        vector = .zero
        landed = nil
    }
}

// MARK: - The face

/// How a control looks: a see-through night-violet face with a lavender rim and its label;
/// pressed, it fills with the logo's light. Sticks are a ring with a knob that follows the thumb.
struct BCDTouchFace: View {
    let action: BCDTouchAction
    let diameter: CGFloat
    var down = false
    /// A key stick's direction (-1 centred, else 0 up and on clockwise).
    var direction = -1
    /// A controller stick's deflection (x right, y down, unit circle).
    var vector = CGSize.zero
    var opacity = 1.0
    /// Selected in the editor: a fuchsia ring around it.
    var selected = false
    /// The player's own shape (BCD's editor, Look); nil: the action's. A stick stays a ring.
    var custom: BCDTouchCustomShape? = nil
    /// The player's own words in place of the label (BCDTouchText.clean); nil: the label. Not on a stick.
    var words: String? = nil
    @Environment(\.bcdTouchLook) var look

    private var paint: BCDTouchPaint { BCDTouchPaint(look: look) }
    private var shape: BCDTouchShape { action.shape(custom: custom) }
    private var size: CGSize { BCDTouchGeometry.size(shape, diameter: Double(diameter)) }

    var body: some View {
        Group {
            if action.isStick { stick } else { button }
        }
        .frame(width: size.width, height: size.height)
        .overlay {
            if selected {
                outline.stroke(BCDTouchPalette.selected, lineWidth: 2.5).padding(-5)
            }
        }
    }

    private var outline: AnyShape {
        switch shape {
        case .wide: return AnyShape(RoundedRectangle(cornerRadius: size.height * 0.32, style: .continuous))
        case .pill: return AnyShape(Capsule())
        case .round, .small: return AnyShape(Circle())
        case .square, .rectangle:
            return AnyShape(RoundedRectangle(cornerRadius: CGFloat(BCDTouchGeometry.cornerRadius(shape, size: size)), style: .continuous))
        }
    }

    private var tint: Color? { paint.tint(pad: action.padName) }
    private var rimWidth: CGFloat { max(1.2, diameter * 0.024) * (down ? paint.pressedRimFactor : 1) }

    // MARK: Buttons

    private var button: some View {
        ZStack {
            if down {
                outline.fill(paint.pressedFill(opacity))
            } else {
                outline.fill(paint.fill.opacity(paint.fillStrength * opacity))
            }
            outline.stroke(rimColor, lineWidth: rimWidth)
            label
        }
    }

    private var rimColor: Color {
        if down { return paint.pressedRim.opacity(0.95 * opacity) }
        if let tint { return tint.opacity(0.8 * opacity) }
        if action == .none { return paint.rim.opacity(0.3 * opacity) }
        return paint.rim.opacity(0.6 * opacity)
    }

    private var labelColor: Color {
        if down { return paint.pressedLabel.opacity(opacity) }
        if let tint, paint.tintsLabels { return tint.opacity(opacity) }
        if action == .none { return paint.label.opacity(0.45 * opacity) }
        return paint.label.opacity(0.94 * opacity)
    }

    /// Type sized to the control: a letter fills more of a button than a word does.
    private func text(_ s: String, box: CGFloat) -> some View {
        let scale: CGFloat = s.count <= 1 ? 0.44 : s.count == 2 ? 0.36 : s.count == 3 ? 0.29 : s.count == 4 ? 0.24 : 0.2
        return Text(s)
            .font(.system(size: max(9, box * scale), weight: .bold, design: .rounded))
            .lineLimit(1)
            .minimumScaleFactor(0.5)
            .foregroundStyle(labelColor)
            .padding(.horizontal, box * 0.08)
    }

    private func symbol(_ name: String, _ fraction: CGFloat) -> some View {
        Image(systemName: name)
            .font(.system(size: max(9, min(size.width, size.height) * fraction), weight: .bold))
            .foregroundStyle(labelColor)
    }

    /// The player's words, as large as they fit inside the outline (BCDTouchTextFit), in the label's colour. Words too
    /// long for the control even at the smallest type end in "…".
    private func ownWords(_ words: String) -> some View {
        let fit = BCDTouchTextFit.fit(words, in: shape, frame: size, measure: BCDTouchTextMeasure.unit)
        let box = BCDTouchTextFit.box(fit, in: shape, frame: size)
        return Text(fit.lines.joined(separator: "\n"))
            .font(.system(size: CGFloat(fit.size), weight: .bold, design: .rounded))
            .lineLimit(fit.lines.count)
            .multilineTextAlignment(.center)
            .minimumScaleFactor(fit.whole ? 0.8 : 1)
            .foregroundStyle(labelColor)
            .frame(width: box.width, height: box.height)
    }

    @ViewBuilder private var label: some View {
        let box = min(size.width, size.height)
        if let words, !action.isStick {
            ownWords(words)
        } else {
            standardLabel(box: box)
        }
    }

    /// What a control of this action always showed.
    @ViewBuilder private func standardLabel(box: CGFloat) -> some View {
        switch action {
        case .none:
            text("–", box: box)
        case .key(let vk):
            text(BCDTouchNames.keyLabel(vk), box: box)
        case .mouseLeft, .mouseRight, .mouseMiddle:
            BCDMouseGlyph(button: action == .mouseRight ? .right : (action == .mouseMiddle ? .middle : .left), color: labelColor)
                .frame(width: box * 0.34, height: box * 0.5)
        case .wheelUp:
            VStack(spacing: 1) {
                Image(systemName: "chevron.up").font(.system(size: max(8, box * 0.22), weight: .bold))
                Image(systemName: "computermouse").font(.system(size: max(9, box * 0.24), weight: .semibold))
            }
            .foregroundStyle(labelColor)
        case .wheelDown:
            VStack(spacing: 1) {
                Image(systemName: "computermouse").font(.system(size: max(9, box * 0.24), weight: .semibold))
                Image(systemName: "chevron.down").font(.system(size: max(8, box * 0.22), weight: .bold))
            }
            .foregroundStyle(labelColor)
        case .keyboard:
            symbol("keyboard", 0.36)
        case .keyStick:
            EmptyView()
        case .pad(let name):
            padLabel(name, box: box)
        }
    }

    /// A controller input's face: its letters or symbol, or the PlayStation symbols of the player's look (BCDTouchLook.swift).
    @ViewBuilder private func padLabel(_ name: String, box: CGFloat) -> some View {
        if let glyph = look.glyph(pad: name) {
            switch glyph {
            case .symbol(let symbolName): symbol(symbolName, 0.36)
            case .text(let words): text(words, box: size.height * 1.05)
            }
        } else {
            switch name {
            case "D↑": symbol("chevron.up", 0.36)
            case "D↓": symbol("chevron.down", 0.36)
            case "D←": symbol("chevron.left", 0.36)
            case "D→": symbol("chevron.right", 0.36)
            case "Menu": symbol("line.3.horizontal", 0.5)
            case "View": symbol("rectangle.on.rectangle", 0.46)
            case "LB", "RB", "LT", "RT": text(name, box: size.height * 1.05)
            default: text(name, box: box)
            }
        }
    }

    // MARK: Sticks

    private var stick: some View {
        let knob = diameter * 0.44
        let travel = diameter * 0.28
        return ZStack {
            Circle().fill(paint.fill.opacity(paint.stickFillStrength * opacity))
            Circle().stroke(down ? paint.pressedRim.opacity(0.9 * opacity) : paint.rim.opacity(0.55 * opacity),
                            lineWidth: rimWidth)
            // The gate the knob travels in.
            Circle().stroke(paint.rim.opacity(0.18 * opacity), lineWidth: 1)
                .frame(width: diameter * 0.74, height: diameter * 0.74)
            if let stick = action.keyStick { compass(stick) }
            ZStack {
                if down {
                    Circle().fill(paint.knobPressedFill(opacity))
                } else {
                    Circle().fill(paint.rim.opacity(0.4 * opacity))
                }
                Circle().stroke(Color.white.opacity(0.6 * opacity), lineWidth: 1)
                if let name = action.padName {
                    Text(BCDTouchNames.padLabel(name))
                        .font(.system(size: max(8, knob * 0.42), weight: .heavy, design: .rounded))
                        .foregroundStyle(Color.white.opacity(0.95 * opacity))
                }
            }
            .frame(width: knob, height: knob)
            .offset(knobOffset(travel))
        }
    }

    private func knobOffset(_ travel: CGFloat) -> CGSize {
        if action.keyStick != nil {
            guard direction >= 0 else { return .zero }
            let angle = Double(direction) * .pi / 4
            return CGSize(width: travel * CGFloat(sin(angle)), height: -travel * CGFloat(cos(angle)))
        }
        return CGSize(width: vector.width * travel, height: vector.height * travel)
    }

    /// A key stick's four keys around its ring; the held ones light up.
    private func compass(_ stick: BCDKeyStick) -> some View {
        let held = Set(BCDTouchRules.held(direction, stick.keys))
        let r = diameter * 0.37
        let spots: [(Int32, CGSize)] = [
            (stick.keys[0], CGSize(width: 0, height: -r)), (stick.keys[1], CGSize(width: r, height: 0)),
            (stick.keys[2], CGSize(width: 0, height: r)), (stick.keys[3], CGSize(width: -r, height: 0)),
        ]
        return ZStack {
            ForEach(spots, id: \.0) { key, offset in
                Text(BCDTouchNames.keyLabel(key))
                    .font(.system(size: max(7, diameter * 0.14), weight: .heavy, design: .rounded))
                    .foregroundStyle(held.contains(key) ? paint.pressedLabel.opacity(opacity)
                                                        : paint.label.opacity(0.62 * opacity))
                    .offset(offset)
            }
        }
    }
}

/// A mouse with its left or right button filled.
/// build 1006 (Discord #ideas #2): also draws the middle wheel button.
struct BCDMouseGlyph: View {
    enum Button { case left, middle, right }
    let button: Button
    let color: Color
    init(right: Bool, color: Color) { self.button = right ? .right : .left; self.color = color }
    init(button: Button, color: Color) { self.button = button; self.color = color }
    var body: some View {
        GeometryReader { g in
            let w = g.size.width, h = g.size.height, split = h * 0.42
            ZStack {
                RoundedRectangle(cornerRadius: w * 0.5, style: .continuous)
                    .stroke(color, lineWidth: max(1.2, w * 0.1))
                Path { p in
                    p.move(to: CGPoint(x: w / 2, y: 0))
                    p.addLine(to: CGPoint(x: w / 2, y: split))
                    p.move(to: CGPoint(x: 0, y: split))
                    p.addLine(to: CGPoint(x: w, y: split))
                }
                .stroke(color, lineWidth: max(1, w * 0.08))
                if button == .middle {
                    Capsule()
                        .fill(color)
                        .frame(width: max(3, w * 0.24), height: max(5, split * 0.62))
                        .position(x: w / 2, y: split * 0.5)
                } else {
                    Path { p in
                        // The pressed button: the top quarter on its side, inside the outline.
                        let inset = w * 0.12
                        let isRight = button == .right
                        let x0 = isRight ? w / 2 + w * 0.04 : inset, x1 = isRight ? w - inset : w / 2 - w * 0.04
                        p.addRoundedRect(in: CGRect(x: x0, y: inset, width: x1 - x0, height: split - inset * 1.4),
                                         cornerSize: CGSize(width: w * 0.12, height: w * 0.12))
                    }
                    .fill(color)
                }
            }
        }
    }
}

/// The player's words measured in the type a face draws them in (bold, rounded), at a size of 1
/// point: what BCDTouchTextFit sizes them by. Each line is measured once (a face is drawn again on
/// every press); faces are drawn on the main thread only.
enum BCDTouchTextMeasure {
    private static let font: UIFont = {
        let bold = UIFont.systemFont(ofSize: 100, weight: .bold)
        return bold.fontDescriptor.withDesign(.rounded).map { UIFont(descriptor: $0, size: 100) } ?? bold
    }()
    nonisolated(unsafe) private static var known: [String: CGSize] = [:]

    static func unit(_ line: String) -> CGSize {
        if let size = known[line] { return size }
        let width = (line as NSString).size(withAttributes: [.font: font]).width
        let size = CGSize(width: width / 100, height: font.lineHeight / 100)
        if known.count >= 256 { known.removeAll() }
        known[line] = size
        return size
    }
}

// MARK: - The key surface (UIKit)

/// The touch area of a key, mouse, keyboard or key-stick control: the circle the control is
/// drawn in, or the shape the player gave it (`own`, BCDTouchItem.ownShape). It follows the first
/// finger down until that finger lifts (or is cancelled, or the app leaves the foreground, or the
/// control leaves the screen); other fingers on it are held and ignored, so they never reach the
/// game as a mouse.
struct BCDTouchKeySurface: UIViewRepresentable {
    let action: BCDTouchAction
    let diameter: Double
    /// The player's own shape; nil: the circle, as always.
    let own: BCDTouchShape?
    let input: BCDTouchInput
    /// madeira-bcd (build 666, issue #45): it holds from one press to the next (BCDTouchItem.holds).
    var latches = false
    /// build 1006 (Discord #ideas #1): floating key-stick support (WASD / Arrows with dynamic zone).
    var floatDiameter: CGFloat? = nil
    var floatFollow = false
    var landed: ((CGSize?) -> Void)? = nil
    /// Pressed, and a key stick's direction.
    let changed: (Bool, Int) -> Void

    func makeUIView(context: Context) -> BCDTouchKeyView { BCDTouchKeyView() }
    func updateUIView(_ view: BCDTouchKeyView, context: Context) {
        view.configure(action: action, diameter: diameter, own: own, input: input, latches: latches,
                       floatDiameter: floatDiameter, floatFollow: floatFollow, landed: landed, changed: changed)
    }
    static func dismantleUIView(_ view: BCDTouchKeyView, coordinator: ()) { view.finish() }
}

final class BCDTouchKeyView: UIView {
    private var press: BCDTouchPress?
    private weak var input: BCDTouchInput?
    /// The finger this control follows (UIKit reuses touch objects, so it is kept by identity).
    private var finger: ObjectIdentifier?
    private var start = CGPoint.zero
    private var diameter = 64.0
    private var own: BCDTouchShape?
    private var floatDiameter: CGFloat?
    private var floatFollow = false
    private var landed: ((CGSize?) -> Void)?

    init() {
        super.init(frame: .zero)
        isMultipleTouchEnabled = true
        backgroundColor = .clear
        NotificationCenter.default.addObserver(self, selector: #selector(interrupted),
                                               name: UIApplication.willResignActiveNotification, object: nil)
    }
    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }
    deinit { NotificationCenter.default.removeObserver(self) }

    func configure(action: BCDTouchAction, diameter: Double, own: BCDTouchShape?, input: BCDTouchInput, latches: Bool = false,
                   floatDiameter: CGFloat? = nil, floatFollow: Bool = false, landed: ((CGSize?) -> Void)? = nil,
                   changed: @escaping (Bool, Int) -> Void) {
        self.diameter = diameter
        self.own = own
        self.input = input
        self.floatDiameter = floatDiameter
        self.floatFollow = floatFollow
        self.landed = landed
        if let press {
            press.rebind(action)
            press.diameter = diameter
            press.changed = changed
            press.latches = latches
        } else {
            let p = BCDTouchPress(action: action, diameter: diameter,
                                  send: { [weak self] event in self?.input?.send(event) },
                                  tap: { BCDTouchHaptic.tap() })
            p.changed = changed
            p.latches = latches
            press = p
        }
    }

    /// A circle of the control's diameter around its centre; the player's own shape, if it has one;
    /// or the full dynamic zone when floating.
    override func point(inside point: CGPoint, with event: UIEvent?) -> Bool {
        if floatDiameter != nil { return bounds.contains(point) }
        let dx = Double(point.x - bounds.midX), dy = Double(point.y - bounds.midY)
        if let own { return BCDTouchGeometry.inside(CGPoint(x: dx, y: dy), own, diameter: diameter) }
        return (dx * dx + dy * dy).squareRoot() <= diameter / 2
    }

    private func field() -> CGRect? {
        guard let w = window else { return nil }
        return convert(w.bounds.inset(by: w.safeAreaInsets), from: w)
    }

    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard UIApplication.shared.applicationState == .active else { interrupted(); return }
        guard finger == nil, let touch = touches.first else { return }
        finger = ObjectIdentifier(touch)
        if let d = floatDiameter {
            let c = BCDFloatingStick.centre(touch: touch.location(in: self), diameter: d, field: field())
            start = c
            landed?(CGSize(width: c.x - bounds.midX, height: c.y - bounds.midY))
        } else {
            start = touch.location(in: self)
        }
        press?.begin()
    }

    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        guard UIApplication.shared.applicationState == .active else { interrupted(); return }
        guard let finger, let touch = touches.first(where: { ObjectIdentifier($0) == finger }) else { return }
        let p = touch.location(in: self)
        if floatFollow, let d = floatDiameter {
            let radius = max(1, d * 0.35)
            let next = BCDFloatingStick.followCentre(start: start, touch: p, radius: radius, diameter: d, field: field())
            if next != start {
                start = next
                landed?(CGSize(width: next.x - bounds.midX, height: next.y - bounds.midY))
            }
        }
        press?.move(dx: Double(p.x - start.x), dy: Double(p.y - start.y))
    }

    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) { lift(touches) }
    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) { cancel(touches) }

    private func lift(_ touches: Set<UITouch>) {
        guard let finger, touches.contains(where: { ObjectIdentifier($0) == finger }) else { return }
        self.finger = nil
        landed?(nil)
        press?.lift()   // build 666: a holding control stays down (BCDTouchPress.lift); every other one lets go, as before
    }

    private func cancel(_ touches: Set<UITouch>) {
        guard let finger, touches.contains(where: { ObjectIdentifier($0) == finger }) else { return }
        self.finger = nil
        landed?(nil)
        press?.cancel()
    }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        if window == nil { finish() } else {
            // build 1006 (GC6A28): defuse SwiftUI ancestor gesture recognizers inside ControlsWindow so
            // touchesBegan fires without ~0.12s recognizer delay.
            var v = superview
            while let s = v, !(s is UIWindow) {
                for g in s.gestureRecognizers ?? [] {
                    g.delaysTouchesBegan = false
                    g.cancelsTouchesInView = false
                }
                v = s.superview
            }
        }
    }

    @objc private func interrupted() { finish() }

    /// Lets go of whatever this control holds.
    func finish() {
        finger = nil
        landed?(nil)
        press?.end()
    }
}

// MARK: - The bar over a game outside the library

/// The round buttons at the top of the screen while a game runs outside the library (the
/// developer interface): keyboard, controls on or off, layouts, edit and the menu. They sit
/// where the overlay's window takes touches: 44-point circles 10 points apart, centred, 10
/// points down.
struct BCDTouchPlayBar: View {
    let visible: Bool
    let showsLayouts: Bool
    let keyboard: () -> Void
    let toggleVisible: () -> Void
    let layouts: () -> Void
    let edit: () -> Void
    let menu: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            round("keyboard", "Keyboard", action: keyboard)
            round(visible ? "gamecontroller.fill" : "gamecontroller", visible ? "Hide touch controls" : "Show touch controls",
                  dim: !visible, action: toggleVisible)
            if showsLayouts { round("square.grid.2x2", "Layouts", action: layouts) }
            round("slider.horizontal.3", "Edit controls", action: edit)
            round("line.3.horizontal", "Menu", action: menu)
        }
        .padding(.top, 10)
    }

    private func round(_ symbol: String, _ label: String, dim: Bool = false, action: @escaping () -> Void) -> some View {
        Button { BCDTouchHaptic.tap(); action() } label: {
            Image(systemName: symbol)
                .font(.system(size: 17, weight: .semibold))
                .foregroundStyle(BCDStyle.text.opacity(dim ? 0.4 : 0.95))
                .frame(width: 44, height: 44)
        }
        .buttonStyle(BCDTouchRoundButtonStyle())
        .accessibilityLabel(label)
    }
}

/// A round chrome button over a game: a darker face while pressed, never animated.
struct BCDTouchRoundButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(Circle().fill(BCDStyle.ground.opacity(configuration.isPressed ? 0.82 : 0.58)))
            .overlay(Circle().stroke(configuration.isPressed ? BCDStyle.fuchsia.opacity(0.9) : BCDStyle.lavender.opacity(0.4),
                                     lineWidth: 1))
            .contentShape(Circle())
            .transaction { $0.animation = nil }
    }
}
