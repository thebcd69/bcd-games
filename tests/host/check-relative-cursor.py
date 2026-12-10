#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Mouse-look and the game's own cursor (round 714, agent A1 S10; feedback 9YXC9N); source checks, nothing runs.

env.MADEIRA_RELATIVE_CURSOR = 1 lets the drawn cursor of a directly started game show in Mouse-look while the program shows
its own cursor (menus) and hide while it hides it (play). Default off, so Mouse-look behaves as before:
  1. the switch is default off and needs the drawn cursor (MADEIRA_DIRECT_CURSOR) to be on;
  2. renderCursor's visibility admits Mouse-look only through the switch, and still needs the program's cursor shown;
  3. the relative finger branch hands the move to stickMoved() (the drawn cursor follows Wine's) only with the switch, outside
     a Windows desktop session, and only for a real move; it still sends the same relative motion and returns;
  4. nothing else that tests Mouse-look changed: the route, the automatic lock, the touch cursor and the tap guards.
"""
import sys
from pathlib import Path

R = Path(__file__).resolve().parents[2]
hw = (R / "app/Madeira/HardwareInput.swift").read_text()
cv = (R / "app/Madeira/ContentView.swift").read_text()
failures = 0


def require(cond, label):
    global failures
    print(("PASS: " if cond else "FAIL: ") + label)
    if not cond:
        failures += 1


require('static let relativeCursorEnabled = directCursorEnabled && flag("MADEIRA_RELATIVE_CURSOR", defaultOn: false)' in hw,
        "the legacy env switch is default off (only 1 turns it on) and needs the drawn cursor")
require('enum RelativeCursorMode: String, CaseIterable { case off, auto, always }' in cv
        and '@Published var relativeCursor: RelativeCursorMode = .off' in cv
        and '@Published var disableLookScroll = false' in cv,
        "build 1006: Mouse-look cursor mode defaults to .off and two-finger look scroll disable defaults to false")
require('static var activeRelativeCursorMode: InputSettings.RelativeCursorMode {' in hw
        and 'guard directCursorEnabled else { return .off }' in hw
        and 'return relativeCursorEnabled ? .auto : .off' in hw,
        "activeRelativeCursorMode combines UI setting and legacy MADEIRA_RELATIVE_CURSOR, gated on directCursorEnabled")
require("let relMode = Self.activeRelativeCursorMode" in hw
        and "let visible = (mouseInUse || touchCursorActive) && focused && shown && (!rel || relMode != .off)" in hw,
        "the drawn cursor shows in Mouse-look only when activeRelativeCursorMode != .off")
branch = cv[cv.index("        if input.relative {\n            let sens = CGFloat(input.sensRel * gain)"):]
branch = branch[:branch.index("            return\n        }\n")]
require("winios_pointer(ix, iy, F_MOVE, 0)\n" in branch
        and "if HardwareInput.activeRelativeCursorMode != .off {" in branch
        and "HardwareInput.shared.stickMoved()" in branch
        and "winios_cursor_move(Int32(Self.cursor.x), Int32(Self.cursor.y))" in branch
        and branch.index("winios_pointer(ix, iy, F_MOVE, 0)") < branch.index("stickMoved()")
        and "if ix != 0 || iy != 0 {" in branch,
        "the finger's relative move is sent as before, then (opt-in on) direct uses stickMoved() and desktop updates the cursor")
require("if InputSettings.shared.relative {" in hw
        and "if Self.desktopMode && Self.activeRelativeCursorMode != .off {" in hw
        and "guard directCursorLive, !InputSettings.shared.relative else { return }" in hw
        and "let relOptIn = InputSettings.shared.relative" in hw
        and "if !desktopMode && !InputSettings.shared.relative {" in cv,
        "the touch cursor, automatic lock, and tap guards still exclude Mouse-look; route admits Mouse-look only in desktop with cursor opt-in")
require("!(InputSettings.shared.relative && InputSettings.shared.disableLookScroll)" in cv,
        "two-finger scroll in Mouse-look is suppressed only when the opt-in toggle is on")
print("\n%s" % ("ALL PASS" if failures == 0 else "%d FAILURE(S)" % failures))
sys.exit(0 if failures == 0 else 1)
