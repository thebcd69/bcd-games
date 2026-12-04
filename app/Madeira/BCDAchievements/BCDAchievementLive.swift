// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Combine
import Foundation

// This adapter never connects until the player opens the achievement page.
@objc(BCDAchievementLive)
@MainActor final class BCDAchievementLive: NSObject, BCDAchievementBackend {
    var invalidated: (() -> Void)? {
        didSet {
            if invalidated == nil { watching.removeAll() }
            else if watching.isEmpty { watch() }
        }
    }
    private var watching = Set<AnyCancellable>()
    private var steam: SteamOwnedLibrary { SteamOwnedLibrary.shared }
    nonisolated override init() { super.init() }
    private func watch() {
        steam.$achievementRevision.dropFirst().sink { [weak self] _ in
            self?.invalidated?()
        }.store(in: &watching)
        // SteamOwnedLibrary may not have started observing yet. This notification
        // invalidates the page even when an account changes directly.
        NotificationCenter.default.publisher(for: SteamSignIn.didChange)
            .receive(on: RunLoop.main).sink { [weak self] _ in self?.invalidated?() }.store(in: &watching)
    }
    var availability: BCDAchievementAvailability {
        guard SteamOwnedLibrary.enabled else { return .unavailable }
        guard steam.signedIn else { return .signedOut }
        guard !steam.achievementBusy else { return .busy }
        return .ready
    }
    func fetch(appID: UInt32) async throws -> [BCDAchievementRow] {
        let result = try await steam.achievementRows(appID: appID, language: "english")
        return result.map { row in
            let status: BCDAchievementRow.Status
            switch row.unlock {
            case .unknown: status = .unknown
            case .locked: status = .locked
            case .unlocked: status = .unlocked
            }
            return BCDAchievementRow(id: row.key, title: row.title, description: row.description, icon: row.icon, status: status)
        }
    }
}
