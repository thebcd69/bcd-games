// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import SwiftUI

/// The signed-in library catalog, grouped by provider. The game's own page still owns installation.
struct BCDStoreCatalogView: View {
    @EnvironmentObject private var store: BCDStore
    @EnvironmentObject private var focus: BCDFocus
    @Environment(\.bcdLayout) private var layout
    @ObservedObject private var compatibility = BCDCompatibilityStore.shared
    @State private var provider: BCDStoreFront?
    @State private var query = ""
    @State private var searching = false
    @State private var descending = false
    @State private var opening: BCDGame?
    @State private var openToInstall = false
    @State private var reviewing: BCDGame?
    @State private var navigationOwner = UUID()
    @FocusState private var typing: Bool
    let searchRequest: Int

    private var availableProviders: [BCDStoreFront] {
        let offered = Set(store.accounts.filter(\.available).map(\.store))
        let owned = Set(store.games.map(\.store))
        return BCDStoreFront.allCases.filter { $0 != .local && (offered.contains($0) || owned.contains($0)) }
    }

    private var groups: [(BCDStoreFront, [BCDGame])] {
        let words = query.split(whereSeparator: \.isWhitespace)
        let matches = store.games.filter { game in
            game.store != .local && !game.isWindowsDesktop && (provider == nil || provider == game.store)
                && words.allSatisfy { game.title.localizedCaseInsensitiveContains($0) }
        }
        let byStore = Dictionary(grouping: matches, by: \.store)
        return availableProviders.compactMap { provider in
            guard let games = byStore[provider], !games.isEmpty else { return nil }
            return (provider, games.sorted { lhs, rhs in
                let order = lhs.title.localizedStandardCompare(rhs.title)
                if order == .orderedSame { return lhs.id < rhs.id }
                return descending ? order == .orderedDescending : order == .orderedAscending
            })
        }
    }

