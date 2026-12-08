// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

@MainActor enum BCDCompatibilitySample {
    static func prepare() {
        guard let portal = BCDCompatibilityProduct(gameID: "steam.620", store: "steam"),
              let hollow = BCDCompatibilityProduct(gameID: "steam.367520", store: "steam") else { return }
        let phone = BCDCompatibilityContext(model: "iPhone16,2", ios: "27.2.0", build: 736)
        let otherPhone = BCDCompatibilityContext(model: "iPhone18,1", ios: "27.2.0", build: 736)
        let catalog = BCDCompatibilityCatalog(schema: BCDCompatibilityCatalog.format, revision: 1, reports: [
            .init(id: UUID(), product: portal, context: phone, verdict: .works, timing: timing(target: 7200)),
            .init(id: UUID(), product: portal, context: otherPhone, verdict: .issues, timing: nil),
            .init(id: UUID(), product: hollow, context: phone, verdict: .works, timing: timing(target: 7200)),
            .init(id: UUID(), product: hollow, context: otherPhone, verdict: .works, timing: nil),
        ], documentedGames: [
            .init(title: "Crysis Remastered", product: .init(gameID: "steam.1715130", store: "steam")),
            .init(title: "Horizon Forbidden West", product: .init(gameID: "steam.2420110", store: "steam")),
            .init(title: "Hollow Knight", note: "Sample README report."),
        ])
        BCDCompatibilityStore.shared.services = .init(
            loadCatalog: { catalog }, refresh: { catalog }, canMeasure: { $0.state.isInstalled },
            arm: { _, duration, received, completed in
                let points = [58.0, 55.0, 60.0, 57.0].enumerated().map { index, fps in
                    BCDPerformancePoint(sampledSeconds: Double(index + 1) * 60, frameCount: UInt64(fps * 60),
                                        averageFPS: fps, low1FPS: fps - 12, high1FPS: fps + 10)
                }
                Task { @MainActor in
                    received(.init(date: .now, context: BCDCompatibilityStore.context,
                                   timing: timing(target: duration), points: points))
                    completed()
                }
                return true
            }
        )
    }

    private static func timing(target: Int) -> BCDCompatibilityTiming {
        .init(method: 1, targetSeconds: target, measuredSeconds: 240, intervals: 13800, averageFPS: 57.5,
              low1FPS: 43.0, high1FPS: 68.0, generated: 0, lost: 0, excludedGaps: 1,
              partial: true, requestedResolution: "1280x720")
    }
}
