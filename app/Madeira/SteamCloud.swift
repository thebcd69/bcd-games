// SPDX-License-Identifier: GPL-3.0-or-later
// Madeira Converter Exception: see LICENSE-EXCEPTION.md
// Portions copyright 2026 wamei: code taken from https://github.com/willfaust/Madeira (pull request #404)
// under GPL-3.0-or-later and modified for BCD in October 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 intraducine and David Brookes: code taken from https://github.com/willfaust/Madeira (pull request #464)
// under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 The Porthole authors: the second fetch of a cut-short file, the failure details and the other packings
// (SteamCloudTransfer.fetch / checked / otherPackings), after https://github.com/tylerkaska112/Porthole 1.3.1 (6d4d1aa), November 2026.
//
// Steam Cloud saves for games in Madeira Dock's Steam library
// (docs/STEAM_CLOUD.md). Written from Steam's published service messages
// (Cloud.GetAppFileChangelist) and the app's `ufs` product info; the same
// model as other open-source Steam clients use.
//
// It asks Steam which save files the account has in the cloud for a game,
// finds the same files in the Wine prefix and compares them, then downloads
// and uploads what changed on one side only. A save that changed on both
// sides, or that differs with no record of an earlier sync, is left alone
// until the user chooses a side. A file a download replaces is copied to a
// backup folder first. Log tag: [steam-cloud] (App IDs, counts, save file
// names under their Steam folder names; never account data or user folder
// names).

import Compression
import CryptoKit
import Foundation

// MARK: - The cloud's file list

/// One file of an app's Steam Cloud, as Cloud.GetAppFileChangelist lists it.
struct SteamCloudFile: Equatable, Sendable {
    /// Folder part, usually starting with a `%Root%` placeholder; may be empty.
    var prefix: String
    var name: String
    var sha: Data
    /// Unix seconds.
    var timestamp: UInt64
    var size: UInt64
    /// persist_state: 0 = present; anything else is a forgotten or deleted file.
    var persistState: UInt32

    var path: String { prefix + name }
}

struct SteamCloudListing: Equatable, Sendable {
    var changeNumber: UInt64 = 0
    var files: [SteamCloudFile] = []

    /// CCloud_GetAppFileChangelist_Response: current_change_number = 1,
    /// files = 2 { file_name = 1, sha_file = 2, time_stamp = 3, raw_file_size = 4,
    /// persist_state = 5, path_prefix_index = 7 }, path_prefixes = 4.
    static func parse(_ data: Data) throws -> SteamCloudListing {
        var decoder = ProtobufDecoder(data)
        var listing = SteamCloudListing()
        var prefixes: [String] = []
        var raw: [(file: SteamCloudFile, prefixIndex: Int?)] = []
        while let tag = try decoder.readTag() {
            switch (tag.fieldNumber, tag.wireType) {
            case (1, .varint): listing.changeNumber = try decoder.readVarint()
            case (4, .lengthDelimited): prefixes.append(try decoder.readString())
            case (2, .lengthDelimited):
                var sub = ProtobufDecoder(try decoder.readBytes())
                var file = SteamCloudFile(prefix: "", name: "", sha: Data(), timestamp: 0, size: 0, persistState: 0)
                var prefixIndex: Int?
                while let field = try sub.readTag() {
                    switch (field.fieldNumber, field.wireType) {
                    case (1, .lengthDelimited): file.name = try sub.readString()
                    case (2, .lengthDelimited): file.sha = try sub.readBytes()
                    case (3, .varint): file.timestamp = try sub.readVarint()
                    case (4, .varint): file.size = try sub.readVarint()
                    case (5, .varint): file.persistState = UInt32(truncatingIfNeeded: try sub.readVarint())
                    case (7, .varint): prefixIndex = Int(truncatingIfNeeded: try sub.readVarint())
                    default: try sub.skip(wireType: field.wireType)
                    }
                }
                raw.append((file, prefixIndex))
                if raw.count > 20_000 { throw SteamFileError.invalid("Steam Cloud lists more files than BCD can handle.") }
            default: try decoder.skip(wireType: tag.wireType)
            }
        }
        listing.files = raw.map { entry in
            var file = entry.file
            if let index = entry.prefixIndex, prefixes.indices.contains(index) { file.prefix = prefixes[index] }
            return file
        }
        return listing
    }
}

// MARK: - Where a cloud path lives in the Wine prefix

/// Maps Steam's save folders to folders of Madeira Dock's Wine prefix.
/// Foundation only.
struct SteamCloudPaths: Sendable {
    /// drive_c
    var drive: URL
    /// drive_c/users/<name>
    var userFolder: URL
    /// The game's folder under steamapps/common.
    var installFolder: URL
    /// Steam's own folder for files written through the Steam Cloud API:
    /// userdata/<account>/<app>/remote.
    var remoteFolder: URL
    var steamID: UInt64
    var overrides: [SteamAppInfo.RootOverride]
    /// Present only for an SSD install. Internal Wine user-folder links retain
    /// their existing behaviour; GameInstall saves must stay inside this library.
    var externalLibraryRoot: URL? = nil
    var externalLibraryID: String? = nil
    /// An explicit registry AppData path for a game that uses a different
    /// Windows profile than the Unix user running BCD.
    var registeredRoamingFolder: URL? = nil
    var scopeRoamingBaseline = false

