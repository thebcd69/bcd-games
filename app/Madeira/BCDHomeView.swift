// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Portions copyright 2026 Paulo Eduardo Correa (pauloec): the native iPhone Duo interface (Liquid Glass, system tabs, controller navigation, Windows desktop on Home), from thebcd69/bcd-games pull request #43; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 creeper4004: colour profiles and Settings > Appearance, from thebcd69/bcd-games pull request #27; GPL-3.0-only, modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.

// Modified by BCD on 2026-12-03 for the Arcade playroom and printed game sleeves.

import SwiftUI

/// Home: the game you were playing in its store's banner art, what is downloading, the
/// device's room, and your recent games as covers that glow in their own colours.
struct BCDHomeView: View {
    @EnvironmentObject private var store: BCDStore
    @EnvironmentObject private var focus: BCDFocus

    /// Round 624 (agent N S10; 2FJV7P: "How do i start my game with steam"): a signed-in Steam account with games, none of them installed.
    private var steamNothingInstalled: Bool {
        let steam = store.games.filter { $0.store == .steam }
        return store.accounts.contains { $0.store == .steam && $0.name != nil } && !steam.isEmpty && !steam.contains { $0.state.isInstalled }
    }
    @Environment(\.bcdLayout) private var layout
    /// The controller's hint bar is up: the screen is 40 pt shorter (see `fit` and `downloadsCard`).
    @Environment(\.bcdHintBar) private var hintBar
    /// An iPhone on its side with the hint bar up: the one case that gets the tighter layout below.
    /// (Without the bar, upright, or on an iPad nothing here differs from what Home always drew.)
    private var short: Bool { hintBar && layout == .phoneLandscape }
    var desktopAsUtility = false
    private var homeRecent: [BCDGame] { store.recent.filter { !desktopAsUtility || !$0.isWindowsDesktop } }
    private var homeContinue: BCDGame? { desktopAsUtility ? homeRecent.first { $0.state.isInstalled } : store.continuePlaying }
    let openLibrary: () -> Void
    let openDownloads: () -> Void
    @State private var opened: BCDGame?
    @State private var recentPosition = ScrollPosition(x: 0)
    @State private var positionedRecentInitially = false
    @State private var navigationOwner = UUID()
    @State private var rememberedRecent: String?
    @State private var homeScrollSection: String?
    @State private var recentViewport: CGRect = .zero
    @State private var widePlayroom = false
    @Environment(\.bcdMenu) private var menu

    var body: some View {
        GeometryReader { proxy in
            ScrollViewReader { verticalScroll in
            ScrollView(.vertical, showsIndicators: false) {
                if BCDInterfaceDesign.isEdition {
                    arcadeHome(width: proxy.size.width)
                } else if layout == .phonePortrait {
                    VStack(alignment: .leading, spacing: 18) {
                        heroCard().frame(height: 236).bcdScrollTarget("home.hero", if: desktopAsUtility)
                        recentRow(tile: 150).bcdScrollTarget("home.recent.row", if: desktopAsUtility)
                        downloadsCard()
                        storageCard
                        desktopUtility
                    }
                    .bcdGlowLayer()
                    .padding(.horizontal, layout.gutter).padding(.top, 6).padding(.bottom, 16)
                } else {
                    // With the hint bar up a phone has 40 pt less height: the layout is tighter then (`short`).
                    let sizes = fit(proxy.size.height, short: short)
                    VStack(alignment: .leading, spacing: sizes.gap) {
                        HStack(alignment: .top, spacing: 14) {
                            heroCard(compact: short && sizes.hero < 130).frame(maxWidth: .infinity).bcdScrollTarget("home.hero", if: desktopAsUtility)
                            sidePanels(short: short).frame(width: layout == .pad ? 320 : 236)
                        }
                        // A frame smaller than its content centres it: a side card taller than the hero used to push
                        // both cards up under the top bar. `short` keeps them on the top (the card is made to fit).
                        .frame(height: sizes.hero, alignment: short ? .top : .center)
                        recentRow(tile: sizes.tile).bcdScrollTarget("home.recent.row", if: desktopAsUtility)
                        desktopUtility
                    }
                    .bcdGlowLayer()
                    .padding(.horizontal, layout.gutter).padding(.top, 6).padding(.bottom, 12)
                }
            }
            // The ring of the first card is drawn above the card's top edge: the fade of the top 14 pt would
            // hide it (nothing scrolls under it while the hint bar is up, the page fits).
            .modifier(BCDSoftTopEdge(height: short || BCDInterfaceDesign.isEdition ? 0 : 14))
            .onScrollPhaseChange { _, phase in if desktopAsUtility && phase == .interacting { focus.touched() } }
            .onChange(of: focus.focused) { _, _ in revealHome(verticalScroll) }
            .onChange(of: focus.controllerActive) { _, _ in homeScrollSection = nil; revealHome(verticalScroll) }
            .onGeometryChange(for: CGSize.self) { $0.size } action: { size in
                widePlayroom = size.width >= 640
                homeScrollSection = nil
                revealHome(verticalScroll)
            }
            }
        }
        .bcdGamePage($opened, from: "Home")
        .onChange(of: store.windowsRunning) { _, running in
            if desktopAsUtility && focus.controllerActive && running && focus.focused == "home.windows" {
                DispatchQueue.main.async {
                    guard focus.controllerActive, focus.ownsRoot("home."), store.windowsRunning,
                          focus.focused == "home.windows" else { return }
                    focus.focused = "home.windows.open"
                }
            }
        }
        .onChange(of: store.windowsNeedsRestart) { _, required in
            if desktopAsUtility && focus.controllerActive && required {
                DispatchQueue.main.async {
                    guard focus.controllerActive, focus.ownsRoot("home."), store.windowsNeedsRestart else { return }
                    focus.focused = "home.windows.restart"
                }
            }
        }
        // The game menu's "Game page" opens the page over Home.
        .onAppear { menu?.openPage = { opened = $0 }; installRecentNavigation() }
        .onDisappear { focus.removeNavigator("home.", owner: navigationOwner) }
        .onChange(of: homeRecent.prefix(10).map(\.id)) { _, _ in installRecentNavigation() }
        .onChange(of: layout) { _, _ in installRecentNavigation() }
        .onChange(of: BCDInterfaceDesign.isEdition) { _, _ in homeScrollSection = nil; installRecentNavigation() }
    }

