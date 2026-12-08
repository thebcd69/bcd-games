// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import SwiftUI
import UIKit

// TV mode (2026-11-26, a player's request): with a TV or another external display connected (AirPlay or a cable), a game is shown
// alone on it, filling it in the game's own shape, while the touch controls, the HUD and BCD's menus stay on the device. Before,
// iOS mirrored the device's screen there, touch controls and all, in the device's shape.
//
// iOS gives an external display a scene of its own (role windowExternalDisplayNonInteractive) because Info.plist names a scene
// configuration for that role, with BCDTVSceneDelegate as its delegate; the app's own scene keeps the configuration SwiftUI makes
// (the app delegate is not asked: answering there for every role left the preview's interface blank). This file owns that scene's
// window; the engine side (BCDTVOutputLive.swift) moves the game's picture into it. Between games the window is hidden and iOS mirrors the device as before. bcd.cfg
// `tv-output = mirror` keeps the mirroring for games too (no window is made). Without an external display nothing here runs.
// Plain UIKit: the preview build (tools/ui-preview.py) compiles this file as it is.

@MainActor final class BCDTVOutput {
    static let shared = BCDTVOutput()

    /// The external display's window while TV mode has one; nil without an external display, or while the device is mirrored.
    private(set) var window: UIWindow?
    private weak var scene: UIWindowScene?
    private var lastSize = CGSize.zero

    /// Asked when an external display connects: false leaves the display to iOS's mirroring. The engine side reads bcd.cfg.
    var wanted: () -> Bool = { true } {
        didSet { syncAccessory?() }
    }
    /// The window appeared (non-nil), went away (nil) or changed size. The engine side moves the game's picture.
    var onChange: ((UIWindow?) -> Void)?
    /// A line for the log.
    var onLog: ((String) -> Void)?
    private var syncAccessory: (() -> Void)?

    /// Whether the window shows: true while a game's picture is shown. False lets iOS mirror the device between games.
    var showsPicture = false {
        didSet {
            if showsPicture != oldValue {
                applyVisibility()
                syncAccessory?()
            }
        }
    }

    fileprivate func attachAccessorySync(_ handler: (() -> Void)?) {
        syncAccessory = handler
    }

    fileprivate func logMirrorWhileAvailable() {
        log("[tv] an external display connected; tv-output = mirror: iOS mirrors the device")
    }

    fileprivate func connect(_ scene: UIWindowScene) {
        let size = scene.coordinateSpace.bounds.size
        guard wanted() else {
            log("[tv] an external display connected (\(Int(size.width))x\(Int(size.height)) pt); tv-output = mirror: iOS mirrors the device")
            return
        }
        guard window == nil else {
            log("[tv] another external display connected; the game stays on the first one")
            return
        }
        self.scene = scene
        let w = UIWindow(windowScene: scene)
        w.backgroundColor = .black
        w.rootViewController = BCDTVRootController { [weak self] in self?.resized() }
        window = w
        lastSize = size
        applyVisibility()
        log("[tv] an external display connected (\(Int(size.width))x\(Int(size.height)) pt, scale \(scene.screen.scale)): "
            + "a game is shown on it alone, the controls stay on the device")
        onChange?(w)
    }

    fileprivate func disconnect(_ scene: UIScene) {
        guard scene === self.scene, let w = window else { return }
        window = nil
        self.scene = nil
        lastSize = .zero
        onChange?(nil)
        w.isHidden = true
        log("[tv] the external display went away: the game is shown on the device again")
    }

    private func resized() {
        guard let w = window, w.bounds.size != lastSize, w.bounds.width > 0, w.bounds.height > 0 else { return }
        lastSize = w.bounds.size
        log("[tv] the external display is now \(Int(lastSize.width))x\(Int(lastSize.height)) pt")
        onChange?(w)
    }

    private func applyVisibility() {
        guard let w = window else { return }
        w.isHidden = !showsPicture
        log(showsPicture ? "[tv] showing the game on the external display" : "[tv] no game shown: iOS mirrors the device")
    }

    private func log(_ line: String) {
        if let onLog { onLog(line) } else { fputs(line + "\n", stderr) }
    }
}