    static func registryRoamingFolder(drive: URL, windowsPath: String) -> URL? {
        let parts = windowsPath.split(separator: "\\", omittingEmptySubsequences: false).map(String.init)
        guard parts.count == 5, parts[0].lowercased() == "c:", parts[1].lowercased() == "users",
              parts[3].lowercased() == "appdata", parts[4].lowercased() == "roaming" else { return nil }
        let profile = parts[2]
        guard !profile.isEmpty, profile != ".", profile != "..",
              profile.rangeOfCharacter(from: CharacterSet(charactersIn: "/:%")) == nil,
              profile.caseInsensitiveCompare("Public") != .orderedSame else { return nil }
        let users = drive.resolvingSymlinksInPath().appendingPathComponent("users", isDirectory: true)
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: users.path),
              let name = names.first(where: { $0.caseInsensitiveCompare(profile) == .orderedSame }) else { return nil }
        let roaming = users.appendingPathComponent(name + "/AppData/Roaming", isDirectory: true)
        let safePath = roaming.resolvingSymlinksInPath().path
        var isDirectory: ObjCBool = false
        guard safePath == roaming.standardizedFileURL.path,
              FileManager.default.fileExists(atPath: safePath, isDirectory: &isDirectory), isDirectory.boolValue else { return nil }
        return roaming
    }

    /// Baselines from the previous location cannot justify overwriting either copy.
    func baselineScope(for base: URL) -> String? {
        guard scopeRoamingBaseline, base == folder(root: "WinAppDataRoaming") else { return nil }
        return roamingBaselineScope
    }

    var roamingBaselineScope: String? {
        guard scopeRoamingBaseline, let base = folder(root: "WinAppDataRoaming") else { return nil }
        let root = drive.resolvingSymlinksInPath().standardizedFileURL.path + "/"
        let path = base.resolvingSymlinksInPath().standardizedFileURL.path
        let identity = path.hasPrefix(root) ? "prefix/" + String(path.dropFirst(root.count)) : path
        let hash = SHA256.hash(data: Data(identity.utf8)).map { String(format: "%02x", $0) }.joined()
        return "roaming-\(hash)"
    }

    /// The Windows user folder games write to. A prefix can hold several
    /// folders under users (the template's, earlier builds'); Wine names the
    /// live one after $USER, else the passwd name, so those are tried first,
    /// then the most recently changed. nil when the prefix has none yet.
    static func userFolder(drive: URL) -> (url: URL, candidates: Int, how: String)? {
        let users = drive.appendingPathComponent("users", isDirectory: true)
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: users.path) else { return nil }
        let own = names.filter { !$0.hasPrefix(".") && $0.caseInsensitiveCompare("Public") != .orderedSame }
        func find(_ name: String?) -> URL? {
            guard let name, let match = own.first(where: { $0.caseInsensitiveCompare(name) == .orderedSame }) else { return nil }
            return users.appendingPathComponent(match, isDirectory: true)
        }
        if let url = find(getenv("USER").map { String(cString: $0) }) { return (url, own.count, "env") }
        if let entry = getpwuid(getuid()), let url = find(String(cString: entry.pointee.pw_name)) { return (url, own.count, "passwd") }
        func changed(_ name: String) -> Date {
            let appData = users.appendingPathComponent(name + "/AppData", isDirectory: true)
            return (try? appData.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate ?? .distantPast
        }
        guard let newest = own.max(by: { changed($0) < changed($1) }) else { return nil }
        return (users.appendingPathComponent(newest, isDirectory: true), own.count, "newest")
    }

    /// The local folder a Steam root name stands for on Windows, or nil for a
    /// root this prefix has no folder for (another platform's).
    func folder(root: String) -> URL? {
        switch root.lowercased() {
        case "gameinstall": return installFolder
        case "winmydocuments": return userFolder.appendingPathComponent("Documents", isDirectory: true)
        case "winappdatalocal": return userFolder.appendingPathComponent("AppData/Local", isDirectory: true)
        case "winappdatalocallow": return userFolder.appendingPathComponent("AppData/LocalLow", isDirectory: true)
        case "winappdataroaming": return registeredRoamingFolder ?? userFolder.appendingPathComponent("AppData/Roaming", isDirectory: true)
        case "winsavedgames": return userFolder.appendingPathComponent("Saved Games", isDirectory: true)
        default: return nil
        }
    }

    /// Steam's own spelling of a root name (product info is not consistent about case).
    static func canonical(root: String) -> String {
        ["GameInstall", "WinMyDocuments", "WinAppDataLocal", "WinAppDataLocalLow", "WinAppDataRoaming", "WinSavedGames"]
            .first { $0.caseInsensitiveCompare(root) == .orderedSame } ?? root
    }

    /// Splits "%Root%rest" into its root name and the rest; no placeholder
    /// gives a nil root (Steam's `remote` folder).
    static func split(_ path: String) -> (root: String?, rest: String) {
        guard path.hasPrefix("%"), let end = path.dropFirst().firstIndex(of: "%") else { return (nil, path) }
        let root = String(path[path.index(after: path.startIndex)..<end])
        return (root, String(path[path.index(after: end)...]))
    }

    /// The path components of a relative save path, or nil when it is not a
    /// plain relative path (empty, absolute, or leaving its folder).
    func components(_ relative: String) -> [String]? {
        let text = relative.replacingOccurrences(of: "\\", with: "/")
            .replacingOccurrences(of: "{64BitSteamID}", with: String(steamID))
            .replacingOccurrences(of: "{Steam3AccountID}", with: String(steamID & 0xFFFF_FFFF))
        let parts = text.split(separator: "/", omittingEmptySubsequences: true).map(String.init)
        guard !parts.isEmpty, parts.count <= 32,
              !parts.contains(where: { $0 == "." || $0 == ".." || $0.contains(":") || $0.utf8.count > 255 }) else { return nil }
        return parts
    }

    /// The base folder and relative components a cloud path maps to, with the
    /// Windows root override applied. nil: no folder here, or an unsafe path.
    func location(cloudPath: String) -> (base: URL, parts: [String])? {
        var (root, rest) = Self.split(cloudPath)
        if let name = root,
           let override = overrides.first(where: { $0.root.caseInsensitiveCompare(name) == .orderedSame
                                                   && $0.os.caseInsensitiveCompare("Windows") == .orderedSame }) {
            if !override.useInstead.isEmpty { root = override.useInstead }
            if !override.addPath.isEmpty { rest = override.addPath + "/" + rest }
        }
        guard let parts = components(rest) else { return nil }
        if let root {
            guard let base = folder(root: root) else { return nil }
            return (base, parts)
        }
        return (remoteFolder, parts)
    }

    /// Wine treats names without regard to case and iOS does not: follow the
    /// components by case-insensitive match, falling back to the given
    /// spelling for the part that does not exist yet.
    func resolve(base: URL, parts: [String]) throws -> URL {
        var url = try validateInstallURL(base)
        for (index, part) in parts.enumerated() {
            let exact = try validateInstallURL(url.appendingPathComponent(part, isDirectory: index < parts.count - 1))
            if FileManager.default.fileExists(atPath: exact.path) { url = exact; continue }
            let names = (try? FileManager.default.contentsOfDirectory(atPath: url.path)) ?? []
            if let match = names.first(where: { $0.caseInsensitiveCompare(part) == .orderedSame }) {
                url = try validateInstallURL(url.appendingPathComponent(match, isDirectory: index < parts.count - 1))
            } else {
                url = exact
            }
        }
        if base == registeredRoamingFolder {
            let resolved = url.resolvingSymlinksInPath().path
            guard resolved == base.path || resolved.hasPrefix(base.path + "/") else { throw ExternalStorageError.unsafePath }
        }
        return url
    }

    /// Check lexical components before following them, including dangling links.
    /// Enumeration also calls this before inspecting a local-only save.
    func validateInstallURL(_ url: URL) throws -> URL {
        guard let externalLibraryRoot else { return url }
        guard try externalLibraryRoot.checkResourceIsReachable() else { throw ExternalStorageError.unavailable }
        if let externalLibraryID { try ExternalStorageIdentity.verify(externalLibraryID, root: externalLibraryRoot) }
        let path = url.standardizedFileURL.path
        let install = installFolder.standardizedFileURL.path
        guard path == install || path.hasPrefix(install + "/") else { return url }
        let root = externalLibraryRoot.resolvingSymlinksInPath().standardizedFileURL
        guard path.hasPrefix(root.path + "/") else { throw ExternalStorageError.unsafePath }
        return try ExternalStoragePath.native(String(path.dropFirst(root.path.count + 1)), root: root)
    }
}

