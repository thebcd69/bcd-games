#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Keep the left-edge Back gesture confined to front-end subpages."""

from pathlib import Path

root = Path(__file__).resolve().parents[2] / "app" / "Madeira"
gesture = (root / "BCDEdgeBack.swift").read_text()
main = (root / "ContentView.swift").read_text()
settings = (root / "BCDSettings.swift").read_text()
game = (root / "BCDGamePage.swift").read_text()

assert 'static let defaultValue: @MainActor () -> Bool = { false }' in gesture
assert 'gesture.edges = .left' in gesture and 'UITouch.TouchType.direct.rawValue' in gesture
assert 'gesture.maximumNumberOfTouches = 1' in gesture
assert 'touch.location(in: window).x <= window.bounds.minX + 20' in gesture
assert 'host.window === window, host !== window' in gesture and 'host.addGestureRecognizer(gesture)' in gesture
assert 'static func dismantleUIView' in gesture and 'gesture.view?.removeGestureRecognizer(gesture)' in gesture
assert 'direction.x > abs(direction.y)' in gesture
assert 'guard gesture.state == .ended, canGoBack() else { return }' in gesture
assert 'guard drag.x >= 52, drag.x > abs(drag.y) else { return }' in gesture

uses = {p.name: p.read_text().count('.bcdEdgeBack(when:') for p in root.rglob('*.swift')}
assert {name: count for name, count in uses.items() if count} == {
    'BCDSettings.swift': 2, 'BCDGamePage.swift': 1, 'BCDAchievementPage.swift': 1,
    'BCDCompatibilityView.swift': 1, 'BCDModsView.swift': 1,
}
assert main.count('.environment(\\.bcdEdgeBackAvailable, {') == 1
frontend = main.split('private var rootContent: some View', 1)[1].split('private func appChrome', 1)[0]
assert frontend.index('sessionBody') < frontend.index('BCDLiveFrontEnd(') < frontend.index('.environment(\\.bcdEdgeBackAvailable, {')
assert 'library.current == nil && library.startingJIT == nil && wine_process_is_running() == 0' in frontend
assert 'mode == .stacked && pushed && covered == nil && confirm == nil && reading == nil && !controllersShown' in settings
assert 'when: { active && model.canGoBackFromEdge }' in settings
assert 'visible && !gameCoverOpen && model.pending == nil && model.chooser == nil' in game
assert 'workshop != nil || compatibilityGame != nil || achievements != nil || modsGame != nil' in game
assert 'focus.ownsLayer(options == nil ? Self.layer : Self.panelLayer)' in game
assert 'showOptions(back.page, focusing: back.focus)' in game.split('private func backFromEdge()', 1)[1].split('private var hasOptions', 1)[0]
assert '!picking && draft == nil && removal == nil && workshop == nil' in (root / 'BCDModsView.swift').read_text()

print('PASS: front-end-only edge Back, live session guard, modal exclusions and existing Back routes')
