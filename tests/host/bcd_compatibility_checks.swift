// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

@main struct CompatibilityChecks {
    private static func require(_ value: @autoclosure () -> Bool, _ label: String) {
        precondition(value(), label)
        print("ok \(label)")
    }

    static func main() throws {
        let context = BCDCompatibilityContext(model: "iPhone16,2", ios: "27.2.0", build: 736)
        let product = BCDCompatibilityProduct(gameID: "steam.620", store: "steam")!
        require(context.deviceName == "iPhone 15 Pro Max", "verified model label")
        require(BCDCompatibilityProduct(gameID: "local.user-file", store: "local") == nil, "no local identifiers in network reports")
        require(BCDCompatibilityProduct(gameID: "steam.620", store: "epic") == nil, "store must match the identifier")
        require(BCDCompatibilityProduct(gameID: "steam.4294967296", store: "steam") == nil, "Steam ID validated")
        require(BCDCompatibilityProduct(gameID: "epic.game/name", store: "epic") == nil, "only bounded public product coordinates")
        require(BCDCompatibilityTiming.checkedResolution("1920X1080") == "1920x1080", "requested resolution normalized")
        require(BCDCompatibilityTiming.checkedResolution("screen@720") == nil, "variable resolution not represented as reported size")
        let timing = BCDCompatibilityTiming(method: 1, targetSeconds: 7200, measuredSeconds: 100,
            intervals: 3000, averageFPS: 30, low1FPS: 22, high1FPS: 38,
            generated: 9, lost: 0, excludedGaps: 2, partial: true, requestedResolution: "1280x720")
        let test = BCDCompatibilityReport(id: UUID(), product: product, context: context, verdict: .works, timing: timing)
        let body = try test.feedbackText()
        require(body.hasPrefix("[compatibility-v1]\n") && FeedbackCore.clean(body) == body, "private intake text round trips")
        let decoded = try BCDCompatibilityReport.parseFeedback(body)
        require(decoded == test, "exact report decoded")
        let request = try FeedbackCore.body(kind: "other", text: body, build: "736", ios: context.ios, model: context.model)
        let envelope = try JSONSerialization.jsonObject(with: request) as! [String: Any]
        require(Set(envelope.keys) == ["kind", "text", "build", "ios", "model"], "no log or account field in the request")
        let catalog = BCDCompatibilityCatalog(schema: BCDCompatibilityCatalog.format, revision: 1, reports: [test])
        let signedShape = try BCDCompatibilityCatalog.parse(JSONEncoder().encode(catalog))
        require(signedShape == catalog, "separate compatibility catalogue")
        require(signedShape.documentedGames == nil, "existing signed lists still decode")
        let listing = BCDDocumentedCompatibility(title: "No, I'm not a Human", aliases: ["No I’m not a Human"],
                                                note: "iPad Air M2")
        let documented = BCDCompatibilityCatalog(schema: catalog.schema, revision: 2, reports: [test],
                                                documentedGames: [listing])
        let documentedBytes = try JSONEncoder().encode(documented)
        let migrated = try BCDCompatibilityCatalog.parse(documentedBytes)
        require(migrated.reports == [test] && migrated.documentedGames == [listing],
                "README entries round trip alongside device reports")
        require(listing.titleKeys == ["noimnotahuman"], "registered game names ignore punctuation and case")
        require(!listing.titleKeys.contains(BCDDocumentedCompatibility.titleKey("No I’m not a Human 2")),
                "a different edition is not a partial title match")
        let duplicateGame = BCDCompatibilityCatalog(schema: catalog.schema, revision: 2, reports: [],
            documentedGames: [listing, .init(title: "No I'm Not A Human")])
        let duplicateGameBytes = try JSONEncoder().encode(duplicateGame)
        require((try? BCDCompatibilityCatalog.parse(duplicateGameBytes)) == nil, "ambiguous README matches rejected")
        require(!BCDDocumentedCompatibility(title: "\nA game").isValid, "malformed README text rejected")
        let duplicate = BCDCompatibilityCatalog(schema: catalog.schema, revision: 2, reports: [test, test])
        let duplicateBytes = try JSONEncoder().encode(duplicate)
        require((try? BCDCompatibilityCatalog.parse(duplicateBytes)) == nil, "duplicate report IDs rejected")
        let lie = BCDCompatibilityTiming(method: 1, targetSeconds: 7200, measuredSeconds: 100,
            intervals: 3000, averageFPS: 30, low1FPS: 33, high1FPS: 20,
            generated: 0, lost: 2, excludedGaps: 0, partial: false, requestedResolution: nil)
        require(!lie.isValid, "an impossible or overstated measurement is rejected")
        let fast = BCDCompatibilityTiming(method: 1, targetSeconds: 7200, measuredSeconds: 60,
            intervals: 7200, averageFPS: 120, low1FPS: 1 / 0.00835, high1FPS: 1 / 0.00835,
            generated: 0, lost: 0, excludedGaps: 0, partial: true, requestedResolution: nil)
        require(fast.isValid, "quantized 120 FPS percentiles are valid")
        require(BCDCompatibilityCatalog.verdictText([.works, .issues]) == "Mixed results", "conflicting device reports stay visible")
        require(BCDCompatibilityCatalog.verdictText([]) == nil, "no claim without evidence")
        let preview = BCDCompatibilityReport(id: UUID(), product: product,
            context: .init(model: "Simulator", ios: "27.2.0", build: 736), verdict: .works, timing: nil)
        require((try? preview.feedbackText()) == nil, "simulator results stay local")
        let rev3 = BCDCompatibilityCatalog(schema: catalog.schema, revision: 3, reports: [test], documentedGames: [listing])
        require(BCDCompatibilityCatalog.preferred(cached: nil, builtIn: rev3) == rev3, "bundled catalog loads on fresh install")
        require(BCDCompatibilityCatalog.preferred(cached: documented, builtIn: rev3) == rev3, "newer bundled revision beats older cache")
        let rev4 = BCDCompatibilityCatalog(schema: catalog.schema, revision: 4, reports: [test], documentedGames: [listing])
        require(BCDCompatibilityCatalog.preferred(cached: rev4, builtIn: rev3) == rev4, "newer cached revision beats older bundled list")
        require(!BCDCompatibilityCatalog.allowsReplacement(from: rev3, to: documented), "online older revision cannot downgrade bundled list")
        require(BCDCompatibilityCatalog.allowsReplacement(from: rev3, to: rev3), "identical revision is accepted")
        let rev3Conflict = BCDCompatibilityCatalog(schema: catalog.schema, revision: 3, reports: [], documentedGames: [listing])
        require(!BCDCompatibilityCatalog.allowsReplacement(from: rev3, to: rev3Conflict), "conflicting same-revision catalog rejected")
        let t0 = Date(timeIntervalSince1970: 1_700_000_000)
        require(BCDCompatibilityRefreshPolicy.shouldRefresh(lastSuccess: nil, lastAttempt: nil, now: t0), "first visit refreshes")
        require(!BCDCompatibilityRefreshPolicy.shouldRefresh(lastSuccess: t0, lastAttempt: t0, now: t0.addingTimeInterval(3600)), "fresh catalog skips refresh within 24h")
        require(BCDCompatibilityRefreshPolicy.shouldRefresh(lastSuccess: t0, lastAttempt: t0, now: t0.addingTimeInterval(24 * 60 * 60 + 1)), "stale catalog refreshes after 24h")
        require(!BCDCompatibilityRefreshPolicy.shouldRefresh(lastSuccess: nil, lastAttempt: t0, now: t0.addingTimeInterval(60)), "failed attempt respects retry cooldown")
        require(BCDCompatibilityRefreshPolicy.shouldRefresh(lastSuccess: nil, lastAttempt: t0, now: t0.addingTimeInterval(5 * 60 + 1)), "failed attempt retries after cooldown")
    }
}
