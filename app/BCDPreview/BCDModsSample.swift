// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

@MainActor final class BCDModsSample: BCDModsBackend {
    private var items = [BCDModListing(id: UUID(), name: "Portal training maps",
                                       path: "portal2/maps/portal-training", presence: .enabled)]

    func supportsLocalMods(_ game: BCDGame) -> Bool { game.store == .steam && game.state.isInstalled }
    func list(_ game: BCDGame) throws -> [BCDModListing] { items }
    func prepare(_ source: URL) async throws -> BCDModDraft {
        BCDModDraft(name: "bonus-map", isFolder: true, files: [("map.txt", Data())])
    }
    func install(_ game: BCDGame, draft: BCDModDraft, parent: String, name: String) throws {
        items.append(.init(id: UUID(), name: name, path: parent.isEmpty ? name : parent + "/" + name, presence: .enabled))
    }
    func setEnabled(_ game: BCDGame, id: UUID, enabled: Bool) throws {
        if let index = items.firstIndex(where: { $0.id == id }) { items[index].presence = enabled ? .enabled : .disabled }
    }
    func remove(_ game: BCDGame, id: UUID) throws { items.removeAll { $0.id == id } }
}
