// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import SwiftUI
import UniformTypeIdentifiers

struct BCDModsView: View {
    let game: BCDGame
    let close: () -> Void
    @EnvironmentObject private var focus: BCDFocus
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    @Environment(\.openURL) private var openURL
    @State private var items: [BCDModListing] = []
    @State private var aspectRatio: BCDAspectRatioDisplayInfo?
    @State private var aspectBusy = false
    @State private var aspectConfirm = false
    @State private var aspectRemoval = false
    @State private var workshop: BCDWorkshopRoute?
    @State private var picking = false
    @State private var preparing = false
    @State private var draft: BCDModDraft?
    @State private var parent = ""
    @State private var name = ""
    @State private var notice: String?
    @State private var removal: BCDModListing?
    private static let layer = "mods."
    private var backend: BCDModsBackend? { BCDModsSource.backend }
    private var aspectBackend: BCDAspectRatioBackend? { BCDAspectRatioSource.backend }
    private var canImport: Bool { backend?.supportsLocalMods(game) == true }
    private var layout: BCDLayout { BCDLayout.of(horizontal: horizontal, vertical: vertical) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                action("Back", id: "back", symbol: "chevron.left", run: close)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Mods").font(BCDStyle.heading(25)).accessibilityAddTraits(.isHeader)
                    Text(game.title).font(.subheadline).foregroundStyle(BCDStyle.textSoft)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, layout.gutter).padding(.vertical, 4)
            ScrollViewReader { scroller in
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        if game.store == .steam, BCDWorkshopSource.backend?.available == true, let steam = BCDAchievementRoute(game) {
                            panel("Steam Workshop") {
                                action("Browse Steam Workshop", id: "workshop", symbol: "square.stack.3d.up") {
                                    workshop = .game(Int(steam.appID))
                                }
                            }
                        }
                        if let ar = aspectRatio {
                            aspectRatioPanel(ar)
                        }
                        panel("Local mods") {
                            if canImport {
                                Text("Install a file or a folder at a new path inside the game. Existing files are kept.")
                                    .font(.callout).foregroundStyle(BCDStyle.textSoft)
                                action("Import a file, folder or ZIP", id: "import", symbol: "square.and.arrow.down",
                                       enabled: !preparing) { picking = true }
                                if preparing { ProgressView("Reading mod…") }
                                Text("Up to 1 GiB per file and 4 GiB per mod. A folder or ZIP installs as one new folder.")
                                    .font(.footnote).foregroundStyle(BCDStyle.textSoft)
                            } else {
                                Text("Local import is available for Steam games installed on this device. For supported games, Steam Workshop manages downloads separately.")
                                    .font(.callout).foregroundStyle(BCDStyle.textSoft)
                            }
                        }
                        if canImport {
                            panel("Imported mods") {
                                if items.isEmpty { Text("No imported mods.").foregroundStyle(BCDStyle.textSoft) }
                                ForEach(items) { item in mod(item) }
                            }
                        }
                        if let notice { Text(notice).font(.callout).foregroundStyle(BCDStyle.textSoft) }
                    }
                    .frame(maxWidth: 720, alignment: .leading)
                    .padding(layout.gutter).frame(maxWidth: .infinity)
                }
                .onChange(of: focus.focused) { _, id in
                    guard let id, id.hasPrefix(Self.layer) else { return }
                    withAnimation(.easeOut(duration: 0.18)) { scroller.scrollTo(id, anchor: .center) }
                }
            }
        }
        .bcdEdgeBack(when: { !picking && draft == nil && removal == nil && workshop == nil && !aspectBusy && !aspectRemoval && !aspectConfirm }, perform: close)
        .background { BCDBackdrop().ignoresSafeArea() }
        .coordinateSpace(name: BCDFocus.space).environment(\.bcdLayout, layout)
        .foregroundStyle(BCDStyle.text).preferredColorScheme(BCDEdition.colorScheme)
        .bcdWorkshop($workshop)
        .fileImporter(isPresented: $picking, allowedContentTypes: [.item, .folder, .zip], allowsMultipleSelection: false, onCompletion: receive)
        .sheet(isPresented: Binding(get: { draft != nil }, set: {
            if !$0 {
                if let pending = draft { backend?.discard(pending) }
                draft = nil
            }
        })) {
            if let draft { preview(draft) }
        }
        .confirmationDialog("Remove this mod?", isPresented: Binding(get: { removal != nil }, set: { if !$0 { removal = nil } }), presenting: removal) { item in
            Button("Remove \(item.name)", role: .destructive) { removal = nil; perform { try $0.remove(game, id: item.id) } }
            Button("Cancel", role: .cancel) { removal = nil }
        } message: { _ in Text("BCD removes the original imported files. Changed or added files are kept.") }
        .confirmationDialog("Install aspect ratio mod?", isPresented: $aspectConfirm) {
            Button("Install anyway") { aspectConfirm = false; installAspectRatio() }
            Button("Cancel", role: .cancel) { aspectConfirm = false }
        } message: {
            Text(aspectRiskDialogMessage)
        }
        .confirmationDialog("Remove aspect ratio mod?", isPresented: $aspectRemoval) {
            Button("Remove mod", role: .destructive) { aspectRemoval = false; removeAspectRatio() }
            Button("Cancel", role: .cancel) { aspectRemoval = false }
        } message: {
            Text("BCD removes the mod files, restores any .bak backups, and reverts only the WINEDLLOVERRIDES entries this mod added.")
        }
        .onAppear {
            focus.openLayer(Self.layer)
            focus.setHandlers([(BCDHint(button: .a, title: "Select"), {}), (BCDHint(button: .b, title: "Back"), close)])
            focus.focused = "mods.back"
            refresh()
        }
        .onDisappear {
            // Workshop owns the child focus while its full-screen cover is visible.
            if workshop == nil { focus.closeLayer(Self.layer) }
        }
    }

    private func panel<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(BCDStyle.heading(19)).accessibilityAddTraits(.isHeader)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(14)
        .background { BCDArcadeReadingSurface() }
    }

    private func action(_ title: String, id: String, symbol: String, enabled: Bool = true,
                        run: @escaping () -> Void) -> some View {
        Button(action: run) {
            Label(title, systemImage: symbol)
                .font(.subheadline.weight(.semibold)).padding(.horizontal, 12).frame(minHeight: 44)
        }
        .buttonStyle(.plain).disabled(!enabled)
        .background(BCDStyle.textSoft.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
        .bcdFocusable(Self.layer + id, enabled: enabled, cornerRadius: 12, action: run)
        .accessibilityIdentifier(Self.layer + id).id(Self.layer + id)
    }

    private func mod(_ item: BCDModListing) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(item.name).font(.headline)
            Text(item.path).font(.footnote).foregroundStyle(BCDStyle.textSoft).textSelection(.enabled)
            Text(item.presence.rawValue).font(.footnote).foregroundStyle(BCDStyle.textSoft)
            if item.presence != .needsAttention {
                let enabled = item.presence == .enabled
                HStack { modActions(item, enabled: enabled) }
            } else {
                Text("BCD could not verify where this mod is installed. Its files were kept.")
                    .font(.callout).foregroundStyle(BCDStyle.textSoft)
            }
        }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 6)
    }

    @ViewBuilder private func modActions(_ item: BCDModListing, enabled: Bool) -> some View {
        action(enabled ? "Disable" : "Enable", id: "toggle.\(item.id)", symbol: enabled ? "pause.circle" : "checkmark.circle") {
            perform { try $0.setEnabled(game, id: item.id, enabled: !enabled) }
        }
        action("Remove", id: "remove.\(item.id)", symbol: "trash") { removal = item }
    }

    private func preview(_ draft: BCDModDraft) -> some View {
        NavigationStack {
            Form {
                Section("Destination inside the game folder") {
                    TextField("Existing folder (optional)", text: $parent).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField(draft.isFolder ? "New folder name" : "New filename", text: $name)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    Text("A blank existing folder uses the game's main folder. Keep the file's extension and check the layout required by your mod.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section("Summary") {
                    Text("\(draft.allFilePaths.count) file\(draft.allFilePaths.count == 1 ? "" : "s") · \(ByteCountFormatter.string(fromByteCount: Int64(draft.totalBytes), countStyle: .file))")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section("Files in this mod") {
                    let paths = draft.allFilePaths
                    ForEach(Array(paths.prefix(200)), id: \.self) { Text($0).textSelection(.enabled) }
                    if paths.count > 200 {
                        Text("… and \(paths.count - 200) more files").font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
            .navigationTitle("Install mod")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        backend?.discard(draft)
                        self.draft = nil
                    }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Install") {
                        let destination = parent, newName = name
                        self.draft = nil
                        perform { try $0.install(game, draft: draft, parent: destination, name: newName) }
                    }.disabled(name.isEmpty)
                }
            }
        }
    }

    private func receive(_ result: Result<[URL], Error>) {
        do {
            guard let backend, let source = try result.get().first else { return }
            notice = nil
            preparing = true
            Task { @MainActor in
                defer { preparing = false }
                do {
                    let prepared = try await backend.prepare(source)
                    parent = ""
                    name = prepared.name
                    draft = prepared
                } catch { notice = error.localizedDescription }
            }
        } catch { notice = error.localizedDescription }
    }

    private func refresh() {
        aspectRatio = aspectBackend?.info(for: game)
        guard canImport, let backend else { return }
        do { items = try backend.list(game) }
        catch { notice = error.localizedDescription }
    }

    private func perform(_ change: (BCDModsBackend) throws -> Void) {
        guard let backend else { return }
        notice = nil
        do { try change(backend) }
        catch { notice = error.localizedDescription }
        refresh()
    }

    @ViewBuilder private func aspectRatioPanel(_ ar: BCDAspectRatioDisplayInfo) -> some View {
        panel("Aspect Ratio Mod") {
            VStack(alignment: .leading, spacing: 8) {
                Text(ar.name).font(.headline)
                if !ar.credits.isEmpty {
                    let names = ar.credits.map(\.name).joined(separator: ", ")
                    Text("By \(names) · Downloaded on demand (SHA-256 verified)")
                        .font(.footnote).foregroundStyle(BCDStyle.textSoft)
                }
                aspectStatusText(ar)
                if !ar.dllOverrides.isEmpty {
                    Text("WINEDLLOVERRIDES: \(ar.dllOverrides.map { "\($0)=n,b" }.joined(separator: ", "))")
                        .font(.footnote).foregroundStyle(BCDStyle.textSoft)
                }
                if ar.isGraphicsProxy {
                    Text("Experimental on iOS: overrides \(ar.graphicsProxyDLLs.joined(separator: ", ")) and may conflict with DXMT. Remove it if the game shows a black screen or crashes.")
                        .font(.footnote).foregroundStyle(.orange)
                }
                if ar.isOfflineOnly || ar.hasLauncherReplacement {
                    Text("Offline play only: \(ar.hasLauncherReplacement ? "replaces the game launcher and disables anti-cheat" : "modifies protected game files"). Do not use online.")
                        .font(.footnote).foregroundStyle(.orange)
                }
                if ar.replacesOriginalFiles {
                    Text("Replaces original game files and keeps a .bak backup for clean removal.")
                        .font(.footnote).foregroundStyle(BCDStyle.textSoft)
                }
                if ar.isManual || ar.isAuthorDownload {
                    Text("This mod is hosted externally or requires manual setup.")
                        .font(.callout).foregroundStyle(BCDStyle.textSoft)
                    if let url = ar.externalPageURL {
                        action("Open mod page", id: "aspect.page", symbol: "safari") { openURL(url) }
                    }
                } else if aspectBusy {
                    ProgressView("Applying aspect ratio mod…")
                } else {
                    HStack(spacing: 10) {
                        if !ar.isInstalled {
                            action("Install & Apply", id: "aspect.install", symbol: "aspectratio") {
                                if ar.requiresRiskConfirmation { aspectConfirm = true }
                                else { installAspectRatio() }
                            }
                            if case .needsAttention = ar.presence {
                                action("Remove", id: "aspect.remove", symbol: "trash") { aspectRemoval = true }
                            }
                        } else {
                            if ar.resolutionNeedsSync, let target = ar.targetResolution {
                                action("Sync \(target.replacingOccurrences(of: "x", with: "×"))", id: "aspect.sync", symbol: "arrow.triangle.2.circlepath") {
                                    syncAspectRatio()
                                }
                            }
                            action("Remove", id: "aspect.remove", symbol: "trash") { aspectRemoval = true }
                        }
                    }
                }
                let shownLinks: [BCDAspectRatioSupportLink] = Array(ar.credits.flatMap(\.displayLinks).prefix(3))
                if !shownLinks.isEmpty {
                    aspectCreditLinks(shownLinks)
                }
            }
        }
    }

    @ViewBuilder private func aspectCreditLinks(_ links: [BCDAspectRatioSupportLink]) -> some View {
        HStack(spacing: 12) {
            ForEach(links, id: \.url) { link in
                if let url = URL(string: link.url) {
                    Link(destination: url) {
                        Label(link.label, systemImage: "arrow.up.right.square")
                            .font(.footnote)
                    }
                    .foregroundStyle(BCDStyle.violet)
                }
            }
        }
    }

    @ViewBuilder private func aspectStatusText(_ ar: BCDAspectRatioDisplayInfo) -> some View {
        switch ar.presence {
        case .notInstalled:
            if ar.supportsResolutionSync, let target = ar.targetResolution {
                Text("Not installed · Will match this game's display size (\(target.replacingOccurrences(of: "x", with: " × "))).")
                    .font(.callout).foregroundStyle(BCDStyle.textSoft)
            } else {
                Text("Not installed · Optional screen-fit patch from the SteamAnyAspectRatioMods catalog.")
                    .font(.callout).foregroundStyle(BCDStyle.textSoft)
            }
        case .installed(let applied):
            if let applied {
                let pretty = applied.replacingOccurrences(of: "x", with: " × ")
                if ar.resolutionNeedsSync, let target = ar.targetResolution {
                    Text("Installed · INI set to \(pretty) (game resolution is now \(target.replacingOccurrences(of: "x", with: " × "))).")
                        .font(.callout).foregroundStyle(BCDStyle.textSoft)
                } else {
                    Text("Installed · INI set to \(pretty).")
                        .font(.callout).foregroundStyle(BCDStyle.textSoft)
                }
            } else {
                Text("Installed.")
                    .font(.callout).foregroundStyle(BCDStyle.textSoft)
            }
        case .needsAttention(let message):
            Text(message)
                .font(.callout).foregroundStyle(.orange)
        }
    }

    private var aspectRiskDialogMessage: String {
        guard let ar = aspectRatio else { return "" }
        var parts: [String] = []
        if ar.isGraphicsProxy {
            parts.append("This mod overrides \(ar.graphicsProxyDLLs.joined(separator: ", ")), which can conflict with DXMT on iOS.")
        }
        if ar.isOfflineOnly || ar.hasLauncherReplacement {
            parts.append("This mod is for offline play only and disables anti-cheat or replaces the launcher.")
        }
        parts.append("You can remove it cleanly from this screen at any time.")
        return parts.joined(separator: " ")
    }

    private func installAspectRatio() {
        guard let aspectBackend, !aspectBusy else { return }
        notice = nil
        aspectBusy = true
        Task { @MainActor in
            defer { aspectBusy = false }
            do {
                aspectRatio = try await aspectBackend.install(for: game)
                notice = "Aspect ratio mod installed."
            } catch {
                notice = error.localizedDescription
                aspectRatio = aspectBackend.info(for: game)
            }
        }
    }

    private func syncAspectRatio() {
        guard let aspectBackend, !aspectBusy else { return }
        notice = nil
        do {
            aspectRatio = try aspectBackend.syncResolution(for: game)
            notice = "Mod resolution synchronized."
        } catch {
            notice = error.localizedDescription
            aspectRatio = aspectBackend.info(for: game)
        }
    }

    private func removeAspectRatio() {
        guard let aspectBackend, !aspectBusy else { return }
        notice = nil
        do {
            aspectRatio = try aspectBackend.remove(for: game)
            notice = "Aspect ratio mod removed."
        } catch {
            notice = error.localizedDescription
            aspectRatio = aspectBackend.info(for: game)
        }
    }
}
