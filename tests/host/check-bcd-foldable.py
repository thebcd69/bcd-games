#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
# Portions copyright 2026 Paulo Eduardo Correa (pauloec): the native iPhone Duo interface (Liquid Glass, system tabs, controller navigation, Windows desktop on Home), from thebcd69/bcd-games pull request #43; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
# Modified by BCD on 2026-12-03 to protect touch selection in the expanded system sidebar.
"""Experimental support for the foldable iPhone, iPhone Duo (BCDFoldable.swift, BCDFoldableLive.swift, BCDFoldableSettings.swift).

Owner's rule (2026-10-25): nothing that works today may change. Every new behaviour runs only on the foldable model (its
model identifier) AND with an experimental switch on; the switch is off by default, also on that model, because nothing here
could be run on the device (Xcode 26.3 has no simulator of it) and the identifier comes from secondary sources. Checks:
  1. The gate, run on the host (BCDFoldable.swift, GuestDisplay.swift and tests/host/bcd_foldable_checks.swift): the model
     table; the switch (unset is off, only "1" turns it on); 56 other model identifiers (every iPhone 17 and 18 generation
     identifier, iPads, the simulator's, look-alikes with a space or another case) give a shut gate for every switch value;
     the inner display's shape and the default Resolution made from it; the scene-size tracker; the log line.
  2. The pure part type-checks against the iOS SDK.
  3. The hooks are the only places the rest of the app mentions any of it, each is one line that tests the gate (or the model)
     first, and the lines they sit beside are as they were: the game view's layout pass, the Resolution screen reading, the
     Settings page. Nothing else in app/ names a BCDFoldable type.
  4. The engine side only follows: it reads the window and the scene, re-frames the control window, refreshes the layer (the
     rotation path), logs. It asks UIKit for no orientation or geometry, reads no UIScreen.main, ends and pauses nothing.
  5. Info.plist and the device families are as they were; the Xcode project builds the three files; the preview build leaves
     the engine side out; no "Madeira" in what a person reads; the workflow runs this check.
tests/host/check-bcd-foldable.py [--require-swift]
"""
import argparse
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

R = Path(__file__).resolve().parents[2]
APP = R / "app/Madeira"
ap = argparse.ArgumentParser()
ap.add_argument("--require-swift", action="store_true")
args = ap.parse_args()
ok = True


def check(what, cond, detail=""):
    global ok
    print(("ok   " if cond else "FAIL ") + what + (("\n     " + str(detail)[-3000:]) if detail and not cond else ""))
    ok = ok and bool(cond)


pure = (APP / "BCDFoldable.swift").read_text()
live = (APP / "BCDFoldableLive.swift").read_text()
row = (APP / "BCDFoldableSettings.swift").read_text()
ui = (APP / "BCDFoldableUI.swift").read_text()
check("the four files and the host test have the BCD licence header",
      all("SPDX-License-Identifier: GPL-3.0-only" in t[:300] and "LICENSE-BCD.md" in t[:400]
          for t in (pure, live, row, ui, (R / "tests/host/bcd_foldable_checks.swift").read_text())))

# ---------------------------------------------------------------- 1 and 2. Swift
xcrun = shutil.which("xcrun")
if not xcrun:
    check("xcrun swiftc is here for the Swift parts", not args.require_swift)
else:
    with tempfile.TemporaryDirectory(prefix="bcd-foldable-") as t:
        t = Path(t)
        (t / "Main.swift").write_text((Path(__file__).resolve().parent / "bcd_foldable_checks.swift").read_text())
        r = subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-swift-version", "5", "-o", str(t / "run"), str(t / "Main.swift"),
                            str(APP / "BCDFoldable.swift"), str(APP / "GuestDisplay.swift")], capture_output=True, text=True)
        check("the gate, the display shape and the tracker compile on the host", r.returncode == 0, r.stderr)
        if r.returncode == 0:
            r = subprocess.run([str(t / "run")], capture_output=True, text=True)
            print(r.stdout, end="")
            check("the gate, the display shape and the tracker behave", r.returncode == 0, r.stdout + r.stderr)
        sdk = subprocess.run(["xcrun", "--sdk", "iphonesimulator", "--show-sdk-path"], capture_output=True, text=True).stdout.strip()
        arch = "arm64" if subprocess.run(["uname", "-m"], capture_output=True, text=True).stdout.strip() == "arm64" else "x86_64"
        r = subprocess.run(["xcrun", "swiftc", "-typecheck", "-swift-version", "5", "-target", arch + "-apple-ios18.0-simulator", "-sdk", sdk,
                            str(APP / "BCDFoldable.swift")], capture_output=True, text=True)
        check("the pure part type-checks against the iOS SDK", r.returncode == 0, r.stderr)