// MARK: - Comparison

/// One save file, on either side or both.
struct SteamCloudEntry: Identifiable, Equatable, Sendable {
    enum Kind: Equatable, Sendable { case same, differ, cloudOnly, localOnly }
    /// The cloud path with its %Root% placeholder (for a local-only file, the
    /// path it would have).
    var path: String
    var kind: Kind
    var cloudSize: UInt64 = 0
    var cloudTime: UInt64 = 0
    var localSize: UInt64 = 0
    var localTime: UInt64 = 0
    var cloudSHA = Data()
    var localSHA = Data()
    var baselineScope: String? = nil

    var id: String { path }
    /// Baseline key: one spelling per file.
    var key: String { baselineScope.map { "\($0):\(path.lowercased())" } ?? path.lowercased() }
    /// The file name without its folders, for display.
    var name: String { path.split(separator: "/").last.map(String.init) ?? path }
}

/// How one app's cloud and local save files compare.
struct SteamCloudAudit: Equatable, Sendable {
    var changeNumber: UInt64 = 0
    var cloudFiles = 0
    var entries: [SteamCloudEntry] = []
    /// Cloud paths under a root this prefix has no folder for.
    var unmapped: [String] = []

    func count(_ kind: SteamCloudEntry.Kind) -> Int { entries.reduce(0) { $0 + ($1.kind == kind ? 1 : 0) } }
    func paths(_ kind: SteamCloudEntry.Kind) -> [String] { entries.filter { $0.kind == kind }.map(\.path) }

    static func sha1(of url: URL) -> Data? {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return nil }
        defer { try? handle.close() }
        var hasher = Insecure.SHA1()
        // madeira-bcd (build 623; upstream Madeira #472 by Jelly-RayTian): a read error is no checksum. The loop used to
        // stop at a failed read as at the end of the file and return the digest of the part read so far.
        do {
            while let chunk = try handle.read(upToCount: 1 << 20), !chunk.isEmpty {
                hasher.update(data: chunk)
            }
        } catch {
            return nil  // A partial digest is not a checksum of this save.
        }
        return Data(hasher.finalize())
    }

    private static func attributes(_ url: URL) -> (size: UInt64, time: UInt64)? {
        guard let values = try? url.resourceValues(forKeys: [.fileSizeKey, .contentModificationDateKey, .isRegularFileKey]),
              values.isRegularFile == true else { return nil }
        return (UInt64(max(0, values.fileSize ?? 0)), UInt64(max(0, values.contentModificationDate?.timeIntervalSince1970 ?? 0)))
    }

    /// One spelling per file, whatever route led to it and whatever its case.
    private static func key(_ url: URL) -> String { url.resolvingSymlinksInPath().path.lowercased() }

    /// Compares the listing with the prefix. Reads files; changes nothing.
    static func run(listing: SteamCloudListing, saveFiles: [SteamAppInfo.SaveFile], paths: SteamCloudPaths) throws -> SteamCloudAudit {
        _ = try paths.validateInstallURL(paths.installFolder)
        var audit = SteamCloudAudit()
        audit.changeNumber = listing.changeNumber
        var known = Set<String>()   // local paths the cloud lists
        for file in listing.files where file.persistState == 0 {
            audit.cloudFiles += 1
            guard let place = paths.location(cloudPath: file.path) else { audit.unmapped.append(file.path); continue }
            let url = try paths.resolve(base: place.base, parts: place.parts)
            known.insert(key(url))
            var entry = SteamCloudEntry(path: file.path, kind: .cloudOnly, cloudSize: file.size, cloudTime: file.timestamp, cloudSHA: file.sha,
                                        baselineScope: paths.baselineScope(for: place.base))
            if let local = attributes(url) {
                entry.localSize = local.size; entry.localTime = local.time
                entry.localSHA = sha1(of: url) ?? Data()
                entry.kind = (local.size == file.size && entry.localSHA == file.sha) ? .same : .differ
            }
            audit.entries.append(entry)
        }
        // Local files the game's save patterns cover that the cloud does not list.
        var folders: [(label: String, url: URL, pattern: String, recursive: Bool, baselineScope: String?)] = []
        for save in saveFiles where save.platforms.isEmpty || save.platforms.contains("windows") {
            guard let place = paths.location(cloudPath: "%\(save.root)%" + (save.path.isEmpty ? "x" : save.path + "/x")) else { continue }
            let folder = try paths.resolve(base: place.base, parts: Array(place.parts.dropLast()))
            // A Windows override moves the folder: its cloud name is not this one, so
            // files found there are not offered for upload.
            if paths.overrides.contains(where: { $0.root.caseInsensitiveCompare(save.root) == .orderedSame
                                                 && $0.os.caseInsensitiveCompare("Windows") == .orderedSame }) { continue }
            // The cloud name has the account IDs filled in ({64BitSteamID} and
            // {Steam3AccountID}), as the device folder does: Steam does not commit
            // an upload named with the placeholder itself.
            let folderPath = save.path.isEmpty ? "" : (paths.components(save.path)?.joined(separator: "/") ?? save.path) + "/"
            let label = "%\(SteamCloudPaths.canonical(root: save.root))%" + folderPath
            folders.append((label, folder, save.pattern.isEmpty ? "*" : save.pattern, save.recursive, paths.baselineScope(for: place.base)))
        }
        folders.append(("", paths.remoteFolder, "*", true, nil))
        var seen = Set<String>()
        for folder in folders {
            let options: FileManager.DirectoryEnumerationOptions = folder.recursive ? [] : [.skipsSubdirectoryDescendants]
            guard let walk = FileManager.default.enumerator(at: folder.url, includingPropertiesForKeys: [.isRegularFileKey],
                                                            options: options) else { continue }
            let base = folder.url.resolvingSymlinksInPath().path
            var visited = 0
            for case let url as URL in walk {
                visited += 1
                if visited > 5_000 { break }
                _ = try paths.validateInstallURL(url)
                guard fnmatch(folder.pattern, url.lastPathComponent, FNM_CASEFOLD) == 0, let local = attributes(url) else { continue }
                let fileKey = key(url)
                guard !known.contains(fileKey), seen.insert(fileKey).inserted else { continue }
                // Both resolved: the enumerator may spell the same folder differently (/private/var).
                let relative = url.resolvingSymlinksInPath().path.dropFirst(base.count).drop { $0 == "/" }
                audit.entries.append(SteamCloudEntry(path: folder.label + String(relative), kind: .localOnly,
                                                     localSize: local.size, localTime: local.time,
                                                     localSHA: sha1(of: url) ?? Data(), baselineScope: folder.baselineScope))
            }
        }
        return audit
    }

    /// Where saves the cloud lists, and this prefix lacks, might really be: the
    /// first file of that name, or folder named like the saves' folder, under
    /// any user folder, as a path relative to `users` with the user folder's
    /// name left out. Diagnostic for a game that keeps its saves somewhere Steam
    /// does not say.
    static func findElsewhere(cloudPath: String, drive: URL) -> String? {
        let parts = SteamCloudPaths.split(cloudPath).rest.split(separator: "/").map(String.init)
        guard let name = parts.last else { return nil }
        let folderName = parts.count >= 2 ? parts[parts.count - 2] : nil
        let users = drive.appendingPathComponent("users", isDirectory: true)
        let userNames = ((try? FileManager.default.contentsOfDirectory(atPath: users.path)) ?? []).sorted()
        for (index, user) in userNames.enumerated() {
            let root = users.appendingPathComponent(user, isDirectory: true)
            guard let walk = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil) else { continue }
            let base = root.resolvingSymlinksInPath().path
            var visited = 0
            for case let url as URL in walk {
                visited += 1
                if visited > 60_000 { break }
                if walk.level > 8 { walk.skipDescendants(); continue }
                let last = url.lastPathComponent
                // Browser caches and the like: large, and never where a game saves.
                if last == "htmlcache" || last == "Temp" || last == "INetCache" { walk.skipDescendants(); continue }
                if last.caseInsensitiveCompare(name) == .orderedSame
                    || (folderName.map { last.caseInsensitiveCompare($0) == .orderedSame } ?? false) {
                    let relative = url.resolvingSymlinksInPath().path.dropFirst(base.count).drop { $0 == "/" }
                    return "<user \(index)>/" + String(relative)
                }
            }
        }
        return nil
    }

    var summary: String {
        "cloud-change=\(changeNumber) cloud-files=\(cloudFiles) same=\(count(.same)) differ=\(count(.differ)) " +
        "missing-local=\(count(.cloudOnly)) local-only=\(count(.localOnly)) unmapped=\(unmapped.count)"
    }
}

