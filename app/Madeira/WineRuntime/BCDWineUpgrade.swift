// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation
import Darwin

/// Atomic, zero-loss in-place upgrader for the single canonical Wine prefix (`Documents/wine`)
/// when moving from Wine 11.4 (`<= 0.1.1014`) or dual-Wine builds (`0.1.1015–0.1.1018`) to
/// single-engine Wine 12.0-rc2.
///
/// Guarantees:
/// 1. Existing `system.reg`, `user.reg`, `userdef.reg`, `.update-timestamp`, and
///    `.bcd-setup-state.json` are preserved intact (Wine 12.0-rc2 reads Wine 11.4 hives
///    directly without schema changes) and backed up atomically to
///    `Documents/wine/.bcd-wine11-backup/<stamp>/` before stamping the new engine version.
/// 2. User data under `Documents/wine/drive_c` (games, Steam/Epic/GOG/local/external,
///    saves, `users/`, `ProgramData/`, `Fonts/`, `mono/`, `gecko/`, `Installer/`, `winsxs/`,
///    and all user-installed runtime DLLs) is NEVER deleted or overwritten.
/// 3. Dangling or legacy `.app/Wine12/` symlinks inside Wine's four DLL farms are unlinked
///    conservatively via POSIX `lstat`/`readlink`/`unlink` without ever touching regular files,
///    directories, or user-created symlinks.
/// 4. Legacy `Library/Application Support/BCD-Wine12-Library` from `0.1.1015–0.1.1018` builds
///    is retired ONLY after every symlink inside its `drive_c/` and `dosdevices/` is unlinked
///    directly via `lstat`+`unlink` and verified gone, guaranteeing `Documents/wine/drive_c`
///    cannot be harmed.
/// 5. Legacy `Documents/BCD-Wine12` (Isolated Lab) is NEVER deleted if it contains user files
///    in `wine/drive_c/Games/` or a custom `bcd.cfg`.
enum BCDWineUpgrade {
    static let engineMarkerName = ".bcd-wine-engine"
    static let engineVersion = "wine-12.0-rc2"
    static let engineMarkerPayload = engineVersion + "\n"
    static let backupRootName = ".bcd-wine11-backup"
    static let journalName = ".bcd-wine-upgrade.journal"
    static let legacySharedMirrorName = "BCD-Wine12-Library"
    static let legacyIsolatedLabName = "BCD-Wine12"

    static let hiveFiles = [
        "system.reg",
        "user.reg",
        "userdef.reg",
        ".update-timestamp",
        ".bcd-setup-state.json",
    ]

    static let farmDirs = [
        "drive_c/windows/system32",
        "drive_c/windows/syswow64",
        "drive_c/windows/sysx64",
        "drive_c/windows/sysaa64",
        "drive_c/windows/system32/wbem",
        "drive_c/windows/syswow64/wbem",
        "drive_c/windows/system32/Speech/Common",
    ]

    static let transientDriveFiles = [
        "madeira-dock.txt",
        "madeira-friends.bin",
        "madeira-friends.tmp",
        "madeira-friends.taken",
        "bcd-dock-installers.cmd",
        "bcd-dock-installers.result",
        "rpm-poison.log",
    ]

    private static let lock = NSLock()

    struct Report: Equatable {
        var alreadyCurrent = false
        var freshPrefix = false
        var backupName: String?
        var prunedLinks = 0
        var cleanedTransients = 0
        var retiredSharedMirror = false
        var sharedMirrorSkippedReason: String?
        var cleanedEmptyLab = false
        var preservedLabGames = false

        var logLine: String {
            var parts = ["[wine-upgrade]"]
            if alreadyCurrent { parts.append("current") }
            if freshPrefix { parts.append("fresh") }
            if let backupName { parts.append("backup=\(backupName)") }
            if prunedLinks > 0 { parts.append("pruned_links=\(prunedLinks)") }
            if cleanedTransients > 0 { parts.append("transients=\(cleanedTransients)") }
            if retiredSharedMirror { parts.append("retired_mirror=1") }
            if let reason = sharedMirrorSkippedReason { parts.append("mirror_kept=\(reason)") }
            if cleanedEmptyLab { parts.append("cleaned_empty_lab=1") }
            if preservedLabGames { parts.append("preserved_lab_games=1") }
            return parts.joined(separator: " ")
        }
    }

