// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import CryptoKit
import Foundation

@objc(BCDModsLive)
@MainActor final class BCDModsLive: NSObject, BCDModsBackend {
    nonisolated override init() { super.init() }

    private static var support: URL {
        URL.applicationSupportDirectory.appendingPathComponent("BCD/LocalMods", isDirectory: true)
    }

    private static func packages(_ root: URL) -> BCDModPackages {
        let canonical = root.standardizedFileURL
        let hash = SHA256.hash(data: Data(canonical.path.utf8)).map { String(format: "%02x", $0) }.joined()
        return BCDModPackages(root: canonical, vault: support.appendingPathComponent(hash, isDirectory: true))
    }

    /// The Steam manifest is the authority for a unique, local game folder, never an executable's parent.
    private func root(_ game: BCDGame) -> URL? {
        guard game.store == .steam, game.state.isInstalled, game.place == .device,
              case .steam(let appID)? = BCDLiveID.parse(game.id),
              let installed = SteamGamesModel.shared.games.first(where: { $0.id == appID && $0.installed }),
              installed.library == SteamInstallPaths.libraryRelative,
              (try? BCDModPackages.components(installed.installDir).count) == 1 else { return nil }
        let spelling = BCDModPackages.normalized(installed.installDir)
        let duplicates = SteamGamesModel.shared.games.contains { other in
            other.id != appID && other.installed && other.library == installed.library && BCDModPackages.normalized(other.installDir) == spelling
        }
        guard !duplicates else { return nil }
        let drive = LibraryModel.drive
        let documents = LibraryModel.documents.resolvingSymlinksInPath().standardizedFileURL.path
        guard drive.standardizedFileURL.path.hasPrefix(documents + "/") else { return nil }
        return try? ExternalStoragePath.native(installed.library + "/common/" + installed.installDir, root: drive)
    }

    func supportsLocalMods(_ game: BCDGame) -> Bool { root(game) != nil }

    private func files(_ game: BCDGame) throws -> BCDModPackages {
        guard let url = root(game) else { throw BCDModFailure("This Steam install folder could not be verified on this device.") }
        return Self.packages(url)
    }

    private func idleFiles(_ game: BCDGame) throws -> BCDModPackages {
        let library = LibraryModel.shared
        guard library.current == nil, !library.launching, GameMover.shared.moving == nil,
              wine_process_is_running() == 0, wineserver_is_running() == 0,
              !SteamOwnedLibrary.shared.hasLocalModConflict else {
            throw BCDModFailure("Close the game and Steam for Windows, and wait for Steam downloads and file operations to finish.")
        }
        return try files(game)
    }

    func list(_ game: BCDGame) throws -> [BCDModListing] { try files(game).list() }

    func prepare(_ source: URL) async throws -> BCDModDraft {
        let scratch = Self.support.appendingPathComponent("Imports", isDirectory: true)
        return try await Task.detached(priority: .userInitiated) {
            try BCDModImport.read(source, scratch: scratch)
        }.value
    }

    func discard(_ draft: BCDModDraft) { BCDModImport.cleanup(draft) }

    func install(_ game: BCDGame, draft: BCDModDraft, parent: String, name: String) throws {
        try idleFiles(game).install(draft, parent: parent, name: name)
    }

    func setEnabled(_ game: BCDGame, id: UUID, enabled: Bool) throws { try idleFiles(game).setEnabled(id, enabled) }
    func remove(_ game: BCDGame, id: UUID) throws { try idleFiles(game).remove(id) }

    static func enabledModsPreventMove(_ root: URL) throws {
        let files = packages(root)
        guard FileManager.default.fileExists(atPath: files.vault.path) else { return }
        if try files.list().contains(where: { $0.presence != .disabled }) {
            throw BCDModFailure("Disable the game's local mods before moving it.")
        }
    }
}
