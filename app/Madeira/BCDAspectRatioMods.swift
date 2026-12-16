// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

// Pure-Foundation catalog, INI resolution rewriter, WINEDLLOVERRIDES merger, and UI model for
// optional per-game aspect ratio mods (catalog metadata from TLin-Y/SteamAnyAspectRatioMods, MIT).
// Built into both the real app and the simulator preview app; no engine or UIKit imports.

struct BCDAspectRatioFailure: LocalizedError, Equatable {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

// MARK: - Catalog Schema (v3)

struct BCDAspectRatioSupportLink: Codable, Equatable, Hashable, Sendable {
    let label: String
    let url: String
}

struct BCDAspectRatioCredit: Codable, Equatable, Hashable, Sendable {
    let name: String
    let url: String?
    let support: [BCDAspectRatioSupportLink]?

    var displayLinks: [BCDAspectRatioSupportLink] {
        var out: [BCDAspectRatioSupportLink] = []
        if let url, !url.isEmpty {
            out.append(BCDAspectRatioSupportLink(label: name, url: url))
        }
        if let support {
            for link in support where !link.url.isEmpty && !out.contains(where: { $0.url == link.url }) {
                out.append(link)
            }
        }
        return out
    }
}

struct BCDAspectRatioBackupEntry: Codable, Equatable, Hashable, Sendable {
    let target: String
    let backup: String
}

struct BCDAspectRatioLauncherReplacement: Codable, Equatable, Hashable, Sendable {
    let source: String
    let target: String
    let backup: String
}

struct BCDAspectRatioSourceSpec: Codable, Equatable, Hashable, Sendable {
    let kind: String
    let path: String?
    let sha256: String?
    let destination: String?
    let archiveRoot: String?
    let fileHashes: [String: String]?
    let page: String?

    enum CodingKeys: String, CodingKey {
        case kind, path, sha256, destination, page
        case archiveRoot = "archive_root"
        case fileHashes = "file_hashes"
    }
}

struct BCDAspectRatioIniResolutionEntry: Codable, Equatable, Hashable, Sendable {
    let section: String
    let width: String
    let height: String
    let kind: String
}

struct BCDAspectRatioIniStringEntry: Codable, Equatable, Hashable, Sendable {
    let section: String
    let key: String
    let replaceAuto: Bool?

    enum CodingKeys: String, CodingKey {
        case section, key
        case replaceAuto = "replace_auto"
    }
}

enum BCDAspectRatioIniRuleKind: String, Equatable, Sendable {
    case pixels
    case ratio
    case pixelsString
    case pixelsStringAuto
}

struct BCDAspectRatioIniRule: Equatable, Sendable {
    let section: String
    let widthKey: String
    let heightKey: String
    let kind: BCDAspectRatioIniRuleKind
}

struct BCDAspectRatioModEntry: Codable, Equatable, Sendable {
    let id: String
    let name: String
    let steamAppId: String
    let installDir: String
    let executable: String
    let executableAlternatives: [String]?
    let source: BCDAspectRatioSourceSpec
    let files: [String]
    let backups: [BCDAspectRatioBackupEntry]?
    let backupFile: String?
    let iniFile: String?
    let iniResolution: [BCDAspectRatioIniResolutionEntry]?
    let iniResolutionStrings: [BCDAspectRatioIniStringEntry]?
    let wineDllOverrides: [String]
    let credits: [BCDAspectRatioCredit]?
    let displayTags: [String]?
    let offlineOnly: Bool?
    let launcherReplacement: BCDAspectRatioLauncherReplacement?
    let mirrorDestinations: [String]?
    let manual: Bool?

    enum CodingKeys: String, CodingKey {
        case id, name, executable, source, files, backups, credits, manual
        case steamAppId = "steam_app_id"
        case installDir = "install_dir"
        case executableAlternatives = "executable_alternatives"
        case backupFile = "backup_file"
        case iniFile = "ini_file"
        case iniResolution = "ini_resolution"
        case iniResolutionStrings = "ini_resolution_strings"
        case wineDllOverrides = "wine_dll_overrides"
        case displayTags = "display_tags"
        case offlineOnly = "offline_only"
        case launcherReplacement = "launcher_replacement"
        case mirrorDestinations = "mirror_destinations"
    }

