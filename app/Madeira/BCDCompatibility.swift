// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation
import Combine

struct BCDLocalCompatibility: Codable, Equatable {
    let id: UUID
    let date: Date
    let context: BCDCompatibilityContext
    let verdict: BCDCompatibilityVerdict
    let timing: BCDCompatibilityTiming?
    var receipt: String?
}

struct BCDLocalMeasurement: Codable, Equatable {
    let date: Date
    let context: BCDCompatibilityContext
    let timing: BCDCompatibilityTiming
    let points: [BCDPerformancePoint]?
}

/// Only the selected game's next session is armed. The sampler lives in the engine adapter.
struct BCDCompatibilityCapture: Equatable {
    let gameID: String
    let targetSeconds: Int
}

@MainActor final class BCDCompatibilityStore: ObservableObject {
    struct Services {
        var loadCatalog: () -> BCDCompatibilityCatalog? = { nil }
        var refresh: (() async throws -> BCDCompatibilityCatalog)?
        var lastRefreshed: () -> Date? = { nil }
        var recordRefresh: (Date) -> Void = { _ in }
        var submit: ((String, @escaping (Result<String, Error>) -> Void) -> Void)?
        var canMeasure: (BCDGame) -> Bool = { _ in false }
        var arm: ((BCDGame, Int, @escaping (BCDLocalMeasurement) -> Void, @escaping () -> Void) -> Bool)?
        var cancel: (() -> Void)?
    }

    private struct Local: Codable {
        var reports: [String: BCDLocalCompatibility] = [:]
        var measurements: [String: BCDLocalMeasurement] = [:]
    }

    static let shared = BCDCompatibilityStore()
    private let file: URL?
    @Published private var local: Local
    @Published private(set) var catalog: BCDCompatibilityCatalog? {
        didSet {
            documentedProducts.removeAll(keepingCapacity: true)
            documentedTitles.removeAll(keepingCapacity: true)
            for entry in catalog?.documentedGames ?? [] {
                if let product = entry.product {
                    documentedProducts[product] = entry
                } else {
                    for title in entry.titleKeys { documentedTitles[title] = entry }
                }
            }
            reportsByProduct = Dictionary(grouping: catalog?.reports ?? [], by: \.product)
        }
    }
    @Published private(set) var refreshing = false
    @Published private(set) var sending: Set<String> = []
    @Published private(set) var capture: BCDCompatibilityCapture?
    var services = Services()
    private var loadedCatalog = false
    private var lastAutoRefreshAttempt: Date?
    private let localReadable: Bool
    private var documentedProducts: [BCDCompatibilityProduct: BCDDocumentedCompatibility] = [:]
    private var documentedTitles: [String: BCDDocumentedCompatibility] = [:]
    private var reportsByProduct: [BCDCompatibilityProduct: [BCDCompatibilityReport]] = [:]

    init(file: URL? = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
        .appendingPathComponent("Compatibility/RecordedTests.json")) {
        self.file = file
        if let file, let data = try? Data(contentsOf: file) {
            let saved = try? JSONDecoder().decode(Local.self, from: data)
            local = saved ?? Local()
            localReadable = saved != nil
        } else {
            local = Local()
            localReadable = file.map { !FileManager.default.fileExists(atPath: $0.path) } ?? true
        }
    }

    static var context: BCDCompatibilityContext {
        let os = ProcessInfo.processInfo.operatingSystemVersion
        #if BCD_PREVIEW || targetEnvironment(simulator)
        let model = "Simulator"
        #else
        let raw = FeedbackUpload.deviceModel
        let appleMobile = raw.hasPrefix("iPhone") || raw.hasPrefix("iPad")
        let model = appleMobile ? raw : "Unknown device"
        #endif
        return BCDCompatibilityContext(model: model, ios: "\(os.majorVersion).\(os.minorVersion).\(os.patchVersion)",
            build: Int(Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "") ?? 1)
    }

    private func keep(_ updated: Local) throws {
        guard localReadable else { throw CocoaError(.fileReadCorruptFile) }
        if let file {
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            let data = try JSONEncoder().encode(updated)
            try data.write(to: file, options: [.atomic, .completeFileProtection])
        }
        local = updated
    }

