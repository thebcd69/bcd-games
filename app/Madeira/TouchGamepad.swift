// Portions copyright 2026 The Porthole authors: code taken from https://github.com/tylerkaska112/Porthole (commit 99ec315,
// app/Sources/UI/HUD.swift) under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
import Foundation
import SwiftUI
import UIKit

// MARK: - Pure touch state (also compiled by the host regression test)
struct GamepadSample: Equatable, Sendable {
    var buttons: UInt16 = 0
    var lt: UInt8 = 0, rt: UInt8 = 0
    var lx: Int16 = 0, ly: Int16 = 0, rx: Int16 = 0, ry: Int16 = 0

    static func axis(_ value: Double) -> Int16 {
        guard value.isFinite else { return 0 }
        let v = max(-1, min(1, value))
        return Int16((v * (v < 0 ? 32768 : 32767)).rounded())
    }

    /// Same arbitration as the fork: a physical stick outside its XInput
    /// dead zone wins; otherwise use a deflected touch stick. A resting touch
    /// stick must not erase a small physical deflection.
    static func merge(physical p: Self, touch t: Self) -> Self {
        var result = p
        result.buttons |= t.buttons
        result.lt = max(p.lt, t.lt); result.rt = max(p.rt, t.rt)
        if hypot(Double(p.lx), Double(p.ly)) <= 7849 && (t.lx != 0 || t.ly != 0) {
            result.lx = t.lx; result.ly = t.ly
        }
        if hypot(Double(p.rx), Double(p.ry)) <= 8689 && (t.rx != 0 || t.ry != 0) {
            result.rx = t.rx; result.ry = t.ry
        }
        return result
    }
}

enum TouchPadAction {
    static let buttons: [String: UInt16] = [
        "A": 0x1000, "B": 0x2000, "X": 0x4000, "Y": 0x8000,
        "D↑": 1, "D↓": 2, "D←": 4, "D→": 8,
        "LB": 0x0100, "RB": 0x0200, "L3": 0x0040, "R3": 0x0080,
        "Menu": 0x0010, "View": 0x0020, "Guide": 0x0400
    ]
    static func supported(_ name: String) -> Bool {
        buttons[name] != nil || ["LT", "RT", "LS", "RS"].contains(name)
    }
    static func vector(x: Double, y: Double) -> (Double, Double) {
        guard x.isFinite && y.isFinite else { return (0, 0) }
        let length = max(1, hypot(x, y))
        return (x / length, y / length)
    }
    static func sample(_ name: String, x: Double = 0, y: Double = 0) -> GamepadSample {
        var result = GamepadSample()
        result.buttons = buttons[name] ?? 0
        if name == "LT" { result.lt = 255 }
        if name == "RT" { result.rt = 255 }
        let (x, y) = vector(x: x, y: y)
        if name == "LS" { result.lx = GamepadSample.axis(x); result.ly = GamepadSample.axis(y) }
        if name == "RS" { result.rx = GamepadSample.axis(x); result.ry = GamepadSample.axis(y) }
        return result
    }
}

struct TouchGamepadState {
    private struct Hold { var control: UUID; var value: GamepadSample }
    private var allowed = Set<UUID>()
    private var holds: [UUID: Hold] = [:]
    private var suspendedConnection = false
    private(set) var acceptingInput = true
    /// Player 1 stays connected at rest for the whole session, even with no
    /// visible touch control (GamepadInput.reserveSessionSlot). Layout changes
    /// and lifecycle clearing release holds but keep the reservation.
    var reserved = false
    private var controlsConnected: Bool { !allowed.isEmpty && (acceptingInput || suspendedConnection) }
    var connected: Bool { reserved || controlsConnected }

    func connected(to slot: Int, touchSlot: Int) -> Bool {
        (slot == 0 && reserved) || (slot == touchSlot && controlsConnected)
    }