    var numericAppID: Int? {
        guard let value = Int(steamAppId), value > 0 else { return nil }
        return value
    }

    var isManual: Bool { manual == true }
    var isOfflineOnly: Bool { offlineOnly == true }
    var isAuthorDownload: Bool { source.kind == "author_download" }

    var effectiveBackups: [BCDAspectRatioBackupEntry] {
        var list = backups ?? []
        if let backupFile, !backupFile.isEmpty, files.count == 1, let target = files.first,
           !list.contains(where: { $0.target == target }) {
            list.append(BCDAspectRatioBackupEntry(target: target, backup: backupFile))
        }
        return list
    }

    var effectiveIniRules: [BCDAspectRatioIniRule] {
        var rules: [BCDAspectRatioIniRule] = []
        for entry in iniResolution ?? [] {
            let kind: BCDAspectRatioIniRuleKind
            switch entry.kind {
            case "pixels": kind = .pixels
            case "ratio": kind = .ratio
            default: continue
            }
            rules.append(BCDAspectRatioIniRule(section: entry.section, widthKey: entry.width, heightKey: entry.height, kind: kind))
        }
        for entry in iniResolutionStrings ?? [] {
            let kind: BCDAspectRatioIniRuleKind = entry.replaceAuto == true ? .pixelsStringAuto : .pixelsString
            rules.append(BCDAspectRatioIniRule(section: entry.section, widthKey: entry.key, heightKey: "", kind: kind))
        }
        return rules
    }

    var supportsResolutionSync: Bool {
        iniFile != nil && !effectiveIniRules.isEmpty
    }

    /// Bare lowercase DLL names required as native-first (`n,b`) in `env.WINEDLLOVERRIDES`.
    var requiredNativeFirstDLLs: [String] {
        BCDAspectRatioOverrides.parseCatalogOverrides(wineDllOverrides)
    }

    /// Graphics proxy DLLs (`dxgi`, `d3d11`, `d3d9`, etc.) that can conflict with DXMT / D3D12 / OpenGL on iOS.
    var graphicsProxyDLLs: [String] {
        requiredNativeFirstDLLs.filter { BCDAspectRatioCatalog.graphicsProxyDLLs.contains($0) }
    }

    var isGraphicsProxy: Bool { !graphicsProxyDLLs.isEmpty }

    /// Relative path inside the mod archive or repository directory for each target file in `files`.
    func sourceFileMap() throws -> [String: String] {
        switch source.kind {
        case "archive":
            let prefix = source.destination.map { $0.isEmpty ? "" : $0 + "/" } ?? ""
            let archiveRoot = source.archiveRoot ?? ""
            var map: [String: String] = [:]
            for path in files {
                guard prefix.isEmpty || path.hasPrefix(prefix) else {
                    throw BCDAspectRatioFailure("Catalog file '\(path)' is outside destination '\(source.destination ?? "")'.")
                }
                let inner = prefix.isEmpty ? path : String(path.dropFirst(prefix.count))
                map[path] = archiveRoot + inner
            }
            return map
        case "directory":
            guard let dir = source.path, !dir.isEmpty else {
                throw BCDAspectRatioFailure("Catalog directory mod '\(id)' is missing its source path.")
            }
            var map: [String: String] = [:]
            for path in files {
                map[path] = dir + "/" + path
            }
            return map
        default:
            throw BCDAspectRatioFailure("Unsupported mod source kind '\(source.kind)'.")
        }
    }

