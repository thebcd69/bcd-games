// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation
import Darwin

/// Safe, high-speed permanent deletion of user-copied folders inside `wine/drive_c`
/// (bypassing FileProvider / Spotlight / Files Trash). Enforces strict containment,
/// per-component `lstat` symlink non-traversal, and immutable protected Windows /
/// save / store-managed subtrees before touching the filesystem.
enum BCDDriveFolderCleaner {
    struct FolderItem: Identifiable, Equatable {
        var id: String { relativePath.lowercased() }
        var name: String
        var relativePath: String
        var windowsPath: String { "C:\\" + relativePath.replacingOccurrences(of: "/", with: "\\") }
        var bytes: Int64
        var fileCount: Int
        var linkedGames: [String]
    }

    struct Failure: LocalizedError {
        let errorDescription: String?
        init(_ message: String) { self.errorDescription = message }
    }

    private static let tombstonePrefix = ".bcd-deleting-"

    /// Lowercased relative subtrees that can NEVER be deleted via `BCDDriveFolderCleaner`.
    private static let immutableSubtrees: Set<String> = [
        "",
        "windows",
        "users",
        "programdata",
        "external",
        "bcd",
        "bcd-games",
        "bcd-launchers",
        "steamapps",
        "madeira downloads",
        "madeira-games",
        "program files/steam",
        "program files (x86)/steam",
        "program files/epic games",
        "program files (x86)/epic games",
        "gog games",
        "itch",
        "program files/ea games",
        "program files/electronic arts",
        "program files (x86)/battle.net",
    ]

    /// Top-level containers whose contents may hold user games or store games, so the container itself is never deleted.
    private static let protectedContainers: Set<String> = [
        "games",
        "program files",
        "program files (x86)",
    ]

    /// Built-in Wine / Windows subfolders under Program Files / Program Files (x86) that must stay intact.
    private static let builtInProgramSubfolders: Set<String> = [
        "common files",
        "internet explorer",
        "windows nt",
        "windows media player",
        "windowspowershell",
        "microsoft",
    ]

    /// Binary subfolders walked upward when resolving a manual game's root folder.
    private static let binaryFolders: Set<String> = [
        "bin", "bin32", "bin64", "binaries", "win32", "win64", "x86", "x64", "release",
    ]

    static func canonicalRelative(_ raw: String) -> String? {
        let slash = raw.replacingOccurrences(of: "\\", with: "/")
        let trimmed = slash.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if raw.contains("\0") { return nil }
        let parts = trimmed.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
        guard !parts.isEmpty else { return nil }
        for part in parts {
            if part == "." || part == ".." || part.contains("\0") || part.hasPrefix(tombstonePrefix) { return nil }
        }
        return parts.joined(separator: "/")
    }

    static func isProtected(relativePath: String, extraProtected: Set<String> = []) -> Bool {
        guard let clean = canonicalRelative(relativePath) else { return true }
        let lower = clean.lowercased()
        let parts = lower.split(separator: "/").map(String.init)
        if immutableSubtrees.contains(lower) || protectedContainers.contains(lower) { return true }
        // Any descendant of windows, users, programdata, external, bcd*, steam, epic, itch, ea, battle.net, gog root.
        for subtree in immutableSubtrees where !subtree.isEmpty {
            if lower == subtree || lower.hasPrefix(subtree + "/") { return true }
        }
        // Built-in subfolders directly inside Program Files or Program Files (x86).
        if parts.count >= 2, (parts[0] == "program files" || parts[0] == "program files (x86)"),
           builtInProgramSubfolders.contains(parts[1]) {
            return true
        }
        // Store-managed game folders (or ancestors/descendants of dynamic install roots).
        for extra in extraProtected {
            guard let exClean = canonicalRelative(extra)?.lowercased() else { continue }
            if lower == exClean || lower.hasPrefix(exClean + "/") || exClean.hasPrefix(lower + "/") {
                return true
            }
        }
        return false
    }

    /// Resolves a safe target URL inside `drive_c`, verifying every component down to the target with `lstat`
    /// so no symlink (neither an ancestor nor the folder itself, such as `C:\External\<name>`) can be followed or deleted.
    static func validateDeletionTarget(relativePath: String, drive: URL, extraProtected: Set<String> = []) throws -> URL {
        guard let clean = canonicalRelative(relativePath) else {
            throw Failure("This folder path is not inside drive_c.")
        }
        guard !isProtected(relativePath: clean, extraProtected: extraProtected) else {
            throw Failure("BCD keeps system, save, and store-managed folders protected.")
        }
        let driveRoot = drive.resolvingSymlinksInPath().standardizedFileURL
        var driveStat = stat()
        guard lstat(driveRoot.path, &driveStat) == 0, (driveStat.st_mode & S_IFMT) == S_IFDIR else {
            throw Failure("The drive_c folder was not found.")
        }
        var current = driveRoot
        let components = clean.split(separator: "/").map(String.init)
        for (idx, part) in components.enumerated() {
            current = current.appendingPathComponent(part, isDirectory: idx < components.count - 1)
            var st = stat()
            guard lstat(current.path, &st) == 0 else {
                throw Failure("\(part) was not found.")
            }
            if (st.st_mode & S_IFMT) == S_IFLNK {
                throw Failure("Symbolic links cannot be deleted here.")
            }
            if idx == components.count - 1, (st.st_mode & S_IFMT) != S_IFDIR {
                throw Failure("Only folders can be deleted here.")
            }
            if idx < components.count - 1, (st.st_mode & S_IFMT) != S_IFDIR {
                throw Failure("The parent path is not a folder.")
            }
        }
        let standardized = current.standardizedFileURL
        let prefix = driveRoot.path.hasSuffix("/") ? driveRoot.path : driveRoot.path + "/"
        guard standardized.path.hasPrefix(prefix) else {
            throw Failure("This folder is outside drive_c.")
        }
        return standardized
    }