    enum Failure: LocalizedError {
        case backupFailed(String)
        case unsafeMirror(String)
        case markerWriteFailed(String)

        var errorDescription: String? {
            switch self {
            case .backupFailed(let detail):
                return "Could not back up the Windows registry before upgrading to Wine 12 (\(detail)). Free some storage space and try again."
            case .unsafeMirror(let detail):
                return "Skipped cleaning old Wine 12 shared folder (\(detail))."
            case .markerWriteFailed(let detail):
                return "Could not record the Wine 12 upgrade state (\(detail))."
            }
        }
    }

    /// Runs the idempotent upgrade and legacy dual-Wine cleanup for the app's real directories.
    @discardableResult
    static func prepareForLaunch(
        documents: URL? = nil,
        applicationSupport: URL? = nil,
        now: Date = Date()
    ) throws -> Report {
        let fm = FileManager.default
        let docs = documents ?? fm.urls(for: .documentDirectory, in: .userDomainMask).first!
        let appSupport = applicationSupport ?? fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        return try prepare(prefix: docs.appendingPathComponent("wine", isDirectory: true),
                           documents: docs,
                           applicationSupport: appSupport,
                           now: now)
    }

    /// Runs the atomic in-place upgrade on `prefix` and retires any legacy dual-Wine directories
    /// under `applicationSupport` / `documents`. Safe to invoke repeatedly and crash-recoverable.
    @discardableResult
    static func prepare(
        prefix: URL,
        documents: URL,
        applicationSupport: URL,
        now: Date = Date()
    ) throws -> Report {
        lock.lock()
        defer { lock.unlock() }

        let fm = FileManager.default
        var report = Report()

        let markerURL = prefix.appendingPathComponent(engineMarkerName)
        let journalURL = prefix.appendingPathComponent(journalName)
        let mirrorURL = applicationSupport.appendingPathComponent(legacySharedMirrorName, isDirectory: true)
        let labURL = documents.appendingPathComponent(legacyIsolatedLabName, isDirectory: true)

        let markerMatches = (try? String(contentsOf: markerURL, encoding: .utf8)) == engineMarkerPayload
        let hasJournal = lstatExists(journalURL)
        let hasMirror = lstatExists(mirrorURL)
        let hasLab = lstatExists(labURL)

        // O(1) fast path for already-upgraded users with no legacy dual-Wine directories left.
        if markerMatches && !hasJournal && !hasMirror && !hasLab {
            report.alreadyCurrent = true
            return report
        }

        // 1. Safely retire legacy 0.1.1015-1018 Library/Application Support/BCD-Wine12-Library.
        if hasMirror {
            do {
                try retireSharedMirror(at: mirrorURL)
                report.retiredSharedMirror = true
            } catch {
                // Never abort a launch if mirror cleanup encounters an unexpected layout;
                // Documents/wine is completely independent and intact.
                report.sharedMirrorSkippedReason = error.localizedDescription
            }
        }

        // 2. Clean legacy Documents/BCD-Wine12 ONLY when empty of user games and custom bcd.cfg.
        if hasLab {
            let labOutcome = retireIsolatedLabIfEmpty(at: labURL)
            report.cleanedEmptyLab = labOutcome.cleaned
            report.preservedLabGames = labOutcome.preservedUserData
        }

        // If the prefix was already upgraded and we only finished legacy retirement, we are done.
        if markerMatches && !hasJournal {
            report.alreadyCurrent = true
            return report
        }

        // 3. Ensure prefix directory exists. If no hives exist yet, this is a brand-new install:
        //    madeira_seed_prefix_if_needed will extract prefix-template.tar.gz right after this.
        if !fm.fileExists(atPath: prefix.path) {
            try fm.createDirectory(at: prefix, withIntermediateDirectories: true)
        }
        let existingHives = hiveFiles.filter { isRegularFile(prefix.appendingPathComponent($0)) }
        if existingHives.isEmpty {
            report.freshPrefix = true
            // Do not stamp marker until after hives exist (or let next launch / seed complete).
            // Sweeping is a no-op on a fresh prefix.
            return report
        }

        // 4. Write crash-recovery journal before modifying any prefix metadata/symlinks.
        cleanIncompleteTmpBackups(in: prefix)
        try? "in-progress\n".write(to: journalURL, atomically: true, encoding: .utf8)

        // 5. Back up existing Wine 11.4 hives atomically before stamping Wine 12.
        //    Reuse an existing completed backup if recovering from an interrupted run.
        let backupName = try backupHivesIfNeeded(in: prefix, existingHives: existingHives, now: now)
        report.backupName = backupName

        // 6. Sweep dangling or legacy .app/Wine12/ bundle symlinks in Wine's four DLL farms.
        //    Never touches regular files, directories, user-installed runtimes, or non-bundle symlinks.
        report.prunedLinks = pruneStaleBundleSymlinks(in: prefix)

        // 7. Clean transient Dock/scratch files at drive_c root (regular files only).
        report.cleanedTransients = cleanTransientDriveFiles(in: prefix)

        // 8. Remove obsolete dual-Wine readiness marker if ever present in Documents/wine.
        let staleReady = prefix.appendingPathComponent(".bcd-wine12-ready")
        if isRegularFile(staleReady) {
            _ = Darwin.unlink(staleReady.path)
        }

        // 9. Atomically stamp the upgraded engine version and clear the recovery journal.
        do {
            try engineMarkerPayload.write(to: markerURL, atomically: true, encoding: .utf8)
        } catch {
            throw Failure.markerWriteFailed(error.localizedDescription)
        }
        _ = Darwin.unlink(journalURL.path)

        return report
    }