    /// Creates a mirrored copy targeting an alternate subfolder (e.g. a remaster/DLC binaries folder).
    func mirrored(to destination: String) -> BCDAspectRatioModEntry? {
        guard let sourceDest = source.destination, !sourceDest.isEmpty else { return nil }
        let prefix = sourceDest + "/"
        guard files.allSatisfy({ $0.hasPrefix(prefix) }) else { return nil }
        func moved(_ path: String) -> String {
            destination + "/" + String(path.dropFirst(prefix.count))
        }
        let nextSource = BCDAspectRatioSourceSpec(
            kind: source.kind, path: source.path, sha256: source.sha256,
            destination: destination, archiveRoot: source.archiveRoot,
            fileHashes: source.fileHashes, page: source.page
        )
        return BCDAspectRatioModEntry(
            id: id, name: name, steamAppId: steamAppId, installDir: installDir, executable: executable,
            executableAlternatives: executableAlternatives, source: nextSource,
            files: files.map(moved), backups: nil, backupFile: nil,
            iniFile: iniFile.map(moved), iniResolution: iniResolution,
            iniResolutionStrings: iniResolutionStrings, wineDllOverrides: wineDllOverrides,
            credits: credits, displayTags: displayTags, offlineOnly: offlineOnly,
            launcherReplacement: nil, mirrorDestinations: nil, manual: manual
        )
    }

    /// Companion `.log` paths written by ASI loaders alongside `.asi` plugins.
    static func asiLogNames(for files: [String]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for path in files where path.lowercased().hasSuffix(".asi") {
            let logPath = String(path.dropLast(4)) + ".log"
            if seen.insert(logPath.lowercased()).inserted { out.append(logPath) }
        }
        return out
    }
}

struct BCDAspectRatioRepository: Codable, Equatable, Sendable {
    let url: String
    let ref: String
}

private struct BCDAspectRatioCatalogDocument: Codable {
    let schemaVersion: Int
    let sourceRepository: BCDAspectRatioRepository
    let defaultCredits: [BCDAspectRatioCredit]?
    let mods: [BCDAspectRatioModEntry]
    let authorDownloads: [BCDAspectRatioModEntry]?

    enum CodingKeys: String, CodingKey {
        case mods
        case schemaVersion = "schema_version"
        case sourceRepository = "source_repository"
        case defaultCredits = "default_credits"
        case authorDownloads = "author_downloads"
    }
}

struct BCDAspectRatioCatalog: Sendable {
    static let schemaVersion = 3
    static let repositoryOwnerAndName = "TLin-Y/SteamAnyAspectRatioMods"
    /// Immutable verified commit of `TLin-Y/SteamAnyAspectRatioMods` matching bundled `aspect-ratio-catalog.json`.
    static let pinnedCommit = "6e4a922f4b00fd85faacd5c82abcb8487162734d"
    /// Expected SHA-256 of the bundled `aspect-ratio-catalog.json` metadata.
    static let pinnedCatalogSHA256 = "52654a5865def7ea1ee9f8adfe20d42bf5c586d25f710b50ec5d28460a5e969c"

    static let graphicsProxyDLLs: Set<String> = [
        "dxgi", "d3d11", "d3d10", "d3d10_1", "d3d10core", "d3d9", "d3d8", "d3d12", "opengl32", "vulkan-1",
    ]

    let repository: BCDAspectRatioRepository
    let defaultCredits: [BCDAspectRatioCredit]
    let mods: [BCDAspectRatioModEntry]
    let authorDownloads: [BCDAspectRatioModEntry]
    private let byAppID: [Int: BCDAspectRatioModEntry]
    private let byID: [String: BCDAspectRatioModEntry]

    static func parse(_ data: Data) throws -> BCDAspectRatioCatalog {
        let doc: BCDAspectRatioCatalogDocument
        do {
            doc = try JSONDecoder().decode(BCDAspectRatioCatalogDocument.self, from: data)
        } catch {
            throw BCDAspectRatioFailure("Aspect ratio catalog could not be decoded: \(error.localizedDescription)")
        }
        guard doc.schemaVersion == schemaVersion else {
            throw BCDAspectRatioFailure("Unsupported aspect ratio catalog schema version \(doc.schemaVersion).")
        }
        return BCDAspectRatioCatalog(
            repository: doc.sourceRepository,
            defaultCredits: doc.defaultCredits ?? [],
            mods: doc.mods,
            authorDownloads: doc.authorDownloads ?? []
        )
    }

