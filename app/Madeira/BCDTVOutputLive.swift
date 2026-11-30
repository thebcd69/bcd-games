// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation
import UIKit

// The engine side of TV mode (BCDTVOutput.swift): the game's picture (MetalHostView, and the Windows compositor of a desktop
// session or a game's own windows) moves into the external display's window when one appears and back to the device's window
// when it goes. MetalBackedView lays the picture out in the TV's bounds meanwhile (applyDisplayMode), and touches on the device
// drive the pointer as a trackpad (they have nothing under them to point at). Left out of the preview build (tools/ui-preview.py,
// ENGINE_BOUND), which names no engine type.
//
// bcd.cfg `tv-output = mirror`: no window is made and iOS mirrors the device, as before TV mode. Without an external display
// nothing here runs beyond install().

@MainActor enum BCDTVOutputLive {
    /// bcd.cfg's key: empty (the default) shows a game alone on an external display; "mirror" leaves it to iOS's mirroring.
    static let key = "tv-output"

    /// The external display's window while the game's picture is on it.
    static var window: UIWindow? { BCDTVOutput.shared.window }
    /// The same as `window != nil`, for code that is not on the main actor (HardwareInput's pointer mapping). Written by move(),
    /// on the main thread; a read that races a connect or disconnect only maps one pointer event the old way.
    nonisolated(unsafe) static var pictureOnTV = false

    /// App start (MadeiraApp.init): the hooks. Nothing reaches UIKit until an external display connects.
    static func install() {
        let tv = BCDTVOutput.shared
        tv.wanted = { MadeiraConfig.get("tv-output") != "mirror" }
        tv.onLog = { LogStore.shared.log($0) }
        tv.onChange = { window in move(to: window) }
    }

    /// The game's picture is shown (MetalHostView became visible) or hidden (the library, Dock's home): the TV shows the
    /// picture or, between games, the mirrored device.
    static func pictureShown(_ shown: Bool) {
        BCDTVOutput.shared.showsPicture = shown
    }

    /// Moves the picture to `tv` (the external display's window) or back to the device (nil).
    private static func move(to tv: UIWindow?) {
        let host = MetalHostView.shared
        if let tv {
            if host.superview !== tv {
                host.removeFromSuperview()
                tv.addSubview(host)
            }
        } else if let device = MetalBackedView.keyboardTarget?.window {
            if host.superview !== device {
                host.removeFromSuperview()
                device.addSubview(host)
            }
        } else {
            host.removeFromSuperview()   // no game view on the device now: the next one attaches it (MetalBackedView.didMoveToWindow)
        }
        pictureOnTV = tv != nil
        // The compositor goes after the host, so it stays above it in its new window.
        winios_set_picture_window(tv.map { Unmanaged.passUnretained($0).toOpaque() })
        BCDTVOutput.shared.showsPicture = host.superview != nil && !host.isHidden
        MetalBackedView.tvChanged()
    }
}