# ---------------------------------------------------------------- 3. the hooks
names = re.compile(r"\bBCDFoldable\w*")
where = {}
for path in sorted(APP.rglob("*")):
    if path.suffix not in (".swift", ".m", ".mm", ".c", ".h") or path.name in ("BCDFoldable.swift", "BCDFoldableLive.swift", "BCDFoldableSettings.swift", "BCDFoldableUI.swift"):
        continue
    for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
        if names.search(line) and not line.strip().startswith("//"):   # code lines only: comments may name it
            where.setdefault(path.name, []).append(line.strip())
check("only three files outside the new ones mention it: ContentView (the two hooks, the two gates of the tabletop pose and the touchpad's gate), GuestDisplay and BCDSettingsSections, one hook each",
      {k: len(v) for k, v in where.items()} == {"ContentView.swift": 5, "GuestDisplay.swift": 1, "BCDSettingsSections.swift": 2}, where)
content = (APP / "ContentView.swift").read_text()
check("the game view's hook tests the gate first and sits at the end of the layout pass's window branch",
      re.search(r"winios_set_compositor_frame\(full\.minX, full\.minY, full\.width, full\.height\)\n"
                r"            if BCDFoldable\.active \{ BCDFoldableLive\.layoutPass\(self, in: w\) \}", content) is not None
      and content.count("BCDFoldableLive.layoutPass") == 1)
check("... and the rest of that layout pass is as it was, but for the tabletop pose (the fold read first, the compositor frame from the game's region)",
      "    override func layoutSubviews() {\n        super.layoutSubviews()\n        if let w = window {\n            FoldTabletop.shared.update()\n            applyDisplayMode(reason: \"layout\")\n"
      "            if tvNote != nil { updateTVNote() }\n            let full = compositorFrame(in: w)\n" in content
      # TV mode (2026-11-26, BCDTVOutputLive.swift): without an external display the compositor frame is still the game's region
      and "        if let tv = BCDTVOutputLive.window { return tv.bounds }\n        return convert(surfaceArea, to: w)\n" in content)
# the tabletop pose (iPhone Duo; thebcd69/bcd-games#31): gated like the rest, the hinge API only where the SDK has it
fold_class = content[content.index("@MainActor final class FoldTabletop"):content.index("// SwiftUI-hosted placeholder: geometry + touch input only.")]
outside = re.sub(r"#if BCD_SDK_IOS27_1.*?#endif", "", fold_class, flags=re.S)
check("the tabletop pose reads the fold only behind the gate (model and experimental switch) and only where the SDK has the hinge API",
      fold_class.count("guard BCDFoldable.active else { return }") == 2
      and fold_class.count("#if BCD_SDK_IOS27_1") == 2 and fold_class.count("#endif") == 2
      and "UIHingeInteraction" in fold_class and "reservedRegions" in fold_class
      and "UIHingeInteraction" not in outside and "reservedRegions" not in outside
      and fold_class.count("@available(iOS 27.1, *)") == 0 and fold_class.count("#available(iOS 27.1, *)") == 2)
pbx = (R / "app/Madeira.xcodeproj/project.pbxproj").read_text()
check("the build setting turns BCD_SDK_IOS27_1 on only for an iPhone OS 27 SDK (Debug and Release)",
      pbx.count('"SWIFT_ACTIVE_COMPILATION_CONDITIONS[sdk=iphoneos27.*]" = "$(inherited)') == 2 and pbx.count("BCD_SDK_IOS27_1") == 2)
