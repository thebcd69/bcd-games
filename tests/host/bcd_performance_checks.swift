// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
import Foundation

@main struct Check {
    static func main() throws {
        func require(_ condition: @autoclosure () -> Bool, _ label: String) {
            guard condition() else { fatalError(label) }
            print("ok \(label)")
        }
        func near(_ a: Double?, _ b: Double, _ e: Double) -> Bool { a.map { abs($0 - b) < e } ?? false }
        require(BCDPerformanceCollector(requestedSeconds: 7199, start: 0) == nil, "reject short")
        require(BCDPerformanceCollector(requestedSeconds: 14401, start: 0) == nil, "reject long")
        require(BCDPerformanceCollector(requestedSeconds: 7200, start: .nan) == nil, "reject invalid clock")
        var c = BCDPerformanceCollector(requestedSeconds: 7200, start: 0)!
        var times = [1.0]
        for _ in 0..<98 { times.append(times.last! + 0.01) }
        times.append(times.last! + 0.1)
        times.append(times.last! + 0.02)
        c.ingest(guest: times, generated: [1.1, 1.2], lost: 0, lostGenerated: 0)
        var r = c.result()
        require(r.frameCount == 100, "count gaps, not presents")
        require(near(r.averageFPS, 100.0 / 1.1, 0.0001), "mean is time weighted")
        require(near(r.low1FPS, 10, 0.02), "worst 1% by time")
        require(near(r.high1FPS, 100, 1.1), "best 1% by time")
        require(near(r.points.last?.low1FPS, 10, 0.02) && near(r.points.last?.high1FPS, 100, 1.1), "interval percentiles are recorded")
        require(r.generatedFrames == 2 && r.isPartial, "generated separate and incomplete")
        let before = r.sampledSeconds
        c.boundary(at: 100)
        c.ingest(guest: [50, 100, 101, 101.01, 104, 104.01], generated: [99, 101], lost: 0, lostGenerated: 0)
        r = c.result()
        require(r.excludedGaps == 1 && abs(r.sampledSeconds - before - 0.02) < 0.000001, "boundaries and 2s idle excluded")
        require(r.generatedFrames == 3, "old generated excluded at boundary")
        let beforeLost = r.frameCount
        c.ingest(guest: [200, 200.01], generated: [], lost: 3, lostGenerated: 1)
        r = c.result()
        require(r.lostFrames == 3 && r.lostGeneratedFrames == 1 && r.frameCount == beforeLost + 1 && r.isPartial, "loss breaks continuity and marks partial")
        c.ingest(guest: [200.02, 200.019, 200.03], generated: [], lost: 0, lostGenerated: 0)
        require(c.result().lostFrames == 4, "out of order marks partial")
        var small = BCDPerformanceCollector(requestedSeconds: 7200, start: 0)!
        small.ingest(guest: [1, 1.01], generated: [], lost: 0, lostGenerated: 0)
        require(small.result().low1FPS == nil && small.result().high1FPS == nil, "small sample has no percentiles")
        var long = BCDPerformanceCollector(requestedSeconds: 7200, start: 0)!
        var t = [Double]()
        for i in 0...14_405 { t.append(1 + Double(i) * 0.5) }
        long.ingest(guest: t, generated: [1.1, 7201, 9000], lost: 0, lostGenerated: 0)
        let final = long.result()
        require(!final.isPartial && final.frameCount == 14400 && near(final.averageFPS, 2, 0.0001), "bounded two hour completion")
        require(final.points.count == 120 && final.generatedFrames == 2, "bounded timeline and completion cutoff")
        var fourHours = BCDPerformanceCollector(requestedSeconds: 14400, start: 0)!
        let fourHourTimes = (0...28_810).map { 1 + Double($0) * 0.5 }
        fourHours.ingest(guest: fourHourTimes, generated: [], lost: 0, lostGenerated: 0)
        let fourHourResult = fourHours.result()
        require(!fourHourResult.isPartial && fourHourResult.frameCount == 28800 && fourHourResult.points.count == 240, "four hour bound and timeline")
        let encoded = try JSONEncoder().encode(final)
        let decoded = try JSONDecoder().decode(BCDPerformanceResult.self, from: encoded)
        require(decoded == final, "result serializes exactly")
    }
}
