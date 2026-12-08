// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import CryptoKit
import Darwin
import Foundation

/// One new file or directory moves between the verified game folder and a private vault on the same volume.
/// Its manifest exists before the first move. No game file is replaced and there is no multi-file commit.
struct BCDModPackages {
    let root: URL
    let vault: URL
    private static let payload = "payload"
    private static let manifestName = "mod.json"
    private static let maxPackages = 16

    private struct Identity: Codable, Equatable {
        let device: UInt64
        let inode: UInt64
        let kind: mode_t
    }

    private struct Manifest: Codable {
        let id: UUID
        let name: String
        let path: String
        let root: Identity
        let asset: Identity
        let digest: Data
    }

    static func components(_ path: String) throws -> [String] {
        let parts = path.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        let reserved = Set(["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
            + (1...9).flatMap { ["COM\($0)", "LPT\($0)"] } + ["COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"])
        guard !parts.isEmpty, parts.count <= 32, path.utf8.count < 2048, parts.allSatisfy({ part in
            guard !part.isEmpty, part != ".", part != "..", part.utf8.count <= 255, !part.hasSuffix("."), !part.hasSuffix(" "),
                  !part.unicodeScalars.contains(where: { $0.value < 32 || "<>\"|?*:\\".unicodeScalars.contains($0) }) else { return false }
            let stem = part.prefix { $0 != "." }.trimmingCharacters(in: .whitespaces).uppercased()
            return !reserved.contains(stem)
        }) else { throw BCDModFailure("This mod has an unsafe Windows path.") }
        return parts
    }

    static func normalized(_ name: String) -> String {
        name.precomposedStringWithCanonicalMapping.lowercased()
    }

    private func directory<T>(_ url: URL, _ action: (Int32) throws -> T) throws -> T {
        let fd = open(url.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw BCDModFailure("This game or mod folder is unavailable.") }
        defer { close(fd) }
        return try action(fd)
    }

    static func names(_ fd: Int32) throws -> [String] {
        let copy = openat(fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard copy >= 0 else { throw BCDModFailure("Cannot read the mod folder.") }
        guard let dir = fdopendir(copy) else { close(copy); throw BCDModFailure("Cannot read the mod folder.") }
        defer { closedir(dir) }
        var result: [String] = []
        while true {
            errno = 0
            guard let entry = readdir(dir) else {
                guard errno == 0 else { throw BCDModFailure("Cannot read the complete mod folder.") }
                return result
            }
            guard let name = withUnsafePointer(to: &entry.pointee.d_name, { pointer in
                pointer.withMemoryRebound(to: CChar.self, capacity: Int(NAME_MAX) + 1) { String(validatingUTF8: $0) }
            }) else { throw BCDModFailure("A filename is not valid UTF-8.") }
            if name != "." && name != ".." { result.append(name) }
            guard result.count <= 65_536 else { throw BCDModFailure("This folder has too many entries to verify.") }
        }
    }

    private func exactName(_ name: String, in fd: Int32) throws {
        let target = Self.normalized(name)
        guard try !Self.names(fd).contains(where: { $0 != name && Self.normalized($0) == target }) else {
            throw BCDModFailure("A file or folder differs only by case or spelling at the selected location.")
        }
    }

    private func identity(_ fd: Int32, _ name: String = ".") throws -> Identity? {
        var info = stat()
        if fstatat(fd, name, &info, AT_SYMLINK_NOFOLLOW) != 0 {
            if errno == ENOENT { return nil }
            throw BCDModFailure("BCD could not verify the mod's location.")
        }
        let kind = info.st_mode & S_IFMT
        return Identity(device: UInt64(info.st_dev), inode: UInt64(info.st_ino),
                        kind: kind == S_IFREG && info.st_nlink != 1 ? 0 : kind)
    }

    private func target(_ path: String, rootFD: Int32) throws -> (Int32, String) {
        let parts = try Self.components(path)
        guard let leaf = parts.last else { throw BCDModFailure("Choose a destination inside the game folder.") }
        var fd = dup(rootFD)
        guard fd >= 0 else { throw BCDModFailure("Cannot open the game folder.") }
        do {
            for part in parts.dropLast() {
                try exactName(part, in: fd)
                let next = openat(fd, part, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
                guard next >= 0 else { throw BCDModFailure("The mod's containing folder must already exist in this game.") }
                close(fd)
                fd = next
            }
            try exactName(leaf, in: fd)
            return (fd, leaf)
        } catch { close(fd); throw error }
    }

    private func manifest(_ id: UUID) throws -> Manifest {
        let metadata = item(id).appendingPathComponent(Self.manifestName)
        let value = try JSONDecoder().decode(Manifest.self, from: Data(contentsOf: metadata))
        guard value.id == id else { throw BCDModFailure("The mod record could not be verified.") }
        return value
    }

    private func item(_ id: UUID) -> URL { vault.appendingPathComponent(id.uuidString, isDirectory: true) }

    private func status(_ manifest: Manifest, privateFD: Int32, rootFD: Int32) throws -> BCDModPresence {
        let parked = try identity(privateFD, Self.payload)
        guard try identity(rootFD) == manifest.root else {
            return parked == manifest.asset ? .disabled : .needsAttention
        }
        let installed: Identity?
        if let (fd, name) = try? target(manifest.path, rootFD: rootFD) {
            defer { close(fd) }
            installed = try identity(fd, name)
        } else { return parked == manifest.asset ? .disabled : .needsAttention }
        if parked == nil && installed == manifest.asset { return .enabled }
        if parked == manifest.asset && installed != manifest.asset { return .disabled }
        return .needsAttention
    }

    func list() throws -> [BCDModListing] {
        guard FileManager.default.fileExists(atPath: vault.path) else { return [] }
        return try directory(root) { rootFD in
            try FileManager.default.contentsOfDirectory(atPath: vault.path).compactMap { name in
                guard let id = UUID(uuidString: name), FileManager.default.fileExists(atPath: item(id).appendingPathComponent(Self.manifestName).path) else { return nil }
                let record = try manifest(id)
                let presence = try directory(item(id)) { try status(record, privateFD: $0, rootFD: rootFD) }
                return BCDModListing(id: id, name: record.name, path: record.path, presence: presence)
            }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        }
    }

    func install(_ draft: BCDModDraft, parent: String, name: String) throws {
        guard try Self.components(name).count == 1 else { throw BCDModFailure("Use one name for this file or folder.") }
        let path = parent.isEmpty ? name : parent + "/" + name
        try directory(root) { rootFD in
            guard let rootID = try identity(rootFD) else { throw BCDModFailure("Cannot verify the game folder.") }
            let (destination, leaf) = try target(path, rootFD: rootFD)
            defer { close(destination) }
            guard try identity(destination, leaf) == nil else { throw BCDModFailure("That path already exists. Choose a different name.") }
            guard try list().count < Self.maxPackages else { throw BCDModFailure("This game already has 16 imported mods.") }
            let id = UUID()
            let folder = item(id)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            var recorded = false
            defer { if !recorded { try? FileManager.default.removeItem(at: folder) } }
            let payload = folder.appendingPathComponent(Self.payload, isDirectory: draft.isFolder)
            if let stagedRoot = draft.stagedRoot {
                let stagedPayload = stagedRoot.appendingPathComponent(Self.payload, isDirectory: draft.isFolder)
                try FileManager.default.moveItem(at: stagedPayload, to: payload)
                try? FileManager.default.removeItem(at: stagedRoot)
            } else if draft.isFolder {
                try FileManager.default.createDirectory(at: payload, withIntermediateDirectories: false)
                for path in draft.directories {
                    _ = try Self.components(path)
                    try FileManager.default.createDirectory(at: payload.appendingPathComponent(path), withIntermediateDirectories: true)
                }
                for file in draft.files {
                    _ = try Self.components(file.path)
                    let output = payload.appendingPathComponent(file.path)
                    try FileManager.default.createDirectory(at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
                    try file.bytes.write(to: output, options: .withoutOverwriting)
                }
            } else {
                guard draft.files.count == 1, let source = draft.files.first else { throw BCDModFailure("Choose one ordinary file.") }
                try source.bytes.write(to: payload, options: .withoutOverwriting)
            }
            try directory(folder) { privateFD in
                guard let asset = try identity(privateFD, Self.payload), asset.device == rootID.device else {
                    throw BCDModFailure("Mods need a game and private storage on the same volume.")
                }
                let digest = try BCDModImport.digest(privateFD, Self.payload, directory: draft.isFolder, synchronize: true)
                let record = Manifest(id: id, name: name, path: path, root: rootID, asset: asset, digest: digest)
                let url = folder.appendingPathComponent(Self.manifestName)
                try JSONEncoder().encode(record).write(to: url, options: .atomic)
                let file = try FileHandle(forWritingTo: url)
                defer { try? file.close() }
                try file.synchronize()
                try sync(privateFD)
                try directory(vault) { try sync($0) }
                recorded = true
                try move(record, source: privateFD, sourceName: Self.payload, destination: destination, destinationName: leaf)
            }
        }
    }

    private func sync(_ fd: Int32) throws {
        guard fsync(fd) == 0 else { throw BCDModFailure("The filesystem could not synchronize this mod. Check its current state and try again.") }
    }

    private func move(_ manifest: Manifest, source: Int32, sourceName: String, destination: Int32, destinationName: String) throws {
        try exactName(sourceName, in: source)
        try exactName(destinationName, in: destination)
        guard try identity(source, sourceName) == manifest.asset,
              try identity(destination, destinationName) == nil,
              renameatx_np(source, sourceName, destination, destinationName, UInt32(RENAME_EXCL)) == 0 else {
            throw BCDModFailure("The game or mod folder changed. No file was replaced.")
        }
        guard try identity(destination, destinationName) == manifest.asset else {
            _ = renameatx_np(destination, destinationName, source, sourceName, UInt32(RENAME_EXCL))
            throw BCDModFailure("The chosen item changed during the move. Close any other file activity and review the Mods list.")
        }
        try sync(destination)
        try sync(source)
    }

    func setEnabled(_ id: UUID, _ enabled: Bool) throws {
        let record = try manifest(id)
        try directory(root) { rootFD in
            guard try identity(rootFD) == record.root else { throw BCDModFailure("This game's install folder was replaced or moved.") }
            let (destination, leaf) = try target(record.path, rootFD: rootFD)
            defer { close(destination) }
            try directory(item(id)) { privateFD in
                let presence = try status(record, privateFD: privateFD, rootFD: rootFD)
                if presence == (enabled ? .enabled : .disabled) { return }
                guard presence != .needsAttention else { throw BCDModFailure("BCD could not locate the original mod. All files were kept.") }
                if enabled { try move(record, source: privateFD, sourceName: Self.payload, destination: destination, destinationName: leaf) }
                else { try move(record, source: destination, sourceName: leaf, destination: privateFD, destinationName: Self.payload) }
            }
        }
    }

    func remove(_ id: UUID) throws {
        let record = try manifest(id)
        let isFolder = record.asset.kind == S_IFDIR
        func verify(_ fd: Int32, _ name: String) throws {
            guard try identity(fd, name) == record.asset,
                  try BCDModImport.digest(fd, name, directory: isFolder) == record.digest else {
                throw BCDModFailure("This mod contains changed or new files. Back them up before removing the mod.")
            }
        }
        try directory(root) { rootFD in
            try directory(item(id)) { privateFD in
                switch try status(record, privateFD: privateFD, rootFD: rootFD) {
                case .enabled:
                    let (fd, leaf) = try target(record.path, rootFD: rootFD)
                    defer { close(fd) }
                    try verify(fd, leaf)
                    try move(record, source: fd, sourceName: leaf, destination: privateFD, destinationName: Self.payload)
                case .disabled: break
                case .needsAttention: throw BCDModFailure("BCD could not locate the original mod. All files were kept.")
                }
                try verify(privateFD, Self.payload)
                // Detach the private record atomically; any later cleanup never touches the game folder.
                let gone = vault.appendingPathComponent("removed-" + id.uuidString)
                guard renamex_np(item(id).path, gone.path, UInt32(RENAME_EXCL)) == 0 else { throw BCDModFailure("Could not remove the disabled mod.") }
                try FileManager.default.removeItem(at: gone)
            }
        }
    }
}