check("the scene follower stays on the shared session content and native navigation is Duo-only",
      content.count(".modifier(BCDFoldableWatch())") == 1
      and "if BCDDuoFeatures.active {\n            appChrome(rootContent)" in content
      and 'NavigationStack {\n                appChrome(rootContent\n                    .navigationTitle("BCD")' in content)
display = (APP / "GuestDisplay.swift").read_text()
check("the Resolution screen's hook is the first line of its UIKit branch, nil off the gate, and the old reading follows it untouched",
      re.search(r"#if canImport\(UIKit\)\n        if let inner = BCDFoldable\.innerScreen \{ return Screen\(points: inner\.points, pixels: inner\.pixels\) \}[^\n]*\n"
                r"        let b = UIScreen\.main\.bounds, n = UIScreen\.main\.nativeBounds\n"
                r"        return Screen\(points: CGSize\(width: max\(b\.width, b\.height\), height: min\(b\.width, b\.height\)\),\n", display) is not None
      and "static func screen(active: Bool) -> (points: CGSize, pixels: CGSize)? {\n        active ? (innerPoints, innerPixels) : nil" in pure)
sections = (APP / "BCDSettingsSections.swift").read_text()
check("Settings exposes the Duo-only interface and gameplay switches inside the model gate",
      'if BCDFoldableDevice.isThisDevice {' in sections
      and 'BCDSettingsGroup(title: "Foldable iPhone")' in sections
      and "BCDDuoEnhancementsSettingsRow()" in sections and "BCDFoldableSettingsRow()" in sections)
check("the gate is read once per run and holds the model and the switch", "static let active: Bool = BCDFoldableSwitch.gate(machine: BCDFoldableDevice.machine, stored: BCDFoldableSwitch.stored)" in pure)
check("the switch is off by default", "static let defaultOn = false" in pure)
check("the model table has the one identifier", 'static let identifiers: [String] = ["iPhone19,4"]' in pure)
check("the pure part needs no UIKit, no engine type and no logging", not re.search(r"import UIKit|import SwiftUI|LogStore|MadeiraConfig|LibraryModel|fputs|print\(", pure))
check("the switch row keeps its answer in UserDefaults, not in bcd.cfg (no catalog entry is needed)",
      "UserDefaults.standard" in pure and "MadeiraConfig" not in row and "MadeiraConfig" not in pure)

# the touchpad below the fold (2026-11-20, the owner): a gesture that starts below the fold takes the trackpad path, behind the same gate
pad_fn = content[content.index("private func padBegins("):content.index("override func touchesBegan(")]
check("the touchpad starts only behind the gate, in the tabletop pose, with the first finger(s) of a gesture below the fold and the touchpad on",
      "guard BCDFoldable.active, let below = FoldTabletop.shared.bottom, let w = window, let t = touches.first else { return false }" in pad_fn
      and "guard mine.count == touches.count," in pad_fn
      and "BCDTabletopTouchpad.owns(t.location(in: w), below: below, on: BCDTabletopTouchpad.on) else { return false }" in pad_fn)
check("only a touchpad gesture counts its own fingers; every other gesture counts every touch as before",
      "let all = padGesture ? (event?.touches(for: self) ?? []) : (event?.allTouches ?? [])" in content)
handlers = {ph: content[content.index(f"override func touches{ph}("):] for ph in ("Began", "Moved", "Ended", "Cancelled")}
check("each touch handler passes a touchpad gesture by the touch-to-mouse gate, Tap to click and Windows touch, to the trackpad path",
      all(f"guard let touches = pad ? touches : tmgFilter(touches, .{ph.lower()}) else {{ return }}" in handlers[ph][:1300]
          and "&& !pad && !onTV {" in handlers[ph][:1300] and "guard pad || onTV || desktopMode || !InputSettings.shared.directTouch else {" in handlers[ph][:1300]
          for ph in handlers))