    /// Stamps a freshly seeded prefix right after `madeira_seed_prefix_if_needed` succeeds,
    /// so the next launch hits the O(1) fast path without creating a Wine 11.4 backup.
    static func markFreshPrefixIfUnstamped(prefix: URL) {
        lock.lock()
        defer { lock.unlock() }
        let markerURL = prefix.appendingPathComponent(engineMarkerName)
        guard !lstatExists(markerURL), isRegularFile(prefix.appendingPathComponent("system.reg")) else { return }
        try? engineMarkerPayload.write(to: markerURL, atomically: true, encoding: .utf8)
    }

    // MARK: - Pre-upgrade registry backup

    private static func cleanIncompleteTmpBackups(in prefix: URL) {
        let backupRoot = prefix.appendingPathComponent(backupRootName, isDirectory: true)
        guard isDirectory(backupRoot),
              let entries = try? FileManager.default.contentsOfDirectory(atPath: backupRoot.path) else { return }
        for name in entries where name.hasSuffix(".tmp") {
            let item = backupRoot.appendingPathComponent(name)
            if isDirectory(item) {
                try? FileManager.default.removeItem(at: item)
            }
        }
    }

    private static func backupHivesIfNeeded(in prefix: URL, existingHives: [String], now: Date) throws -> String {
        let fm = FileManager.default
        let backupRoot = prefix.appendingPathComponent(backupRootName, isDirectory: true)
        if !lstatExists(backupRoot) {
            do {
                try fm.createDirectory(at: backupRoot, withIntermediateDirectories: true)
            } catch {
                throw Failure.backupFailed("cannot create backup directory: \(error.localizedDescription)")
            }
        }
        guard isDirectory(backupRoot) else {
            throw Failure.backupFailed("backup path is not a directory")
        }

        // If a previous interrupted upgrade already completed a valid hive backup, keep and reuse it.
        if let existing = try? fm.contentsOfDirectory(atPath: backupRoot.path).sorted().last,
           !existing.hasSuffix(".tmp") {
            let candidate = backupRoot.appendingPathComponent(existing, isDirectory: true)
            if existingHives.allSatisfy({ isRegularFile(candidate.appendingPathComponent($0)) }) {
                return existing
            }
        }

        var t = time_t(now.timeIntervalSince1970)
        var utc = tm()
        gmtime_r(&t, &utc)
        let baseName = String(
            format: "%04d%02d%02d-%02d%02d%02d",
            Int(utc.tm_year) + 1900, Int(utc.tm_mon) + 1, Int(utc.tm_mday),
            Int(utc.tm_hour), Int(utc.tm_min), Int(utc.tm_sec)
        )
        var finalName = baseName
        var suffix = 1
        while lstatExists(backupRoot.appendingPathComponent(finalName)) {
            suffix += 1
            finalName = "\(baseName)-\(suffix)"
        }

        let tmpURL = backupRoot.appendingPathComponent(finalName + ".tmp", isDirectory: true)
        let finalURL = backupRoot.appendingPathComponent(finalName, isDirectory: true)
        do {
            try fm.createDirectory(at: tmpURL, withIntermediateDirectories: false)
            for name in existingHives {
                let src = prefix.appendingPathComponent(name)
                let dst = tmpURL.appendingPathComponent(name)
                try fm.copyItem(at: src, to: dst)
            }
            // Verify every copied hive is non-empty and matches source byte size before publishing.
            for name in existingHives {
                let srcSize = regularFileSize(prefix.appendingPathComponent(name))
                let dstSize = regularFileSize(tmpURL.appendingPathComponent(name))
                guard srcSize != nil && srcSize == dstSize else {
                    throw Failure.backupFailed("size mismatch verifying \(name)")
                }
            }
            try fm.moveItem(at: tmpURL, to: finalURL)
            return finalName
        } catch let failure as Failure {
            try? fm.removeItem(at: tmpURL)
            throw failure
        } catch {
            try? fm.removeItem(at: tmpURL)
            throw Failure.backupFailed(error.localizedDescription)
        }
    }