    mutating func configure(_ controls: Set<UUID>, acceptingInput: Bool = true) {
        // Menus temporarily suppress controls, not the controller identity.
        // Preserve an already exposed pad, without connecting one early while
        // the session is still launching. Hiding/removing all controls disconnects.
        suspendedConnection = controlsConnected && !controls.isEmpty && !acceptingInput
        self.acceptingInput = acceptingInput
        allowed = controls
        // Layout changes invalidate all in-flight gestures, including remaps
        // which preserve the control's ID.
        clear()
    }
    mutating func update(owner: UUID, control: UUID, value: GamepadSample?) {
        guard acceptingInput, allowed.contains(control), let value else { holds[owner] = nil; return }
        holds[owner] = Hold(control: control, value: value)
    }
    mutating func clear() { holds.removeAll() }
    var sample: GamepadSample {
        var result = GamepadSample()
        for hold in holds.values {
            let s = hold.value
            result.buttons |= s.buttons
            result.lt = max(result.lt, s.lt); result.rt = max(result.rt, s.rt)
            // Duplicate stick controls choose the stronger vector; lexical
            // tie-breaking makes equal opposite inputs deterministic.
            func stronger(_ x: Int16, _ y: Int16, _ a: Int16, _ b: Int16) -> Bool {
                let n = Int64(x) * Int64(x) + Int64(y) * Int64(y)
                let m = Int64(a) * Int64(a) + Int64(b) * Int64(b)
                return n > m || (n == m && (x > a || (x == a && y > b)))
            }
            if stronger(s.lx, s.ly, result.lx, result.ly) { result.lx = s.lx; result.ly = s.ly }
            if stronger(s.rx, s.ry, result.rx, result.ry) { result.rx = s.rx; result.ry = s.ry }
        }
        return result
    }
}
// MARK: - UIKit touch lifetime

/// UIKit supplies explicit cancellation and independent finger identities;
/// SwiftUI's DragGesture.onEnded alone cannot release every interrupted press.
struct TouchPadSurface: UIViewRepresentable {
    let control: UUID
    let action: String
    let changed: (CGSize, Bool) -> Void
    /// madeira-bcd (Porthole port, item 9): a floating stick's diameter (the surface is then its whole zone) and where its ring is drawn
    /// while a thumb is on it, from the surface's centre (nil at rest). nil: the stick as it always was.
    var floatDiameter: CGFloat? = nil
    var floatFollow = false
    var landed: ((CGSize?) -> Void)? = nil
    /// madeira-bcd (build 666, issue #45): a button that holds from one press to the next (BCDTouchItem.holds); never a stick.
    var latches = false
    func makeUIView(context: Context) -> TouchPadView { TouchPadView() }
    func updateUIView(_ view: TouchPadView, context: Context) {
        view.configure(control: control, action: action, changed: changed)
        view.floatDiameter = floatDiameter
        view.floatFollow = floatFollow
        view.landed = landed
        view.latches = latches && floatDiameter == nil && action != "LS" && action != "RS"
    }
    static func dismantleUIView(_ view: TouchPadView, coordinator: ()) { view.releaseAll() }
}

final class TouchPadView: UIView {
    private struct Finger { var owner: UUID; var start: CGPoint }
    private var fingers: [ObjectIdentifier: Finger] = [:]
    private var control = UUID()
    private var action = ""
    private var changed: ((CGSize, Bool) -> Void)?
    private var previousSize = CGSize.zero
    /// madeira-bcd (Porthole port, item 9): set for a floating stick only (TouchPadSurface.floatDiameter, .landed).
    var floatDiameter: CGFloat?
    var floatFollow = false
    var landed: ((CGSize?) -> Void)?
    /// madeira-bcd (build 666, issue #45): a lifted finger leaves the button held (`held`, its touch owner) and the next press
    /// lets it go; that press's finger is then only watched to its lift (`swallowed`). Turned off while held, it lets go.
    var latches = false {
        didSet {
            guard oldValue && !latches, let owner = held else { return }
            held = nil
            GamepadInput.shared.touch(owner: owner, control: control, value: nil)
            if fingers.isEmpty { changed?(.zero, false) }
        }
    }
    private var held: UUID?
    private var swallowed: Set<ObjectIdentifier> = []