check("a touchpad gesture starts in touchesBegan and ends with its last finger, or on a cancel",
      "if !padGesture && padBegins(touches, event) { padGesture = true }" in handlers["Began"][:1300]
      and "defer { if pad && activeTouches(event).isEmpty { padGesture = false } }" in handlers["Ended"][:700]
      and "defer { if pad { padGesture = false } }" in handlers["Cancelled"][:700])
check("the pad's surface is drawn under the controls only in the tabletop pose, never in the editor, and takes no touch",
      "if let pad = fold.bottom, !m.editing, !library.blocksGameplayTouch, BCDTabletopTouchpad.on {\n                        BCDTabletopTouchpadSurface(area: pad, screen: geo.size)" in content
      and ".allowsHitTesting(false)" in ui[ui.index("struct BCDTabletopTouchpadSurface"):])
check("Settings has the touchpad's switch in the foldable iPhone's group; it is kept in UserDefaults and on by default",
      "BCDFoldableSettingsRow()\n                    BCDTabletopTouchpadSettingsRow()" in sections
      and 'static let key = "bcd.foldable.touchpad"' in pure and '!= "0"' in pure[pure.index("enum BCDTabletopTouchpad"):]
      and "BCDTabletopTouchpad.store(value)" in row)

# ---------------------------------------------------------------- 4. the engine side only follows
check("the engine side has one entry point, layoutPass", len(re.findall(r"^\s+static func layoutPass", live, re.M)) == 1
      and len(re.findall(r"^\s+static func ", live, re.M)) == 1 and len(re.findall(r"private static func ", live)) == 4)
check("it follows by the paths rotation uses: the control window's attach and the layer's refresh",
      "TouchControlsHost.attach()" in live and 'MetalBackedView.refreshDisplayMode(reason: "foldable")' in live)
check("it asks UIKit for no orientation or geometry and reads no UIScreen.main",
      not re.search(r"requestGeometryUpdate|setNeedsUpdateOfSupportedInterfaceOrientations|UIDevice\.current|UIScreen\.main|BCDOrientation|sizeRestrictions", live))
check("it ends, pauses and restarts nothing", not re.search(r"\bexit\(|abort\(|suspend|terminate|wine_process|madeira_[a-z_]*stop|isHidden = true|removeFromSuperview|rootViewController =", live))
check("it logs with one [foldable] line per change, through LogStore", live.count("LogStore.shared.log(") == 1 and "BCDFoldableTracker.line(" in live)
check("a burst of layout passes logs at most one line per half second", "t - lastLogged >= 0.5" in live and "asyncAfter(deadline: .now() + 0.5" in live)

# The interface side: a narrow window reads as compact (BCDFoldableUI.swift).
check("the size-class follower sets only the horizontal size class of each window of the scene, to compact, and takes the override off at 700 pt and more",
      "window.traitOverrides.horizontalSizeClass = .compact" in ui and "window.traitOverrides.remove(UITraitHorizontalSizeClass.self)" in ui
      and "for window in scene.windows" in ui and "verticalSizeClass" not in ui and "userInterfaceIdiom" not in ui and "scene.traitOverrides" not in ui.replace("the UIWindowScene itself", ""))
check("it decides from the width alone, through the pure rule, and does nothing when a window is already right",
      "BCDFoldableLayout.compact(forWidth: width)" in ui and "guard want != window.traitOverrides.contains(UITraitHorizontalSizeClass.self) else { return false }" in ui)
check("a window that appears later gets what the others have, when it becomes visible",
      "UIWindow.didBecomeVisibleNotification" in ui and "apply(wanted, to: window)" in ui)
check("the Duo interface flag and existing experimental gate can adapt Duo; other devices keep their content",
      re.search(r"if !BCDDuoFeatures\.active && BCDFoldable\.active \{\n            content\.background\(BCDFoldableProbe\(\)\)\n        \} else \{\n            content\n        \}", ui) is not None)
check("the probe is clear, untouchable and reads the window's width",
      "isUserInteractionEnabled = false" in ui and "backgroundColor = .clear" in ui and "Double(window.bounds.width)" in ui)
