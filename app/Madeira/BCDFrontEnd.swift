// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// BCD modifications: Edition navigation styling, 2026-12-03.
// BCD modifications: storefront catalog and controller tab navigation, 2026-12-04.
// Portions copyright 2026 creeper4004: colour profiles and Settings > Appearance, from thebcd69/bcd-games pull request #27; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.

import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

/// BCD's interface: the shell around Home, Library and Downloads (docs/BCD-UI-ARCHITECTURE.md).
/// Tabs across the top (LB/RB), the device's state on the right, the buttons' hints along
/// the bottom; on an upright iPhone the tabs move to the bottom. While a game runs
/// (`store.inGame`) the whole tree is gone, so it draws nothing and holds no animation.
// The native Duo interface (below, BCDDuoFrontEnd) is thebcd69/bcd-games#43 by Paulo Eduardo Correa / pauloec; it runs only on the foldable
// iPhone with Duo enhancements on (BCDDuoFeatures). Every other device draws BCDOriginalFrontEnd, the shell BCD had before.
struct BCDFrontEnd: View {
    @ObservedObject var store: BCDStore
    var tab: BCDTab = .home
    var focus: BCDFocus? = nil
    var body: some View {
        if BCDDuoFeatures.active { BCDDuoFrontEnd(store: store, tab: tab, focus: focus) }
        else { BCDOriginalFrontEnd(store: store, tab: tab, focus: focus) }
    }
}

private struct BCDOriginalFrontEnd: View {
    @ObservedObject var store: BCDStore
    @StateObject private var focus: BCDFocus
    @State private var tab: BCDTab
    /// 2026-11-20 (the iPhone Duo's outer display, 678 pt wide in landscape: the settings button ran off the right edge): the
    /// screen's width under the top bar, the top bar's own width, and the width the top bar needed the last time it did not fit
    /// with "Update available" (0: it fits, and the bar is what it always was). While the screen is narrower than that the update
    /// chip says "Update". Measured, never assumed: a bar that fits is never changed.
    @State private var shellWidth: CGFloat = 0
    @State private var topBarWidth: CGFloat = 0
    @State private var topBarNeeds: CGFloat = 0
    @State private var showSettings = false
    /// The section Settings opens at (the update chip's Updates); nil is its list.
    @State private var settingsSection: BCDSettingsSection?
    /// Y on the library tab: each press opens or closes its search.
    @State private var librarySearch = 0
    @State private var storeSearch = 0
    /// The menus over the shell (BCDMenu.swift): a game's, on a long press or X, and the library's sort.
    /// A plain reference: the screens only call it; the overlay (BCDMenuHost) is what observes it.
    @State private var cardMenu = BCDMenuModel()
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical

    init(store: BCDStore, tab: BCDTab = .home, focus: BCDFocus? = nil) {
        self.store = store
        _tab = State(initialValue: tab == .store && !BCDInterfaceDesign.isEdition ? .library : tab)
        _focus = StateObject(wrappedValue: focus ?? BCDFocus())
    }

    private var layout: BCDLayout { BCDLayout.of(horizontal: horizontal, vertical: vertical) }

    /// The hint bar under the screen: a controller was the last input and the screen has buttons.
    /// (Never on an upright iPhone, which has the tab bar there.) The screens read it as `\.bcdHintBar`.
    private var hintBarShown: Bool { layout != .phonePortrait && focus.controllerActive && !focus.hints.isEmpty }

    var body: some View {
        Group {
            if store.inGame {
                Color.black.ignoresSafeArea()
            } else {
                shell
            }
        }
        .onChange(of: store.inGame) { _, playing in
            focus.enabled = !playing
            // The game gets the memory the pictures held; they decode again afterwards.
            if playing { BCDArt.shared.purge() }
        }
    }

    private var shell: some View {
        Group {
            if BCDInterfaceDesign.isEdition { editionShell }
            else { legacyShell }
        }
        .coordinateSpace(name: BCDFocus.space)
        // The menu reads the focus and the layout from the environment: it sits inside them.
        .modifier(BCDMenuHost(model: cardMenu))
        .environment(\.bcdLayout, layout)
        .environment(\.bcdHintBar, hintBarShown)
        .environmentObject(focus)
        .environmentObject(store)
        .environment(\.bcdMenu, cardMenu)
        .foregroundStyle(BCDStyle.text)
        .preferredColorScheme(BCDEdition.colorScheme)
        // Settings clears the buttons when it goes: the shell's come back once it has.
        .fullScreenCover(isPresented: $showSettings, onDismiss: { installButtons(); BCDPresentation.didClose() }) {
            BCDSettingsRoot(store: store, close: { showSettings = false; settingsSection = nil }, section: settingsSection)
                .environmentObject(focus)
        }
        .onAppear {
            cardMenu.store = store
            if tab == .store { focus.scope(to: "store.") }
            installButtons()
        }
        .onChange(of: tab) { old, next in
            if next == .store || old == .store { focus.scope(to: next == .store ? "store." : nil) }
            installButtons()
        }
        .onChange(of: BCDInterfaceDesign.isEdition) { _, edition in
            if !edition && tab == .store { tab = .library }
        }
        // X shows while the ring is on a game's card.
        .onChange(of: focus.focused) { _, _ in installButtons() }
    }