    /// Resolves the game's deletable folder from a local entry's executable `relativePath` (e.g. `Games/MyGame/bin/win64/game.exe` -> `Games/MyGame`).
    /// Returns nil when the executable lives directly inside `drive_c` or a protected container (`Games/foo.exe`).
    static func gameFolder(forRelativePath relativePath: String, drive: URL, extraProtected: Set<String> = []) -> String? {
        guard let clean = canonicalRelative(relativePath) else { return nil }
        let parts = clean.split(separator: "/").map(String.init)
        guard parts.count >= 2 else { return nil } // directly in drive_c root
        var folderParts = Array(parts.dropLast())
        while folderParts.count >= 2, binaryFolders.contains(folderParts.last!.lowercased()) {
            let parentRel = folderParts.dropLast().joined(separator: "/")
            if isProtected(relativePath: parentRel, extraProtected: extraProtected) { break }
            folderParts.removeLast()
        }
        let resolved = folderParts.joined(separator: "/")
        guard !isProtected(relativePath: resolved, extraProtected: extraProtected) else { return nil }
        guard (try? validateDeletionTarget(relativePath: resolved, drive: drive, extraProtected: extraProtected)) != nil else {
            return nil
        }
        return resolved
    }

    /// Measures files and total bytes without following symlinks into external volumes.
    static func measure(folder: URL) -> (bytes: Int64, files: Int) {
        var totalBytes: Int64 = 0
        var totalFiles = 0
        func walk(_ path: String) {
            guard let dir = opendir(path) else { return }
            defer { closedir(dir) }
            let fd = dirfd(dir)
            while let ent = readdir(dir) {
                let name = withUnsafeBytes(of: ent.pointee.d_name) { raw -> String in
                    String(cString: raw.bindMemory(to: CChar.self).baseAddress!)
                }
                if name == "." || name == ".." { continue }
                var st = stat()
                guard fstatat(fd, name, &st, AT_SYMLINK_NOFOLLOW) == 0 else { continue }
                let kind = st.st_mode & S_IFMT
                if kind == S_IFLNK {
                    totalFiles += 1
                } else if kind == S_IFREG {
                    totalFiles += 1
                    totalBytes += Int64(st.st_size)
                } else if kind == S_IFDIR {
                    walk(path + "/" + name)
                }
            }
        }
        walk(folder.path)
        return (totalBytes, totalFiles)
    }

    /// Lists user-copied folders inside `drive_c` (top-level non-protected folders + user subfolders of
    /// `Games`, `Program Files`, `Program Files (x86)`), largest first.
    static func scanDeletableFolders(
        in drive: URL,
        extraProtected: Set<String> = [],
        libraryEntries: [(title: String, relativePath: String)] = []
    ) -> [FolderItem] {
        let driveRoot = drive.resolvingSymlinksInPath().standardizedFileURL
        var candidates: [String] = []
        guard let topNames = try? FileManager.default.contentsOfDirectory(atPath: driveRoot.path) else { return [] }
        for name in topNames where !name.hasPrefix(".") {
            let lower = name.lowercased()
            let topURL = driveRoot.appendingPathComponent(name)
            var st = stat()
            guard lstat(topURL.path, &st) == 0, (st.st_mode & S_IFMT) == S_IFDIR else { continue }
            if protectedContainers.contains(lower) {
                if let subNames = try? FileManager.default.contentsOfDirectory(atPath: topURL.path) {
                    for sub in subNames where !sub.hasPrefix(".") {
                        let rel = "\(name)/\(sub)"
                        if !isProtected(relativePath: rel, extraProtected: extraProtected),
                           (try? validateDeletionTarget(relativePath: rel, drive: driveRoot, extraProtected: extraProtected)) != nil {
                            candidates.append(rel)
                        }
                    }
                }
            } else if !isProtected(relativePath: name, extraProtected: extraProtected),
                      (try? validateDeletionTarget(relativePath: name, drive: driveRoot, extraProtected: extraProtected)) != nil {
                candidates.append(name)
            }
        }
        var items: [FolderItem] = []
        for rel in candidates {
            let url = driveRoot.appendingPathComponent(rel)
            let stats = measure(folder: url)
            let relLower = rel.lowercased() + "/"
            let linked = libraryEntries.compactMap { entry -> String? in
                let p = entry.relativePath.replacingOccurrences(of: "\\", with: "/").lowercased()
                return (p == rel.lowercased() || p.hasPrefix(relLower)) ? entry.title : nil
            }
            items.append(FolderItem(
                name: URL(fileURLWithPath: rel).lastPathComponent,
                relativePath: rel,
                bytes: stats.bytes,
                fileCount: stats.files,
                linkedGames: linked
            ))
        }
        return items.sorted {
            if $0.bytes != $1.bytes { return $0.bytes > $1.bytes }
            return $0.relativePath.localizedStandardCompare($1.relativePath) == .orderedAscending
        }
    }