// MARK: - Download

/// Where Steam says a cloud file can be fetched (Cloud.ClientFileDownload).
struct SteamCloudDownloadInfo: Sendable {
    var fileSize: UInt64 = 0      // bytes on the wire
    var rawSize: UInt64 = 0       // bytes of the file itself
    var host = ""
    var path = ""
    var https = true
    var headers: [(name: String, value: String)] = []
    var encrypted = false

    /// CCloud_ClientFileDownload_Response: file_size = 2, raw_file_size = 3,
    /// url_host = 7, url_path = 8, use_https = 9, request_headers = 10
    /// { name = 1, value = 2 }, encrypted = 11.
    static func parse(_ data: Data) throws -> SteamCloudDownloadInfo {
        var decoder = ProtobufDecoder(data)
        var info = SteamCloudDownloadInfo()
        while let tag = try decoder.readTag() {
            switch (tag.fieldNumber, tag.wireType) {
            case (2, .varint): info.fileSize = try decoder.readVarint()
            case (3, .varint): info.rawSize = try decoder.readVarint()
            case (7, .lengthDelimited): info.host = try decoder.readString()
            case (8, .lengthDelimited): info.path = try decoder.readString()
            case (9, .varint): info.https = try decoder.readVarint() != 0
            case (11, .varint): info.encrypted = try decoder.readVarint() != 0
            case (10, .lengthDelimited):
                var sub = ProtobufDecoder(try decoder.readBytes())
                var name = "", value = ""
                while let field = try sub.readTag() {
                    switch (field.fieldNumber, field.wireType) {
                    case (1, .lengthDelimited): name = try sub.readString()
                    case (2, .lengthDelimited): value = try sub.readString()
                    default: try sub.skip(wireType: field.wireType)
                    }
                }
                if !name.isEmpty, info.headers.count < 32 { info.headers.append((name, value)) }
            default: try decoder.skip(wireType: tag.wireType)
            }
        }
        return info
    }

    var url: URL? {
        guard !host.isEmpty, !host.contains("/"), !host.contains("@") else { return nil }
        // Saves and request headers always go over TLS, whatever use_https says.
        return URL(string: "https://" + host + (path.hasPrefix("/") ? path : "/" + path))
    }
}

enum SteamCloudTransfer {
    /// Saves are small; anything larger than this is refused.
    static let maxFileBytes = 256 << 20