    // The original 727 arrangement remains a separate, unchanged fallback.
    private var legacyShell: some View {
        VStack(spacing: 0) {
            if layout != .phonePortrait { topBar }
            else { portraitTitle }
            content
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { shellWidth = $0; fitTopBar() }
            if layout == .phonePortrait { portraitTabs }
            else if hintBarShown { hintBar }
        }
        .background { BCDBackdrop() }
    }

    // Edition's rail stays in the shell; the in-game branch never constructs it.
    private var editionShell: some View {
        BCDArcadeNavigation(selected: BCDDuoTab(rawValue: tab.rawValue)!, downloads: store.downloads.count) { next in
            if let page = BCDTab(rawValue: next.rawValue) { tab = page } else { openSettings() }
        } content: {
            VStack(spacing: 0) {
                editionStatusBar
                if tab != .home {
                    Text(tab.title)
                        .font(.system(size: layout == .pad ? 28 : 23, weight: .black))
                        .foregroundStyle(BCDEdition.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, layout.gutter).padding(.top, 8).padding(.bottom, 4)
                        .accessibilityAddTraits(.isHeader)
                }
                content.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                if hintBarShown { hintBar }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .foregroundStyle(BCDEdition.ink)
            .background {
                if tab == .home || tab == .library || tab == .store { BCDArcadePageBackdrop() }
                else { BCDEdition.paper }
            }
        }
        .background(BCDEdition.paper.ignoresSafeArea())
    }

    private var editionStatusBar: some View {
        BCDArcadeFlow(trailing: true, gap: 8) {
            if focus.controllerActive { HStack(spacing: 4) { editionShoulder("LB"); editionShoulder("RB") } }
            BCDUpdateChip(compact: true) { settingsSection = .updates; showSettings = true }
            if let name = store.system.controllerName { controllerChip(name) }
            HStack(spacing: 8) { jitChip; memoryChip }
        }
        .padding(.horizontal, layout == .pad ? layout.gutter : 8)
        .frame(minHeight: 44)
        .background(BCDEdition.paper)
        .overlay(alignment: .bottom) { Rectangle().fill(BCDEdition.rule).frame(height: 1) }
    }

    private func editionShoulder(_ text: String) -> some View {
        Text(text).font(.system(size: 11, weight: .heavy))
            .foregroundStyle(BCDEdition.onBlue)
            .frame(width: 30, height: 22)
            .background(BCDEdition.blue, in: Capsule())
            .accessibilityHidden(true)
    }

    // MARK: Screens

    @ViewBuilder private var content: some View {
        switch tab {
        case .home: BCDHomeView(openLibrary: { tab = .library }, openDownloads: { tab = .downloads })
        case .library: BCDLibraryView(searchRequest: librarySearch)
        case .store:
            if BCDInterfaceDesign.isEdition { BCDStoreCatalogView(searchRequest: storeSearch) }
            else { BCDLibraryView(searchRequest: librarySearch) }
        case .downloads: BCDDownloadsView()
        }
    }

    private func installButtons() {
        // A page or menu over the shell has its own buttons; Settings sets its own too.
        guard !focus.layerOpen, !showSettings else { return }
        var list: [(BCDHint, () -> Void)] = [
            (BCDHint(button: .leftShoulder, title: "Previous"), { cycle(-1) }),
            (BCDHint(button: .rightShoulder, title: "Next"), { cycle(1) }),
            (BCDHint(button: .a, title: tab == .downloads ? "Pause or resume" : "Open"), {}),
        ]
        // The library's search: Y opens it (and closes it again).
        if tab == .library { list.append((BCDHint(button: .y, title: "Search"), { librarySearch += 1 })) }
        if tab == .store { list.append((BCDHint(button: .y, title: "Search"), { storeSearch += 1 })) }
        // A game's menu: X while the ring is on its card (Home's recent games and Continue playing, the Library's grid).
        if tab != .downloads, let game = BCDMenuModel.gameID(focused: focus.focused, store: store) {
            list.append((BCDHint(button: .x, title: "Menu"), { cardMenu.showCard(game) }))
        }
        list.append((BCDHint(button: .menu, title: "Settings"), { openSettings() }))
        focus.setHandlers(list)
    }

    private func openSettings() {
        showSettings = true
    }

    private func cycle(_ step: Int) {
        let all = BCDInterfaceDesign.isEdition ? BCDTab.allCases : BCDTab.classic
        let index = ((all.firstIndex(of: tab) ?? 0) + step + all.count) % all.count
        withAnimation(.easeOut(duration: 0.18)) { tab = all[index] }
    }

    // MARK: Bars

    private var topBar: some View {
        HStack(spacing: 8) {
            if focus.controllerActive { shoulder("LB") }
            ForEach(BCDTab.classic) { item in tabButton(item) }
            if focus.controllerActive { shoulder("RB") }
            Spacer(minLength: 12)
            statusChips(tight: topBarTight)
            settingsButton
        }
        .padding(.horizontal, layout.gutter).padding(.top, layout == .pad ? 10 : 6).padding(.bottom, 6)
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { topBarWidth = $0; fitTopBar() }
        // What the bar holds besides the update chip: a change re-measures it with "Update available".
        .onChange(of: focus.controllerActive) { _, _ in topBarNeeds = 0 }
        .onChange(of: store.system.jit) { _, _ in topBarNeeds = 0 }
        .onChange(of: store.downloads.isEmpty) { _, _ in topBarNeeds = 0 }   // the Downloads tab's badge
    }

    /// The top bar did not fit with "Update available" in a screen this wide or narrower (topBarNeeds).
    private var topBarTight: Bool { topBarNeeds > 0 && shellWidth < topBarNeeds }

    /// Wider than the screen with the long chip: remember how wide, so the short chip stays until the screen is that wide again.
    private func fitTopBar() {
        guard shellWidth > 0, topBarWidth > 0 else { return }
        if topBarNeeds == 0 {
            if topBarWidth > shellWidth + 0.5 { topBarNeeds = topBarWidth }
        } else if shellWidth >= topBarNeeds {
            topBarNeeds = 0
        }
    }

    private var portraitTitle: some View {
        HStack {
            Text(tab.title).font(BCDStyle.title(30))
            Spacer()
            statusChips(tight: false)
            settingsButton
        }
        .padding(.horizontal, 20).padding(.top, 8).padding(.bottom, 6)
    }

    private var portraitTabs: some View {
        HStack {
            ForEach(BCDTab.classic) { item in
                Button { tab = item } label: {
                    VStack(spacing: 4) {
                        Image(systemName: item.symbol).font(.system(size: 20, weight: .semibold))
                        Text(item.title).font(BCDStyle.label(11))
                    }
                    .frame(maxWidth: .infinity, minHeight: 50)
                    .foregroundStyle(item == tab ? AnyShapeStyle(BCDStyle.glow) : AnyShapeStyle(BCDStyle.textSoft))
                    .overlay(alignment: .topTrailing) {
                        if item == .downloads && !store.downloads.isEmpty { badge.offset(x: -22, y: -2) }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.top, 6)
        // The bar's ground and its line reach both sides of the screen (2026-11-20: upright, the iPhone Duo's outer display keeps
        // a column on the right for the camera and the status bar, and the bar stopped short of it). An iPhone upright has no
        // side insets: there nothing moves.
        .background(alignment: .top) {
            BCDStyle.ground.opacity(0.92)
                .overlay(alignment: .top) { Rectangle().fill(BCDStyle.stroke).frame(height: 1) }
                .ignoresSafeArea(edges: [.bottom, .leading, .trailing])
        }
    }

    private func tabButton(_ item: BCDTab) -> some View {
        let selected = item == tab
        return Button { withAnimation(.easeOut(duration: 0.18)) { tab = item } } label: {
            HStack(spacing: 7) {
                Text(item.title).font(BCDStyle.heading(layout == .pad ? 18 : 16))
                if item == .downloads && !store.downloads.isEmpty { badge }
            }
            .padding(.horizontal, 14).padding(.vertical, 8)
            .foregroundStyle(selected ? BCDStyle.ground : BCDStyle.textSoft)
            .background { if selected { Capsule().fill(BCDStyle.text) } }
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var badge: some View {
        Text("\(store.downloads.count)")
            .font(.system(size: 11, weight: .heavy, design: .rounded))
            .foregroundStyle(BCDStyle.onAccent)
            .frame(minWidth: 18, minHeight: 18)
            .background(BCDStyle.glow, in: Capsule())
    }

    private func shoulder(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 11, weight: .heavy, design: .rounded))
            .foregroundStyle(BCDStyle.ground)
            .frame(width: 30, height: 22)
            .background(BCDStyle.text, in: Capsule())
            .accessibilityHidden(true)
    }

    /// `tight`: the top bar did not fit with "Update available" (topBarTight); the update chip says "Update" and the memory chip
    /// and the controller's name are left out.
    @ViewBuilder private func statusChips(tight: Bool) -> some View {
        let system = store.system
        HStack(spacing: 8) {
            BCDUpdateChip(compact: (layout == .phonePortrait && system.jit != .on) || tight) { settingsSection = .updates; showSettings = true }
            if layout != .phonePortrait || system.jit != .on { jitChip }
            if layout == .pad && !tight { memoryChip }
            if layout != .phonePortrait, !tight, let name = system.controllerName { controllerChip(name) }
        }
    }

    private func controllerChip(_ name: String) -> some View {
        HStack(spacing: 6) {
            Image(systemName: "gamecontroller.fill")
            Text(store.system.controllerBattery.map { "\(name) · \($0)%" } ?? name)
                .lineLimit(BCDInterfaceDesign.isEdition ? nil : 1)
        }
        .font(BCDStyle.label(12)).foregroundStyle(BCDStyle.textSoft)
    }

    @ViewBuilder private var jitChip: some View {
        let system = store.system
        let chip = BCDStatusChip(text: system.jit == .on ? "JIT on" : system.jit == .waiting ? "JIT…" : "JIT off",
                                 color: system.jit == .on ? BCDStyle.mint : BCDStyle.amber).fixedSize()
        if system.jit == .off {
            Button { store.actions?.enableJIT() } label: { chip }
                .buttonStyle(.plain).accessibilityLabel("JIT is off. Turn JIT on")
                .accessibilityIdentifier("bcd.home.jit-chip")
        } else { chip.accessibilityIdentifier("bcd.status.jit") }
    }

    @ViewBuilder private var memoryChip: some View {
        if let limit = store.system.memoryLimitBytes {
            BCDStatusChip(text: "Memory \(BCDFormat.bytes(limit))",
                          color: store.system.increasedMemoryLimit ? BCDStyle.mint : BCDStyle.amber)
                .accessibilityIdentifier("bcd.status.memory")
        }
    }

    private var settingsButton: some View {
        Button { openSettings() } label: {
            Image(systemName: "gearshape.fill")
                .font(.system(size: 17, weight: .semibold))
                .frame(width: 38, height: 38)
                .background(BCDStyle.surfaceRaised, in: Circle())
                .overlay(Circle().strokeBorder(BCDStyle.stroke, lineWidth: 1))
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Settings")
    }

    private var hintBar: some View {
        HStack(spacing: 22) {
            Spacer()
            ForEach(focus.hints.filter { $0.button != .leftShoulder && $0.button != .rightShoulder }) { BCDHintView(hint: $0) }
        }
        // Under a menu or page the overlay draws its own hints; the bar keeps its room.
        .opacity(focus.layerOpen ? 0 : 1)
        .padding(.horizontal, layout.gutter).frame(height: 40)
        .overlay(alignment: .top) { Rectangle().fill(BCDStyle.stroke.opacity(0.7)).frame(height: 1) }
    }
}

enum BCDTab: String, CaseIterable, Identifiable {
    case home, library, store, downloads
    static var classic: [Self] { allCases.filter { $0 != .store } }
    var id: String { rawValue }
    var title: String {
        switch self {
        case .home: return "Home"
        case .library: return "Library"
        case .store: return "Store"
        case .downloads: return "Downloads"
        }
    }
    var symbol: String {
        switch self {
        case .home: return "house.fill"
        case .library: return "square.grid.2x2.fill"
        case .store: return "bag.fill"
        case .downloads: return "arrow.down.circle.fill"
        }
    }
}

// Native Duo navigation; the original interface above remains the fallback.
private enum BCDDuoTab: String, CaseIterable, Identifiable {
    case home, library, store, downloads, settings
    static var visible: [Self] { BCDInterfaceDesign.isEdition ? allCases : allCases.filter { $0 != .store } }
    var id: String { rawValue }
    var title: String { self == .settings ? "Settings" : BCDTab(rawValue: rawValue)!.title }
    var symbol: String { self == .settings ? "gearshape.fill" : BCDTab(rawValue: rawValue)!.symbol }
}
/// Only the bar moves. The content keeps its place in the SwiftUI tree, including
/// the native Duo navigation stacks, and keeps its own reading and gesture directions.
/// Issue #97 (iPhone Duo outer display portrait): when a vertical rail shares an edge with a wide
/// vertical system status/dock strip (`sideInset >= 64` while `height > width`), dock the rail inside
/// that strip below the system clock/status controls (with overflow scrolling if constrained) instead
/// of placing a second column beside it. Every other device and orientation has `sideInset < 64` or
/// `width >= height` and keeps its exact layout.
private struct BCDArcadeStripMetrics: Equatable {
    var width: CGFloat = 0
    var height: CGFloat = 0
    var leading: CGFloat = 0
    var trailing: CGFloat = 0
    var top: CGFloat = 0
    var bottom: CGFloat = 0
}

private struct BCDArcadeNavigation<Content: View>: View {
    var shown = true
    let selected: BCDDuoTab
    let downloads: Int
    let select: (BCDDuoTab) -> Void
    @ViewBuilder let content: () -> Content
    @Environment(\.layoutDirection) private var direction
    @Environment(\.bcdLayout) private var layout
    @State private var metrics = BCDArcadeStripMetrics()

    private var position: BCDInterfaceDesign.RailPosition { BCDInterfaceDesign.shared.railPosition }
    private var onRight: Bool { position != .left }
    private var leading: Bool { onRight == (direction == .rightToLeft) }
    private var horizontal: Bool { position.isHorizontal }
    private var beforeContent: Bool { horizontal ? position == .top : leading }
    private var backgroundEdges: Edge.Set {
        if horizontal { return [position == .top ? .top : .bottom, .leading, .trailing] }
        return [.top, .bottom, leading ? .leading : .trailing]
    }

    private var sideInset: CGFloat { leading ? metrics.leading : metrics.trailing }
    private var dockInSystemStrip: Bool {
        shown && !horizontal && metrics.height > metrics.width && sideInset >= 64
    }

    var body: some View {
        let arrangement = horizontal ? AnyLayout(VStackLayout(spacing: 0)) : AnyLayout(HStackLayout(spacing: 0))
        let sideEdge: Edge.Set = leading ? .leading : .trailing
        arrangement {
            if shown && !dockInSystemStrip && beforeContent { rail }
            content()
            if shown && !dockInSystemStrip && !beforeContent { rail }
        }
        .onGeometryChange(for: BCDArcadeStripMetrics.self) { proxy in
            BCDArcadeStripMetrics(
                width: proxy.size.width,
                height: proxy.size.height,
                leading: proxy.safeAreaInsets.leading,
                trailing: proxy.safeAreaInsets.trailing,
                top: proxy.safeAreaInsets.top,
                bottom: proxy.safeAreaInsets.bottom
            )
        } action: { metrics = $0 }
        .overlay(alignment: leading ? .topLeading : .topTrailing) {
            if dockInSystemStrip {
                ZStack(alignment: leading ? .topLeading : .topTrailing) {
                    Color.clear.allowsHitTesting(false)
                    duoDockedRail(stripWidth: sideInset, topInset: metrics.top, bottomInset: metrics.bottom)
                }
                .ignoresSafeArea(edges: [sideEdge, .top, .bottom])
            }
        }
    }

    private func duoDockedRail(stripWidth: CGFloat, topInset: CGFloat, bottomInset: CGFloat) -> some View {
        // Reserve room for the Duo vertical system status controls (clock + battery/signal ring) at the top
        // of the strip, and fall back to vertical scrolling if system controls or Live Activities reduce the
        // remaining height below the natural pill height.
        let statusBottom = Self.duoVerticalStatusBottom(stripWidth: stripWidth, leading: leading)
        let systemClearance = max(172, topInset + 156, statusBottom)
        let pillWidth = min(max(stripWidth - 22, 52), 58)
        let buttons = VStack(spacing: 2) {
            ForEach(BCDDuoTab.allCases) { item in button(item) }
        }
        .padding(.vertical, 8)
        .frame(width: pillWidth)
        return VStack(spacing: 0) {
            Color.clear.frame(height: systemClearance).allowsHitTesting(false)
            ViewThatFits(in: .vertical) {
                buttons
                ScrollView(.vertical, showsIndicators: false) {
                    buttons
                }
                .scrollBounceBehavior(.basedOnSize)
            }
            .frame(width: pillWidth)
            .bcdArcadeGlass(in: RoundedRectangle(cornerRadius: 24).inset(by: 2), tint: BCDEdition.rail, interactive: false) {
                RoundedRectangle(cornerRadius: 24).fill(BCDEdition.rail)
            }
            Spacer(minLength: 0)
        }
        .padding(.bottom, max(bottomInset, 22))
        .frame(width: stripWidth, alignment: .center)
        .accessibilityElement(children: .contain)
    }

    private static func duoVerticalStatusBottom(stripWidth: CGFloat, leading: Bool) -> CGFloat {
        #if os(iOS)
        guard let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .first(where: { $0.activationState == .foregroundActive })
            ?? UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
              let status = scene.statusBarManager?.statusBarFrame,
              !status.isEmpty,
              status.width <= stripWidth + 24 else { return 0 }
        let onEdge = leading ? status.minX <= stripWidth + 8 : status.maxX >= (scene.coordinateSpace.bounds.width - stripWidth - 8)
        return onEdge ? status.maxY + 14 : 0
        #else
        return 0
        #endif
    }

    private var rail: some View {
        let arrangement = horizontal ? AnyLayout(HStackLayout(spacing: 8)) : AnyLayout(VStackLayout(spacing: 0))
        let thickness: CGFloat = horizontal || layout == .phonePortrait ? 52 : 64
        return arrangement {
            ForEach(BCDDuoTab.allCases) { item in button(item) }
        }
        .frame(width: horizontal ? nil : thickness, height: horizontal ? thickness : nil)
        .frame(maxWidth: horizontal ? .infinity : nil, maxHeight: horizontal ? nil : .infinity, alignment: .center)
        .bcdArcadeGlass(in: RoundedRectangle(cornerRadius: 24).inset(by: 2), tint: BCDEdition.rail, interactive: false) {
            BCDEdition.rail.ignoresSafeArea(edges: backgroundEdges)
        }
        .accessibilityElement(children: .contain)
    }

    private var selectionEdge: Alignment {
        horizontal ? (position == .top ? .bottom : .top) : (leading ? .trailing : .leading)
    }

    private func button(_ item: BCDDuoTab) -> some View {
        let active = item == selected
        return Button { withAnimation(.easeOut(duration: 0.18)) { select(item) } } label: {
            Image(systemName: item.symbol)
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(active ? BCDEdition.rail : BCDEdition.onRail)
                .frame(width: 44, height: 44)
                .background {
                    if active { RoundedRectangle(cornerRadius: 9).fill(BCDEdition.onRail) }
                    else if let backing = BCDThemeStore.shared.railIconBacking {
                        RoundedRectangle(cornerRadius: 10).fill(backing.color).frame(width: 32, height: 32)
                    }
                }
                .overlay(alignment: selectionEdge) {
                    if active {
                        RoundedRectangle(cornerRadius: 1).fill(BCDEdition.orange)
                            .frame(width: horizontal ? 23 : 3, height: horizontal ? 3 : 23)
                            .offset(x: horizontal ? 0 : (onRight ? -4 : 4),
                                    y: horizontal ? (position == .top ? -4 : 4) : 0)
                            .accessibilityHidden(true)
                    }
                }
                .overlay(alignment: horizontal || leading ? .topTrailing : .topLeading) {
                    if item == .downloads && downloads > 0 {
                        Text("\(downloads)").font(.system(size: 10, weight: .bold)).monospacedDigit()
                            .foregroundStyle(Color.black).padding(.horizontal, 4).frame(minWidth: 17, minHeight: 17)
                            .background(BCDEdition.orange, in: Capsule()).offset(y: -3).accessibilityHidden(true)
                    }
                }
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(item.title)
        .accessibilityIdentifier("arcade.bar." + item.rawValue)
        .accessibilityValue(item == .downloads && downloads > 0 ? "\(downloads)" : "")
        .accessibilityAddTraits(active ? .isSelected : [])
    }
}

private struct BCDDuoFrontEnd: View {
    @ObservedObject var store: BCDStore
    @StateObject private var focus: BCDFocus
    @State private var tab: BCDDuoTab
    /// The section Settings opens at (the update chip's Updates); nil is its list.
    @State private var settingsSection: BCDSettingsSection?
    @State private var settingsRequest = 0
    /// Y on the library tab: each press opens or closes its search.
    @State private var librarySearch = 0
    @State private var storeSearch = 0
    /// The menus over the shell (BCDMenu.swift): a game's, on a long press or X, and the library's sort.
    /// A plain reference: the screens only call it; the overlay (BCDMenuHost) is what observes it.
    @State private var cardMenu = BCDMenuModel()
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical

    init(store: BCDStore, tab: BCDTab = .home, focus: BCDFocus? = nil) {
        self.store = store
        let initialTab: BCDTab = tab == .store && !BCDInterfaceDesign.isEdition ? .library : tab
        _tab = State(initialValue: BCDDuoTab(rawValue: initialTab.rawValue)!)
        _focus = StateObject(wrappedValue: focus ?? BCDFocus())
    }

    private var layout: BCDLayout { BCDLayout.of(horizontal: horizontal, vertical: vertical) }

    /// The hint bar under the screen: a controller was the last input and the screen has buttons.
    /// (Never on an upright iPhone, which has the tab bar there.) The screens read it as `\.bcdHintBar`.
    private var hintBarShown: Bool { focus.controllerActive && !focus.hints.isEmpty }
    private var hideTabsForController: Bool { focus.controllerActive && (!focus.layerOpen || tab == .settings) }

    private var usesArcadeBar: Bool { BCDInterfaceDesign.isEdition && BCDInterfaceDesign.shared.railPosition != .system }
    private var controllerTabsAtBottom: Bool { usesArcadeBar && BCDInterfaceDesign.shared.railPosition == .bottom }

    var body: some View {
        Group {
            if store.inGame {
                Color.black.ignoresSafeArea()
            } else {
                shell
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("BCDDesktopDidQuit"))) { _ in
            select(.home)
        }
        .onChange(of: store.restartMessage) { _, message in
            guard let message else { return }
            store.restartMessage = nil
            cardMenu.confirm(BCDGameQuestion(title: "Close BCD to restart?", message: message,
                confirm: "Close BCD", destructive: false, defaultCancel: true)) { store.closeForRestart?() }
        }
        // A touch only needs to hand control back after gamepad input. An active ancestor
        // recognizer can otherwise consume the first tap on UIKit's expanded sidebar.
        .simultaneousGesture(TapGesture().onEnded { focus.touched() }, isEnabled: focus.controllerActive && !store.inGame)
        .onChange(of: store.inGame) { _, playing in
            focus.enabled = !playing
            // The game gets the memory the pictures held; they decode again afterwards.
            if playing { BCDArt.shared.purge() }
        }
    }

    private var shell: some View {
        VStack(spacing: 0) {
            if hideTabsForController && !controllerTabsAtBottom { controllerTabs }
            // Reserve actual layout space: TabView's UIKit containers do not
            // consistently propagate an ancestor's safe-area inset to pages.
            BCDArcadeNavigation(shown: usesArcadeBar && !hideTabsForController, selected: tab,
                                downloads: store.downloads.count, select: select) {
                nativeTabs.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            if hideTabsForController && controllerTabsAtBottom { controllerTabs }
        }
            .background((BCDInterfaceDesign.isEdition ? BCDEdition.paper : BCDStyle.ground).ignoresSafeArea())
            .coordinateSpace(name: BCDFocus.space)
            .modifier(BCDMenuHost(model: cardMenu))
            .environment(\.bcdLayout, layout)
            .environment(\.bcdHintBar, hintBarShown)
            .environmentObject(focus)
            .environmentObject(store)
            .environment(\.bcdMenu, cardMenu)
            .foregroundStyle(BCDStyle.text)
            // The native sidebar draws white selected titles. Use the action fill there;
            // the pages keep the lighter link color on dark paper.
            .tint(BCDInterfaceDesign.isEdition && BCDEdition.colorScheme == .dark ? BCDStyle.violet : BCDStyle.lavender)
            .preferredColorScheme(BCDEdition.colorScheme)
            .onAppear { focus.scope(to: tab.rawValue + "."); cardMenu.store = store; installButtons() }
            .onChange(of: BCDInterfaceDesign.isEdition) { _, edition in
                if !edition && tab == .store { select(.library) }
            }
            .onChange(of: tab) { _, _ in DispatchQueue.main.async { installButtons() } }
            .onChange(of: focus.focused) { _, _ in installButtons() }
    }

    /// System tabs own their glass and placement: a sidebar on the inner display,
    /// vertical bars where Duo requires them, and standard tabs on other phones.
    /// build 1006 (ZMM36T): when BCD's own Arcade rail (or controller tabs) replaces the
    /// system navigation, switch TabView to .tabBarOnly so UIKit does not render a second
    /// system sidebar or stray sidebar-toggle chrome alongside BCDArcadeNavigation.
    @ViewBuilder private var nativeTabs: some View {
        let tabs = TabView(selection: Binding(get: { tab }, set: select)) {
            ForEach(BCDDuoTab.visible) { item in
                Tab(item.title, systemImage: item.symbol, value: item) {
                    page(item)
                        .tint(BCDStyle.lavender)
                        .toolbarVisibility(usesArcadeBar || hideTabsForController ? .hidden : .visible, for: .tabBar)
                }
                .badge(item == .downloads ? store.downloads.count : 0)
            }
        }
        if usesArcadeBar || hideTabsForController {
            tabs.tabViewStyle(.tabBarOnly)
        } else {
            tabs
                .tabViewStyle(.sidebarAdaptable)
                .defaultAdaptableTabBarPlacement(.sidebar)
                .tabViewSidebarHeader {
                    if !BCDInterfaceDesign.isEdition {
                        Label("BCD", systemImage: "gamecontroller.fill")
                            .font(.title2.bold()).padding(.vertical, 12)
                    }
                }
                .tabViewSidebarFooter {
                    jitStatus.padding(.vertical, 10)
                }
        }
    }

    @ViewBuilder private func page(_ item: BCDDuoTab) -> some View {
        if item == .settings {
            BCDDuoSettingsRoot(store: store, close: { select(.home) }, section: settingsSection, requestID: settingsRequest,
                               active: tab == .settings, cycleTabs: cycle)
        } else {
        NavigationStack {
            GeometryReader { proxy in
                // A sidebar can leave a compact content column in a regular window.
                // Adapt that content without changing the system tab bar traits.
                let pageLayout = BCDLayout.of(horizontal: proxy.size.width < 700 ? .compact : horizontal,
                                              vertical: vertical)
                VStack(spacing: 0) {
                    if BCDInterfaceDesign.isEdition {
                        // The outer display's native toolbar compresses custom items
                        // to an ellipsis when Library also offers search and actions.
                        BCDArcadeFlow(trailing: true, gap: 8) {
                            arcadeStatus
                        }
                        .padding(.horizontal, pageLayout.gutter).padding(.vertical, 4)
                    }
                    content(for: item)
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                    if hintBarShown { hintBar }
                }
                .environment(\.bcdLayout, pageLayout)
                .background {
                    if BCDInterfaceDesign.isEdition && (item == .home || item == .library || item == .store) { BCDArcadePageBackdrop() }
                    else { BCDBackdrop() }
                }
            }
            .navigationTitle(item.title)
            .navigationBarTitleDisplayMode(.large)
            .toolbar(.visible, for: .navigationBar)
            .toolbar {
                if !BCDInterfaceDesign.isEdition {
                    ToolbarItem(placement: .topBarLeading) { jitStatus }
                }
                // 2026-11-20 (the iPhone Duo simulator): in the system's glass the chip's white words sat on a pale lavender
                // capsule and could hardly be read; without the shared glass the chip is the one Home's own bar shows.
                if #available(iOS 26.0, *) {
                    ToolbarItem(placement: .primaryAction) {
                        BCDUpdateChip { settingsSection = .updates; settingsRequest += 1; select(.settings) }
                    }
                    .sharedBackgroundVisibility(.hidden)
                } else {
                    ToolbarItem(placement: .primaryAction) {
                        BCDUpdateChip { settingsSection = .updates; settingsRequest += 1; select(.settings) }
                    }
                }
            }
        }
        }
    }

    @ViewBuilder private func content(for item: BCDDuoTab) -> some View {
        switch item {
        case .home: BCDHomeView(desktopAsUtility: true, openLibrary: { select(.library) }, openDownloads: { select(.downloads) })
        case .library: BCDDuoLibraryView(searchRequest: librarySearch)
        case .store: BCDStoreCatalogView(searchRequest: storeSearch)
        case .downloads: BCDDownloadsView(nativeControllerNavigation: true)
        case .settings: EmptyView()
        }
    }

    private func installButtons() {
        // A page or menu over the shell has its own buttons; Settings sets its own too.
        guard !focus.layerOpen, tab != .settings else { return }
        var list: [(BCDHint, () -> Void)] = [
            (BCDHint(button: .leftShoulder, title: "Previous"), { cycle(-1) }),
            (BCDHint(button: .rightShoulder, title: "Next"), { cycle(1) }),
            (BCDHint(button: .a, title: tab == .downloads ? "Pause or resume" : "Open"), {}),
        ]
        // The library's search: Y opens it (and closes it again).
        if tab == .library { list.append((BCDHint(button: .y, title: "Search"), { librarySearch += 1 })) }
        if tab == .store { list.append((BCDHint(button: .y, title: "Search"), { storeSearch += 1 })) }
        // A game's menu: X while the ring is on its card (Home's recent games and Continue playing, the Library's grid).
        if tab != .downloads, let game = BCDMenuModel.gameID(focused: focus.focused, store: store) {
            list.append((BCDHint(button: .x, title: "Menu"), { cardMenu.showCard(game) }))
        }
        list.append((BCDHint(button: .menu, title: "Settings"), { openSettings() }))
        focus.setHandlers(list)
    }

    private func select(_ next: BCDDuoTab) {
        guard next != tab else { return }
        BCDDuoPageOwner.end()
        focus.scope(to: next.rawValue + ".")
        tab = next
    }

    private func openSettings() { select(.settings) }

    private func cycle(_ step: Int) {
        let all = BCDDuoTab.visible
        let index = ((all.firstIndex(of: tab) ?? 0) + step + all.count) % all.count
        withAnimation(.easeOut(duration: 0.18)) { select(all[index]) }
    }

    // MARK: Native navigation controls

    @ViewBuilder private var arcadeStatus: some View {
        jitStatus.labelStyle(.titleAndIcon).fixedSize()
        if let limit = store.system.memoryLimitBytes {
            BCDStatusChip(text: "Memory \(BCDFormat.bytes(limit))",
                          color: store.system.increasedMemoryLimit ? BCDStyle.mint : BCDStyle.amber)
                .fixedSize()
                .accessibilityIdentifier("bcd.status.memory")
        }
    }

    @ViewBuilder private var jitStatus: some View {
        let ready = store.system.jit == .on
        let title = ready ? "JIT on" : store.system.jit == .waiting ? "JIT…" : "JIT off"
        let label = Group {
            if BCDInterfaceDesign.isEdition {
                BCDStatusChip(text: title, color: ready ? BCDStyle.mint : BCDStyle.amber)
            } else {
                Label(title, systemImage: ready ? "bolt.fill" : "bolt.slash")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(ready ? BCDStyle.mint : BCDStyle.textSoft)
            }
        }
        // Build 655 (owner, 2026-11-11): "JIT off" runs Enable JIT here too, as on the classic Home.
        if store.system.jit == .off {
            Button { store.actions?.enableJIT() } label: { label }
                .buttonStyle(.plain)
                .accessibilityLabel("JIT is off. Turn JIT on")
                .accessibilityIdentifier("bcd.duo.jit-chip")
        } else {
            label.accessibilityLabel(ready ? "JIT is enabled" : "JIT is not enabled")
        }
    }

    /// The system bar yields space to gamepad browsing, but destinations remain visible.
    private var controllerTabs: some View {
        let canCycle = focus.hints.contains { $0.button == .leftShoulder }
            && focus.hints.contains { $0.button == .rightShoulder }
        return HStack(spacing: 8) {
            Text("LB").font(.caption2.bold()).padding(6).background(BCDStyle.surfaceRaised, in: Capsule())
            ForEach(BCDDuoTab.visible) { item in
                Button { select(item) } label: {
                    Label(item.title, systemImage: item.symbol)
                        .font(.caption.weight(tab == item ? .bold : .medium))
                        .lineLimit(1).minimumScaleFactor(0.8)
                        .padding(.horizontal, 10).padding(.vertical, 8)
                        .frame(maxWidth: .infinity)
                        .foregroundStyle(BCDInterfaceDesign.isEdition && tab == item ? BCDStyle.onAccent : BCDStyle.text)
                        .background(tab == item ? BCDStyle.violet : .clear, in: Capsule())
                }
                .buttonStyle(.plain)
                .disabled(!canCycle)
                .accessibilityAddTraits(tab == item ? .isSelected : [])
            }
            Text("RB").font(.caption2.bold()).padding(6).background(BCDStyle.surfaceRaised, in: Capsule())
        }
        .foregroundStyle(BCDStyle.text)
        .opacity(canCycle ? 1 : 0.55)
        .padding(.horizontal, 12).padding(.vertical, 6)
        .background(BCDStyle.ground)
        .overlay(alignment: controllerTabsAtBottom ? .top : .bottom) { Rectangle().fill(BCDStyle.stroke).frame(height: 1) }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Main tabs. Use the left and right shoulder buttons to switch.")
    }

    private var hintBar: some View {
        HStack(spacing: 22) {
            Spacer()
            ForEach(focus.hints.filter { $0.button != .leftShoulder && $0.button != .rightShoulder }) { BCDHintView(hint: $0) }
        }
        .opacity(focus.layerOpen ? 0 : 1)
        .padding(.horizontal, layout.gutter).frame(height: 40)
        .background(BCDStyle.ground.ignoresSafeArea(edges: .bottom))
        .overlay(alignment: .top) { Rectangle().fill(BCDStyle.stroke).frame(height: 1) }
    }
}
