// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation
import Darwin

/// Player-managed `.lnk` shortcuts placed on the Wine Desktop (`C:\users\<user>\Desktop`),
/// built through `BCDStartMenu.c`'s `[MS-SHLLINK]` writer with `[BCD] ` ownership markers.
enum BCDDesktopShortcuts {
    struct Item: Identifiable, Equatable {
        var id: String { url.lastPathComponent }
        var name: String
        var url: URL
        var ownedByBCD: Bool
    }

    /// Resolves the active user Desktop directory in `drive_c`, matching `WineProcessBridge.m`.
    static var desktopURL: URL {
        let user: String = {
            if let pw = getpwuid(getuid()), let cName = pw.pointee.pw_name {
                let s = String(cString: cName)
                if !s.isEmpty { return s }
            }
            if let env = ProcessInfo.processInfo.environment["USER"], !env.isEmpty { return env }
            return "madeira"
        }()
        return LibraryModel.drive.appendingPathComponent("users/\(user)/Desktop", isDirectory: true)
    }

    static func sanitizedFileStem(_ raw: String) -> String? {
        let forbidden = CharacterSet(charactersIn: "/\\:*?\"<>|").union(.controlCharacters)
        let cleaned = raw.unicodeScalars.filter { !forbidden.contains($0) }.map(String.init).joined()
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "."))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty, cleaned != ".", cleaned != ".." else { return nil }
        return cleaned
    }

    static func command(windowsPath: String, workingDirectory: String? = nil, arguments: String? = nil)
        -> (target: String, arguments: String?, workingDir: String) {
        let dir = workingDirectory?.trimmingCharacters(in: .whitespacesAndNewlines)
        let wd = (dir?.isEmpty == false ? dir! : LibraryEntry.folder(of: windowsPath))
        let extra = arguments?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let lower = windowsPath.lowercased()
        if lower.hasSuffix(".bat") || lower.hasSuffix(".cmd") {
            let cmdArgs = "/c \"\(windowsPath)\"" + (extra.isEmpty ? "" : " " + extra)
            return ("C:\\windows\\system32\\cmd.exe", cmdArgs, wd)
        }
        return (windowsPath, extra.isEmpty ? nil : extra, wd)
    }

    static func targetURL(name: String, in directory: URL) -> URL? {
        guard let stem = sanitizedFileStem(name) else { return nil }
        let base = directory.resolvingSymlinksInPath().standardizedFileURL
        let file = base.appendingPathComponent(stem + ".lnk").standardizedFileURL
        guard file.deletingLastPathComponent().path == base.path else { return nil }
        return file
    }

    static func owner(of file: URL) -> Int {
        guard let data = try? Data(contentsOf: file), data.count <= 65_536 else { return -1 }
        return data.withUnsafeBytes { raw in
            guard let ptr = raw.bindMemory(to: UInt8.self).baseAddress else { return -1 }
            return Int(bcd_lnk_owner(ptr, data.count))
        }
    }

    static func list(in directory: URL = desktopURL) -> [Item] {
        guard let urls = try? FileManager.default.contentsOfDirectory(
            at: directory, includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey], options: .skipsHiddenFiles
        ) else { return [] }
        return urls.compactMap { url -> Item? in
            guard url.pathExtension.lowercased() == "lnk" else { return nil }
            let vals = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
            guard vals?.isSymbolicLink != true, vals?.isRegularFile == true else { return nil }
            return Item(name: url.deletingPathExtension().lastPathComponent, url: url, ownedByBCD: owner(of: url) == 1)
        }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    static func existingBCDShortcut(named name: String, in directory: URL = desktopURL) -> URL? {
        guard let candidate = targetURL(name: name, in: directory),
              FileManager.default.fileExists(atPath: candidate.path),
              owner(of: candidate) == 1 else { return nil }
        return candidate
    }

    @discardableResult
    static func create(name: String, windowsPath: String, workingDirectory: String? = nil, arguments: String? = nil,
                       in directory: URL = desktopURL) throws -> URL {
        guard let stem = sanitizedFileStem(name) else {
            throw BCDGameError("Choose a valid shortcut name.")
        }
        try ensureDirectory(directory)
        var dest = targetURL(name: stem, in: directory)!
        if FileManager.default.fileExists(atPath: dest.path) && owner(of: dest) != 1 {
            var n = 2
            while n < 100 {
                if let alt = targetURL(name: "\(stem) (\(n))", in: directory),
                   !FileManager.default.fileExists(atPath: alt.path) || owner(of: alt) == 1 {
                    dest = alt
                    break
                }
                n += 1
            }
            if FileManager.default.fileExists(atPath: dest.path) && owner(of: dest) != 1 {
                throw BCDGameError("A shortcut with this name already exists on the Windows Desktop.")
            }
        }
        let spec = command(windowsPath: windowsPath, workingDirectory: workingDirectory, arguments: arguments)
        var buf = [UInt8](repeating: 0, count: 16_384)
        let written: Int = spec.target.withCString { tPtr in
            descriptionCString(stem, target: spec.target, workingDir: spec.workingDir, arguments: spec.arguments) { aPtr, wPtr, dPtr in
                Int(bcd_lnk_build_utf8(tPtr, aPtr, wPtr, dPtr, &buf, buf.count))
            }
        }
        guard written > 0 else {
            throw BCDGameError("BCD couldn't create the Windows shortcut.")
        }
        try Data(buf.prefix(written)).write(to: dest, options: .atomic)
        return dest
    }

    static func remove(url: URL, in directory: URL = desktopURL) throws {
        let base = directory.resolvingSymlinksInPath().standardizedFileURL
        let resolved = url.resolvingSymlinksInPath().standardizedFileURL
        guard resolved.deletingLastPathComponent().path == base.path,
              url.pathExtension.lowercased() == "lnk",
              owner(of: url) == 1 else {
            throw BCDGameError("Only shortcuts created by BCD can be removed here.")
        }
        try FileManager.default.removeItem(at: url)
    }

    private static func descriptionCString(_ name: String, target: String, workingDir: String, arguments: String?,
                                           _ body: (UnsafePointer<CChar>?, UnsafePointer<CChar>?, UnsafePointer<CChar>) -> Int) -> Int {
        name.withCString { dPtr in
            workingDir.withCString { wPtr in
                if let arguments {
                    return arguments.withCString { aPtr in body(aPtr, wPtr, dPtr) }
                }
                return body(nil, wPtr, dPtr)
            }
        }
    }

    private static func ensureDirectory(_ directory: URL) throws {
        var lst = stat()
        if lstat(directory.path, &lst) == 0 {
            if (lst.st_mode & S_IFMT) == S_IFLNK {
                var tgt = stat()
                if stat(directory.path, &tgt) != 0 {
                    _ = unlink(directory.path)
                }
            }
        }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }
}
