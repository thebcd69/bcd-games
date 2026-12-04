// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

@MainActor enum BCDCompatibilityLive {
    private struct SignedCatalog: Codable {
        let body: Data
        let signature: Data
    }

    private static let source = URL(string: "https://raw.githubusercontent.com/thebcd69/bcd-games/main/recommended/compatibility.json")!
    private static let signatureSource = source.appendingPathExtension("sig")
    private static let cached = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
        .appendingPathComponent("Compatibility/ReviewedTests.json")

    static func install() {
        BCDCompatibilityStore.shared.services = BCDCompatibilityStore.Services(
            loadCatalog: { try? cachedCatalog() },
            refresh: refresh,
            submit: { text, done in FeedbackUpload.send(kind: "other", text: text, done: done) },
            canMeasure: { game in game.state.isInstalled && !game.isWindowsDesktop },
            arm: arm,
            cancel: { BCDPerfTraceLive.shared.cancelPerformance() })
    }

    private static func check(_ signed: SignedCatalog) throws -> BCDCompatibilityCatalog {
        guard signed.body.count <= BCDCompatibilityCatalog.maxBytes, signed.signature.count == 64,
              RecommendationsSignature.isValid(signed.signature, for: signed.body, publicKey: RecommendationsSignature.publicKey) else {
            throw BCDCompatibilityError.invalidSignature
        }
        return try BCDCompatibilityCatalog.parse(signed.body)
    }

    private static func cachedCatalog() throws -> BCDCompatibilityCatalog? {
        guard let cached, FileManager.default.fileExists(atPath: cached.path) else { return nil }
        guard let size = try cached.resourceValues(forKeys: [.fileSizeKey]).fileSize,
              size <= 2 * BCDCompatibilityCatalog.maxBytes else { throw BCDCompatibilityError.invalidCatalog }
        let raw = try Data(contentsOf: cached)
        guard raw.count <= 2 * BCDCompatibilityCatalog.maxBytes else { throw BCDCompatibilityError.invalidCatalog }
        return try check(JSONDecoder().decode(SignedCatalog.self, from: raw))
    }

    private static func refresh() async throws -> BCDCompatibilityCatalog {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.timeoutIntervalForRequest = 20
        configuration.timeoutIntervalForResource = 40
        let session = URLSession(configuration: configuration)
        defer { session.invalidateAndCancel() }
        async let body = fetch(source, with: session, atMost: BCDCompatibilityCatalog.maxBytes)
        async let rawSignature = fetch(signatureSource, with: session, atMost: 256)
        let (data, text) = try await (body, rawSignature)
        guard let signature = RecommendationsSignature.signature(fromFile: text) else {
            throw BCDCompatibilityError.invalidSignature
        }
        let value = SignedCatalog(body: data, signature: signature)
        let next = try check(value)
        if let old = try? cachedCatalog(),
           next.revision < old.revision || (next.revision == old.revision && next != old) {
            throw BCDCompatibilityError.olderCatalog
        }
        if let cached {
            try FileManager.default.createDirectory(at: cached.deletingLastPathComponent(), withIntermediateDirectories: true)
            try JSONEncoder().encode(value).write(to: cached, options: [.atomic, .completeFileProtection])
        }
        return next
    }

    private static func fetch(_ url: URL, with session: URLSession, atMost limit: Int) async throws -> Data {
        let (bytes, response) = try await session.bytes(from: url)
        guard let response = response as? HTTPURLResponse, response.url == url, response.statusCode == 200 else {
            throw BCDCompatibilityError.unavailable
        }
        guard response.expectedContentLength <= Int64(limit) else { throw BCDCompatibilityError.invalidCatalog }
        var data = Data()
        for try await byte in bytes {
            guard data.count < limit else { throw BCDCompatibilityError.invalidCatalog }
            data.append(byte)
        }
        return data
    }

    private static func arm(_ game: BCDGame, seconds: Int, keep: @escaping (BCDLocalMeasurement) -> Void,
                            finished: @escaping () -> Void) -> Bool {
        guard game.state.isInstalled, !game.isWindowsDesktop, let entry = BCDGamePageLive().entry(for: game) else { return false }
        let context = BCDCompatibilityStore.context
        // Capture the then-current setting at the session boundary. The result keeps the request
        // as context and does not infer the game scene's actual render size from it.
        func preserve(_ entryID: UUID, _ value: BCDPerformanceResult) {
            guard entryID == entry.id, let mean = value.averageFPS, value.sampledSeconds.isFinite,
                  value.sampledSeconds >= 1, value.sampledSeconds <= Double(value.requestedSeconds) + 2 else { return }
            let current = LibraryModel.shared.activeEntry
            let resolution = BCDCompatibilityTiming.checkedResolution(current?.id == entryID ? current?.resolution ?? "" : entry.resolution)
            let loss = value.lostFrames.addingReportingOverflow(value.lostGeneratedFrames)
            let timing = BCDCompatibilityTiming(method: value.version, targetSeconds: value.requestedSeconds,
                measuredSeconds: min(value.requestedSeconds, Int(value.sampledSeconds)), intervals: value.frameCount,
                averageFPS: mean, low1FPS: value.low1FPS, high1FPS: value.high1FPS,
                generated: value.generatedFrames, lost: loss.overflow ? UInt64.max : loss.partialValue,
                excludedGaps: value.excludedGaps, partial: value.isPartial, requestedResolution: resolution)
            keep(BCDLocalMeasurement(date: .now, context: context, timing: timing, points: value.points))
        }
        return BCDPerfTraceLive.shared.armPerformance(gameID: entry.id, durationSeconds: seconds, onResult: { id, result in
            preserve(id, result)
            finished()
        }, onCheckpoint: preserve)
    }
}