    init(repository: BCDAspectRatioRepository,
         defaultCredits: [BCDAspectRatioCredit],
         mods: [BCDAspectRatioModEntry],
         authorDownloads: [BCDAspectRatioModEntry]) {
        self.repository = repository
        self.defaultCredits = defaultCredits
        self.mods = mods
        self.authorDownloads = authorDownloads
        var appMap: [Int: BCDAspectRatioModEntry] = [:]
        var idMap: [String: BCDAspectRatioModEntry] = [:]
        for entry in mods + authorDownloads {
            idMap[entry.id] = entry
            if let appID = entry.numericAppID, appMap[appID] == nil {
                appMap[appID] = entry
            }
        }
        byAppID = appMap
        byID = idMap
    }

    func mod(forSteamAppID appID: Int) -> BCDAspectRatioModEntry? {
        guard appID > 0 else { return nil }
        return byAppID[appID]
    }

    func mod(id: String) -> BCDAspectRatioModEntry? {
        byID[id]
    }

    func credits(for mod: BCDAspectRatioModEntry) -> [BCDAspectRatioCredit] {
        if let list = mod.credits, !list.isEmpty { return list }
        return defaultCredits
    }

    /// Raw GitHub URL pinned to the immutable commit SHA so upstream `main` cannot silently swap binaries.
    static func pinnedRawURL(for repoPath: String, commit: String = pinnedCommit) -> URL? {
        let trimmed = repoPath.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard !trimmed.isEmpty, !trimmed.contains("..") else { return nil }
        var allowed = CharacterSet.urlPathAllowed
        allowed.remove(charactersIn: "/?#%")
        let encodedSegments = trimmed.split(separator: "/", omittingEmptySubsequences: false).compactMap { segment -> String? in
            let s = String(segment)
            guard !s.isEmpty, s != ".", s != ".." else { return nil }
            return s.addingPercentEncoding(withAllowedCharacters: allowed)
        }
        guard encodedSegments.count == trimmed.split(separator: "/", omittingEmptySubsequences: false).count else { return nil }
        return URL(string: "https://raw.githubusercontent.com/\(repositoryOwnerAndName)/\(commit)/\(encodedSegments.joined(separator: "/"))")
    }

    static func repositoryPageURL(for mod: BCDAspectRatioModEntry) -> URL? {
        if let page = mod.source.page, let url = URL(string: page) { return url }
        if let path = mod.source.path {
            let folder = (path as NSString).deletingLastPathComponent
            if !folder.isEmpty {
                var allowed = CharacterSet.urlPathAllowed
                allowed.remove(charactersIn: "/?#%")
                let parts = folder.split(separator: "/").compactMap { String($0).addingPercentEncoding(withAllowedCharacters: allowed) }
                if !parts.isEmpty {
                    return URL(string: "https://github.com/\(repositoryOwnerAndName)/tree/\(pinnedCommit)/\(parts.joined(separator: "/"))")
                }
            }
        }
        return URL(string: "https://github.com/\(repositoryOwnerAndName)")
    }
}

// MARK: - Byte-Exact INI Resolution Rewriter

enum BCDAspectRatioINI {
    static let maxBytes = 256 * 1024
    private static let utf8BOM: [UInt8] = [0xEF, 0xBB, 0xBF]

    struct ValueSpan: Equatable {
        let line: Int
        let start: Int
        let end: Int
    }

    /// Parses `"1408x648"` or `"1920×1080"` into positive pixel dimensions.
    static func parseResolution(_ text: String) -> (width: Int, height: Int)? {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "×", with: "x")
            .lowercased()
        let parts = clean.split(separator: "x", omittingEmptySubsequences: false)
        guard parts.count == 2,
              let w = Int(parts[0].trimmingCharacters(in: .whitespaces)),
              let h = Int(parts[1].trimmingCharacters(in: .whitespaces)),
              w > 0, h > 0, w <= 16384, h <= 16384 else { return nil }
        return (w, h)
    }