    // MARK: - Stale Wine bundle symlink sweep

    private static func pruneStaleBundleSymlinks(in prefix: URL) -> Int {
        let fm = FileManager.default
        var pruned = 0
        for relDir in farmDirs {
            let dirURL = prefix.appendingPathComponent(relDir, isDirectory: true)
            guard isDirectory(dirURL),
                  let names = try? fm.contentsOfDirectory(atPath: dirURL.path) else { continue }
            for name in names {
                let entryURL = dirURL.appendingPathComponent(name)
                guard let target = symlinkTarget(entryURL) else { continue }
                guard isAppBundleWineTarget(target) else { continue }
                let isLegacyWine12Path = target.contains(".app/Wine12/")
                let isDangling = !statTargetExists(entryURL)
                if isDangling || isLegacyWine12Path {
                    if Darwin.unlink(entryURL.path) == 0 {
                        pruned += 1
                    }
                }
            }
        }
        return pruned
    }

    /// True ONLY for symlinks created by BCD pointing into an iOS `.app` bundle's Wine/driver folders.
    /// Never matches `/System/Library/Fonts/`, `Documents/`, `Game Saves/`, or user symlinks.
    static func isAppBundleWineTarget(_ target: String) -> Bool {
        guard let appRange = target.range(of: ".app/") else { return false }
        let suffix = String(target[appRange.upperBound...])
        let wineSubdirs = [
            "arm64ec-windows/",
            "aarch64-windows/",
            "i386-windows/",
            "vulkan/",
            "gecko-x64/",
            "gecko-x64",
            "gl/",
            "Wine12/",
            "x86_64-vcruntime/",
            "wine-mono/",
        ]
        return wineSubdirs.contains(where: { suffix == $0 || suffix.hasPrefix($0) })
    }

    private static func cleanTransientDriveFiles(in prefix: URL) -> Int {
        let drive = prefix.appendingPathComponent("drive_c", isDirectory: true)
        guard isDirectory(drive) else { return 0 }
        var removed = 0
        for name in transientDriveFiles {
            let fileURL = drive.appendingPathComponent(name)
            if isRegularFile(fileURL), Darwin.unlink(fileURL.path) == 0 {
                removed += 1
            }
        }
        return removed
    }

    // MARK: - Legacy 0.1.1015-1018 dual-Wine retirement