    /// Atomically hides `relativePath` via `rename()` into `drive_c/.bcd-deleting-<uuid>` and removes it
    /// bottom-up with POSIX `opendir` / `fstatat(AT_SYMLINK_NOFOLLOW)` / `unlinkat`, never following symlinks.
    static func deleteFolder(
        relativePath: String,
        in drive: URL,
        extraProtected: Set<String> = [],
        progress: ((_ deletedFiles: Int, _ totalFiles: Int, _ fraction: Double) -> Void)? = nil
    ) throws -> (bytes: Int64, files: Int) {
        let driveRoot = drive.resolvingSymlinksInPath().standardizedFileURL
        let target = try validateDeletionTarget(relativePath: relativePath, drive: driveRoot, extraProtected: extraProtected)
        let measured = measure(folder: target)
        let tombstone = driveRoot.appendingPathComponent(tombstonePrefix + UUID().uuidString, isDirectory: true)
        if Darwin.rename(target.path, tombstone.path) != 0 {
            let code = errno
            throw Failure("Could not move \(target.lastPathComponent) for deletion (\(String(cString: strerror(code)))).")
        }
        var deletedFiles = 0
        var lastTick = Date.distantPast
        let total = max(1, measured.files)
        func removeTree(at path: String) throws {
            guard let dir = opendir(path) else {
                let code = errno
                throw Failure("Could not open \(URL(fileURLWithPath: path).lastPathComponent) (\(String(cString: strerror(code)))).")
            }
            let fd = dirfd(dir)
            var entries: [(name: String, isDir: Bool)] = []
            while let ent = readdir(dir) {
                let name = withUnsafeBytes(of: ent.pointee.d_name) { raw -> String in
                    String(cString: raw.bindMemory(to: CChar.self).baseAddress!)
                }
                if name == "." || name == ".." { continue }
                var st = stat()
                if fstatat(fd, name, &st, AT_SYMLINK_NOFOLLOW) != 0 {
                    let code = errno
                    closedir(dir)
                    throw Failure("Could not inspect \(name) (\(String(cString: strerror(code)))).")
                }
                entries.append((name, (st.st_mode & S_IFMT) == S_IFDIR))
            }
            for item in entries where item.isDir {
                try removeTree(at: path + "/" + item.name)
                if unlinkat(fd, item.name, AT_REMOVEDIR) != 0 {
                    let code = errno
                    closedir(dir)
                    throw Failure("Could not remove folder \(item.name) (\(String(cString: strerror(code)))).")
                }
            }
            for item in entries where !item.isDir {
                if unlinkat(fd, item.name, 0) != 0 {
                    let code = errno
                    closedir(dir)
                    throw Failure("Could not remove file \(item.name) (\(String(cString: strerror(code)))).")
                }
                deletedFiles += 1
                if let progress {
                    let now = Date()
                    if now.timeIntervalSince(lastTick) >= 0.1 {
                        lastTick = now
                        progress(deletedFiles, total, min(1.0, Double(deletedFiles) / Double(total)))
                    }
                }
            }
            closedir(dir)
        }
        try removeTree(at: tombstone.path)
        if rmdir(tombstone.path) != 0 {
            let code = errno
            throw Failure("Could not finish removing \(target.lastPathComponent) (\(String(cString: strerror(code)))).")
        }
        progress?(measured.files, total, 1.0)
        return (measured.bytes, measured.files)
    }

    /// Cleans up any leftover `.bcd-deleting-*` tombstones in `drive_c` if an earlier deletion was interrupted.
    static func sweepOrphanedTombstones(in drive: URL) {
        let driveRoot = drive.resolvingSymlinksInPath().standardizedFileURL
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: driveRoot.path) else { return }
        for name in names where name.hasPrefix(tombstonePrefix) {
            let url = driveRoot.appendingPathComponent(name)
            var st = stat()
            guard lstat(url.path, &st) == 0, (st.st_mode & S_IFMT) != S_IFLNK else { continue }
            try? FileManager.default.removeItem(at: url)
        }
    }
}