    init() {
        super.init(frame: .zero)
        isMultipleTouchEnabled = true
        backgroundColor = .clear
        NotificationCenter.default.addObserver(self, selector: #selector(interrupted),
            name: UIApplication.willResignActiveNotification, object: nil)
    }
    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }
    deinit { NotificationCenter.default.removeObserver(self) }
    func configure(control: UUID, action: String, changed: @escaping (CGSize, Bool) -> Void) {
        if self.control != control || self.action != action { releaseAll() }
        self.control = control; self.action = action; self.changed = changed
    }
    override func layoutSubviews() {
        super.layoutSubviews()
        if previousSize != bounds.size { releaseAll(); previousSize = bounds.size }
    }
    override func didMoveToWindow() {
        super.didMoveToWindow()
        if window == nil {
            releaseAll()
        } else {
            // build 1006 (GC6A28): defuse SwiftUI ancestor gesture recognizers inside ControlsWindow so
            // touchesBegan reaches game controls immediately without ~0.12s recognizer delay.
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
    @objc private func interrupted() { releaseAll(); changed?(.zero, false); landed?(nil) }
    func releaseAll() {
        for finger in fingers.values {
            GamepadInput.shared.touch(owner: finger.owner, control: control, value: nil)
        }
        fingers.removeAll()
        if let owner = held {   // build 666: a held button too, and its face no longer pressed
            held = nil
            GamepadInput.shared.touch(owner: owner, control: control, value: nil)
            changed?(.zero, false)
        }
        swallowed.removeAll()
    }
    override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent?) {
        let wasIdle = fingers.isEmpty && held == nil
        var pressedDiscrete = false
        for touch in touches {
            if let owner = held {   // build 666 (issue #45): this press lets the held button go
                held = nil
                GamepadInput.shared.touch(owner: owner, control: control, value: nil)
                swallowed.insert(ObjectIdentifier(touch))
                if fingers.isEmpty { changed?(.zero, false) }
                continue
            }
            if let d = floatDiameter {
                // A floating stick: one thumb moves it; its ring is centred where the thumb landed, kept on the screen.
                guard fingers.isEmpty else { continue }
                let c = BCDFloatingStick.centre(touch: touch.location(in: self), diameter: d, field: field())
                fingers[ObjectIdentifier(touch)] = Finger(owner: UUID(), start: c)
                landed?(CGSize(width: c.x - bounds.midX, height: c.y - bounds.midY))
                continue
            }
            fingers[ObjectIdentifier(touch)] = Finger(owner: UUID(), start: touch.location(in: self))
            if action != "LS" && action != "RS" { pressedDiscrete = true }
        }
        // build 1006 (CZHBTN): fire button haptics on discrete controller button press (respects BCDTouchFeel.haptics).
        if wasIdle && pressedDiscrete { BCDTouchHaptic.tap() }
        update(touches)
    }
    /// The part of the screen a floating stick's ring may be drawn in (the window's safe area), in this view's points.
    private func field() -> CGRect? {
        guard let w = window else { return nil }
        return convert(w.bounds.inset(by: w.safeAreaInsets), from: w)
    }
    override func touchesMoved(_ touches: Set<UITouch>, with event: UIEvent?) {
        // build 1006 (GC6A28): digital controller buttons need no 120 Hz SwiftUI state churn on finger micro-jitter.
        guard action == "LS" || action == "RS" else { return }
        update(touches)
    }
    private func update(_ touches: Set<UITouch>) {
        guard UIApplication.shared.applicationState == .active else { interrupted(); return }
        for touch in touches {
            let key = ObjectIdentifier(touch)
            guard var finger = fingers[key] else { continue }
            let point = touch.location(in: self), radius = max(1, (floatDiameter ?? bounds.width) * 0.35)
            if floatFollow, let d = floatDiameter {
                let next = BCDFloatingStick.followCentre(start: finger.start, touch: point, radius: radius, diameter: d, field: field())
                if next != finger.start {
                    finger.start = next
                    fingers[key] = finger
                    landed?(CGSize(width: next.x - bounds.midX, height: next.y - bounds.midY))
                }
            }
            let (x, y) = TouchPadAction.vector(x: Double((point.x - finger.start.x) / radius),
                                              y: Double((finger.start.y - point.y) / radius))
            GamepadInput.shared.touch(owner: finger.owner, control: control,
                value: TouchPadAction.sample(action, x: x, y: y))
            changed?(CGSize(width: x, height: -y), true)
        }
    }
    override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent?) { finish(touches) }
    override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent?) { cancel(touches) }
    private func finish(_ touches: Set<UITouch>) {
        for touch in touches {
            if swallowed.remove(ObjectIdentifier(touch)) != nil { continue }   // build 666: the press that let a held button go
            guard let finger = fingers.removeValue(forKey: ObjectIdentifier(touch)) else { continue }
            if latches && held == nil && fingers.isEmpty { held = finger.owner; continue }   // build 666: the button stays held
            GamepadInput.shared.touch(owner: finger.owner, control: control, value: nil)
        }
        if fingers.isEmpty { changed?(.zero, held != nil); landed?(nil) }
    }
    private func cancel(_ touches: Set<UITouch>) {
        for touch in touches {
            if swallowed.remove(ObjectIdentifier(touch)) != nil { continue }
            guard let finger = fingers.removeValue(forKey: ObjectIdentifier(touch)) else { continue }
            GamepadInput.shared.touch(owner: finger.owner, control: control, value: nil)
        }
        if fingers.isEmpty { changed?(.zero, held != nil); landed?(nil) }
    }
}