    /// Rewrites matching INI resolution entries in place while preserving BOM, comments, spacing, and CRLF/LF endings.
    static func rewrite(_ content: Data, width: Int, height: Int, rules: [BCDAspectRatioIniRule]) throws -> (data: Data, changed: Int) {
        guard width > 0, height > 0 else {
            throw BCDAspectRatioFailure("Target display resolution must be positive.")
        }
        guard content.count <= maxBytes else {
            throw BCDAspectRatioFailure("Mod INI file exceeds the 256 KiB safety limit.")
        }
        var lines = splitKeepingLineEndings([UInt8](content))
        let sections = valuesBySection(lines)
        let divisor = gcd(width, height)
        var replacements: [Int: (span: ValueSpan, bytes: [UInt8])] = [:]

        for rule in rules {
            let sectionKey = rule.section.lowercased()
            let sectionMap = sections[sectionKey] ?? [:]
            let wRows = sectionMap[rule.widthKey.lowercased()] ?? []
            let hRows = rule.heightKey.isEmpty ? [] : (sectionMap[rule.heightKey.lowercased()] ?? [])

            switch rule.kind {
            case .pixelsString, .pixelsStringAuto:
                guard wRows.count == 1, let row = wRows.first else { continue }
                let current = Array(lines[row.line][row.start..<row.end])
                var quote = resolutionQuote(current)
                if quote == nil && rule.kind == .pixelsStringAuto {
                    quote = autoQuote(current)
                }
                if let quote {
                    let next = quote + Array("\(width)x\(height)".utf8) + quote
                    replacements[row.line] = (row, next)
                }

            case .ratio:
                guard wRows.count == 1, hRows.count == 1, let wRow = wRows.first, let hRow = hRows.first else { continue }
                let curW = Array(lines[wRow.line][wRow.start..<wRow.end])
                let curH = Array(lines[hRow.line][hRow.start..<hRow.end])
                guard isPositiveDecimal(curW), isPositiveDecimal(curH) else { continue }
                replacements[wRow.line] = (wRow, withDecimals(of: curW, number: width / divisor))
                replacements[hRow.line] = (hRow, withDecimals(of: curH, number: height / divisor))

            case .pixels:
                guard wRows.count == 1, hRows.count == 1, let wRow = wRows.first, let hRow = hRows.first else { continue }
                let curW = Array(lines[wRow.line][wRow.start..<wRow.end])
                let curH = Array(lines[hRow.line][hRow.start..<hRow.end])
                guard isPositiveWholeNumber(curW), isPositiveWholeNumber(curH) else { continue }
                replacements[wRow.line] = (wRow, Array("\(width)".utf8))
                replacements[hRow.line] = (hRow, Array("\(height)".utf8))
            }
        }

        var changed = 0
        for (lineIndex, edit) in replacements {
            let original = Array(lines[lineIndex][edit.span.start..<edit.span.end])
            if original != edit.bytes {
                lines[lineIndex].replaceSubrange(edit.span.start..<edit.span.end, with: edit.bytes)
                changed += 1
            }
        }

        var out = Data()
        out.reserveCapacity(content.count + 32)
        for line in lines { out.append(contentsOf: line) }
        return (out, changed)
    }

    private static func gcd(_ a: Int, _ b: Int) -> Int {
        var x = abs(a), y = abs(b)
        while y != 0 { let t = x % y; x = y; y = t }
        return max(x, 1)
    }

    private static func splitKeepingLineEndings(_ bytes: [UInt8]) -> [[UInt8]] {
        var lines: [[UInt8]] = []
        var start = 0
        var i = 0
        while i < bytes.count {
            if bytes[i] == 0x0A { // \n
                lines.append(Array(bytes[start...i]))
                start = i + 1
            } else if bytes[i] == 0x0D { // \r or \r\n
                if i + 1 < bytes.count && bytes[i + 1] == 0x0A {
                    lines.append(Array(bytes[start...(i + 1)]))
                    i += 1
                } else {
                    lines.append(Array(bytes[start...i]))
                }
                start = i + 1
            }
            i += 1
        }
        if start < bytes.count {
            lines.append(Array(bytes[start..<bytes.count]))
        }
        return lines
    }