    private static let http: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 60
        config.urlCache = nil
        return URLSession(configuration: config)
    }()

    /// The first entry of a ZIP archive (Steam sends a compressed cloud file
    /// as a one-entry archive): stored or deflated. Sizes come from the
    /// central directory, which is always filled in.
    static func unzipFirstEntry(_ data: Data, rawSize: Int) -> Data? {
        let bytes = [UInt8](data)
        func u16(_ at: Int) -> Int { Int(bytes[at]) | Int(bytes[at + 1]) << 8 }
        func u32(_ at: Int) -> Int { u16(at) | u16(at + 2) << 16 }
        guard bytes.count >= 30, u32(0) == 0x04034b50, rawSize >= 0, rawSize <= maxFileBytes else { return nil }
        let method = u16(8)
        let start = 30 + u16(26) + u16(28)
        var packed = u32(18)
        if packed == 0 {   // sizes deferred to the central directory
            var at = bytes.count - 46
            var found = false
            while at >= start {
                if u32(at) == 0x02014b50 { packed = u32(at + 20); found = true; break }
                at -= 1
            }
            guard found else { return nil }
        }
        guard start <= bytes.count, packed >= 0, start + packed <= bytes.count else { return nil }
        let payload = Array(bytes[start..<(start + packed)])
        if method == 0 { return payload.count == rawSize ? Data(payload) : nil }
        guard method == 8, rawSize > 0 else { return rawSize == 0 && method == 8 ? Data() : nil }
        let capacity = rawSize + 64
        var output = [UInt8](repeating: 0, count: capacity)
        let written = compression_decode_buffer(&output, capacity, payload, payload.count, nil, COMPRESSION_ZLIB)
        return written == rawSize ? Data(output[0..<rawSize]) : nil
    }

    /// Fetches one cloud file's bytes and checks them against the SHA-1 the
    /// cloud's own list gives. Throws rather than return anything unverified.
    static func fetch(_ info: SteamCloudDownloadInfo, expectedSHA: Data) async throws -> Data {
        guard !info.encrypted else { throw SteamFileError.invalid("BCD can't read encrypted Steam Cloud files.") }
        guard let url = info.url, info.fileSize <= UInt64(maxFileBytes), info.rawSize <= UInt64(maxFileBytes) else {
            throw SteamFileError.invalid("Steam didn't give a usable download link for this Steam Cloud file.")
        }
        var request = URLRequest(url: url)
        for header in info.headers { request.setValue(header.value, forHTTPHeaderField: header.name) }
        func get() async throws -> Data {
            let (body, response) = try await http.data(for: request)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else {
                throw SteamFileError.invalid("Steam Cloud returned an error (HTTP \((response as? HTTPURLResponse)?.statusCode ?? 0)).")
            }
            return body
        }
        var body = try await get()
        var outcome = checked(body, info: info, expectedSHA: expectedSHA)
        // madeira-bcd (Porthole 1.3.1, 6d4d1aa): a link that was cut short (fewer bytes than Steam said it serves) is fetched once more
        // before the file is given up on.
        if case .failure = outcome, info.fileSize > 0, body.count != Int(info.fileSize) {
            body = try await get()
            outcome = checked(body, info: info, expectedSHA: expectedSHA)
        }
        return try outcome.get()
    }

    /// madeira-bcd (Porthole 1.3.1): what arrived when a cloud file does not check out, for the log (the player sees `userText`).
    struct FetchError: LocalizedError {
        let kind: String
        let detail: String
        let userText: String
        var errorDescription: String? { userText }
    }

    /// The file's bytes, checked against Steam's SHA-1. As before: the bytes as served, or the zip's first entry when Steam says the
    /// served form differs from the file. Only when that fails (madeira-bcd, Porthole 1.3.1): the other ways Steam may have packed it
    /// (a zlib stream, gzip, bare deflate), each kept only if its SHA-1 is the one Steam listed.
    static func checked(_ body: Data, info: SteamCloudDownloadInfo, expectedSHA: Data) -> Result<Data, Error> {
        func ok(_ d: Data) -> Bool { Data(Insecure.SHA1.hash(data: d)) == expectedSHA }
        let rawSize = Int(info.rawSize)
        var unpackFailed = false
        if info.fileSize != info.rawSize || (body.count != rawSize && body.starts(with: [0x50, 0x4b, 0x03, 0x04])) {
            if let unpacked = unzipFirstEntry(body, rawSize: rawSize) {
                if ok(unpacked) { return .success(unpacked) }
            } else { unpackFailed = true }
        } else if ok(body) { return .success(body) }
        for candidate in otherPackings(body, rawSize: rawSize) {
            if let data = candidate(), ok(data) { return .success(data) }
        }
        let head = body.prefix(8).map { String(format: "%02x", $0) }.joined()
        let detail = "served=\(body.count) head=\(head.isEmpty ? "-" : head) steam-served=\(info.fileSize) raw=\(info.rawSize)"
        return .failure(unpackFailed
            ? FetchError(kind: "decompress", detail: detail, userText: "A file from Steam Cloud couldn't be decompressed.")
            : FetchError(kind: "checksum", detail: detail, userText: "A file from Steam Cloud failed its integrity check."))
    }

    /// zlib (78 xx, header and Adler-32 around a deflate stream), gzip (1f 8b 08 and its header) and bare deflate, each decoded into
    /// exactly `rawSize` bytes (at most maxFileBytes).
    private static func otherPackings(_ body: Data, rawSize: Int) -> [() -> Data?] {
        guard rawSize > 0, rawSize <= maxFileBytes, body.count >= 2 else { return [] }
        let b = [UInt8](body.prefix(10))
        var list: [() -> Data?] = []
        if b[0] & 0x0F == 8, b[0] >> 4 <= 7, (UInt16(b[0]) << 8 | UInt16(b[1])) % 31 == 0, body.count > 6 {
            list.append { inflate(body.dropFirst(2).dropLast(4), rawSize: rawSize) }
            list.append { inflate(body.dropFirst(2), rawSize: rawSize) }
        }
        if b.count >= 10, b[0] == 0x1f, b[1] == 0x8b, b[2] == 8 {
            list.append {
                let all = [UInt8](body), flags = all[3]
                var at = 10
                if flags & 4 != 0, all.count >= at + 2 { at += 2 + (Int(all[at]) | Int(all[at + 1]) << 8) }   // FEXTRA
                if flags & 8 != 0 { while at < all.count, all[at] != 0 { at += 1 }; at += 1 }             // FNAME
                if flags & 16 != 0 { while at < all.count, all[at] != 0 { at += 1 }; at += 1 }            // FCOMMENT
                if flags & 2 != 0 { at += 2 }                                                            // FHCRC
                return at < all.count ? inflate(Data(all[at...]), rawSize: rawSize) : nil
            }
        }
        list.append { inflate(body, rawSize: rawSize) }
        return list
    }

    /// A raw deflate stream (Compression's ZLIB is RFC 1951) decoded into exactly `rawSize` bytes, or nil.
    private static func inflate(_ data: Data, rawSize: Int) -> Data? {
        guard !data.isEmpty else { return nil }
        var out = Data(count: rawSize)
        let written = out.withUnsafeMutableBytes { dst -> Int in
            data.withUnsafeBytes { src -> Int in
                guard let d = dst.bindMemory(to: UInt8.self).baseAddress, let s = src.bindMemory(to: UInt8.self).baseAddress else { return 0 }
                return compression_decode_buffer(d, rawSize, s, data.count, nil, COMPRESSION_ZLIB)
            }
        }
        return written == rawSize ? out : nil
    }

    /// Puts downloaded bytes in place. An existing file is first copied under
    /// `backup` (same relative path); the new file replaces it atomically and
    /// takes the cloud's modification time.
    static func place(_ file: Data, at url: URL, backupTo backup: URL, relative: [String], time: UInt64) throws {
        let manager = FileManager.default
        if manager.fileExists(atPath: url.path) {
            var target = backup
            for part in relative { target.appendPathComponent(part) }
            try manager.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            if manager.fileExists(atPath: target.path) { try manager.removeItem(at: target) }
            try manager.copyItem(at: url, to: target)
        }
        try manager.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try file.write(to: url, options: .atomic)
        if time > 0 {
            try? manager.setAttributes([.modificationDate: Date(timeIntervalSince1970: TimeInterval(time))], ofItemAtPath: url.path)
        }
    }
}