    private func revealHome(_ reader: ScrollViewProxy) {
        guard desktopAsUtility || BCDInterfaceDesign.isEdition, focus.controllerActive, let id = focus.focused else { return }
        let target: String
        if id.hasPrefix("home.recent.") || id == "home.add" { target = BCDInterfaceDesign.isEdition ? id : "home.recent.row" }
        else if id.hasPrefix("home.windows") { target = "home.windows.section" }
        else if id == "home.downloads" { target = "home.downloads.section" }
        else if id.hasPrefix("home.continue") || id == "home.start" { target = "home.hero" }
        else { return }
        guard homeScrollSection != target else { return }
        homeScrollSection = target
        DispatchQueue.main.async {
            guard focus.controllerActive, homeScrollSection == target else { return }
            withAnimation(.easeOut(duration: 0.18)) { reader.scrollTo(target, anchor: .center) }
        }
    }

    private func askToStopWindows() {
        menu?.confirm(BCDGameQuestion(title: "Close Windows?",
            message: "All Windows programs will close. Unsaved changes will be lost.",
            confirm: "Stop Windows", destructive: true)) { store.stopWindows?() }
    }

    /// On a phone on its side the hero and one row of covers share the height left between
    /// the bars; the covers take about a third of it. An iPad has room for larger ones.
    ///
    /// `short` (the controller's hint bar is up, an iPhone 13 Pro then has 279 pt, not 319): the covers
    /// and the hero may go below their usual floors (96 and 130 pt), which together were 17 pt more than
    /// the height there was. No phone without the bar is that short (an iPhone 13 Pro has 319 pt, an SE 325),
    /// the floors do not bite on it, so its layout is what it was.
    private func fit(_ height: CGFloat, short: Bool = false) -> (hero: CGFloat, tile: CGFloat, gap: CGFloat) {
        let pad = layout == .pad
        let gap: CGFloat = pad ? 22 : 12
        let tile = min(pad ? 210 : 150, max(pad ? 150 : short ? 88 : 96, (height * (pad ? 0.32 : 0.34)).rounded()))
        let row = (pad ? 26 : 20) + 8 + tile + 12
        let hero = min(pad ? 420 : 260, max(short ? 108 : 130, height - 6 - 12 - gap - row))
        return (hero, tile, gap)
    }

    // MARK: The game you were playing

