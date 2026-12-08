// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import CryptoKit
import SwiftUI
import UIKit
import ImageIO

struct BCDAchievementRow: Identifiable, Equatable {
    enum Status: Equatable { case unknown, locked, unlocked }
    let id: UInt32
    let title: String
    let description: String
    let icon: URL?
    let status: Status
}

@MainActor protocol BCDAchievementBackend: AnyObject {
    /// Fires immediately when the account or its connection is handed off.
    var invalidated: (() -> Void)? { get set }
    var availability: BCDAchievementAvailability { get }
    func fetch(appID: UInt32) async throws -> [BCDAchievementRow]
}
enum BCDAchievementAvailability { case ready, signedOut, busy, unavailable }
@MainActor enum BCDAchievementSource {
    static var make: () -> BCDAchievementBackend? = {
        (NSClassFromString("BCDAchievementLive") as? NSObject.Type)?.init() as? BCDAchievementBackend
    }
}
struct BCDAchievementRoute: Identifiable {
    let appID: UInt32
    let title: String
    var id: UInt32 { appID }
    init(appID: UInt32, title: String) { self.appID = appID; self.title = title }
    init?(_ game: BCDGame) {
        guard game.store == .steam else { return nil }
        #if BCD_PREVIEW
        let rawID = game.id.hasPrefix("steam.") ? String(game.id.dropFirst(6)) : game.id
        #else
        guard game.id.hasPrefix("steam.") else { return nil }
        let rawID = String(game.id.dropFirst(6))
        #endif
        guard let id = UInt32(rawID), id > 0 else { return nil }
        appID = id; title = game.title
    }
}

private final class BCDAchievementNoRedirect: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
/// One Steam icon; no cookies, credentials, redirects or unbounded response body.
private enum BCDAchievementImage {
    static func allowed(_ url: URL) -> Bool {
        guard let c = URLComponents(url: url, resolvingAgainstBaseURL: false), c.scheme?.lowercased() == "https",
              c.user == nil, c.password == nil, c.port == nil, let h = c.host?.lowercased() else { return false }
        return ["cdn.cloudflare.steamstatic.com", "shared.cloudflare.steamstatic.com", "shared.akamai.steamstatic.com",
                "cdn.akamai.steamstatic.com", "cdn.fastly.steamstatic.com", "shared.fastly.steamstatic.com",
                "steamcdn-a.akamaihd.net", "steamcommunity-a.akamaihd.net", "media.steampowered.com"].contains(h)
    }
    private static var cacheDirectory: URL? {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first?
            .appendingPathComponent("BCD/AchievementIcons", isDirectory: true)
    }
    private static func cacheFile(for url: URL) -> URL? {
        guard let dir = cacheDirectory else { return nil }
        let digest = SHA256.hash(data: Data(url.absoluteString.utf8)).map { String(format: "%02x", $0) }.joined()
        return dir.appendingPathComponent(digest + ".png")
    }
    private static func fallbackURL(for url: URL) -> URL? {
        guard url.host?.lowercased() == "shared.fastly.steamstatic.com",
              url.path.hasPrefix("/community_assets/images/apps/") else { return nil }
        let tail = url.path.dropFirst("/community_assets/images/apps/".count)
        return URL(string: "https://cdn.fastly.steamstatic.com/steamcommunity/public/images/apps/\(tail)")
    }
    private static func fetch(_ url: URL) async -> UIImage? {
        guard allowed(url) else { return nil }
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        config.urlCache = nil
        config.timeoutIntervalForRequest = 12
        let session = URLSession(configuration: config, delegate: BCDAchievementNoRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        do {
            var req = URLRequest(url: url); req.httpShouldHandleCookies = false
            let (bytes, response) = try await session.bytes(for: req)
            guard let http = response as? HTTPURLResponse, http.statusCode == 200,
                  response.mimeType?.lowercased().hasPrefix("image/") == true,
                  response.expectedContentLength <= 1_048_576 else { return nil }
            var data = Data()
            for try await byte in bytes {
                guard data.count < 1_048_576, !Task.isCancelled else { return nil }
                data.append(byte)
            }
            guard let source = CGImageSourceCreateWithData(data as CFData, nil),
                  let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
                  let width = properties[kCGImagePropertyPixelWidth] as? Int, (1...2048).contains(width),
                  let height = properties[kCGImagePropertyPixelHeight] as? Int, (1...2048).contains(height),
                  let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceThumbnailMaxPixelSize: 128,
                    kCGImageSourceCreateThumbnailWithTransform: true
                  ] as CFDictionary) else { return nil }
            return UIImage(cgImage: image)
        } catch { return nil }
    }
    static func load(_ url: URL) async -> UIImage? {
        if let file = cacheFile(for: url),
           let data = try? Data(contentsOf: file),
           let cached = UIImage(data: data) {
            return cached
        }
        let fetched: UIImage?
        if let primary = await fetch(url) {
            fetched = primary
        } else if let fallback = fallbackURL(for: url) {
            fetched = await fetch(fallback)
        } else {
            fetched = nil
        }
        if let fetched, let file = cacheFile(for: url), let png = fetched.pngData() {
            try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? png.write(to: file, options: .atomic)
        }
        return fetched
    }
}
private struct BCDAchievementIcon: View {
    let url: URL?
    @State private var image: UIImage?
    var body: some View {
        Group {
            if let image { Image(uiImage: image).resizable().scaledToFill() }
            else { Image(systemName: "medal").font(.system(size: 23)).foregroundStyle(BCDStyle.textSoft) }
        }
        .frame(width: 56, height: 56).background(BCDStyle.textSoft.opacity(0.12))
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .task(id: url) { image = nil; if let url { image = await BCDAchievementImage.load(url) } }
        .accessibilityHidden(true)
    }
}