    private static func valuesBySection(_ lines: [[UInt8]]) -> [String: [String: [ValueSpan]]] {
        var sections: [String: [String: [ValueSpan]]] = [:]
        var currentSection = ""
        for (index, line) in lines.enumerated() {
            let offset = (index == 0 && line.starts(with: utf8BOM)) ? utf8BOM.count : 0
            var bodyEnd = line.count
            while bodyEnd > offset && (line[bodyEnd - 1] == 0x0A || line[bodyEnd - 1] == 0x0D) {
                bodyEnd -= 1
            }
            let body = Array(line[offset..<bodyEnd])
            if let section = parseSectionName(body) {
                currentSection = section
                continue
            }
            if let (key, start, end) = parseAssignment(body) {
                sections[currentSection, default: [:]][key, default: []].append(
                    ValueSpan(line: index, start: start + offset, end: end + offset)
                )
            }
        }
        return sections
    }

    private static func isBlank(_ b: UInt8) -> Bool { b == 0x20 || b == 0x09 }

    private static func trimBlanks(_ bytes: [UInt8]) -> [UInt8] {
        var lo = 0, hi = bytes.count
        while lo < hi && isBlank(bytes[lo]) { lo += 1 }
        while hi > lo && isBlank(bytes[hi - 1]) { hi -= 1 }
        return Array(bytes[lo..<hi])
    }

    private static func parseSectionName(_ body: [UInt8]) -> String? {
        let trimmed = trimBlanks(body)
        guard trimmed.first == 0x5B, let close = trimmed.firstIndex(of: 0x5D) else { return nil } // '[' and ']'
        let inner = trimBlanks(Array(trimmed[1..<close]))
        return String(bytes: inner, encoding: .isoLatin1)?.lowercased()
    }

    private static func isValidIniKey(_ bytes: [UInt8]) -> Bool {
        guard !bytes.isEmpty else { return false }
        return bytes.allSatisfy { b in
            (b >= 0x30 && b <= 0x39) || (b >= 0x41 && b <= 0x5A) || (b >= 0x61 && b <= 0x7A)
                || b == 0x5F || b == 0x2D || b == 0x2E || b == 0x20 // _ - . space
        }
    }

    private static func parseAssignment(_ body: [UInt8]) -> (key: String, start: Int, end: Int)? {
        guard let eq = body.firstIndex(of: 0x3D) else { return nil } // '='
        let keyBytes = trimBlanks(Array(body[0..<eq]))
        guard isValidIniKey(keyBytes), let key = String(bytes: keyBytes, encoding: .ascii)?.lowercased() else { return nil }
        var start = eq + 1
        while start < body.count && isBlank(body[start]) { start += 1 }
        var commentAt = body.count
        for i in start..<body.count where body[i] == 0x3B || body[i] == 0x23 { // ';' or '#'
            commentAt = i
            break
        }
        var end = commentAt
        while end > start && isBlank(body[end - 1]) { end -= 1 }
        return (key, start, end)
    }

    private static func isDigits(_ bytes: [UInt8]) -> Bool {
        !bytes.isEmpty && bytes.allSatisfy { $0 >= 0x30 && $0 <= 0x39 }
    }

    private static func isPositiveWholeNumber(_ bytes: [UInt8]) -> Bool {
        guard isDigits(bytes), let s = String(bytes: bytes, encoding: .ascii), let v = Int(s), v > 0 else { return false }
        return true
    }

    private static func isPositiveDecimal(_ bytes: [UInt8]) -> Bool {
        if let dot = bytes.firstIndex(of: 0x2E) {
            let whole = Array(bytes[0..<dot])
            let frac = Array(bytes[(dot + 1)...])
            guard isDigits(whole), isDigits(frac) else { return false }
        } else {
            guard isDigits(bytes) else { return false }
        }
        guard let s = String(bytes: bytes, encoding: .ascii), let v = Double(s), v > 0 else { return false }
        return true
    }