    /// `compact`: a hero under 130 pt (the controller's hint bar is up) keeps its three lines inside
    /// the card with less padding and spacing and a smaller title.
    @ViewBuilder private func heroCard(compact: Bool = false) -> some View {
        if let game = homeContinue {
            BCDGameButton(gameID: game.id, tap: { store.actions?.play(game) }) {
                ZStack(alignment: .bottomLeading) {
                    BCDGameArt(game: game, kind: .hero, glow: BCDGlowRequest(id: "home.hero", strength: 0.5), showTitle: false)
                    LinearGradient(stops: [.init(color: BCDStyle.ground.opacity(0.92), location: 0),
                                           .init(color: BCDStyle.ground.opacity(0.45), location: 0.5),
                                           .init(color: .clear, location: 1)],
                                   startPoint: .bottomLeading, endPoint: .topTrailing)
                    VStack(alignment: .leading, spacing: compact ? 5 : 8) {
                        HStack(spacing: 10) {
                            BCDEyebrow(text: "Continue playing")
                            if game.autoTuned {
                                Text("Auto-tuned").font(BCDStyle.label(11))
                                    .padding(.horizontal, 8).padding(.vertical, 3)
                                    .background(BCDStyle.violet.opacity(0.35), in: Capsule())
                            }
                        }
                        BCDGameLogo(game: game, titleSize: layout == .pad ? 38 : compact ? 22 : 26,
                                    maxWidth: layout == .pad ? 380 : 230, maxHeight: layout == .pad ? 110 : compact ? 40 : 58)
                        HStack(spacing: 10) {
                            // While its Play turns JIT on first, as the classic Play button said so.
                            let waiting = store.startingJIT == game.id
                            Label(waiting ? "Turning on JIT…" : "Play", systemImage: waiting ? "bolt.fill" : "play.fill")
                                .font(BCDStyle.label(14)).foregroundStyle(BCDStyle.onAccent)
                                .padding(.horizontal, 14).padding(.vertical, compact ? 5 : 7)
                                .background(BCDStyle.glow, in: Capsule())
                            Text(heroDetail(game)).font(BCDStyle.body(13)).foregroundStyle(BCDStyle.text.opacity(0.9))
                                .lineLimit(1).minimumScaleFactor(0.85)
                        }
                    }
                    .padding(layout == .pad ? 26 : compact ? 12 : 18)
                }
                .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(Color.white.opacity(0.1), lineWidth: 1))
            }
            .bcdFocusable(desktopAsUtility ? "home.continue.\(game.id)" : "home.continue", cornerRadius: 22) { store.actions?.play(game) }
            .accessibilityLabel("Continue playing \(game.title)")
        } else {
            Button(action: openLibrary) {
                VStack(alignment: .leading, spacing: 10) {
                    BCDEyebrow(text: "Start here")
                    Text("Pick a game to play").font(BCDStyle.title(28))
                    Text(steamNothingInstalled
                         ? "Open a Steam game and tap Install: BCD downloads it itself. When it is done, tap Play."
                         : "Your library shows every game you own, installed or not.")
                        .font(BCDStyle.body(15)).foregroundStyle(BCDStyle.textSoft)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
                .padding(22)
                .background(BCDStyle.surface, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(BCDStyle.glow, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .bcdFocusable("home.start", cornerRadius: 22, action: openLibrary)
        }
    }

    private func heroDetail(_ game: BCDGame) -> String {
        var parts: [String] = []
        if let last = game.lastPlayed { parts.append("Played \(BCDFormat.ago(last))") }
        if game.minutesPlayed > 0 && layout != .phoneLandscape { parts.append("\(BCDFormat.playtime(game.minutesPlayed)) in all") }
        return parts.joined(separator: " · ")
    }

    // MARK: Downloads and room

    /// Beside the hero: on a phone one card (the download when there is one, else the room),
    /// on an iPad both.
    @ViewBuilder private func sidePanels(short: Bool) -> some View {
        if layout == .pad {
            VStack(spacing: 12) { downloadsCard(); storageCard }
        } else if store.downloads.isEmpty {
            storageCard
        } else {
            downloadsCard(short: short)
        }
    }

    /// How much of the download card is drawn (`short` only): the card sits beside the hero and must fit
    /// its height. The first of these that fits is the one shown; with the room it had before the
    /// controller's hint bar, `full` is.
    private enum DownloadsDetail { case full, noQueue, small, tiny }

    private func downloadsCard(short: Bool = false) -> some View {
        Button(action: openDownloads) {
            if short {
                ViewThatFits(in: .vertical) {
                    downloadsContent(.full)
                    downloadsContent(.noQueue)   // the Downloads tab's badge counts the queue
                    downloadsContent(.small)
                    downloadsContent(.tiny)
                }
            } else {
                downloadsContent(.full)
            }
        }
        .buttonStyle(.plain)
        .bcdFocusable("home.downloads", cornerRadius: 20, action: openDownloads)
        .bcdScrollTarget("home.downloads.section", if: desktopAsUtility)
    }

    private func downloadsContent(_ detail: DownloadsDetail) -> some View {
        let small = detail == .small || detail == .tiny
        let tiny = detail == .tiny
        return VStack(alignment: .leading, spacing: tiny ? 6 : 9) {
            BCDEyebrow(text: store.downloads.isEmpty ? "Downloads" : "Downloading")
            if let first = store.downloads.first {
                HStack(alignment: .top, spacing: small ? 10 : 12) {
                    if let game = store.games.first(where: { $0.id == first.id }) {
                        BCDGameArt(game: game, kind: .cover, showTitle: false)
                            .frame(width: small ? 32 : 42, height: small ? 48 : 63)
                            .clipShape(RoundedRectangle(cornerRadius: small ? 6 : 8, style: .continuous))
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        Text(first.title).font(BCDStyle.heading(17)).lineLimit(small ? 1 : 2)
                        Text("\(Int(first.fraction * 100))% · \(BCDFormat.eta(first) ?? BCDFormat.bytes(first.totalBytes))")
                            .font(BCDStyle.body(12)).foregroundStyle(BCDStyle.textSoft).lineLimit(1)
                    }
                }
                BCDProgressBar(fraction: first.fraction)
                if layout != .phonePortrait && !tiny {
                    Text("\(BCDFormat.bytes(first.doneBytes)) of \(BCDFormat.bytes(first.totalBytes))"
                         + (first.bytesPerSecond > 0 ? " · \(BCDFormat.bytes(Int64(first.bytesPerSecond)))/s" : ""))
                        .font(BCDStyle.body(12)).foregroundStyle(BCDStyle.textSoft).monospacedDigit().lineLimit(1)
                }
                if store.downloads.count > 1 && detail == .full {
                    Text("+\(store.downloads.count - 1) more waiting").font(BCDStyle.body(12)).foregroundStyle(BCDStyle.textSoft)
                }
            } else {
                Text("Nothing downloading").font(BCDStyle.body(15)).foregroundStyle(BCDStyle.textSoft)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: layout == .phonePortrait ? nil : .infinity, alignment: .topLeading)
        .bcdCard(padding: tiny ? 12 : 16)
    }

    private var storageCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            BCDEyebrow(text: "Storage")
            if let free = store.system.freeDeviceBytes {
                Text("\(BCDFormat.bytes(free)) free on this device").font(BCDStyle.label(14))
                if let total = store.system.totalDeviceBytes, total > 0 {
                    BCDProgressBar(fraction: 1 - Double(free) / Double(total))
                }
                if free < Int64(3) << 30 {   // round 624 (agent N S11, H0TBAZ with 1 GB free): the prefix, a swap file and a game's files need room
                    Text("Very little space is left. iOS closes apps in the background when it needs room, and games need space to start. "
                         + "Free some up before you play.")
                        .font(BCDStyle.body(13)).foregroundStyle(BCDStyle.textSoft)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let external = store.system.freeExternalBytes {
                Text("\(BCDFormat.bytes(external)) free on the external drive").font(BCDStyle.label(14))
                    .foregroundStyle(BCDStyle.lavender)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: layout == .phonePortrait ? nil : .infinity, alignment: .topLeading)
        .bcdCard(padding: 16)
    }

    private var desktopUtility: some View { desktopUtility(width: nil) }

    @ViewBuilder private func desktopUtility(width: CGFloat?) -> some View {
        if desktopAsUtility, let desktop = store.games.first(where: \.isWindowsDesktop) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    if !desktop.coverArt.isEmpty {
                        HStack(spacing: 8) {
                            BCDEditionCover(game: desktop)
                                .frame(width: 24, height: 34)
                                .clipShape(RoundedRectangle(cornerRadius: 4, style: .continuous))
                            Text(desktop.title).font(BCDStyle.heading(17)).lineLimit(1)
                        }
                    } else {
                        Label(desktop.title, systemImage: "desktopcomputer").font(BCDStyle.heading(17)).lineLimit(1)
                    }
                    Spacer()
                    Text(store.windowsError != nil ? "Could not close" : store.windowsClosing ? "Closing…" : store.windowsStarting ? "Starting…" : store.windowsRunning ? "Running" : "Stopped")
                        .font(BCDStyle.body(13)).foregroundStyle(BCDStyle.textSoft)
                }
                if let width {
                    if width < 520 {
                        // BCD 2026-12-16. Keep the two sets of desktop commands
                        // visible on a folded Duo. Use the card's measured width
                        // so the side rail cannot cover the Options button.
                        BCDArcadeFlow(gap: 7, rowGap: 8) {
                            HStack(spacing: 7) { desktopSessionButtons(desktop) }
                            HStack(spacing: 7) { desktopSystemButtons(desktop, spaced: false) }
                        }
                        .font(BCDStyle.label(14))
                        .buttonStyle(BCDDesktopCommandStyle())
                    } else {
                        desktopActions(desktop).buttonStyle(BCDDesktopCommandStyle())
                    }
                } else {
                    desktopActions(desktop).buttonStyle(.plain)
                }
                if store.windowsError != nil || store.windowsNeedsRestart {
                    Text(store.windowsError ?? "Starting Windows again requires restarting BCD.")
                        .font(BCDStyle.body(13)).foregroundStyle(BCDStyle.textSoft)
                }
            }
            .foregroundStyle(BCDStyle.lavender)
            .bcdCard(padding: 16)
            .id("home.windows.section")
        }
    }

    private func desktopActions(_ desktop: BCDGame) -> some View {
        HStack(spacing: BCDInterfaceDesign.isEdition ? 7 : 18) {
            desktopSessionButtons(desktop)
            desktopSystemButtons(desktop, spaced: true)
        }
        .font(BCDStyle.label(14))
    }

    @ViewBuilder private func desktopSessionButtons(_ desktop: BCDGame) -> some View {
        Button("Start") {
            if store.windowsRunning { store.showWindows?() } else { store.actions?.play(desktop) }
        }
        .disabled(store.windowsRunning || store.windowsClosing || store.windowsNeedsRestart)
        .bcdFocusable("home.windows", enabled: !store.windowsRunning && !store.windowsClosing && !store.windowsNeedsRestart) {
            guard !store.windowsClosing && !store.windowsNeedsRestart else { return }
            if store.windowsRunning { store.showWindows?() } else { store.actions?.play(desktop) }
        }
        .id("home.windows")
        Button("Open") { store.showWindows?() }
            .disabled(!store.windowsRunning || store.windowsStarting || store.windowsClosing)
            .bcdFocusable("home.windows.open", enabled: store.windowsRunning && !store.windowsStarting && !store.windowsClosing) { store.showWindows?() }
            .id("home.windows.open")
        Button("Stop", role: .destructive, action: askToStopWindows)
            .disabled(!store.windowsRunning || store.windowsStarting || store.windowsClosing)
            .bcdFocusable("home.windows.stop", enabled: store.windowsRunning && !store.windowsStarting && !store.windowsClosing, action: askToStopWindows)
            .id("home.windows.stop")
    }

    @ViewBuilder private func desktopSystemButtons(_ desktop: BCDGame, spaced: Bool) -> some View {
        Button("Restart BCD") { store.restartWindows?() }
            .disabled(store.windowsError == nil && (store.windowsRunning || !store.windowsNeedsRestart))
            .bcdFocusable("home.windows.restart", enabled: store.windowsError != nil || (!store.windowsRunning && store.windowsNeedsRestart)) { store.restartWindows?() }
            .id("home.windows.restart")
        if spaced { Spacer() }
        Button { opened = desktop } label: { Image(systemName: "slider.horizontal.3") }
            .accessibilityLabel("\(desktop.title) options")
            .disabled(store.windowsRunning)
            .bcdFocusable("home.windows.options", enabled: !store.windowsRunning) { opened = desktop }
            .id("home.windows.options")
    }

    // MARK: Recent games

    /// Nothing but the Wine desktop (which the app always lists) and no store game: no game of the
    /// player's yet. The Library's drive_c line uses the same test for the games added by hand.
    private var noGamesYet: Bool { store.games.allSatisfy { $0.store == .local } && store.count(.local) <= 1 }

    private var desktopFocusIDs: [String] {
        var ids: [String] = []
        if !store.windowsRunning && !store.windowsClosing && !store.windowsNeedsRestart { ids.append("home.windows") }
        if store.windowsRunning && !store.windowsStarting && !store.windowsClosing { ids += ["home.windows.open", "home.windows.stop"] }
        if store.windowsError != nil || (!store.windowsRunning && store.windowsNeedsRestart) { ids.append("home.windows.restart") }
        if !store.windowsRunning { ids.append("home.windows.options") }
        return ids
    }

    private func installRecentNavigation() {
        guard desktopAsUtility || BCDInterfaceDesign.isEdition else {
            focus.removeNavigator("home.", owner: navigationOwner)
            return
        }
        focus.setNavigator("home.", owner: navigationOwner) { direction in
            let ids = homeRecent.prefix(10).map { "home.recent." + $0.id } + ["home.add"]
            let hero = homeContinue.map { "home.continue." + $0.id } ?? "home.start"
            guard let current = focus.focused else { return false }
            let next = BCDInterfaceDesign.isEdition
                ? playroomTarget(from: current, direction: direction, recent: ids, hero: hero)
                : BCDHomeNavigation.target(from: current, direction: direction, recent: ids,
                      desktop: desktopFocusIDs, hero: hero, downloadsBelow: layout == .phonePortrait,
                      downloadsVisible: layout != .phoneLandscape || !store.downloads.isEmpty, remembered: rememberedRecent)
            guard let next else { return false }
            if ids.contains(current) { rememberedRecent = current }
            focus.focused = next
            return true
        }
    }

    private func playroomTarget(from current: String, direction: BCDMove, recent: [String], hero duoHero: String) -> String? {
        let hero = homeContinue != nil && !desktopAsUtility ? "home.continue" : duoHero
        let desktop = desktopAsUtility ? desktopFocusIDs : []
        let rows = [hero] + recent + ["home.downloads"] + desktop.prefix(1)
        if let i = desktop.firstIndex(of: current) {
            if let next = BCDHomeNavigation.adjacentDesktopRow(from: current, direction: direction,
                                                               desktop: desktop, frame: focus.frame(of:)) {
                return next
            }
            switch direction {
            case .left: return desktop[max(0, i - 1)]
            case .right: return desktop[min(desktop.count - 1, i + 1)]
            case .up: return "home.downloads"
            case .down: return current
            }
        }
        guard let i = rows.firstIndex(of: current) else { return nil }
        switch direction {
        case .up: return rows[max(0, i - 1)]
        case .down: return rows[min(rows.count - 1, i + 1)]
        case .right:
            return widePlayroom && current == hero ? (rememberedRecent.flatMap { recent.contains($0) ? $0 : nil } ?? recent.first) : current
        case .left: return widePlayroom && recent.contains(current) ? hero : current
        }
    }

    private func positionRecentInitially(tile: CGFloat) {
        guard desktopAsUtility, !positionedRecentInitially, !homeRecent.isEmpty else { return }
        positionedRecentInitially = true
        if focus.controllerActive, let id = focus.focused, id.hasPrefix("home.recent.") || id == "home.add" {
            revealRecent(tile: tile)
        } else {
            recentPosition.scrollTo(x: 0)
        }
    }

    private func revealRecent(tile: CGFloat) {
        guard desktopAsUtility, focus.controllerActive, let id = focus.focused,
              id.hasPrefix("home.recent.") || id == "home.add" else { return }
        DispatchQueue.main.async {
            guard focus.controllerActive, focus.focused == id else { return }
            let ids = homeRecent.prefix(10).map { "home.recent." + $0.id } + ["home.add"]
            guard let index = ids.firstIndex(of: id) else { return }
            let x = BCDRailPosition.offset(index: index, count: ids.count, width: (tile * 2 / 3).rounded(),
                                           spacing: layout == .pad ? 18 : 12, viewport: recentViewport.width)
            withAnimation(.easeOut(duration: 0.14)) { recentPosition.scrollTo(x: x) }
        }
    }

    private func recentRow(tile: CGFloat) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Recently played").font(BCDStyle.heading(layout == .pad ? 20 : 16))
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: layout == .pad ? 18 : 12) { recentCards(tile: tile) }
                .bcdGlowLayer()
                .padding(.vertical, 6).padding(.horizontal, 2)
            }
            .modifier(BCDHomeRecentPosition(enabled: desktopAsUtility, height: tile + 12, position: $recentPosition))
            .onAppear { positionRecentInitially(tile: tile) }
            .onChange(of: homeRecent.prefix(10).map(\.id)) { _, _ in positionRecentInitially(tile: tile); revealRecent(tile: tile) }
            .scrollClipDisabled()
            .onScrollPhaseChange { _, phase in if desktopAsUtility && phase == .interacting { focus.touched() } }
            .onChange(of: focus.focused) { _, _ in revealRecent(tile: tile) }
            .onChange(of: focus.controllerActive) { _, _ in revealRecent(tile: tile) }
            .onGeometryChange(for: CGRect.self) { $0.frame(in: .named(BCDFocus.space)) } action: { frame in recentViewport = frame; revealRecent(tile: tile) }
        }
    }
    @ViewBuilder private func recentCards(tile: CGFloat) -> some View {
                    ForEach(homeRecent.prefix(10).map { BCDHomeRecentItem(game: $0) }) { item in
                        let game = item.game
                        BCDCoverCard(game: game, focusID: "home.recent.\(game.id)", showText: false) { opened = game }
                            .frame(width: (tile * 2 / 3).rounded(), height: tile)
                            .bcdScrollTarget("home.recent.\(game.id)", if: desktopAsUtility)
                    }
                    Button { store.actions?.addGameFromFiles() } label: {
                        VStack(spacing: 8) {
                            Image(systemName: "plus").font(.system(size: 20, weight: .semibold))
                            Text("Add a game").font(BCDStyle.label(13)).multilineTextAlignment(.center)
                        }
                        .foregroundStyle(BCDStyle.textSoft)
                        .frame(width: (tile * 2 / 3).rounded(), height: tile)
                        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .strokeBorder(BCDStyle.stroke, style: StrokeStyle(lineWidth: 2, dash: [6, 5])))
                    }
                    .buttonStyle(.plain)
                    .bcdFocusable("home.add", cornerRadius: 12) { store.actions?.addGameFromFiles() }
                    .bcdScrollTarget("home.add", if: desktopAsUtility)
                    // A new install: beside the "+", how games get in (the Library says it too).
                    if noGamesYet {
                        Text("Copy a game's folder into BCD › wine › drive_c with the Files app, then tap + Add a game.")
                            .font(BCDStyle.body(layout == .pad ? 15 : 13)).foregroundStyle(BCDStyle.textSoft)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(width: layout == .pad ? 340 : layout == .phonePortrait ? 220 : 250, alignment: .leading)
                    }
    }

}