check("the follower reads no UIScreen.main and asks for no orientation or geometry",
      not re.search(r"UIScreen\.main|requestGeometryUpdate|UIDevice|BCDOrientation", ui))

# ---------------------------------------------------------------- 5. as before
plist = plistlib.loads((APP / "Info.plist").read_bytes())
# TV mode (2026-11-26, BCDTVOutput.swift): the scene manifest names only the external display's scene; the app's own scene keeps
# what SwiftUI makes, one scene, as without a manifest.
manifest = plist.get("UIApplicationSceneManifest", {})
check("Info.plist is as it was: three orientations, no UIRequiresFullScreen, no iPad orientation key, and a scene manifest with only the TV's scene",
      plist["UISupportedInterfaceOrientations"] == ["UIInterfaceOrientationPortrait", "UIInterfaceOrientationLandscapeLeft", "UIInterfaceOrientationLandscapeRight"]
      and "UIRequiresFullScreen" not in plist and "UISupportedInterfaceOrientations~ipad" not in plist
      and manifest.get("UIApplicationSupportsMultipleScenes") is False
      and list(manifest.get("UISceneConfigurations", {})) == ["UIWindowSceneSessionRoleExternalDisplayNonInteractive"])
pbx = (R / "app/Madeira.xcodeproj/project.pbxproj").read_text()
tv_out = (APP / "BCDTVOutput.swift").read_text()
madeira_app = (APP / "MadeiraApp.swift").read_text()
preview_app = (R / "app/BCDPreview/BCDPreviewApp.swift").read_text()
check("iOS 27 TV mode registers UISceneAccessory.externalNonInteractive without generated scene manifest",
      "INFOPLIST_KEY_UIApplicationSceneManifest_Generation" not in pbx
      and "@available(iOS 27.0, *)" in tv_out
      and "UISceneAccessory" in tv_out
      and ".externalNonInteractive(sceneConfiguration:" in tv_out
      and "config.delegateClass = BCDTVSceneDelegate.self" in tv_out
      and "BCDTVAccessoryBridge()" in madeira_app
      and "BCDTVAccessoryBridge()" in preview_app)
check("the Xcode project builds the four files", all(f"{n} in Sources" in pbx and pbx.count(n) >= 4
                                                    for n in ("BCDFoldable.swift", "BCDFoldableLive.swift", "BCDFoldableSettings.swift", "BCDFoldableUI.swift")))
check("the device families are as they were", pbx.count('TARGETED_DEVICE_FAMILY = "1,2";') >= 1)
prev = (R / "tools/ui-preview.py").read_text()
check("the preview build leaves the engine side out and keeps the gate and the Settings row",
      'ENGINE_BOUND |= {"BCDFoldableLive.swift"}' in prev and "BCDFoldable.swift" not in re.search(r"ENGINE_BOUND = \{[^}]*\}", prev).group(0))
strings = re.sub(r"//[^\n]*", "", pure + live + row + ui)
check("no Madeira in what a person reads", "Madeira" not in strings)
# ---------------------------------------------------------------- 6. the top bar on a narrow landscape screen (2026-11-20)
# The Duo's outer display is 678 pt wide in landscape: the bar ran off the right edge (the settings button cut), seen in the
# iPhone Duo simulator. The bar is measured, not guessed: only a bar wider than the screen under it switches the update chip
# to "Update" and leaves the controller's name out; a bar that fits is the bar it always was (the inner display, pixel for
# pixel in the simulator, 2026-11-20).
fe = (APP / "BCDFrontEnd.swift").read_text()
arcade_rail = fe.split("private var rail: some View {", 1)[1].split("private func button(_ item: BCDDuoTab)", 1)[0]
check("Arcade centers the four navigation controls on either axis",
      "ForEach(BCDDuoTab.allCases)" in arcade_rail and "alignment: .center" in arcade_rail
      and "HStackLayout" in arcade_rail and "VStackLayout" in arcade_rail
      and "Spacer(" not in arcade_rail and 'Text("BCD")' not in arcade_rail)