    /// Safely retires `Library/Application Support/BCD-Wine12-Library` WITHOUT ever following
    /// symlinks into `Documents/wine/drive_c`.
    private static func retireSharedMirror(at mirrorURL: URL) throws {
        // If the mirror path itself is somehow a symlink, unlink only the symlink.
        if symlinkTarget(mirrorURL) != nil {
            guard Darwin.unlink(mirrorURL.path) == 0 else {
                throw Failure.unsafeMirror("could not unlink top-level symlink")
            }
            return
        }
        guard isDirectory(mirrorURL) else { return }

        let fm = FileManager.default
        // Step 1: Unlink EVERY symlink inside drive_c and dosdevices directly via POSIX unlink().
        for sub in ["drive_c", "dosdevices"] {
            let subURL = mirrorURL.appendingPathComponent(sub, isDirectory: true)
            if symlinkTarget(subURL) != nil {
                guard Darwin.unlink(subURL.path) == 0 else {
                    throw Failure.unsafeMirror("could not unlink \(sub)")
                }
                continue
            }
            guard isDirectory(subURL) else { continue }
            let entries = try fm.contentsOfDirectory(atPath: subURL.path)
            for name in entries {
                let item = subURL.appendingPathComponent(name)
                if symlinkTarget(item) != nil {
                    guard Darwin.unlink(item.path) == 0 else {
                        throw Failure.unsafeMirror("could not unlink \(sub)/\(name)")
                    }
                }
            }
            // Step 2: Re-verify ZERO symlinks remain before allowing directory removal.
            let remaining = try fm.contentsOfDirectory(atPath: subURL.path)
            for name in remaining {
                let item = subURL.appendingPathComponent(name)
                if symlinkTarget(item) != nil {
                    throw Failure.unsafeMirror("symlink remained at \(sub)/\(name)")
                }
            }
        }

        // Step 3: Remove the private mirror directory (now contains zero links to Documents/wine).
        try fm.removeItem(at: mirrorURL)
    }

    /// Cleans `Documents/BCD-Wine12` ONLY if the user placed no games in `wine/drive_c/Games`
    /// and no custom `bcd.cfg`. Otherwise preserves it completely untouched.
    private static func retireIsolatedLabIfEmpty(at labURL: URL) -> (cleaned: Bool, preservedUserData: Bool) {
        if symlinkTarget(labURL) != nil {
            return (false, true)
        }
        guard isDirectory(labURL) else { return (false, false) }

        let fm = FileManager.default
        let gamesURL = labURL.appendingPathComponent("wine/drive_c/Games", isDirectory: true)
        if isDirectory(gamesURL),
           let items = try? fm.contentsOfDirectory(atPath: gamesURL.path),
           items.contains(where: { !$0.hasPrefix(".") }) {
            return (false, true)
        }
        let labCfg = labURL.appendingPathComponent("bcd.cfg")
        if isRegularFile(labCfg), (regularFileSize(labCfg) ?? 0) > 0 {
            return (false, true)
        }

        // Unlink dosdevices/c: directly before removing the empty lab skeleton.
        let cLink = labURL.appendingPathComponent("wine/dosdevices/c:")
        if symlinkTarget(cLink) != nil {
            _ = Darwin.unlink(cLink.path)
        }
        do {
            try fm.removeItem(at: labURL)
            return (true, false)
        } catch {
            return (false, false)
        }
    }

    // MARK: - POSIX non-following helpers

    private static func lstatMode(_ url: URL) -> mode_t? {
        var st = stat()
        guard Darwin.lstat(url.path, &st) == 0 else { return nil }
        return st.st_mode & S_IFMT
    }

    private static func lstatExists(_ url: URL) -> Bool {
        lstatMode(url) != nil
    }

    private static func isRegularFile(_ url: URL) -> Bool {
        lstatMode(url) == S_IFREG
    }

    private static func isDirectory(_ url: URL) -> Bool {
        lstatMode(url) == S_IFDIR
    }

    private static func regularFileSize(_ url: URL) -> off_t? {
        var st = stat()
        guard Darwin.lstat(url.path, &st) == 0, (st.st_mode & S_IFMT) == S_IFREG else { return nil }
        return st.st_size
    }

    private static func statTargetExists(_ url: URL) -> Bool {
        Darwin.access(url.path, F_OK) == 0
    }

    private static func symlinkTarget(_ url: URL) -> String? {
        guard lstatMode(url) == S_IFLNK else { return nil }
        var buf = [CChar](repeating: 0, count: Int(PATH_MAX) + 1)
        let n = Darwin.readlink(url.path, &buf, Int(PATH_MAX))
        guard n > 0 else { return nil }
        buf[n] = 0
        return String(cString: buf)
    }
}