// MARK: - Valve's client's file list

/// madeira-bcd: userdata/<account>/<app>/remotecache.vdf, the list of an
/// app's Steam Cloud API files that Valve's client in a Madeira Dock session
/// answers ISteamRemoteStorage from. That client syncs an app only at its
/// "init" (the launch download never runs: Madeira starts the game itself), and
/// an init with no list deletes the file and leaves the list empty. So the
/// files Madeira downloaded into `remote` were invisible to the game: Slay the
/// Spire 2 saw no saves, started a new profile and wrote it over the
/// downloaded progress.save, which the next sync then uploaded as a change
/// made on this device (cloud_log.txt: only "Starting sync (init,)" for the
/// app; remotecache.vdf: ChangeNumber 0 and the two files the game wrote).
///
/// After each comparison, while no session runs, the list is rewritten from
/// what is on the device: a file identical to the cloud's is listed as synced
/// (syncstate 1) at the cloud's change number; a file that differs or that only
/// the device has keeps the client's entry, or gets the one the client gives a
/// file the game wrote (syncstate 3); a file only the cloud has is left out.
/// Entries for files not under `remote` (AutoCloud roots) are kept as they are.
/// Foundation only.
enum SteamRemoteCache {
    typealias Fields = [(key: String, value: String)]

    struct List: Equatable {
        var appID = ""
        var header: Fields = []
        var files: [(name: String, fields: Fields)] = []

        static func == (a: List, b: List) -> Bool {
            func same(_ x: Fields, _ y: Fields) -> Bool { x.elementsEqual(y) { $0.key == $1.key && $0.value == $1.value } }
            return a.appID == b.appID && same(a.header, b.header)
                && a.files.elementsEqual(b.files) { $0.name == $1.name && same($0.fields, $1.fields) }
        }
    }

    private enum Token: Equatable { case text(String), open, close }

    private static func tokens(_ text: String) -> [Token] {
        var out: [Token] = []
        var chars = Array(text)[...]
        while let char = chars.popFirst() {
            switch char {
            case "{": out.append(.open)
            case "}": out.append(.close)
            case "\"":
                var value = ""
                while let c = chars.popFirst(), c != "\"" {
                    if c == "\\", let next = chars.popFirst() { value.append(next) } else { value.append(c) }
                }
                out.append(.text(value))
            default: continue
            }
        }
        return out
    }

    /// The flat two-level layout the client writes: "app" { "Key" "value" ... "file" { "key" "value" ... } }.
    static func parse(_ text: String) -> List? {
        var t = tokens(text)[...]
        guard case .text(let app)? = t.popFirst(), t.popFirst() == .open else { return nil }
        var list = List(appID: app)
        while let token = t.popFirst() {
            guard case .text(let key) = token else { return token == .close ? list : nil }
            switch t.popFirst() {
            case .text(let value)?: list.header.append((key, value))
            case .open?:
                var fields: Fields = []
                while let inner = t.popFirst(), inner != .close {
                    guard case .text(let k) = inner, case .text(let v)? = t.popFirst() else { return nil }
                    fields.append((k, v))
                }
                list.files.append((key, fields))
            default: return nil
            }
        }
        return nil   // no closing brace
    }

    static func format(_ list: List) -> String {
        func quoted(_ s: String) -> String { "\"" + s.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\"" }
        var out = quoted(list.appID) + "\n{\n"
        for field in list.header { out += "\t" + quoted(field.key) + "\t\t" + quoted(field.value) + "\n" }
        for file in list.files {
            out += "\t" + quoted(file.name) + "\n\t{\n"
            for field in file.fields { out += "\t\t" + quoted(field.key) + "\t\t" + quoted(field.value) + "\n" }
            out += "\t}\n"
        }
        return out + "}\n"
    }

    /// madeira-bcd (round 714, D1-S1): what the client's list says about the comparison's `remote` files (Cloud API saves; no %Root%):
    /// `device` files the device holds (identical, differing or device-only), `listed` of them named in the list (any case), `missing`
    /// identical files the list does not name. A missing one is a save the account has that the game cannot see in a Dock session.
    static func census(audit: SteamCloudAudit, paths: SteamCloudPaths) -> (listed: Int, device: Int, missing: Int) {
        let url = paths.remoteFolder.deletingLastPathComponent().appendingPathComponent("remotecache.vdf")
        let names = Set(((try? String(contentsOf: url, encoding: .utf8)).flatMap(parse)?.files ?? []).map { $0.name.lowercased() })
        let remote = audit.entries.filter { SteamCloudPaths.split($0.path).root == nil && $0.kind != .cloudOnly }
        let listed = remote.filter { names.contains($0.path.lowercased()) }.count
        let missing = remote.filter { $0.kind == .same && !names.contains($0.path.lowercased()) }.count
        return (listed, remote.count, missing)
    }

