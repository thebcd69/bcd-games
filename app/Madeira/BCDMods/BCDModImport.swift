// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import CryptoKit
import Darwin
import Foundation

/// Read bounded, ordinary files without following links. Large files and archives stream through private disk storage.
enum BCDModImport {
    private static let maxFiles = 16_384
    private static let maxFile: UInt64 = 1024 << 20
    private static let maxTotal: UInt64 = 4096 << 20
    private static let maxArchive: UInt64 = 4096 << 20
    private static let chunkSize = 1 << 20

    static func cleanup(_ draft: BCDModDraft) {
        guard let root = draft.stagedRoot else { return }
        try? FileManager.default.removeItem(at: root)
    }

    private static func cleanupStale(in scratch: URL) {
        let fm = FileManager.default
        guard let names = try? fm.contentsOfDirectory(atPath: scratch.path) else { return }
        let cutoff = Date().addingTimeInterval(-7200)
        for name in names {
            let item = scratch.appendingPathComponent(name)
            guard let attrs = try? fm.attributesOfItem(atPath: item.path),
                  let modified = attrs[.modificationDate] as? Date,
                  modified < cutoff else { continue }
            try? fm.removeItem(at: item)
        }
    }

    static func read(_ source: URL, scratch: URL) throws -> BCDModDraft {
        cleanupStale(in: scratch)
        let access = source.startAccessingSecurityScopedResource()
        defer { if access { source.stopAccessingSecurityScopedResource() } }
        let fd = open(source.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { throw BCDModFailure("The selected mod is unavailable or is a link.") }
        defer { close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0 else { throw BCDModFailure("The selected mod could not be read.") }

        let fm = FileManager.default
        try fm.createDirectory(at: scratch, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let stageDir = scratch.appendingPathComponent("stage-" + UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: stageDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var keepStage = false
        defer { if !keepStage { try? fm.removeItem(at: stageDir) } }

        let stagedPayload = stageDir.appendingPathComponent("payload", isDirectory: info.st_mode & S_IFMT == S_IFDIR || source.pathExtension.lowercased() == "zip")
        if info.st_mode & S_IFMT == S_IFDIR {
            let summary = try copyFolder(from: fd, to: stagedPayload)
            guard !summary.filePaths.isEmpty else { throw BCDModFailure("This mod has no files.") }
            keepStage = true
            return BCDModDraft(name: source.lastPathComponent, isFolder: true, files: [],
                               directories: summary.directories, filePaths: summary.filePaths,
                               totalBytes: summary.totalBytes, stagedRoot: stageDir)
        }
        let ext = source.pathExtension.lowercased()
        if ext == "zip" {
            let inputZip = stageDir.appendingPathComponent("input.zip")
            _ = try streamCopy(from: fd, to: inputZip, limit: maxArchive)
            defer { try? fm.removeItem(at: inputZip) }
            try validateZip(at: inputZip)
            _ = try ItchArchive.unpack(inputZip, to: stagedPayload)
            try? fm.removeItem(at: inputZip)
            let summary = try inspectFolder(at: stagedPayload)
            guard !summary.filePaths.isEmpty else { throw BCDModFailure("This mod has no files.") }
            keepStage = true
            return BCDModDraft(name: source.deletingPathExtension().lastPathComponent, isFolder: true, files: [],
                               directories: summary.directories, filePaths: summary.filePaths,
                               totalBytes: summary.totalBytes, stagedRoot: stageDir)
        }
        if ["7z", "rar", "fomod"].contains(ext) {
            throw BCDModFailure("Extract the mod first, then import an ordinary file, folder or ZIP.")
        }
        let name = source.lastPathComponent
        let size = try streamCopy(from: fd, to: stagedPayload, limit: maxFile)
        keepStage = true
        return BCDModDraft(name: name, isFolder: false, files: [], directories: [],
                           filePaths: [name], totalBytes: size, stagedRoot: stageDir)
    }

    @discardableResult
    private static func streamCopy(from fd: Int32, to destination: URL, limit: UInt64,
                                   synchronize: Bool = false) throws -> UInt64 {
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1,
              info.st_size >= 0, UInt64(info.st_size) <= limit else {
            throw BCDModFailure("This item is a link, special file, or exceeds the import limit.")
        }
        let copyFD = dup(fd)
        guard copyFD >= 0 else { throw BCDModFailure("Cannot read the mod file.") }
        let input = FileHandle(fileDescriptor: copyFD, closeOnDealloc: true)
        defer { try? input.close() }
        let outFD = open(destination.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o644)
        guard outFD >= 0 else { throw BCDModFailure("Cannot stage the mod file.") }
        let output = FileHandle(fileDescriptor: outFD, closeOnDealloc: true)
        defer { try? output.close() }
        var total: UInt64 = 0
        while true {
            let chunk = try input.read(upToCount: chunkSize) ?? Data()
            if chunk.isEmpty { break }
            total += UInt64(chunk.count)
            guard total <= limit else { throw BCDModFailure("This mod exceeds the import limit.") }
            try output.write(contentsOf: chunk)
        }
        if synchronize, fsync(outFD) != 0 { throw BCDModFailure("Unable to synchronize the mod files.") }
        return total
    }

    private struct FolderSummary {
        var directories: [String] = []
        var filePaths: [String] = []
        var totalBytes: UInt64 = 0
    }

    private static func copyFolder(from sourceFD: Int32, to destination: URL) throws -> FolderSummary {
        let fm = FileManager.default
        try fm.createDirectory(at: destination, withIntermediateDirectories: false)
        var summary = FolderSummary()
        func walk(_ fd: Int32, _ prefix: String, _ targetDir: URL) throws {
            var seen = Set<String>()
            for name in try BCDModPackages.names(fd).sorted() {
                let path = prefix + name
                _ = try BCDModPackages.components(path)
                guard !path.lowercased().hasSuffix("fomod/moduleconfig.xml") else {
                    throw BCDModFailure("This mod requires a FOMOD installer. Import the files you have selected and extracted instead.")
                }
                guard seen.insert(BCDModPackages.normalized(name)).inserted,
                      summary.filePaths.count + summary.directories.count < maxFiles else {
                    throw BCDModFailure("A mod has conflicting file names or too many entries.")
                }
                let next = openat(fd, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
                guard next >= 0 else { throw BCDModFailure("A mod file is unavailable or is a link.") }
                defer { close(next) }
                var info = stat()
                guard fstat(next, &info) == 0 else { throw BCDModFailure("Cannot inspect a mod file.") }
                let childURL = targetDir.appendingPathComponent(name)
                if info.st_mode & S_IFMT == S_IFDIR {
                    summary.directories.append(path)
                    try fm.createDirectory(at: childURL, withIntermediateDirectories: false)
                    try walk(next, path + "/", childURL)
                } else {
                    let room = min(maxFile, maxTotal - summary.totalBytes)
                    let bytes = try streamCopy(from: next, to: childURL, limit: room)
                    summary.totalBytes += bytes
                    summary.filePaths.append(path)
                }
            }
        }
        try walk(sourceFD, "", destination)
        return summary
    }

    private static func inspectFolder(at root: URL) throws -> FolderSummary {
        let fd = open(root.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw BCDModFailure("Cannot verify the extracted mod.") }
        defer { close(fd) }
        var summary = FolderSummary()
        func walk(_ dirFD: Int32, _ prefix: String) throws {
            var seen = Set<String>()
            for name in try BCDModPackages.names(dirFD).sorted() {
                let path = prefix + name
                _ = try BCDModPackages.components(path)
                guard !path.lowercased().hasSuffix("fomod/moduleconfig.xml") else {
                    throw BCDModFailure("This mod requires a FOMOD installer. Import the files you have selected and extracted instead.")
                }
                guard seen.insert(BCDModPackages.normalized(name)).inserted,
                      summary.filePaths.count + summary.directories.count < maxFiles else {
                    throw BCDModFailure("A mod has conflicting file names or too many entries.")
                }
                let next = openat(dirFD, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
                guard next >= 0 else { throw BCDModFailure("A mod file is unavailable or is a link.") }
                defer { close(next) }
                var info = stat()
                guard fstat(next, &info) == 0 else { throw BCDModFailure("Cannot inspect an extracted mod file.") }
                if info.st_mode & S_IFMT == S_IFDIR {
                    summary.directories.append(path)
                    try walk(next, path + "/")
                } else {
                    guard info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1,
                          info.st_size >= 0, UInt64(info.st_size) <= maxFile else {
                        throw BCDModFailure("An extracted item is a link, special file, or exceeds the import limit.")
                    }
                    let sz = UInt64(info.st_size)
                    guard summary.totalBytes + sz <= maxTotal else {
                        throw BCDModFailure("This mod exceeds the 4 GiB import limit.")
                    }
                    summary.totalBytes += sz
                    summary.filePaths.append(path)
                }
            }
        }
        try walk(fd, "")
        return summary
    }

    private static func hashFile(_ fd: Int32, limit: UInt64, synchronize: Bool) throws -> Data {
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1,
              info.st_size >= 0, UInt64(info.st_size) <= limit else {
            throw BCDModFailure("This item is a link, special file, or exceeds the import limit.")
        }
        let copyFD = dup(fd)
        guard copyFD >= 0 else { throw BCDModFailure("Cannot read the mod file.") }
        let handle = FileHandle(fileDescriptor: copyFD, closeOnDealloc: true)
        defer { try? handle.close() }
        var total: UInt64 = 0
        var hasher = SHA256()
        while true {
            let chunk = try handle.read(upToCount: chunkSize) ?? Data()
            if chunk.isEmpty { break }
            total += UInt64(chunk.count)
            guard total <= limit else { throw BCDModFailure("This mod exceeds the import limit.") }
            hasher.update(data: chunk)
        }
        if synchronize, fsync(fd) != 0 { throw BCDModFailure("Unable to synchronize the mod files.") }
        return Data(hasher.finalize())
    }

    static func digest(_ fd: Int32, _ name: String, directory: Bool, synchronize: Bool = false) throws -> Data {
        let next = openat(fd, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC | (directory ? O_DIRECTORY : 0))
        guard next >= 0 else { throw BCDModFailure("The mod's files could not be verified.") }
        defer { close(next) }
        guard directory else { return try hashFile(next, limit: maxFile, synchronize: synchronize) }

        var hash = SHA256()
        var filePaths: [(path: String, fileHash: Data)] = []
        var directories: [String] = []
        var totalBytes: UInt64 = 0
        func walk(_ dirFD: Int32, _ prefix: String) throws {
            var seen = Set<String>()
            for entryName in try BCDModPackages.names(dirFD).sorted() {
                let path = prefix + entryName
                _ = try BCDModPackages.components(path)
                guard seen.insert(BCDModPackages.normalized(entryName)).inserted,
                      filePaths.count + directories.count < maxFiles else {
                    throw BCDModFailure("A mod has conflicting file names or too many entries.")
                }
                let childFD = openat(dirFD, entryName, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
                guard childFD >= 0 else { throw BCDModFailure("A mod file is unavailable or is a link.") }
                defer { close(childFD) }
                var info = stat()
                guard fstat(childFD, &info) == 0 else { throw BCDModFailure("Cannot inspect a mod file.") }
                if info.st_mode & S_IFMT == S_IFDIR {
                    directories.append(path)
                    try walk(childFD, path + "/")
                } else {
                    let room = min(maxFile, maxTotal - totalBytes)
                    let digest = try hashFile(childFD, limit: room, synchronize: synchronize)
                    totalBytes += UInt64(info.st_size)
                    filePaths.append((path, digest))
                }
            }
            if synchronize, fsync(dirFD) != 0 { throw BCDModFailure("Unable to synchronize the mod folder.") }
        }
        try walk(next, "")
        for path in directories { hash.update(data: Data("D\0\(path)\0".utf8)) }
        for item in filePaths {
            hash.update(data: Data("F\0\(item.path)\0".utf8))
            hash.update(data: item.fileHash)
        }
        return Data(hash.finalize())
    }

    private static func validateZip(at url: URL) throws {
        let invalid = BCDModFailure("Choose an ordinary ZIP under 4 GiB, with up to 1 GiB per file and 4 GiB of extracted files.")
        let entries: [ItchArchive.Entry]
        do {
            entries = try ItchArchive.entries(url)
        } catch let e as ItchArchiveError {
            throw BCDModFailure(e.localizedDescription)
        }
        guard (1...maxFiles).contains(entries.count) else { throw invalid }
        var expanded: UInt64 = 0
        var seen = Set<String>()
        for entry in entries {
            _ = try BCDModPackages.components(entry.name)
            guard !entry.name.lowercased().hasSuffix("fomod/moduleconfig.xml") else {
                throw BCDModFailure("This mod requires a FOMOD installer. Import the files you have selected and extracted instead.")
            }
            guard seen.insert(BCDModPackages.normalized(entry.name)).inserted else {
                throw BCDModFailure("This ZIP contains duplicate paths.")
            }
            if !entry.directory {
                guard entry.size <= maxFile, expanded + entry.size <= maxTotal else { throw invalid }
                expanded += entry.size
            }
        }
        // Check Unix external attributes for special files (sockets/devices/FIFOs) beyond symlinks.
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        let length = try handle.seekToEnd()
        guard length >= 22 else { throw invalid }
        let tailSize = Int(min(length, 65_557))
        try handle.seek(toOffset: length - UInt64(tailSize))
        let tail = try handle.read(upToCount: tailSize) ?? Data()
        func u16(_ d: Data, _ at: Int) -> UInt64 { UInt64(d[d.startIndex + at]) | UInt64(d[d.startIndex + at + 1]) << 8 }
        func u32(_ d: Data, _ at: Int) -> UInt64 { u16(d, at) | u16(d, at + 2) << 16 }
        func u64(_ d: Data, _ at: Int) -> UInt64 { u32(d, at) | u32(d, at + 4) << 32 }
        guard let eocd = stride(from: tailSize - 22, through: 0, by: -1).first(where: { u32(tail, $0) == 0x06054b50 }) else {
            throw invalid
        }
        var dirSize = u32(tail, eocd + 12)
        var dirOffset = u32(tail, eocd + 16)
        let eocdOffset = length - UInt64(tailSize) + UInt64(eocd)
        if dirSize == 0xffff_ffff || dirOffset == 0xffff_ffff, eocdOffset >= 20 {
            try handle.seek(toOffset: eocdOffset - 20)
            let locator = try handle.read(upToCount: 20) ?? Data()
            if locator.count == 20, u32(locator, 0) == 0x07064b50 {
                try handle.seek(toOffset: u64(locator, 8))
                let rec = try handle.read(upToCount: 56) ?? Data()
                if rec.count == 56, u32(rec, 0) == 0x06064b50 {
                    dirSize = u64(rec, 40)
                    dirOffset = u64(rec, 48)
                }
            }
        }
        guard dirSize <= 64 << 20, dirOffset + dirSize <= length else { throw invalid }
        try handle.seek(toOffset: dirOffset)
        let directory = try handle.read(upToCount: Int(dirSize)) ?? Data()
        var pos = 0
        while pos + 46 <= directory.count {
            guard u32(directory, pos) == 0x02014b50 else { throw invalid }
            let nameLen = Int(u16(directory, pos + 28))
            let extraLen = Int(u16(directory, pos + 30))
            let commentLen = Int(u16(directory, pos + 32))
            guard pos + 46 + nameLen <= directory.count else { throw invalid }
            let madeBy = u16(directory, pos + 4) >> 8
            let attrs = u32(directory, pos + 38)
            let nameData = directory.subdata(in: (pos + 46)..<(pos + 46 + nameLen))
            let rawName = String(data: nameData, encoding: .utf8) ?? String(data: nameData, encoding: .isoLatin1) ?? ""
            let isDir = rawName.hasSuffix("/") || rawName.hasSuffix("\\")
            if madeBy == 3 {
                let kind = (attrs >> 16) & 0xf000
                guard kind == 0 || (isDir ? kind == 0x4000 : kind == 0x8000) else {
                    throw BCDModFailure("This ZIP contains a link or special file.")
                }
            }
            pos += 46 + nameLen + extraLen + commentLen
        }
    }
}