check("the root tap recognizer only handles a handoff from the controller outside gameplay",
      ".simultaneousGesture(TapGesture().onEnded { focus.touched() }, isEnabled: focus.controllerActive && !store.inGame)" in fe)
check("the top bar measures itself and the screen under it",
      ".onGeometryChange(for: CGFloat.self) { $0.size.width } action: { topBarWidth = $0; fitTopBar() }" in fe
      and ".onGeometryChange(for: CGFloat.self) { $0.size.width } action: { shellWidth = $0; fitTopBar() }" in fe)
check("only a bar wider than the screen goes tight, and it comes back once the screen is as wide as it needed",
      "if topBarWidth > shellWidth + 0.5 { topBarNeeds = topBarWidth }" in fe and "} else if shellWidth >= topBarNeeds {\n            topBarNeeds = 0" in fe
      and "private var topBarTight: Bool { topBarNeeds > 0 && shellWidth < topBarNeeds }" in fe)
check("what the bar holds re-measures it (a controller, JIT, the Downloads badge)",
      all(f".onChange(of: {k}) {{ _, _ in topBarNeeds = 0 }}" in fe for k in ("focus.controllerActive", "store.system.jit", "store.downloads.isEmpty")))
check("tight: the short update chip, no memory chip, no controller name; the upright phone's title bar is never tight",
      "statusChips(tight: topBarTight)" in fe and "statusChips(tight: false)" in fe
      and "statusChips(tight: Bool)" in fe
      and "BCDUpdateChip(compact: (layout == .phonePortrait && system.jit != .on) || tight)" in fe
      and "if layout != .phonePortrait, !tight, let name = system.controllerName" in fe
      and "if layout == .pad && !tight { memoryChip }" in fe)
arcade_bar = fe[fe.index("private var editionStatusBar:"):fe.index("private func editionShoulder(")]
check("Arcade wraps whole status items to the trailing edge and shows both JIT and Memory on phones",
      "BCDArcadeFlow(trailing: true, gap: 8)" in fe
      and "jitChip" in arcade_bar and "memoryChip" in arcade_bar
      and "memoryLimitBytes" in fe and "if layout" not in arcade_bar)
check("on Duo both Arcade status labels get intrinsic space outside the native action toolbar",
      "BCDArcadeFlow(trailing: true, gap: 8) {\n                            arcadeStatus" in fe
      and "jitStatus.labelStyle(.titleAndIcon).fixedSize()" in fe
      and '.accessibilityIdentifier("bcd.status.memory")' in fe)
check("the Duo interface's update chip sits outside the system's shared glass on iOS 26 (it could hardly be read there)",
      "ToolbarItem(placement: .primaryAction) {\n                        BCDUpdateChip { settingsSection = .updates; settingsRequest += 1; select(.settings) }\n                    }\n                    .sharedBackgroundVisibility(.hidden)" in fe
      and "if #available(iOS 26.0, *) {" in fe)
check("upright, the tab bar's ground and line reach both sides; an iPhone without side insets is unchanged",
      ".ignoresSafeArea(edges: [.bottom, .leading, .trailing])" in fe
      and ".overlay(alignment: .top) { Rectangle().fill(BCDStyle.stroke).frame(height: 1) }\n                .ignoresSafeArea" in fe)
check("Issue #97: Duo outer portrait docks the Arcade rail inside the wide vertical system strip with overflow scroll",
      "dockInSystemStrip" in fe
      and "shown && !horizontal && metrics.height > metrics.width && sideInset >= 64" in fe
      and "ViewThatFits(in: .vertical)" in fe
      and "ScrollView(.vertical, showsIndicators: false)" in fe
      and "duoVerticalStatusBottom" in fe
      and "Color.clear.allowsHitTesting(false)" in fe)

wf = (R / ".github/workflows/build-ipa.yml").read_text()
check("the workflow runs this check", "tests/host/check-bcd-foldable.py" in wf)
sys.exit(0 if ok else 1)