struct BCDAchievementPage: View {
    @EnvironmentObject private var focus: BCDFocus
    @Environment(\.horizontalSizeClass) private var horizontal
    @Environment(\.verticalSizeClass) private var vertical
    let route: BCDAchievementRoute
    let close: () -> Void
    @State private var backend: BCDAchievementBackend?
    @State private var rows: [BCDAchievementRow] = []
    @State private var status: String? = nil
    @State private var loading = false
    @State private var generation = 0
    @State private var worker: Task<Void, Never>?
    @State private var navigator = UUID()
    private static let layer = "achievements."

    init(route: BCDAchievementRoute, backend: BCDAchievementBackend? = nil, close: @escaping () -> Void) {
        self.route = route; self.close = close
        _backend = State(initialValue: backend ?? BCDAchievementSource.make())
    }
    private var layout: BCDLayout { BCDLayout.of(horizontal: horizontal, vertical: vertical) }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Button(action: close) { Label("Back", systemImage: "arrow.left").frame(minHeight: 44) }
                    .buttonStyle(.plain)
                    .bcdFocusable("achievements.back", cornerRadius: 12, action: close)
                Spacer()
                Button(action: refresh) { Label("Refresh", systemImage: "arrow.clockwise").frame(minHeight: 44) }
                    .buttonStyle(.plain).disabled(loading)
                    .bcdFocusable("achievements.refresh", enabled: !loading, cornerRadius: 12, action: refresh)
            }.padding(.horizontal, layout.gutter)
            ScrollViewReader { scroller in
              ScrollView {
                LazyVStack(alignment: .leading, spacing: 16) {
                    Text("Achievements").font(BCDEdition.display(30)).accessibilityAddTraits(.isHeader)
                    Text(route.title).font(BCDStyle.body(15)).foregroundStyle(BCDStyle.textSoft)
                    if loading { ProgressView("Loading from Steam…") }
                    if let status { Text(status).font(BCDStyle.body(15)).foregroundStyle(BCDStyle.textSoft) }
                    if !rows.isEmpty {
                        Text("\(rows.filter { $0.status == .unlocked }.count) unlocked of \(rows.count) shown")
                            .font(BCDEdition.caption(12)).foregroundStyle(BCDStyle.textSoft)
                        ForEach(rows) { row in
                            HStack(alignment: .top, spacing: 12) {
                                BCDAchievementIcon(url: row.icon)
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(row.title).font(BCDStyle.label(16))
                                    if !row.description.isEmpty { Text(row.description).font(BCDStyle.body(14)).foregroundStyle(BCDStyle.textSoft) }
                                    Text(statusText(row.status)).font(BCDEdition.caption(11)).foregroundStyle(BCDStyle.textSoft)
                                }
                                Spacer(minLength: 0)
                            }
                            .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                            .background(BCDStyle.textSoft.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
                            .bcdFocusable("achievements.row.\(row.id)", cornerRadius: 12, action: {})
                            .accessibilityElement(children: .ignore)
                            .accessibilityLabel([row.title, row.description, statusText(row.status)].filter { !$0.isEmpty }.joined(separator: ", "))
                            .accessibilityRemoveTraits(.isButton)
                            .accessibilityIdentifier("achievements.row.\(row.id)")
                            .id("achievements.row.\(row.id)")
                        }
                    }
                }.frame(maxWidth: 680, alignment: .leading).frame(maxWidth: .infinity)
                    .padding(.horizontal, layout.gutter).padding(.top, 20).padding(.bottom, 50)
              }
              .onChange(of: focus.focused) { _, id in
                  guard let id, id.hasPrefix("achievements.row.") else { return }
                  withAnimation(.easeOut(duration: 0.2)) { scroller.scrollTo(id, anchor: .center) }
              }
            }
        }
        .bcdEdgeBack(when: { true }, perform: close)
        .background { BCDBackdrop().ignoresSafeArea() }
        .coordinateSpace(name: BCDFocus.space).environment(\.bcdLayout, layout)
        .foregroundStyle(BCDStyle.text).preferredColorScheme(BCDEdition.colorScheme)
        .onAppear {
            focus.openLayer(Self.layer)
            focus.setHandlers([(BCDHint(button: .a, title: "Select"), {}), (BCDHint(button: .b, title: "Back"), close)])
            focus.focused = "achievements.back"
            backend?.invalidated = { invalidate() }
            refresh()
        }
        .onChange(of: rows, initial: true) { _, updated in
            let ids = updated.map { "achievements.row.\($0.id)" }
            focus.setNavigator(Self.layer, owner: navigator) { direction in
                guard let selected = focus.focused else { return false }
                switch direction {
                case .down:
                    if let index = ids.firstIndex(of: selected), index + 1 < ids.count {
                        focus.focused = ids[index + 1]
                    } else if let first = ids.first, selected == "achievements.back" || selected == "achievements.refresh" {
                        focus.focused = first
                    } else { return false }
                case .up:
                    guard let index = ids.firstIndex(of: selected) else { return false }
                    focus.focused = index > 0 ? ids[index - 1] : "achievements.back"
                default: return false
                }
                return true
            }
        }
        .onDisappear {
            invalidate(); backend?.invalidated = nil
            focus.removeNavigator(Self.layer, owner: navigator)
            focus.closeLayer(Self.layer)
        }
    }
    private func statusText(_ status: BCDAchievementRow.Status) -> String {
        switch status { case .unknown: "Status unavailable"; case .locked: "Locked"; case .unlocked: "Unlocked" }
    }
    private func invalidate() {
        generation &+= 1; worker?.cancel(); worker = nil; rows = []; loading = false
        status = "Steam account or session changed. Refresh to try again."
    }
    private func refresh() {
        guard !loading else { return }
        rows = []; generation &+= 1
        guard let backend else { status = "Achievements are unavailable here."; return }
        switch backend.availability {
        case .signedOut: status = "Sign in to Steam to view achievements."; return
        case .busy: status = "Achievements are unavailable while a game or Steam holds the account."; return
        case .unavailable: status = "Steam achievements are unavailable here."; return
        case .ready: break
        }
        loading = true; status = nil
        let current = generation
        worker = Task { @MainActor in
            do {
                let found = try await backend.fetch(appID: route.appID)
                guard !Task.isCancelled, current == generation else { return }
                rows = found
                status = found.isEmpty ? "Steam did not provide an achievement list for this game." : nil
            } catch {
                guard !Task.isCancelled, current == generation else { return }
                status = "Steam could not provide achievements. Check your connection and try again."
            }
            if current == generation { loading = false; worker = nil }
        }
    }
}