    func localReport(_ game: BCDGame) -> BCDLocalCompatibility? { local.reports[game.id] }
    func measurement(_ game: BCDGame) -> BCDLocalMeasurement? { local.measurements[game.id] }
    func product(_ game: BCDGame) -> BCDCompatibilityProduct? {
        #if BCD_PREVIEW
        if game.store == .steam, UInt32(game.id) != nil {
            return BCDCompatibilityProduct(gameID: "steam.\(game.id)", store: game.store.rawValue)
        }
        #endif
        return BCDCompatibilityProduct(gameID: game.id, store: game.store.rawValue)
    }

    func loadCatalogIfNeeded() {
        guard !loadedCatalog else { return }
        loadedCatalog = true
        catalog = services.loadCatalog()
    }

    func refreshCatalog(now: Date = .now) async throws {
        guard !refreshing else { return }
        guard let refresh = services.refresh else { throw BCDCompatibilityError.unavailable }
        refreshing = true
        defer { refreshing = false }
        let next = try await refresh()
        guard BCDCompatibilityCatalog.allowsReplacement(from: catalog, to: next) else {
            throw BCDCompatibilityError.olderCatalog
        }
        catalog = next
        services.recordRefresh(now)
    }

    /// Silently refreshes the signed community catalog at most once every 24 hours.
    func refreshCatalogIfStale(now: Date = .now) async {
        loadCatalogIfNeeded()
        guard !refreshing, services.refresh != nil else { return }
        guard BCDCompatibilityRefreshPolicy.shouldRefresh(
            lastSuccess: services.lastRefreshed(), lastAttempt: lastAutoRefreshAttempt, now: now) else { return }
        lastAutoRefreshAttempt = now
        do {
            try await refreshCatalog(now: now)
        } catch {
            // Keep bundled/cached compatibility visible offline; manual Refresh still reports errors.
        }
    }

    func communityReports(_ game: BCDGame) -> [BCDCompatibilityReport] {
        guard let product = product(game) else { return [] }
        return reportsByProduct[product] ?? []
    }

    func documentedGame(_ game: BCDGame) -> BCDDocumentedCompatibility? {
        guard !game.isWindowsDesktop else { return nil }
        if let product = product(game), let entry = documentedProducts[product] { return entry }
        return documentedTitles[BCDDocumentedCompatibility.titleKey(game.title)]
    }

    func save(_ verdict: BCDCompatibilityVerdict, game: BCDGame, includeMeasurement: Bool) throws {
        let context = Self.context
        let sample = measurement(game)
        let timing = includeMeasurement && sample?.context == context ? sample?.timing : nil
        var updated = local
        updated.reports[game.id] = BCDLocalCompatibility(id: UUID(), date: .now, context: context, verdict: verdict, timing: timing)
        try keep(updated)
    }

    func submission(_ game: BCDGame) -> BCDCompatibilityReport? {
        guard let local = localReport(game), local.receipt == nil, let product = product(game) else { return nil }
        let report = BCDCompatibilityReport(id: local.id, product: product, context: local.context,
                                           verdict: local.verdict, timing: local.timing)
        return report.isValid ? report : nil
    }

    func send(_ game: BCDGame, approvedID: UUID, done: @escaping (Result<String, Error>) -> Void) {
        guard !sending.contains(game.id), let send = services.submit, let report = submission(game),
              report.id == approvedID, let text = try? report.feedbackText() else {
            done(.failure(BCDCompatibilityError.invalidReport))
            return
        }
        sending.insert(game.id)
        send(text) { [weak self] result in
            guard let self else { return }
            self.sending.remove(game.id)
            if case .success(let code) = result, self.local.reports[game.id]?.id == approvedID {
                var updated = self.local
                updated.reports[game.id]?.receipt = code
                do { try self.keep(updated) }
                catch {
                    // An acknowledged server submission must never look unsent during this run.
                    self.local = updated
                }
            }
            done(result)
        }
    }

    func arm(_ game: BCDGame, duration: Int) -> Bool {
        guard capture == nil, services.canMeasure(game), let start = services.arm else { return false }
        let selected = BCDCompatibilityCapture(gameID: game.id, targetSeconds: duration)
        let accepted = start(game, duration, { [weak self] sample in
            guard let self, sample.timing.isValid else { return }
            var updated = self.local
            updated.measurements[game.id] = sample
            try? self.keep(updated)
        }, { [weak self] in
            if self?.capture == selected { self?.capture = nil }
        })
        if accepted { capture = selected }
        return accepted
    }

    func cancel(_ game: BCDGame) {
        guard capture?.gameID == game.id else { return }
        services.cancel?()
        capture = nil
    }
}