    /// True when a file identical on both sides is missing from the client's list: the default (`when-missing`) rewrites only then.
    static func listMisses(audit: SteamCloudAudit, paths: SteamCloudPaths) -> Bool { census(audit: audit, paths: paths).missing > 0 }

    /// Rewrites the app's list from a comparison. Returns the counts written,
    /// or nil when there is nothing to write (no `remote` files, or no change).
    static func write(appID: Int, audit: SteamCloudAudit, paths: SteamCloudPaths) -> (synced: Int, local: Int, dropped: Int)? {
        let url = paths.remoteFolder.deletingLastPathComponent().appendingPathComponent("remotecache.vdf")
        let remote = audit.entries.filter { SteamCloudPaths.split($0.path).root == nil }
        let existing = (try? String(contentsOf: url, encoding: .utf8)).flatMap(parse)
        guard !remote.isEmpty || existing != nil else { return nil }
        var list = existing ?? List()
        list.appID = String(appID)
        func setHeader(_ key: String, _ value: String) {
            if let at = list.header.firstIndex(where: { $0.key == key }) { list.header[at].value = value } else { list.header.append((key, value)) }
        }
        setHeader("ChangeNumber", String(audit.changeNumber))
        if !list.header.contains(where: { $0.key == "OSType" }) { setHeader("OSType", "0") }
        func at(_ name: String) -> Int? { list.files.firstIndex { $0.name.caseInsensitiveCompare(name) == .orderedSame } }
        func isRemote(_ fields: Fields) -> Bool { (fields.first { $0.key == "root" }?.value ?? "0") == "0" }
        var synced = 0, local = 0, dropped = 0
        for entry in remote {
            let index = at(entry.path)
            if let index, !isRemote(list.files[index].fields) { continue }
            switch entry.kind {
            case .same:
                let fields: Fields = [("root", "0"), ("size", String(entry.localSize)), ("localtime", String(entry.localTime)),
                                      ("time", String(entry.cloudTime)), ("remotetime", String(entry.cloudTime)),
                                      ("sha", SteamCloudPlan.hex(entry.localSHA)), ("syncstate", "1"),
                                      ("persiststate", "0"), ("platformstosync2", "-1")]
                if let index { list.files[index] = (list.files[index].name, fields) } else { list.files.append((entry.path, fields)) }
                synced += 1
            case .differ, .localOnly:
                if index == nil {
                    list.files.append((entry.path, [("root", "0"), ("size", String(entry.localSize)), ("localtime", String(entry.localTime)),
                                                    ("time", String(entry.localTime)), ("remotetime", "0"),
                                                    ("sha", SteamCloudPlan.hex(entry.localSHA)), ("syncstate", "3"),
                                                    ("persiststate", "0"), ("platformstosync2", "-1")]))
                }
                local += 1
            case .cloudOnly:
                if let index { list.files.remove(at: index); dropped += 1 }
            }
        }
        guard list != existing else { return nil }
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(format(list).utf8).write(to: url, options: .atomic)
        } catch { return nil }
        return (synced, local, dropped)
    }
}

// MARK: - What to do with a comparison

/// Decides, from a comparison and the record of what was last in sync, which
/// files changed on one side only (and can be copied without asking) and
/// which need the user's choice. Foundation only.
struct SteamCloudPlan: Equatable, Sendable {
    var download: [SteamCloudEntry] = []
    var upload: [SteamCloudEntry] = []
    /// Differ, and either both sides changed since the last sync or there is
    /// no record of one.
    var conflicts: [SteamCloudEntry] = []
    /// New record entries: SHA-1 of the files identical on both sides now, and
    /// the marks below.
    var settled: [String: String] = [:]

    static func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }

    /// Record marks besides a SHA-1. `missing:<sha>`: a save synced here at
    /// <sha> is gone from this device while the cloud still has it, and no
    /// choice was made yet. `deleted:<sha>`: the user chose to leave it gone
    /// while the cloud held <sha>.
    static let missingMark = "missing:", deletedMark = "deleted:"

    /// `baseline`: SHA-1 (hex) of each file when it was last the same on both
    /// sides, or a mark, by `SteamCloudEntry.key`.
    static func make(audit: SteamCloudAudit, baseline: [String: String]) -> SteamCloudPlan {
        var plan = SteamCloudPlan()
        for entry in audit.entries {
            let known = baseline[entry.key]
            let marked = known.map { $0.hasPrefix(missingMark) || $0.hasPrefix(deletedMark) } ?? false
            switch entry.kind {
            case .same:
                plan.settled[entry.key] = hex(entry.cloudSHA)
            case .differ:
                // madeira-bcd (build 623; upstream #472): without a complete local checksum neither side can be chosen
                // automatically (an unreadable save with an unchanged cloud copy was planned as an upload).
                guard !entry.localSHA.isEmpty else { plan.conflicts.append(entry); continue }
                // A save that was missing here and is back is a new file, not a
                // change of the synced one: never copied over the cloud's unasked.
                let cloud = hex(entry.cloudSHA), local = hex(entry.localSHA)
                if let known, !marked, known == cloud, known != local { plan.upload.append(entry) }
                else if let known, !marked, known == local, known != cloud { plan.download.append(entry) }
                else { plan.conflicts.append(entry) }
            case .cloudOnly:
                let cloud = hex(entry.cloudSHA)
                if known == nil {
                    plan.download.append(entry)          // new in the cloud
                } else if known == deletedMark + cloud {
                    break                                // left gone, by the user's choice
                } else if known?.hasPrefix(deletedMark) == true {
                    plan.download.append(entry)          // changed in the cloud since: nothing here to lose
                } else {
                    // Synced here once and gone now: lost with the prefix or deleted
                    // by the game. The user chooses; until then the mark keeps a new
                    // save of that name from going up over the cloud's copy.
                    plan.conflicts.append(entry)
                    if !marked { plan.settled[entry.key] = missingMark + (known ?? "") }
                }
            case .localOnly:
                // New on this device. A file the cloud once had and no longer has was
                // deleted elsewhere: it is not sent back.
                if known == nil, !entry.localSHA.isEmpty { plan.upload.append(entry) }
            }
        }
        return plan
    }
}

// MARK: - Upload

/// One HTTP request of a file upload (ClientCloudFileUploadBlockDetails).
struct SteamCloudUploadBlock: Sendable {
    var host = ""
    var path = ""
    var https = true
    var method: Int32 = 0
    var headers: [(name: String, value: String)] = []
    var offset: UInt64 = 0
    var length: UInt64 = 0
    var explicitBody = Data()