    var body: some View {
        let groups = groups
        let rows = groups.flatMap { $0.1 }
        let paths = rows.map { game in
            let base = id(game)
            return game.state == .notInstalled ? [base, base + ".compatibility", base + ".install"] : [base, base + ".compatibility"]
        }
        VStack(spacing: 0) {
            controls
            ScrollViewReader { reader in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(groups.map { $0.0 }, id: \.self) { provider in
                            if let games = groups.first(where: { $0.0 == provider })?.1 {
                                Text(provider.title)
                                    .font(BCDStyle.heading(19)).accessibilityAddTraits(.isHeader)
                                    .padding(.top, 7)
                                ForEach(games) { game in
                                    row(game).id(id(game))
                                }
                            }
                        }
                        if groups.isEmpty { empty }
                    }
                    .padding(.horizontal, layout.gutter).padding(.vertical, 12)
                }
                .scrollDismissesKeyboard(.interactively)
                .onScrollPhaseChange { _, phase in if phase == .interacting { focus.touched() } }
                .onAppear { register(paths) }
                .onChange(of: paths) { _, changed in register(changed) }
                .onChange(of: focus.focused) { _, target in
                    guard let target, focus.controllerActive,
                          let row = paths.first(where: { $0.contains(target) })?.first else { return }
                    withAnimation(.easeOut(duration: 0.18)) { reader.scrollTo(row, anchor: .center) }
                }
                .onDisappear { focus.removeNavigator("store.game.", owner: navigationOwner) }
            }
        }
        .onChange(of: searchRequest) { _, _ in toggleSearch() }
        .onChange(of: availableProviders) { _, providers in
            if let provider, !providers.contains(provider) { self.provider = nil }
        }
        .onAppear {
            compatibility.loadCatalogIfNeeded()
            Task { await compatibility.refreshCatalogIfStale() }
        }
        .bcdGamePage($opening, from: "Store", startInstall: openToInstall)
        .bcdCompatibility($reviewing)
    }

    private var controls: some View {
        VStack(alignment: .leading, spacing: 6) {
            BCDArcadeFlow(gap: 10) {
                Menu {
                    Button("All stores") { provider = nil }
                    ForEach(availableProviders, id: \.self) { option in
                        Button(option.title) { provider = option }
                    }
                } label: {
                    control(provider?.title ?? "All stores", symbol: "line.3.horizontal.decrease")
                }
                .buttonStyle(.plain)
                .bcdFocusable("store.filters", cornerRadius: 14) { nextStore() }
                .accessibilityLabel("Filter by store")
                .accessibilityValue(provider?.title ?? "All stores")
                .accessibilityIdentifier("bcd.store.filter")
                Button { descending.toggle() } label: {
                    control(descending ? "Z–A" : "A–Z", symbol: "arrow.up.arrow.down")
                }
                .buttonStyle(.plain)
                .bcdFocusable("store.sort", cornerRadius: 14) { descending.toggle() }
                .accessibilityLabel("Sort games")
                .accessibilityValue(descending ? "Z to A" : "A to Z")
                Button(action: toggleSearch) { control("Search", symbol: "magnifyingglass") }
                    .buttonStyle(.plain)
                    .bcdFocusable("store.search", cornerRadius: 14, action: toggleSearch)
                if store.accounts.contains(where: \.available) {
                    Menu {
                        ForEach(store.accounts.filter(\.available)) { account in
                            if let name = account.name {
                                Text(account.store.title + " · " + name)
                            } else {
                                Button("Sign in to " + account.store.title) { store.actions?.signIn(account.store) }
                            }
                        }
                    } label: { control("Accounts", symbol: "person.crop.circle") }
                    .buttonStyle(.plain)
                    .bcdFocusable("store.accounts", cornerRadius: 14) { signIn() }
                }
            }
            if searching {
                TextField("Search owned games", text: $query)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.search)
                    .focused($typing)
                    .onSubmit { typing = false }
                    .padding(.horizontal, 12).frame(minHeight: 44)
                    .background(BCDStyle.surfaceRaised, in: RoundedRectangle(cornerRadius: 14))
                    .accessibilityIdentifier("bcd.store.search.field")
            }
        }
        .padding(.horizontal, layout.gutter).padding(.vertical, 6)
    }

    private func control(_ title: String, symbol: String) -> some View {
        Label(title, systemImage: symbol)
            .font(BCDStyle.label(14))
            .padding(.horizontal, 10).padding(.vertical, 7)
            .bcdArcadeActionSurface()
            .frame(minWidth: 44, minHeight: 44)
            .contentShape(Rectangle())
    }

    private var empty: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(query.isEmpty ? "No games in this catalog" : "No matching games")
                .font(BCDStyle.heading(20))
            Text(query.isEmpty ? "Connect a store account to browse the games you own." : "Try a shorter title or choose another store.")
                .font(.callout).foregroundStyle(BCDStyle.textSoft)
        }
        .padding(.vertical, 12)
    }

    private func row(_ game: BCDGame) -> some View {
        let key = id(game)
        let install = game.state == .notInstalled
        let reports = compatibility.communityReports(game)
        let verdict = BCDCompatibilityCatalog.verdictText(Set(reports.map(\.verdict)))
        let documented = compatibility.documentedGame(game)
        let local = compatibility.localReport(game)
        return VStack(alignment: .leading, spacing: 8) {
            Button {
                show(game, install: false)
            } label: {
                HStack(spacing: 12) {
                    BCDEditionCover(game: game).frame(width: 48, height: 70)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                    VStack(alignment: .leading, spacing: 5) {
                        Text(game.title).font(BCDStyle.heading(16)).foregroundStyle(BCDEdition.ink)
                        BCDArcadeGameStatus(game: game)
                        Group {
                            if let local {
                                Text("Your result · " + local.verdict.title)
                            } else if let verdict {
                                Text("Community · " + verdict)
                            } else if documented != nil {
                                BCDDocumentedResultText()
                            } else {
                                Text("No reviewed tests")
                            }
                        }
                        .font(.footnote).foregroundStyle(BCDStyle.textSoft)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    Image(systemName: "chevron.right").font(.caption).foregroundStyle(BCDStyle.textSoft)
                        .accessibilityHidden(true)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .bcdFocusable(key, cornerRadius: 12) { show(game, install: false) }
            .accessibilityIdentifier(key)
            BCDArcadeFlow(gap: 10) {
                Button {
                    reviewing = game
                } label: { control("Compatibility", symbol: "checkmark.seal") }
                    .buttonStyle(.plain)
                    .bcdFocusable(key + ".compatibility", cornerRadius: 14) { reviewing = game }
                    .accessibilityIdentifier(key + ".compatibility")
                if install {
                    Button {
                        show(game, install: true)
                    } label: { control("Install", symbol: "arrow.down.circle") }
                        .buttonStyle(.plain)
                        .bcdFocusable(key + ".install", cornerRadius: 14) { show(game, install: true) }
                        .accessibilityIdentifier(key + ".install")
                }
            }
        }
        .padding(10)
        .background { BCDArcadeReadingSurface() }
    }

    private func id(_ game: BCDGame) -> String { "store.game." + game.id }

    private func show(_ game: BCDGame, install: Bool) {
        typing = false
        openToInstall = install
        opening = game
    }

    private func register(_ paths: [[String]]) {
        focus.setNavigator("store.game.", owner: navigationOwner) { direction in
            guard let selected = focus.focused,
                  let row = paths.firstIndex(where: { $0.contains(selected) }),
                  let control = paths[row].firstIndex(of: selected) else { return false }
            switch direction {
            case .down where control == 0: focus.focused = paths[row][1]
            case .down where row + 1 < paths.count: focus.focused = paths[row + 1][0]
            case .up where control != 0: focus.focused = paths[row][0]
            case .up where row > 0: focus.focused = paths[row - 1][1]
            case .right where control + 1 < paths[row].count: focus.focused = paths[row][control + 1]
            case .left where control > 0: focus.focused = paths[row][control - 1]
            default: return false
            }
            return true
        }
    }

    private func nextStore() {
        let choices: [BCDStoreFront?] = [nil] + availableProviders.map(Optional.some)
        let current = choices.firstIndex(of: provider) ?? 0
        provider = choices[(current + 1) % choices.count]
    }

    private func toggleSearch() {
        if searching { query = "" }
        searching.toggle()
        typing = searching
    }

    private func signIn() {
        if let account = store.accounts.first(where: { $0.available && $0.name == nil }) {
            store.actions?.signIn(account.store)
        }
    }
}
