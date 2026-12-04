// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import SwiftUI
import UIKit

private struct BCDEdgeBackAvailability: EnvironmentKey {
    static let defaultValue: @MainActor () -> Bool = { false }
}

extension EnvironmentValues {
    /// The front end provides a live check. Session views and their previews default to disabled.
    var bcdEdgeBackAvailable: @MainActor () -> Bool {
        get { self[BCDEdgeBackAvailability.self] }
        set { self[BCDEdgeBackAvailability.self] = newValue }
    }
}

extension View {
    func bcdEdgeBack(when canGoBack: @escaping @MainActor () -> Bool,
                     perform back: @escaping @MainActor () -> Void) -> some View {
        modifier(BCDEdgeBackModifier(canGoBack: canGoBack, back: back))
    }
}

private struct BCDEdgeBackModifier: ViewModifier {
    @Environment(\.bcdEdgeBackAvailable) private var available
    let canGoBack: @MainActor () -> Bool
    let back: @MainActor () -> Void

    func body(content: Content) -> some View {
        content.background {
            BCDEdgeBackAnchor(enabled: available(), canGoBack: { available() && canGoBack() }, back: back)
                .allowsHitTesting(false)
        }
    }
}

private struct BCDEdgeBackAnchor: UIViewRepresentable {
    let enabled: Bool
    let canGoBack: @MainActor () -> Bool
    let back: @MainActor () -> Void

    func makeUIView(context: Context) -> AnchorView { AnchorView() }

    func updateUIView(_ anchor: AnchorView, context: Context) {
        anchor.configure(enabled: enabled, canGoBack: canGoBack, back: back)
    }

    static func dismantleUIView(_ anchor: AnchorView, coordinator: Void) { anchor.detach() }

    final class AnchorView: UIView, UIGestureRecognizerDelegate {
        private var enabled = false
        private var canGoBack: @MainActor () -> Bool = { false }
        private var back: @MainActor () -> Void = {}
        private lazy var gesture: UIScreenEdgePanGestureRecognizer = {
            let gesture = UIScreenEdgePanGestureRecognizer(target: self, action: #selector(finished(_:)))
            gesture.edges = .left
            gesture.allowedTouchTypes = [NSNumber(value: UITouch.TouchType.direct.rawValue)]
            gesture.maximumNumberOfTouches = 1
            gesture.delegate = self
            return gesture
        }()

        func configure(enabled: Bool, canGoBack: @escaping @MainActor () -> Bool, back: @escaping @MainActor () -> Void) {
            self.enabled = enabled
            self.canGoBack = canGoBack
            self.back = back
            attach()
        }

        override func didMoveToWindow() {
            super.didMoveToWindow()
            attach()
        }

        private func attach() {
            guard enabled, let window else { detach(); return }
            // The hosting controller owns the whole page, including its scroll view and the left margin.
            var responder = next
            while let current = responder, !(current is UIViewController) { responder = current.next }
            guard let host = (responder as? UIViewController)?.viewIfLoaded, host.window === window, host !== window else {
                detach()
                return
            }
            guard gesture.view !== host else { return }
            detach()
            host.addGestureRecognizer(gesture)
        }

        func detach() { gesture.view?.removeGestureRecognizer(gesture) }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            guard canGoBack(), let window, touch.window === window else { return false }
            return touch.location(in: window).x <= window.bounds.minX + 20
        }

        override func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
            guard canGoBack(), let pan = gestureRecognizer as? UIScreenEdgePanGestureRecognizer else { return false }
            let direction = pan.velocity(in: pan.view)
            return direction.x > abs(direction.y)
        }

        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer) -> Bool {
            // Leave scrolling free to track its axis while this recognizer decides whether to go back.
            guard canGoBack(), let scrollView = otherGestureRecognizer.view as? UIScrollView else { return false }
            return otherGestureRecognizer === scrollView.panGestureRecognizer
        }

        @objc private func finished(_ gesture: UIScreenEdgePanGestureRecognizer) {
            guard gesture.state == .ended, canGoBack() else { return }
            let drag = gesture.translation(in: gesture.view)
            guard drag.x >= 52, drag.x > abs(drag.y) else { return }
            back()
        }
    }
}