    /// CCloud_ClientBeginFileUpload_Response: encrypt_file = 1, block_requests = 2
    /// { url_host = 1, url_path = 2, use_https = 3, http_method = 4,
    /// request_headers = 5 { name = 1, value = 2 }, block_offset = 6,
    /// block_length = 7, explicit_body_data = 8 }.
    static func parse(_ data: Data) throws -> (encrypt: Bool, blocks: [SteamCloudUploadBlock]) {
        var decoder = ProtobufDecoder(data)
        var encrypt = false
        var blocks: [SteamCloudUploadBlock] = []
        while let tag = try decoder.readTag() {
            switch (tag.fieldNumber, tag.wireType) {
            case (1, .varint): encrypt = try decoder.readVarint() != 0
            case (2, .lengthDelimited):
                var sub = ProtobufDecoder(try decoder.readBytes())
                var block = SteamCloudUploadBlock()
                while let field = try sub.readTag() {
                    switch (field.fieldNumber, field.wireType) {
                    case (1, .lengthDelimited): block.host = try sub.readString()
                    case (2, .lengthDelimited): block.path = try sub.readString()
                    case (3, .varint): block.https = try sub.readVarint() != 0
                    case (4, .varint): block.method = Int32(truncatingIfNeeded: try sub.readVarint())
                    case (6, .varint): block.offset = try sub.readVarint()
                    case (7, .varint): block.length = try sub.readVarint()
                    case (8, .lengthDelimited): block.explicitBody = try sub.readBytes()
                    case (5, .lengthDelimited):
                        var header = ProtobufDecoder(try sub.readBytes())
                        var name = "", value = ""
                        while let part = try header.readTag() {
                            switch (part.fieldNumber, part.wireType) {
                            case (1, .lengthDelimited): name = try header.readString()
                            case (2, .lengthDelimited): value = try header.readString()
                            default: try header.skip(wireType: part.wireType)
                            }
                        }
                        if !name.isEmpty, block.headers.count < 32 { block.headers.append((name, value)) }
                    default: try sub.skip(wireType: field.wireType)
                    }
                }
                blocks.append(block)
                if blocks.count > 4096 { throw SteamFileError.invalid("Steam split the upload into more parts than BCD allows.") }
            default: try decoder.skip(wireType: tag.wireType)
            }
        }
        return (encrypt, blocks)
    }

    var url: URL? {
        guard !host.isEmpty, !host.contains("/"), !host.contains("@") else { return nil }
        // Saves and request headers always go over TLS, whatever use_https says.
        return URL(string: "https://" + host + (path.hasPrefix("/") ? path : "/" + path))
    }
}

extension SteamCloudTransfer {
    /// madeira-bcd: the bytes of a file of `fileCount` bytes that one upload block asks for, or nil when the block lies outside the file.
    /// offset and length come from Steam: a sum past 2^64 or a length past Int.max stopped the app before; both lie outside the file.
    static func blockRange(offset: UInt64, length: UInt64, fileCount: Int) -> Range<Int>? {
        let (stop, overflow) = offset.addingReportingOverflow(length)
        guard !overflow, length <= UInt64(fileCount) else { return nil }
        let start = Int(min(offset, UInt64(fileCount)))
        let end = Int(min(stop, UInt64(fileCount)))
        guard end - start == Int(length) else { return nil }
        return start..<end
    }

    /// Sends the parts of one file where Steam asked for them. k_EHTTPMethodPOST
    /// is 3; Steam's storage otherwise takes PUT. Returns each part's HTTP status.
    @discardableResult
    static func send(_ file: Data, blocks: [SteamCloudUploadBlock]) async throws -> [Int] {
        var statuses: [Int] = []
        for block in blocks {
            guard let url = block.url else { throw SteamFileError.invalid("Steam gave no usable address for an upload.") }
            var body = block.explicitBody
            if body.isEmpty {
                guard let range = blockRange(offset: block.offset, length: block.length, fileCount: file.count) else {
                    throw SteamFileError.invalid("Steam asked for a part outside the file.")
                }
                body = file.subdata(in: range)
            }
            var request = URLRequest(url: url)
            request.httpMethod = block.method == 3 ? "POST" : "PUT"
            for header in block.headers { request.setValue(header.value, forHTTPHeaderField: header.name) }
            let (_, response) = try await uploadSession.upload(for: request, from: body)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            statuses.append(status)
            guard (200..<300).contains(status) else { throw SteamFileError.invalid("Steam Cloud upload failed (HTTP \(status)).") }
        }
        return statuses
    }

    private static let uploadSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 120
        config.urlCache = nil
        return URLSession(configuration: config)
    }()
}

// MARK: - State the interface shows

/// One game's Steam Cloud state, as its Game details page shows it.
struct SteamCloudState: Equatable, Sendable {
    enum Phase: Equatable, Sendable {
        case checking, ready, failed(String)
        case downloading(done: Int, of: Int), uploading(done: Int, of: Int)
    }
    /// What the last comparison leaves to the user.
    var conflicts: [SteamCloudEntry] = []
    /// madeira-bcd: what the last comparison's plan would move without asking: up to the cloud, and down to this device. For the
    /// game's page, which lists them before anything moves; a sync works from its own fresh plan, not from these.
    var pendingUp: [SteamCloudEntry] = []
    var pendingDown: [SteamCloudEntry] = []
    var phase: Phase = .checking
    var checkID: UUID?
    var audit = SteamCloudAudit()
    var checked: Date?
    /// The last download: how many files arrived, and how many replaced files were backed up.
    var lastDownload: (files: Int, backedUp: Int)?
    /// How many files the last upload sent.
    var lastUpload: Int?
    /// Why the last download or upload stopped, shown on the game's page.
    var problem: String?

    mutating func retryFailedCheck() {
        guard case .failed = phase else { return }
        phase = .ready
        checked = nil // cloudHold treats this as stale and requires a fresh audit.
        problem = nil
    }

    static func == (a: SteamCloudState, b: SteamCloudState) -> Bool {
        a.phase == b.phase && a.audit == b.audit && a.checked == b.checked && a.conflicts == b.conflicts
            && a.lastUpload == b.lastUpload && a.problem == b.problem
            && a.lastDownload?.files == b.lastDownload?.files && a.lastDownload?.backedUp == b.lastDownload?.backedUp
    }
}
