// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

/// Preview only: synthetic values; opening this never touches Steam.
@MainActor final class BCDAchievementSample: BCDAchievementBackend {
    var invalidated: (() -> Void)?
    var availability: BCDAchievementAvailability = .ready
    func fetch(appID: UInt32) async throws -> [BCDAchievementRow] {
        [BCDAchievementRow(id: 1, title: "First step", description: "Begin the journey.", icon: nil, status: .unlocked),
         BCDAchievementRow(id: 2, title: "Explorer", description: "Find the hidden path.", icon: nil, status: .locked),
         BCDAchievementRow(id: 3, title: "Collector", description: "Complete the collection.", icon: nil, status: .unknown)]
    }
}