/// The external display's scene: its window comes and goes with it. Info.plist names this class (UISceneConfigurations,
/// UIWindowSceneSessionRoleExternalDisplayNonInteractive) by its Objective-C name, the same in the app and the preview.
@objc(BCDTVSceneDelegate) final class BCDTVSceneDelegate: UIResponder, UIWindowSceneDelegate {
    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }
        BCDTVOutput.shared.connect(windowScene)
    }

    func sceneDidDisconnect(_ scene: UIScene) {
        BCDTVOutput.shared.disconnect(scene)
    }
}

/// The window's black backdrop; it reports a change of the display's size.
private final class BCDTVRootController: UIViewController {
    private let resized: () -> Void

    init(resized: @escaping () -> Void) {
        self.resized = resized
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError() }

    override func loadView() {
        let backdrop = UIView()
        backdrop.backgroundColor = .black
#if BCD_PREVIEW
        // The preview has no game: a sample picture shows where it would be.
        let sample = UILabel()
        sample.text = "BCD: the game on the TV"
        sample.textColor = .white
        sample.font = .systemFont(ofSize: 48, weight: .semibold)
        sample.translatesAutoresizingMaskIntoConstraints = false
        backdrop.addSubview(sample)
        NSLayoutConstraint.activate([sample.centerXAnchor.constraint(equalTo: backdrop.centerXAnchor),
                                     sample.centerYAnchor.constraint(equalTo: backdrop.centerYAnchor)])
#endif
        view = backdrop
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        resized()
    }
}

extension UIApplication {
    /// The app's own window scenes: every connected window scene except an external display's (TV mode, BCDTVOutput). Without an
    /// external display these are all the window scenes, as `connectedScenes` gave them before.
    var bcdAppScenes: [UIWindowScene] {
        connectedScenes.compactMap { $0 as? UIWindowScene }.filter { $0.session.role != .windowExternalDisplayNonInteractive }
    }
}

/// Hosts the iOS 27+ external non-interactive scene accessory registration behind `#available(iOS 27.0, *)`
/// so TV mode works on iOS 27 SDK builds while keeping `Info.plist` for iOS 18–26.
struct BCDTVAccessoryBridge: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> UIViewController {
        if #available(iOS 27.0, *) {
            return BCDTVAccessoryController()
        }
        let vc = UIViewController()
        vc.view.isHidden = true
        vc.view.isUserInteractionEnabled = false
        return vc
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {
        if #available(iOS 27.0, *), let controller = uiViewController as? BCDTVAccessoryController {
            controller.syncAccessoryState()
        }
    }

    static func dismantleUIViewController(_ uiViewController: UIViewController, coordinator: ()) {
        if #available(iOS 27.0, *), let controller = uiViewController as? BCDTVAccessoryController {
            controller.teardown()
        }
    }
}

@available(iOS 27.0, *)
private final class BCDTVAccessoryController: UIViewController {
    private var registration: UISceneAccessoryRegistration?
    private var loggedMirrorForAvailable = false

    override func loadView() {
        let v = UIView()
        v.isHidden = true
        v.isUserInteractionEnabled = false
        view = v
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        let config = UISceneConfiguration(name: "BCD TV")
        config.delegateClass = BCDTVSceneDelegate.self
        registration = registerSceneAccessory(.externalNonInteractive(sceneConfiguration: config))
        BCDTVOutput.shared.attachAccessorySync { [weak self] in self?.syncAccessoryState() }
        syncAccessoryState()
    }

    override func viewWillLayoutSubviews() {
        super.viewWillLayoutSubviews()
        let available = registration?.isAvailable ?? false
        if available && !loggedMirrorForAvailable && !BCDTVOutput.shared.wanted() {
            loggedMirrorForAvailable = true
            BCDTVOutput.shared.logMirrorWhileAvailable()
        } else if !available {
            loggedMirrorForAvailable = false
        }
    }

    func syncAccessoryState() {
        guard let registration else { return }
        let tv = BCDTVOutput.shared
        let enabled = tv.wanted() && tv.showsPicture
        if registration.isEnabled != enabled {
            registration.isEnabled = enabled
        }
    }

    func teardown() {
        BCDTVOutput.shared.attachAccessorySync(nil)
        if let registration {
            unregisterSceneAccessory(registration)
            self.registration = nil
        }
    }
}