// MARK: Arcade playroom

private extension BCDHomeView {
    func arcadeHome(width: CGFloat) -> some View {
        let inset: CGFloat = width < 390 ? 16 : layout == .pad ? 30 : 22
        let wide = width >= 640
        let available = max(1, width - 2 * inset)
        let featureWidth = wide ? min(available * 0.62, available - 250) : available
        return VStack(alignment: .leading, spacing: wide ? 16 : 12) {
            if !desktopAsUtility {
                HStack(alignment: .lastTextBaseline, spacing: 8) {
                    Text("Playroom").font(BCDEdition.display(wide ? 55 : 46)).tracking(-1.8)
                        .accessibilityAddTraits(.isHeader)
                    Spacer(minLength: 2)
                    let count = store.games.filter { !$0.isWindowsDesktop }.count
                    Text(count == 1 ? "1 game" : "\(count) games")
                        .font(BCDEdition.caption()).foregroundStyle(BCDEdition.secondaryInk)
                }
                .padding(.bottom, 5)
                .overlay(alignment: .bottom) { Rectangle().fill(BCDEdition.ink).frame(height: 2) }
            }
            if wide {
                HStack(alignment: .top, spacing: 20) {
                    arcadeFeature(width: featureWidth).frame(width: featureWidth)
                        .padding(.top, layout == .phoneLandscape ? 8 : 22)
                    arcadeRecents
                }
            } else {
                arcadeFeature(width: available).padding(.top, 8)
                arcadeRecents
            }
            arcadeActivity
            desktopUtility(width: available)
        }
        .padding(.horizontal, inset).padding(.top, 8).padding(.bottom, 24)
        .frame(maxWidth: .infinity, alignment: .leading)
        .foregroundStyle(BCDEdition.ink)
    }

