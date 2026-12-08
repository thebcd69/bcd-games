// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

struct BCDModFailure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

enum BCDModPresence: String {
    case enabled = "Enabled", disabled = "Disabled", needsAttention = "Needs attention"
}

struct BCDModListing: Identifiable {
    let id: UUID
    let name: String
    let path: String
    var presence: BCDModPresence
}

struct BCDModDraft: Sendable {
    let name: String
    let isFolder: Bool
    let files: [(path: String, bytes: Data)]
    var directories: [String] = []
    var filePaths: [String] = []
    var totalBytes: UInt64 = 0
    var stagedRoot: URL? = nil

    var allFilePaths: [String] { filePaths.isEmpty ? files.map(\.path) : filePaths }
}

@MainActor protocol BCDModsBackend: AnyObject {
    func supportsLocalMods(_ game: BCDGame) -> Bool
    func list(_ game: BCDGame) throws -> [BCDModListing]
    func prepare(_ source: URL) async throws -> BCDModDraft
    func discard(_ draft: BCDModDraft)
    func install(_ game: BCDGame, draft: BCDModDraft, parent: String, name: String) throws
    func setEnabled(_ game: BCDGame, id: UUID, enabled: Bool) throws
    func remove(_ game: BCDGame, id: UUID) throws
}

extension BCDModsBackend {
    func discard(_ draft: BCDModDraft) {}
}

@MainActor enum BCDModsSource {
    static var backend: BCDModsBackend? = (NSClassFromString("BCDModsLive") as? NSObject.Type)?.init() as? BCDModsBackend
}