    private static func withDecimals(of current: [UInt8], number: Int) -> [UInt8] {
        if let dot = current.firstIndex(of: 0x2E) {
            let fracCount = current.count - dot - 1
            return Array("\(number).\(String(repeating: "0", count: fracCount))".utf8)
        }
        return Array("\(number)".utf8)
    }

    private static func quoteOf(_ value: [UInt8]) -> [UInt8] {
        if value.count >= 2, let first = value.first, (first == 0x22 || first == 0x27), value.last == first {
            return [first]
        }
        return []
    }

    private static func autoQuote(_ value: [UInt8]) -> [UInt8]? {
        let quote = quoteOf(value)
        let inner = Array(value[quote.count..<(value.count - quote.count)])
        return String(bytes: inner, encoding: .ascii)?.lowercased() == "auto" ? quote : nil
    }

    private static func resolutionQuote(_ value: [UInt8]) -> [UInt8]? {
        let quote = quoteOf(value)
        let inner = Array(value[quote.count..<(value.count - quote.count)])
        guard let xIdx = inner.firstIndex(where: { $0 == 0x78 || $0 == 0x58 }) else { return nil } // 'x' or 'X'
        let w = Array(inner[0..<xIdx])
        let h = Array(inner[(xIdx + 1)...])
        guard isDigits(w), isDigits(h), w.first != 0x30, h.first != 0x30 else { return nil }
        return quote
    }
}

// MARK: - Surgical WINEDLLOVERRIDES Merger

enum BCDAspectRatioOverrides {
    /// Extracts unique bare lowercase DLL names from catalog strings like `["dinput8,d3d11=n,b"]`.
    static func parseCatalogOverrides(_ entries: [String]) -> [String] {
        var seen = Set<String>()
        var out: [String] = []
        for raw in entries {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { continue }
            let lhs: Substring
            if let eq = trimmed.firstIndex(of: "=") {
                let rhs = trimmed[trimmed.index(after: eq)...]
                guard BCDDllComponents.isNativeFirst(rhs) else { continue }
                lhs = trimmed[..<eq]
            } else {
                lhs = trimmed[...]
            }
            for part in lhs.split(separator: ",") {
                let bare = BCDDllComponents.bare(part.trimmingCharacters(in: .whitespaces))
                guard !bare.isEmpty, seen.insert(bare).inserted else { continue }
                out.append(bare)
            }
        }
        return out
    }

    /// Adds required `native,builtin` DLL overrides without disturbing existing overrides.
    /// Returns the new `env.WINEDLLOVERRIDES` line and the exact list of DLLs added by this call.
    static func apply(dlls: [String], to existing: String?) throws -> (line: String, added: [String]) {
        let off = Set(BCDDllComponents.switchedOff(existing).map(BCDDllComponents.bare))
        let conflicts = dlls.filter { off.contains(BCDDllComponents.bare($0)) }
        guard conflicts.isEmpty else {
            throw BCDAspectRatioFailure(
                "This mod needs \(conflicts.joined(separator: ", ")) set to native-first, which is currently switched off in Options › Components. Re-enable it there first."
            )
        }
        let existingNative = BCDDllComponents.nativeFirst(existing)
        let existingBare = Set(existingNative.map(BCDDllComponents.bare))
        var added: [String] = []
        var seen = Set<String>()
        for dll in dlls {
            let bare = BCDDllComponents.bare(dll)
            guard !bare.isEmpty, !existingBare.contains(bare), seen.insert(bare).inserted else { continue }
            added.append(bare)
        }
        guard !added.isEmpty else {
            return (existing ?? "", [])
        }
        let updated = BCDDllComponents.settingNativeFirst(existing, to: existingNative + added)
        return (updated, added)
    }

    /// Removes ONLY the DLLs previously added by this mod, preserving every other user or preset override.
    static func revert(added: [String], from existing: String?) -> String {
        guard !added.isEmpty else { return existing ?? "" }
        let drop = Set(added.map(BCDDllComponents.bare))
        let remaining = BCDDllComponents.nativeFirst(existing).filter { !drop.contains(BCDDllComponents.bare($0)) }
        return BCDDllComponents.settingNativeFirst(existing, to: remaining)
    }
}