    @ViewBuilder func arcadeFeature(width: CGFloat) -> some View {
        if let game = homeContinue {
            BCDGameButton(gameID: game.id, tap: { store.actions?.play(game) }) {
                featureSpread(game: game, width: width)
            }
            .bcdFocusable(desktopAsUtility ? "home.continue.\(game.id)" : "home.continue", cornerRadius: 3) { store.actions?.play(game) }
            .accessibilityLabel("Continue playing \(game.title)")
            .id("home.hero")
        } else {
            Button(action: openLibrary) { featureSpread(game: nil, width: width) }
                .buttonStyle(.plain)
                .bcdFocusable("home.start", cornerRadius: 3, action: openLibrary)
                .id("home.hero")
        }
    }

    func featureSpread(game: BCDGame?, width: CGFloat) -> some View {
        // The jackets are objects on the page. Title, state and Play are live text below the print.
        let height = layout == .phoneLandscape ? min(200, max(150, width * 0.48)) : min(390, max(170, width * 0.66))
        let waiting = game.map { store.startingJIT == $0.id } ?? false
        return VStack(alignment: .leading, spacing: 0) {
            ZStack {
                BCDEdition.printGround
                GeometryReader { geo in
                    let w = geo.size.width, h = geo.size.height
                    Canvas { context, _ in
                        // A screenprinted sun and a fine ruled grid, behind the three physical jackets.
                        let disc = CGRect(x: -w * 0.17, y: h * 0.37, width: w * 0.68, height: w * 0.68)
                        context.fill(Path(ellipseIn: disc), with: .color(BCDEdition.orange))
                        var grid = Path()
                        for x in stride(from: 0, to: w, by: 17) { grid.move(to: .init(x: x, y: 0)); grid.addLine(to: .init(x: x, y: h)) }
                        for y in stride(from: 0, to: h, by: 17) { grid.move(to: .init(x: 0, y: y)); grid.addLine(to: .init(x: w, y: y)) }
                        let gridInk = BCDEdition.colorScheme == .dark ? Color.white.opacity(0.15) : .black.opacity(0.1)
                        context.stroke(grid, with: .color(gridInk), lineWidth: 0.5)
                    }
                    let jacket = min(h * 0.85, w * 0.47)
                    let others = homeRecent.filter { $0.id != game?.id }.prefix(2)
                    Group {
                        if let other = others.first { BCDEditionCover(game: other) } else { BCDEditionPrint(index: 2) }
                    }
                        .frame(width: jacket * 0.69, height: jacket)
                        .overlay(Rectangle().strokeBorder(.white.opacity(0.8), lineWidth: 1))
                        .rotationEffect(.degrees(-15)).position(x: w * 0.33, y: h * 0.58)
                    Group {
                        if let other = others.dropFirst().first { BCDEditionCover(game: other) } else { BCDEditionPrint(index: 1) }
                    }
                        .frame(width: jacket * 0.69, height: jacket)
                        .overlay(Rectangle().strokeBorder(.white.opacity(0.8), lineWidth: 1))
                        .rotationEffect(.degrees(15)).position(x: w * 0.69, y: h * 0.53)
                    Group {
                        if let game { BCDEditionCover(game: game) } else { BCDEditionPrint(index: 0) }
                    }
                    .frame(width: jacket * 0.73, height: jacket * 1.08)
                    .overlay(Rectangle().strokeBorder(.white.opacity(0.85), lineWidth: 1))
                    .shadow(color: .black.opacity(0.32), radius: 5, x: 2, y: 4)
                    .rotationEffect(.degrees(-4)).position(x: w * 0.51, y: h * 0.50)
                }
            }
            .frame(height: height).clipped().accessibilityHidden(true)
            HStack(alignment: .bottom, spacing: 10) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(game == nil ? "Start here" : "Continue playing")
                        .textCase(.uppercase).tracking(1.4).font(BCDEdition.caption(10)).foregroundStyle(BCDEdition.blue)
                    Text(game?.title ?? "Pick a game to play")
                        .font(BCDEdition.display(width > 370 ? 34 : 29)).tracking(-0.7)
                        .lineLimit(3).fixedSize(horizontal: false, vertical: true)
                    if let game {
                        let detail = heroDetail(game)
                        if !detail.isEmpty { Text(detail).font(BCDStyle.body(12)).foregroundStyle(BCDEdition.secondaryInk) }
                        if game.autoTuned { Label("Auto-tuned", systemImage: "wand.and.stars").font(BCDEdition.caption(10)) }
                    }
                }
                Spacer(minLength: 0)
                HStack(spacing: 5) {
                    Image(systemName: game == nil ? "arrow.up.right" : waiting ? "bolt.fill" : "play.fill")
                        .font(.system(size: 16, weight: .bold))
                    Text(game == nil ? "Library" : waiting ? "JIT…" : "Play").font(BCDEdition.caption(11))
                }
                .foregroundStyle(BCDEdition.onBlue).padding(.horizontal, 11).frame(minHeight: 44)
                .bcdArcadeActionSurface(primary: true)
            }
            .padding(.vertical, 12)
            if game == nil {
                Text(steamNothingInstalled
                     ? "Open a Steam game and tap Install: BCD downloads it itself. When it is done, tap Play."
                     : "Your library shows every game you own, installed or not.")
                    .font(BCDStyle.body(13)).foregroundStyle(BCDEdition.secondaryInk).padding(.bottom, 10)
            }
        }
        .multilineTextAlignment(.leading).contentShape(Rectangle())
    }

    var arcadeRecents: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Recently played").font(BCDEdition.display(24)).padding(.bottom, 8).accessibilityAddTraits(.isHeader)
            ForEach(homeRecent.prefix(10).map { BCDHomeRecentItem(game: $0) }) { item in
                let game = item.game
                BCDGameButton(gameID: game.id, tap: { opened = game }) {
                    HStack(spacing: 12) {
                        BCDEditionCover(game: game).frame(width: 38, height: 54)
                            .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                        VStack(alignment: .leading, spacing: 3) {
                            Text(game.title).font(BCDStyle.heading(15)).multilineTextAlignment(.leading)
                            Text(game.store.title).font(BCDEdition.caption(10)).foregroundStyle(BCDEdition.secondaryInk)
                            BCDArcadeGameStatus(game: game)
                        }
                        .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 3)
                        Image(systemName: "arrow.up.right").font(.system(size: 13, weight: .bold)).foregroundStyle(BCDEdition.blue)
                    }
                    .padding(.vertical, 8).contentShape(Rectangle())
                }
                .bcdFocusable(item.id, cornerRadius: BCDEdition.controlRadius) { opened = game }
                .id(item.id).accessibilityLabel("\(game.title) · \(game.arcadeInstallDescription)")
                .accessibilityIdentifier("arcade.recent." + game.id)
                Rectangle().fill(BCDEdition.rule).frame(height: 1)
            }
            Button { store.actions?.addGameFromFiles() } label: {
                Label("Add a game", systemImage: "plus").font(BCDStyle.label(15))
                    .foregroundStyle(BCDEdition.blue).frame(maxWidth: .infinity, minHeight: 46, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain).bcdFocusable("home.add", cornerRadius: 2) { store.actions?.addGameFromFiles() }.id("home.add")
            if noGamesYet {
                Text("Copy a game's folder into BCD › wine › drive_c with the Files app, then tap + Add a game.")
                    .font(BCDStyle.body(13)).foregroundStyle(BCDEdition.secondaryInk)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background { BCDArcadeReadingSurface() }
    }

    var arcadeActivity: some View {
        VStack(alignment: .leading, spacing: 0) {
            Rectangle().fill(BCDEdition.ink).frame(height: 2)
            Button(action: openDownloads) {
                HStack {
                    Image(systemName: "arrow.down.to.line").foregroundStyle(BCDEdition.blue)
                    VStack(alignment: .leading, spacing: 3) {
                        Text("Downloads").font(BCDStyle.heading(16))
                        if let first = store.downloads.first {
                            Text(first.title).font(BCDStyle.body(13)).foregroundStyle(BCDEdition.secondaryInk)
                            Text("\(BCDFormat.bytes(first.doneBytes)) of \(BCDFormat.bytes(first.totalBytes))")
                                .font(BCDEdition.caption(10)).foregroundStyle(BCDEdition.secondaryInk)
                            HStack {
                                if let eta = BCDFormat.eta(first) { Text(eta) }
                                if first.bytesPerSecond > 0 { Text("\(BCDFormat.bytes(Int64(first.bytesPerSecond)))/s") }
                                if store.downloads.count > 1 { Text("+\(store.downloads.count - 1) waiting") }
                            }
                            .font(BCDEdition.caption(10)).foregroundStyle(BCDEdition.secondaryInk)
                        } else { Text("Nothing downloading").font(BCDStyle.body(13)).foregroundStyle(BCDEdition.secondaryInk) }
                    }
                    Spacer()
                    if let first = store.downloads.first { Text("\(Int(first.fraction * 100))%").font(BCDEdition.display(25)) }
                    Image(systemName: "chevron.right").font(.caption.bold())
                }
                .padding(.vertical, 12).contentShape(Rectangle())
            }.buttonStyle(.plain).bcdFocusable("home.downloads", cornerRadius: 2, action: openDownloads).id("home.downloads.section")
            // Keep the device, external drive and low-space warning together.
            storageCard
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Keep the original Home scroll behavior outside the native Duo interface.
private struct BCDHomeRecentPosition: ViewModifier {
    var enabled: Bool
    var height: CGFloat
    @Binding var position: ScrollPosition
    @ViewBuilder func body(content: Content) -> some View {
        if enabled { content.frame(height: height).defaultScrollAnchor(.leading).scrollPosition($position) }
        else { content }
    }
}

/// The scroll target and ForEach identity must be the same as the controller focus ID.
private struct BCDHomeRecentItem: Identifiable {
    let game: BCDGame
    var id: String { "home.recent." + game.id }
}

/// The Duo desktop commands share the same actions and focus IDs in every presentation.
private struct BCDDesktopCommandStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .lineLimit(1).fixedSize()
            .padding(.horizontal, 9).frame(minWidth: 44, minHeight: 44)
            .foregroundStyle(enabled ? BCDEdition.blue : BCDEdition.secondaryInk)
            .bcdArcadeGlass(in: Capsule()) {
                RoundedRectangle(cornerRadius: 4).fill(BCDStyle.surfaceRaised)
                    .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(BCDEdition.rule))
            }
            .opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.65)
    }
}
