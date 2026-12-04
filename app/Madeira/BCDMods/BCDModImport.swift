// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import CryptoKit
import Darwin
import Foundation

/// Read bounded, ordinary files without following links. Archive extraction happens in private storage.
enum BCDModImport {
    private static let maxFiles = 2048
    private static let maxFile = 16 << 20
    private static let maxTotal = 32 << 20
    private static let maxArchive = 64 << 20
    private typealias Contents = (files: [(path: String, bytes: Data)], directories: [String])

    static func read(_ source: URL, scratch: URL) throws -> BCDModDraft {
        let access = source.startAccessingSecurityScopedResource()
        defer { if access { source.stopAccessingSecurityScopedResource() } }
        let fd = open(source.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { throw BCDModFailure("The selected mod is unavailable or is a link.") }
        defer { close(fd) }
        var info = stat()
        guard fstat(fd, &info) == 0 else { throw BCDModFailure("The selected mod could not be read.") }
        if info.st_mode & S_IFMT == S_IFDIR {
            return try draft(source.lastPathComponent, folder(fd))
        }
        if source.pathExtension.lowercased() == "zip" {
            return try draft(source.deletingPathExtension().lastPathComponent, zip(fd, scratch: scratch))
        }
        if ["7z", "rar", "fomod"].contains(source.pathExtension.lowercased()) {
            throw BCDModFailure("Extract the mod first, then import an ordinary file, folder or ZIP.")
        }
        let name = source.lastPathComponent
        return BCDModDraft(name: name, isFolder: false, files: [(name, try ordinary(fd, limit: maxFile))])
    }

    private static func draft(_ name: String, _ contents: Contents) throws -> BCDModDraft {
        guard !contents.files.isEmpty else { throw BCDModFailure("This mod has no files.") }
        guard !contents.files.contains(where: { $0.path.lowercased().hasSuffix("fomod/moduleconfig.xml") }) else {
            throw BCDModFailure("This mod requires a FOMOD installer. Import the files you have selected and extracted instead.")
        }
        return BCDModDraft(name: name, isFolder: true, files: contents.files, directories: contents.directories)
    }

    private static func ordinary(_ fd: Int32, limit: Int, synchronize: Bool = false) throws -> Data {
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1,
              info.st_size >= 0, info.st_size <= limit else { throw BCDModFailure("This item is a link, special file, or exceeds the import limit.") }
        let copy = dup(fd)
        guard copy >= 0 else { throw BCDModFailure("Cannot copy the mod file.") }
        let handle = FileHandle(fileDescriptor: copy, closeOnDealloc: true)
        defer { try? handle.close() }
        var result = Data()
        while true {
            let bytes = try handle.read(upToCount: 1 << 20) ?? Data()
            if bytes.isEmpty { break }
            guard result.count + bytes.count <= limit else { throw BCDModFailure("This mod exceeds the import limit.") }
            result.append(bytes)
        }
        if synchronize, fsync(fd) != 0 { throw BCDModFailure("Unable to synchronize the mod files.") }
        return result
    }

    private static func folder(_ fd: Int32, synchronize: Bool = false) throws -> Contents {
        var contents: Contents = ([], [])
        var total = 0
        func walk(_ fd: Int32, _ prefix: String) throws {
            var seen = Set<String>()
            for name in try BCDModPackages.names(fd).sorted() {
                let path = prefix + name
                _ = try BCDModPackages.components(path)
                guard seen.insert(BCDModPackages.normalized(name)).inserted,
                      contents.files.count + contents.directories.count < maxFiles else {
                    throw BCDModFailure("A mod has conflicting file names or too many entries.")
                }
                let next = openat(fd, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
                guard next >= 0 else { throw BCDModFailure("A mod file is unavailable or is a link.") }
                defer { close(next) }
                var info = stat()
                guard fstat(next, &info) == 0 else { throw BCDModFailure("Cannot inspect a mod file.") }
                if info.st_mode & S_IFMT == S_IFDIR {
                    contents.directories.append(path)
                    try walk(next, path + "/")
                } else {
                    let data = try ordinary(next, limit: min(maxFile, maxTotal - total), synchronize: synchronize)
                    total += data.count
                    contents.files.append((path, data))
                }
            }
            if synchronize, fsync(fd) != 0 { throw BCDModFailure("Unable to synchronize the mod folder.") }
        }
        try walk(fd, "")
        return contents
    }

    static func digest(_ fd: Int32, _ name: String, directory: Bool, synchronize: Bool = false) throws -> Data {
        let next = openat(fd, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC | (directory ? O_DIRECTORY : 0))
        guard next >= 0 else { throw BCDModFailure("The mod's files could not be verified.") }
        defer { close(next) }
        guard directory else { return Data(SHA256.hash(data: try ordinary(next, limit: maxFile, synchronize: synchronize))) }
        let contents = try folder(next, synchronize: synchronize)
        var hash = SHA256()
        for path in contents.directories { hash.update(data: Data("D\0\(path)\0".utf8)) }
        for file in contents.files {
            hash.update(data: Data("F\0\(file.path)\0".utf8))
            hash.update(data: Data(SHA256.hash(data: file.bytes)))
        }
        return Data(hash.finalize())
    }

    private static func validateZip(_ data: Data) throws {
        let invalid = BCDModFailure("Choose an ordinary ZIP under 64 MiB, with up to 32 MiB of extracted files.")
        func u16(_ at: Int) -> Int { Int(data[at]) | Int(data[at + 1]) << 8 }
        func u32(_ at: Int) -> Int { u16(at) | u16(at + 2) << 16 }
        guard data.count >= 22,
              let end = stride(from: data.count - 22, through: max(0, data.count - 65_557), by: -1)
                .first(where: { u32($0) == 0x06054b50 }),
              end + 22 + u16(end + 20) == data.count, u16(end + 4) == 0, u16(end + 6) == 0 else { throw invalid }
        let count = u16(end + 10), size = u32(end + 12), start = u32(end + 16)
        guard (1...maxFiles).contains(count), count == u16(end + 8), start <= end, size == end - start else { throw invalid }
        var position = start
        var expanded = 0
        var seen = Set<String>()
        for _ in 0..<count {
            guard position <= end - 46, u32(position) == 0x02014b50 else { throw invalid }
            let flags = u16(position + 8), method = u16(position + 10)
            let packed = u32(position + 20), plain = u32(position + 24)
            let nameLength = u16(position + 28)
            let attributes = u32(position + 38), local = u32(position + 42)
            let next = position + 46 + nameLength + u16(position + 30) + u16(position + 32)
            guard next <= end, flags & 1 == 0, method == 0 || method == 8, plain <= maxFile,
                  local <= start - 30, u32(local) == 0x04034b50,
                  let name = String(data: data.subdata(in: (position + 46)..<(position + 46 + nameLength)), encoding: .utf8) else { throw invalid }
            let fileStart = local + 30 + u16(local + 26) + u16(local + 28)
            guard fileStart <= start, packed <= start - fileStart, method != 0 || packed == plain else { throw invalid }
            let directory = name.hasSuffix("/")
            let path = directory ? String(name.dropLast()) : name
            _ = try BCDModPackages.components(path)
            guard seen.insert(BCDModPackages.normalized(path)).inserted else { throw BCDModFailure("This ZIP contains duplicate paths.") }
            if u16(position + 4) >> 8 == 3 {
                let kind = attributes >> 16 & 0xf000
                guard kind == 0 || (directory ? kind == 0x4000 : kind == 0x8000) else {
                    throw BCDModFailure("This ZIP contains a link or special file.")
                }
            }
            expanded += plain
            guard expanded <= maxTotal else { throw invalid }
            position = next
        }
        guard position == end else { throw invalid }
    }

    private static func zip(_ fd: Int32, scratch: URL) throws -> Contents {
        let bytes = try ordinary(fd, limit: maxArchive)
        try validateZip(bytes)
        let fm = FileManager.default
        let work = scratch.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: work, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        defer { try? fm.removeItem(at: work) }
        let copy = work.appendingPathComponent("input.zip")
        try bytes.write(to: copy, options: .withoutOverwriting)
        let unpacked = work.appendingPathComponent("extracted", isDirectory: true)
        _ = try ItchArchive.unpack(copy, to: unpacked)
        let unpackedFD = open(unpacked.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard unpackedFD >= 0 else { throw BCDModFailure("Cannot open the extracted mod.") }
        defer { close(unpackedFD) }
        return try folder(unpackedFD)
    }
}