// MARK: - UI State & Backend Bridge (Preview-Safe)

enum BCDAspectRatioPresence: Equatable, Sendable {
    case notInstalled
    case installed(appliedResolution: String?)
    case needsAttention(String)
}

struct BCDAspectRatioDisplayInfo: Equatable, Sendable {
    let modID: String
    let name: String
    let credits: [BCDAspectRatioCredit]
    let displayTags: [String]
    let dllOverrides: [String]
    let graphicsProxyDLLs: [String]
    let isOfflineOnly: Bool
    let hasLauncherReplacement: Bool
    let replacesOriginalFiles: Bool
    let isManual: Bool
    let isAuthorDownload: Bool
    let externalPageURL: URL?
    let supportsResolutionSync: Bool
    let targetResolution: String?
    let presence: BCDAspectRatioPresence

    var isGraphicsProxy: Bool { !graphicsProxyDLLs.isEmpty }
    var requiresRiskConfirmation: Bool { isGraphicsProxy || isOfflineOnly || hasLauncherReplacement }

    var isInstalled: Bool {
        if case .installed = presence { return true }
        return false
    }

    var resolutionNeedsSync: Bool {
        guard supportsResolutionSync, let target = targetResolution,
              case .installed(let applied) = presence else { return false }
        return applied != target
    }
}

@MainActor protocol BCDAspectRatioBackend: AnyObject {
    func info(for game: BCDGame) -> BCDAspectRatioDisplayInfo?
    func install(for game: BCDGame) async throws -> BCDAspectRatioDisplayInfo
    func syncResolution(for game: BCDGame) throws -> BCDAspectRatioDisplayInfo
    func remove(for game: BCDGame) throws -> BCDAspectRatioDisplayInfo
}

@MainActor enum BCDAspectRatioSource {
    static var backend: BCDAspectRatioBackend? = {
        if let live = (NSClassFromString("BCDAspectRatioModsLive") as? NSObject.Type)?.init() as? BCDAspectRatioBackend {
            return live
        }
        #if BCD_PREVIEW
        return BCDAspectRatioPreviewBackend()
        #else
        return nil
        #endif
    }()
}

#if BCD_PREVIEW
@MainActor private final class BCDAspectRatioPreviewBackend: BCDAspectRatioBackend {
    private var installed = false
    private var appliedRes: String? = "1408x648"

    func info(for game: BCDGame) -> BCDAspectRatioDisplayInfo? {
        guard game.store == .steam else { return nil }
        return BCDAspectRatioDisplayInfo(
            modID: "hollow-knight-ultra-wide",
            name: "Hollow Knight - Ultra-Wide",
            credits: [
                BCDAspectRatioCredit(
                    name: "TLin-Y",
                    url: nil,
                    support: [BCDAspectRatioSupportLink(label: "Mod list", url: "https://github.com/TLin-Y/SteamAnyAspectRatioMods#game-mods")]
                ),
            ],
            displayTags: ["fov-fix"],
            dllOverrides: ["winhttp"],
            graphicsProxyDLLs: [],
            isOfflineOnly: false,
            hasLauncherReplacement: false,
            replacesOriginalFiles: false,
            isManual: false,
            isAuthorDownload: false,
            externalPageURL: URL(string: "https://github.com/TLin-Y/SteamAnyAspectRatioMods"),
            supportsResolutionSync: true,
            targetResolution: "1408x648",
            presence: installed ? .installed(appliedResolution: appliedRes) : .notInstalled
        )
    }

    func install(for game: BCDGame) async throws -> BCDAspectRatioDisplayInfo {
        installed = true
        appliedRes = "1408x648"
        return info(for: game)!
    }

    func syncResolution(for game: BCDGame) throws -> BCDAspectRatioDisplayInfo {
        appliedRes = "1408x648"
        return info(for: game)!
    }

    func remove(for game: BCDGame) throws -> BCDAspectRatioDisplayInfo {
        installed = false
        appliedRes = nil
        return info(for: game)!
    }
}
#endif
