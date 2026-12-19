// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright 2026 125hz
// Madeira Converter Exception: see LICENSE-EXCEPTION.md
// Portions copyright 2026 meshoklv: code taken from https://github.com/willfaust/Madeira (pull request #389)
// under GPL-3.0-or-later and modified for BCD in October 2026. See THIRD-PARTY-NOTICES.md.
// Modified by BCD 2026-12-16 for the shared Wine 12 library.

import Foundation
import zlib
#if canImport(CryptoKit)
import CryptoKit
#endif

// Valve's client components for Madeira Dock, fetched from Valve's own update
// CDN (one host, HTTPS) and checked against pinned sizes and SHA-256 sums; the
// unpacked steamclient64.dll must be the client build the Dock host supports.
// Pins never follow a moving client manifest. No Valve binary is bundled.
enum SteamRuntimeFiles {
    struct Package: Sendable {
        let file: String
        let bytes: Int
        let sha256: String
    }
    static let origin = "https://client-update.akamai.steamstatic.com/"
    /// Round 660 (M139, owner 2026-11-15): the Valve client builds BCD can install, each one a build the Dock host checks steamclient64.dll against
    /// (madeira-dock src/client_layout.c). January 2026 (202601) stays the default; September 2026 (202609) is chosen in Settings > BCD Dock for
    /// games that want a newer Steam interface: its steamclient64.dll offers SteamUtils011, which the January build lacks (Grim Dawn RATVJF's
    /// "No SteamUtils011" box, Hades II 3XXGJE, Enshrouded). Its two packages are Valve's win64 manifest version 1788400362 (2026-09-03), the first
    /// after that DLL was built; their sizes and SHA-256 sums were checked against the files on Valve's server, and the unpacked steamclient64.dll
    /// against the host's table, on 2026-11-15. bins_win64 carries steamclient.dll and steamclient64.dll (32- and 64-bit games), steam_win64 steam.exe.
    /// 2026-11-21: November 2026 (202611) is a third choice, Valve's current client, for a game whose Steam library asks for more than the
    /// other two offer: beside SteamUtils011 its steamclient64.dll has SteamUser024, SteamInput007, SteamNetworkingSockets013,
    /// SteamGameServer016 and SteamMatchMakingServers003, none of which the January 2026 one has (the September 2026 file was not at hand
    /// to compare). Its two packages are Valve's win64 manifest version 1794536281 (2026-11-13); sizes and SHA-256 sums were checked against
    /// the manifest and the files on Valve's server, and the unpacked steamclient64.dll against the host's table, on 2026-11-21. The host's
    /// table for it comes from static inspection alone (madeira-dock docs/CLIENT_LAYOUTS.md, "202611"): until a device has run it, it
    /// stays a choice and January 2026 the default.
    struct Build: Sendable, Equatable {
        let id: Int
        let title: String
        let packages: [Package]
        let clientSHA256: String
        static func == (a: Build, b: Build) -> Bool { a.id == b.id }
    }
    static let january = Build(id: 202601, title: "January 2026", packages: [
        Package(file: "bins_win32.zip.23e34a6d4b10596a44561a5100dac5585d2517da", bytes: 59_544_006,
                sha256: "8b712b2a3412a9066b7725f4e1c5cef9a7ca5b187b6585a5b92d25d09df0ba62"),
        Package(file: "bins_win64_win32.zip.f29d67dc38a4be027f1734802697c668621a6da1", bytes: 10_509_550,
                sha256: "345f6e4bdc19b27ae53bf752c21e2d894e0e899d94823222fb426e890d1226b5"),
        Package(file: "steam_win32.zip.3e96965d109fc2d4cc14206b2fc4ec960a746ed3", bytes: 2_307_664,
                sha256: "1369615c795b60de822876b4dc4042186cf58d0dc8f63ea1371167f667e16925")
    ], clientSHA256: "71b391fe9f3e2006cbc81a5c75eef3eb4186012deabfdb2c8b7e8d4850ecf640")
    static let september = Build(id: 202609, title: "September 2026", packages: [
        Package(file: "bins_win64.zip.36f5d9202e79ab2aa3e3c5902e84bbd799d31fc0", bytes: 63_700_191,
                sha256: "93f5b6bea0267fd85dc8cc823fdab5c5fb55d7f3a1deab0598acefef0e133bce"),
        Package(file: "steam_win64_steamrow.zip.6f024698857e81681cf673422a8c1a4d06e2be7f", bytes: 2_668_385,
                sha256: "5dbc39918056cc8b7815daaa181eb3fa19a264b25dab33f3d1ad631b79ee3bb8")
    ], clientSHA256: "caba4826aa3501039d095aee1843a6bfb270fb43a3ab4455b2d6733223579fee")
    static let november = Build(id: 202611, title: "November 2026", packages: [
        Package(file: "bins_win64.zip.119a215939f1426cff28bdf03a5c55fcd865720c", bytes: 64_658_652,
                sha256: "5c9337cc6712adc696db81d483cc63663559bcf8604539f6b745883f505526d6"),
        Package(file: "steam_win64_steamrow.zip.42bca491d43dcfea62720044b1b8abdbb185b3fc", bytes: 2_696_423,
                sha256: "3f23dea515f9ef1470fd69283603f6852a823598de0b11f743f97592e27bf49f")
    ], clientSHA256: "669fa08e259277fbf5a1dfe15ce88afe734e89151194304b44d92f418dcc985b")
    static let builds = [january, september, november]
    /// Settings > BCD Dock's choice (UserDefaults): 202609 picks September 2026, 202611 November 2026; anything else, or nothing, January 2026.
    static let buildKey = "bcd.dock.clientBuild"
    static var selected: Build {
        let id = UserDefaults.standard.integer(forKey: buildKey)
        return builds.first { $0.id == id } ?? january
    }
    static func build(sha: String) -> Build? { builds.first { $0.clientSHA256 == sha } }
    /// The packages and the client DLL of the chosen build: what a download installs.
    static var packages: [Package] { selected.packages }
    static var clientSHA256: String { selected.clientSHA256 }
    /// Night round 2026-11-11 (A1 S7, A2 S7; SQDE4K, T12JFC, AT5CSS): every client build the Dock host accepts (madeira-dock src/client_layout.c, the
    /// table the host checks `steamclient64.dll` against): the builds above. A client whose SHA-256 is in none of them makes the host end every start
    /// with code 30 (session-unsupported-client=1). tests/host/check-dock-client-status.py keeps this set equal to the host's table.
    static let supportedClientSHA256: Set<String> = Set(builds.map(\.clientSHA256))
    static let relativeRoot = "Program Files (x86)/Steam"
    static let windowsRoot = "C:\\Program Files (x86)\\Steam"

    enum Failure: LocalizedError {
        case invalidPackage, conflict, activeSession, prefixMissing
        var errorDescription: String? {
            switch self {
            case .invalidPackage: return "The downloaded client components didn't pass verification. Download them again."
            case .conflict: return "Steam files already here conflict with this setup, so BCD left them alone. Set Steam up through the desktop option instead."
            case .activeSession: return "A session is still running. Close it, then set up the client components."
            case .prefixMissing: return "BCD's Windows environment isn't ready, so the client components can't be added."
            }
        }
    }

    static func validPath(_ name: String) -> Bool {
        guard !name.isEmpty, name.utf8.count < 240,
              !name.contains("\\"), !name.contains(":"),
              !name.unicodeScalars.contains(where: { $0.value < 32 }) else { return false }
        return !name.split(separator: "/", omittingEmptySubsequences: false)
            .contains { $0.isEmpty || $0 == "." || $0 == ".." || $0.hasSuffix(".") || $0.hasSuffix(" ") }
    }

    static func destination(_ relative: String, under drive: URL) throws -> URL {
        guard validPath(relative) else { throw Failure.conflict }
        let fm = FileManager.default
        var result = drive
        for component in relative.split(separator: "/") {
            if fm.fileExists(atPath: result.path) {
                let matches = try fm.contentsOfDirectory(atPath: result.path)
                    .filter { $0.caseInsensitiveCompare(String(component)) == .orderedSame }
                guard matches.isEmpty || matches == [String(component)] else { throw Failure.conflict }
            }
            result.appendPathComponent(String(component))
            guard result.standardizedFileURL.path == result.resolvingSymlinksInPath().standardizedFileURL.path else {
                throw Failure.conflict
            }
        }
        return result
    }

    // Parse the central directory, then validate each local header. ZIP64,
    // encryption, symlinks and duplicate/case-colliding names are rejected.
    // Called only AFTER the whole archive's pinned SHA-256 has been checked.
    static func unpack(_ data: Data, write: (String, Data) throws -> Void) throws {
        func need(_ condition: Bool) throws { if !condition { throw Failure.invalidPackage } }
        try need(data.count >= 22 && data.count <= 64 * 1024 * 1024)
        func u16(_ p: Int) -> Int { Int(data[p]) | Int(data[p + 1]) << 8 }
        func u32(_ p: Int) -> Int { u16(p) | u16(p + 2) << 16 }
        guard let end = stride(from: data.count - 22, through: max(0, data.count - 65557), by: -1)
            .first(where: { u32($0) == 0x06054b50 && $0 + 22 + u16($0 + 20) == data.count }) else {
            throw Failure.invalidPackage
        }
        let count = u16(end + 10), central = u32(end + 16), centralSize = u32(end + 12)
        try need(u16(end + 4) == 0 && u16(end + 6) == 0 && u16(end + 8) == count && count <= 256)
        try need(central <= end && centralSize == end - central)
        var cursor = central, total = 0
        var seen = Set<String>()
        for _ in 0..<count {
            try Task.checkCancellation()
            try need(cursor + 46 <= end && u32(cursor) == 0x02014b50)
            let flags = u16(cursor + 8), method = u16(cursor + 10)
            let crc = UInt32(u32(cursor + 16)), compressed = u32(cursor + 20), size = u32(cursor + 24)
            let nameLength = u16(cursor + 28), local = u32(cursor + 42)
            let next = cursor + 46 + nameLength + u16(cursor + 30) + u16(cursor + 32)
            let kind = (u32(cursor + 38) >> 16) & 0xf000
            try need(next <= end && flags & 1 == 0 && (method == 0 || method == 8))
            try need(kind == 0 || kind == 0x8000 || kind == 0x4000)
            guard let rawName = String(data: data.subdata(in: cursor + 46..<cursor + 46 + nameLength), encoding: .utf8) else {
                throw Failure.invalidPackage
            }
            // Valve's Windows packages use backslashes. Normalize BEFORE all
            // traversal/duplicate checks, but compare local headers verbatim.
            let normalizedName = rawName.replacingOccurrences(of: "\\", with: "/")
            let directory = normalizedName.hasSuffix("/")
            let name = directory ? String(normalizedName.dropLast()) : normalizedName
            try need(validPath(name) && seen.insert(name.lowercased()).inserted)
            try need(size <= 64 * 1024 * 1024 && local + 30 <= central && u32(local) == 0x04034b50)
            try need(u16(local + 6) == flags && u16(local + 8) == method && u16(local + 26) == nameLength)
            let body = local + 30 + nameLength + u16(local + 28)
            try need(body <= central && compressed <= central - body)
            try need(data.subdata(in: local + 30..<local + 30 + nameLength) == Data(rawName.utf8))
            if flags & 8 == 0 { try need(u32(local + 18) == compressed && u32(local + 22) == size) }
            total += size
            try need(total <= 256 * 1024 * 1024)
            if directory { try need(size == 0 && compressed == 0); cursor = next; continue }
            let encoded = data.subdata(in: body..<body + compressed)
            var decoded: Data
            if method == 0 {
                try need(compressed == size); decoded = encoded
            } else {
                decoded = Data(count: max(size, 1))
                var stream = z_stream(), valid = false
                encoded.withUnsafeBytes { source in
                    decoded.withUnsafeMutableBytes { destination in
                        stream.next_in = UnsafeMutablePointer(mutating: source.bindMemory(to: UInt8.self).baseAddress)
                        stream.avail_in = UInt32(compressed)
                        stream.next_out = destination.bindMemory(to: UInt8.self).baseAddress
                        stream.avail_out = UInt32(max(size, 1))
                        guard inflateInit2_(&stream, -15, ZLIB_VERSION, Int32(MemoryLayout<z_stream>.size)) == Z_OK else { return }
                        let result = inflate(&stream, Z_FINISH)
                        valid = result == Z_STREAM_END && stream.total_in == compressed && stream.total_out == size
                        inflateEnd(&stream)
                    }
                }
                try need(valid); decoded.count = size
            }
            let actualCRC = decoded.withUnsafeBytes { crc32(0, $0.bindMemory(to: UInt8.self).baseAddress, UInt32(size)) }
            try need(UInt32(actualCRC) == crc)
            try write(name, decoded)
            cursor = next
        }
        try need(cursor == end)
    }

    /// The registry value or file that stopped the last setup, for the log.
    nonisolated(unsafe) static var lastConflict: String?

    /// A REG_SZ line's value, unescaped ("C:\\\\Steam" in the hive is C:\Steam), or nil.
    static func stringValue(_ line: String, after prefix: String) -> String? {
        let rest = line.dropFirst(prefix.count)
        guard rest.hasPrefix("\""), rest.hasSuffix("\""), rest.count >= 2 else { return nil }
        return String(rest.dropFirst().dropLast())
            .replacingOccurrences(of: "\\\\", with: "\u{0}").replacingOccurrences(of: "\u{0}", with: "\\")
    }

    // Only fixed client-discovery paths are written. Never write user IDs,
    // licenses, login cache, tokens, or a value asserting ownership.
    // - stale: whether a value already there names a Steam client that is not
    //   on the drive (a C:\ path, unescaped). A Steam emulator shipped with a
    //   game, or a client removed since, leaves SteamPath / SteamClientDll64
    //   pointing at a folder without Steam: such a value is replaced (both hives
    //   keep their .dock-setup-bak copy), and any other differing value is kept.
    static func registry(_ text: String, machine: Bool, stale: (String) -> Bool = { _ in false }) throws -> String {
        guard text.hasPrefix("WINE REGISTRY Version 2") else { throw Failure.prefixMissing }
        let root = windowsRoot.replacingOccurrences(of: "\\", with: "\\\\")
        let sections: [(String, [(String, String)])] = machine
            ? [("Software\\\\Valve\\\\Steam", [("InstallPath", root)]),
               ("Software\\\\Wow6432Node\\\\Valve\\\\Steam", [("InstallPath", root)])]
            : [("Software\\\\Valve\\\\Steam", [("SteamPath", root), ("SteamExe", root + "\\\\steam.exe")]),
               ("Software\\\\Valve\\\\Steam\\\\ActiveProcess",
                [("SteamClientDll", root + "\\\\steamclient.dll"), ("SteamClientDll64", root + "\\\\steamclient64.dll")])]
        var lines = text.components(separatedBy: "\n")
        for (key, values) in sections {
            let header = "[\(key)]"
            let starts = lines.indices.filter { lines[$0].lowercased().hasPrefix(header.lowercased()) }
            guard starts.count <= 1 else { throw Failure.conflict }
            if let start = starts.first {
                let end = lines[(start + 1)...].firstIndex { $0.hasPrefix("[") } ?? lines.count
                var additions: [String] = []
                for (name, value) in values {
                    let prefix = "\"\(name)\"="
                    let found = lines[(start + 1)..<end].indices.filter { lines[$0].lowercased().hasPrefix(prefix.lowercased()) }
                    let expected = prefix + "\"\(value)\""
                    if found.count == 1, lines[found[0]] != expected, let old = stringValue(lines[found[0]], after: prefix),
                       stale(old) {
                        lines[found[0]] = expected
                        continue
                    }
                    guard found.isEmpty || found.map({ lines[$0] }) == [expected] else {
                        lastConflict = "\(key)\\\(name)"
                        throw Failure.conflict
                    }
                    if found.isEmpty { additions.append(expected) }
                }
                lines.insert(contentsOf: additions, at: end)
            } else {
                lines += ["", header] + values.map { "\"\($0.0)\"=\"\($0.1)\"" } + [""]
            }
        }
        return lines.joined(separator: "\n")
    }

    /// Night round 2026-11-11 (G10 S1, A2 S3, G9 S5, G5 S8; GNWWRT, RAC3KD, ZB8E97, GWX5H2, DP9TVR): the Dock host opens HKLM Software\Valve\Steam
    /// (32-bit view) and HKCU Software\Valve\Steam\ActiveProcess before it asks Valve's client to start the game, and ends with result 42 when one
    /// is missing. `SteamRuntimeInstaller.prepare` seeds both hives once, at the client download, and refuses to run again once steam.exe is there,
    /// so a prefix that lost the sections was never put right (five logs, three players, every game of those prefixes failed). Called by startDock
    /// before each Dock start, while no session runs: `registry` returns the text unchanged when everything is there (nothing is written); a section
    /// or value that is missing is added (the hive's `.dock-setup-bak` copy is kept first); a value that differs stays as it is. Returns one word
    /// per hive and logs the line `[dock-registry]`, so the next log says what each hive held. env.MADEIRA_DOCK_REGISTRY_REPAIR = 0 skips it.
    /// Branch steam-client (2026-11-21, real-client measurement M0): the real Steam client installed for the Wine desktop lives in
    /// `desktopRoot` and, when it runs, points the discovery values at its own folder (Steam writes them lower case with slashes). A value that
    /// names that folder is the one differing value put back to the Dock's (`desktop-client N` in the log), so a Dock start after a desktop
    /// session still hands games the Dock's client. Any other differing value stays as before; no folder of that name exists without the user
    /// installing Steam there.
    static let desktopRoot = "C:\\Program Files (x86)\\Steam Desktop"
    static func namesDesktopClient(_ value: String) -> Bool {
        let v = value.lowercased().replacingOccurrences(of: "/", with: "\\")
        let root = desktopRoot.lowercased()
        return v == root || v.hasPrefix(root + "\\")
    }
    @discardableResult
    static func repairRegistry(prefix: URL, log: (String) -> Void) -> [String] {
        let fm = FileManager.default
        guard fm.fileExists(atPath: prefix.appendingPathComponent("drive_c/\(relativeRoot)/steamclient64.dll").path) else { return [] }
        guard wine_process_is_running() == 0, wineserver_is_running() == 0 else {
            log("[dock-registry] skipped: a session is running")
            return ["skipped"]
        }
        let kept = lastConflict
        defer { lastConflict = kept }
        func headers(_ text: String) -> [String] { text.split(separator: "\n").filter { $0.hasPrefix("[") }.map(String.init) }
        var state: [String] = []
        for (file, machine) in [("system.reg", true), ("user.reg", false)] {
            let url = prefix.appendingPathComponent(file)
            guard url.standardizedFileURL.path == url.resolvingSymlinksInPath().standardizedFileURL.path,
                  let text = try? String(contentsOf: url, encoding: .utf8) else { state.append("\(file)=unreadable"); continue }
            lastConflict = nil
            do {
                var reclaimed = 0
                let fixed = try registry(text, machine: machine, stale: { value in
                    guard namesDesktopClient(value) else { return false }
                    reclaimed += 1
                    return true
                })
                if fixed == text { state.append("\(file)=ok"); continue }
                let known = Set(headers(text).map { $0.lowercased() })
                let added = headers(fixed).filter { !known.contains($0.lowercased()) }
                let backup = url.appendingPathExtension("dock-setup-bak")
                if !fm.fileExists(atPath: backup.path) { try fm.copyItem(at: url, to: backup) }
                try Data(fixed.utf8).write(to: url, options: .atomic)
                let desktop = reclaimed > 0 ? ", desktop-client \(reclaimed)" : ""
                state.append("\(file)=put-back(sections \(added.count), values \(max(0, fixed.split(separator: "\n").count - text.split(separator: "\n").count - added.count))\(desktop))")
            } catch Failure.prefixMissing {
                state.append("\(file)=not-a-registry-file")
            } catch Failure.conflict {
                state.append("\(file)=left-alone(\(lastConflict ?? "conflict"))")
            } catch {
                state.append("\(file)=not-written")
            }
        }
        log("[dock-registry] " + state.joined(separator: " "))
        return state
    }
}

#if canImport(CryptoKit)
private final class SteamRuntimeRedirects: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        let url = request.url
        let allowed = url?.scheme == "https" && url?.host == "client-update.akamai.steamstatic.com"
            && (url?.port == nil || url?.port == 443) && url?.user == nil && url?.password == nil
        completionHandler(allowed ? request : nil)
    }
}

/// Night round 2026-11-11 (A1 S7, A2 S7): which Valve client build is in the prefix.
extension SteamRuntimeFiles {
    enum ClientStatus: Equatable {
        /// No steamclient64.dll in the prefix: Dock's own "download the client files" message applies.
        case missing
        /// One of `supportedClientSHA256`, or a file that could not be read (the host decides then).
        case supported
        /// Another build; `sha` is its SHA-256 (64 hex digits).
        case unsupported(sha: String)
    }

    /// The SHA-256 of a file read in 1 MB pieces (a 15 MB client costs tens of milliseconds); nil when it cannot be read.
    static func sha256(ofFile url: URL) -> String? {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return nil }
        defer { try? handle.close() }
        var hasher = SHA256()
        do {
            while let chunk = try handle.read(upToCount: 1 << 20), !chunk.isEmpty { hasher.update(data: chunk) }   // nil at the end
        } catch { return nil }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    static func clientStatus(drive: URL) -> ClientStatus { clientStatus(drive: drive, supported: supportedClientSHA256) }

    static func clientStatus(drive: URL, supported: Set<String>) -> ClientStatus {
        let url = drive.appendingPathComponent(relativeRoot + "/steamclient64.dll")
        guard FileManager.default.fileExists(atPath: url.path) else { return .missing }
        guard let sha = sha256(ofFile: url) else { return .supported }
        return supported.contains(sha) ? .supported : .unsupported(sha: sha)
    }

    /// Renames the client folder of an unsupported build to "Steam.unsupported-<sha12>" beside it (a second one gets a number); nothing is deleted.
    /// Round 660 (M139): a supported build that makes way for another one Settings chose is "Steam.<build id>-<sha12>" (`label`).
    static func moveClientAside(root: URL, sha: String, label: String = "unsupported") throws -> URL {
        let fm = FileManager.default
        let parent = root.deletingLastPathComponent()
        var aside = parent.appendingPathComponent("Steam.\(label)-" + sha.prefix(12))
        var number = 1
        while fm.fileExists(atPath: aside.path) { number += 1; aside = parent.appendingPathComponent("Steam.\(label)-\(sha.prefix(12))-\(number)") }
        try fm.moveItem(at: root, to: aside)
        return aside
    }

    /// The installed games stay where Dock looks for them: `steamapps` moves from the renamed folder into the new client folder when the new one has none.
    @discardableResult
    static func moveSteamapps(from aside: URL, into root: URL) -> Bool { moveFolder("steamapps", from: aside, into: root) }

    /// Round 660 (M139): on a change between two supported builds the player's data moves along too: the games (steamapps), the local copy of
    /// cloud saves and per-game settings (userdata), the client's own settings (config) and the downloaded depot lists (depotcache); each one only
    /// when the new folder has none. What stays behind is the old build's binaries and caches, in the renamed folder.
    static let playerFolders = ["steamapps", "userdata", "config", "depotcache"]

    @discardableResult
    static func moveFolder(_ name: String, from aside: URL, into root: URL) -> Bool {
        let fm = FileManager.default
        let old = aside.appendingPathComponent(name), new = root.appendingPathComponent(name)
        guard fm.fileExists(atPath: old.path), !fm.fileExists(atPath: new.path) else { return false }
        do { try fm.moveItem(at: old, to: new); return true } catch { return false }
    }

    /// Round 660 (M139): the supported build the client folder holds, nil when it holds none, an unsupported one, or a file that could not be read.
    static func installedBuild(drive: URL) -> Build? {
        let url = drive.appendingPathComponent(relativeRoot + "/steamclient64.dll")
        guard FileManager.default.fileExists(atPath: url.path), let sha = sha256(ofFile: url) else { return nil }
        return build(sha: sha)
    }

    /// The words for the player when the client is a build the Dock host does not know.
    static func unsupportedClientWords(sha: String) -> String {
        "The Steam client files in BCD's Windows folder (build \(sha.prefix(12))) are not a build BCD Dock supports; running Steam on the Desktop can "
            + "replace them. Open Settings > BCD Dock and choose Replace client components, then play again."
    }
}

actor SteamRuntimeInstaller {
    static let shared = SteamRuntimeInstaller()
    private var busy = false

    // Runs before any Wine session in this app run; no Wine/JIT run.
    // Night round 2026-11-11 (A1 S7): `replacing` is Settings' "Replace client components": the client folder of a build the Dock host does not
    // support is RENAMED to "Steam.unsupported-<sha12>" (nothing is deleted) after the download was verified, the pinned client is installed, and the
    // old folder's steamapps (the installed games) moves into the new one. Without it an existing client is never touched.
    func prepare(prefix: URL, replacing: Bool = false, progress: @Sendable (String) async -> Void) async throws {
        guard !busy, wine_process_is_running() == 0, wineserver_is_running() == 0 else {
            throw SteamRuntimeFiles.Failure.activeSession
        }
        busy = true; defer { busy = false }
        SteamRuntimeFiles.lastConflict = nil
        let fm = FileManager.default
        // Do not let the template seeder overwrite a preexisting, unstamped
        // registry. Fresh downloads may have created drive_c/steamapps only.
        if !fm.fileExists(atPath: prefix.appendingPathComponent(".update-timestamp").path),
           ["system.reg", "user.reg"].contains(where: { fm.fileExists(atPath: prefix.appendingPathComponent($0).path) }) {
            SteamRuntimeFiles.lastConflict = "an unstamped registry"
            throw SteamRuntimeFiles.Failure.conflict
        }
        let drive = prefix.appendingPathComponent("drive_c")
        let root = drive.appendingPathComponent(SteamRuntimeFiles.relativeRoot)
        guard root.standardizedFileURL.path == root.resolvingSymlinksInPath().standardizedFileURL.path else {
            SteamRuntimeFiles.lastConflict = "a linked Steam folder"
            throw SteamRuntimeFiles.Failure.conflict
        }
        // Existing installs are retained; this trial prepares missing files.
        var unsupportedSHA: String?
        // Round 660 (M139): the supported build that makes way for the one Settings chose (its folder is renamed "Steam.<id>-<sha12>"); any
        // of the builds for any other.
        var switchingFrom: SteamRuntimeFiles.Build?
        let chosen = SteamRuntimeFiles.selected
        if replacing {
            switch SteamRuntimeFiles.clientStatus(drive: drive) {
            case .unsupported(let sha):
                unsupportedSHA = sha
            case .supported:
                guard let installed = SteamRuntimeFiles.installedBuild(drive: drive), installed != chosen else {
                    SteamRuntimeFiles.lastConflict = "the client is a supported build"
                    throw SteamRuntimeFiles.Failure.conflict
                }
                switchingFrom = installed
                unsupportedSHA = installed.clientSHA256
            case .missing:
                SteamRuntimeFiles.lastConflict = "no client is installed"
                throw SteamRuntimeFiles.Failure.conflict
            }
        } else {
            guard !fm.fileExists(atPath: root.appendingPathComponent("steam.exe").path) else {
                SteamRuntimeFiles.lastConflict = "steam.exe already there"
                throw SteamRuntimeFiles.Failure.conflict
            }
        }
        let stage = fm.temporaryDirectory.appendingPathComponent("madeira-runtime-" + UUID().uuidString)
        try fm.createDirectory(at: stage, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: stage) }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil; configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForRequest = 60; configuration.timeoutIntervalForResource = 900
        let session = URLSession(configuration: configuration, delegate: SteamRuntimeRedirects(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var names = Set<String>(), files: [String] = []
        SteamLog.event("[dock-client] download: build \(chosen.id) (\(chosen.packages.count) packages)")
        for (index, package) in chosen.packages.enumerated() {
            try Task.checkCancellation()
            await progress("Getting the client components, part \(index + 1) of \(SteamRuntimeFiles.packages.count)…")
            let url = URL(string: SteamRuntimeFiles.origin + package.file)!
            let (temporary, response) = try await session.download(from: url)
            defer { try? fm.removeItem(at: temporary) }
            guard let http = response as? HTTPURLResponse, http.statusCode == 200,
                  http.url?.host == url.host, http.url?.scheme == "https",
                  (try temporary.resourceValues(forKeys: [.fileSizeKey])).fileSize == package.bytes else {
                throw SteamRuntimeFiles.Failure.invalidPackage
            }
            let archive = try Data(contentsOf: temporary, options: .mappedIfSafe)
            guard Self.hash(archive) == package.sha256 else { throw SteamRuntimeFiles.Failure.invalidPackage }
            await progress("Checking the download…")
            try SteamRuntimeFiles.unpack(archive) { name, bytes in
                guard names.insert(name.lowercased()).inserted else { throw SteamRuntimeFiles.Failure.invalidPackage }
                let file = stage.appendingPathComponent(name)
                try fm.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
                try bytes.write(to: file, options: .atomic)
                files.append(name)
            }
        }
        guard Self.hash(try Data(contentsOf: stage.appendingPathComponent("steamclient64.dll"))) == chosen.clientSHA256,
              files.contains("steam.exe") else { throw SteamRuntimeFiles.Failure.invalidPackage }
        try Task.checkCancellation()
        guard wine_process_is_running() == 0, wineserver_is_running() == 0 else { throw SteamRuntimeFiles.Failure.activeSession }
        await progress("Installing the components into Windows…")
        try Task.checkCancellation()
        guard wine_process_is_running() == 0, wineserver_is_running() == 0 else { throw SteamRuntimeFiles.Failure.activeSession }
        madeira_seed_prefix_if_needed(prefix.path)
        // Preflight all destinations and both hives before publishing anything.
        // A discovery value naming a C:\ folder (or a file in one) without steam.exe
        // points at no Steam client: an emulator's or a removed client's leftover.
        // Branch steam-client (2026-11-21, M1): a value that names Steam for Windows' own folder (SteamDesktop.swift; Steam writes it in
        // lower case with slashes when it runs) is that client's and is put back to the Dock's, as repairRegistry does before a Dock
        // start. Its folder has a steam.exe, so the rule below took it for a live client in the Dock's place and the setup stopped
        // with "Steam files already here conflict".
        let stale: (String) -> Bool = { value in
            if SteamRuntimeFiles.namesDesktopClient(value) { return true }
            guard value.lowercased().hasPrefix("c:\\") else { return false }
            var folder = drive.appendingPathComponent(value.dropFirst(3).replacingOccurrences(of: "\\", with: "/"))
            if [".exe", ".dll"].contains(where: value.lowercased().hasSuffix) { folder.deleteLastPathComponent() }
            return !fm.fileExists(atPath: folder.appendingPathComponent("steam.exe").path)
        }
        var pending: [(URL, Data)] = []
        for (file, machine) in [("system.reg", true), ("user.reg", false)] {
            let url = prefix.appendingPathComponent(file)
            guard url.standardizedFileURL.path == url.resolvingSymlinksInPath().standardizedFileURL.path else {
                throw SteamRuntimeFiles.Failure.conflict
            }
            let text = try String(contentsOf: url, encoding: .utf8)
            pending.append((url, Data(try SteamRuntimeFiles.registry(text, machine: machine, stale: stale).utf8)))
        }
        // Replacing: the old client folder moves aside (a rename: nothing is deleted); the install below then finds an empty folder.
        var renamedClient: URL?
        if let sha = unsupportedSHA {
            do { renamedClient = try SteamRuntimeFiles.moveClientAside(root: root, sha: sha, label: switchingFrom.map { String($0.id) } ?? "unsupported") } catch {
                SteamRuntimeFiles.lastConflict = "the old client folder could not be renamed"
                throw SteamRuntimeFiles.Failure.conflict
            }
            SteamLog.event("[dock-client] replaced: the old client folder is now \(renamedClient?.lastPathComponent ?? "?") (sha256=\(sha))"
                           + (switchingFrom.map { " build \($0.id) -> \(chosen.id)" } ?? ""))
        }
        for name in files {
            let target = try SteamRuntimeFiles.destination(SteamRuntimeFiles.relativeRoot + "/" + name, under: drive)
            if fm.fileExists(atPath: target.path), !fm.contentsEqual(atPath: target.path, andPath: stage.appendingPathComponent(name).path) {
                SteamRuntimeFiles.lastConflict = name
                throw SteamRuntimeFiles.Failure.conflict
            }
        }
        try Task.checkCancellation()
        // No suspension during commit. steam.exe is last, so a check for an installed
        // client never mistakes a partial package for one. A retry accepts
        // identical files left by an interrupted commit, never replaces others.
        for (url, bytes) in pending {
            let backup = url.appendingPathExtension("dock-setup-bak")
            if !fm.fileExists(atPath: backup.path) { try fm.copyItem(at: url, to: backup) }
            try bytes.write(to: url, options: .atomic)
        }
        for name in files.sorted(by: { $0 == "steam.exe" ? false : ($1 == "steam.exe" ? true : $0 < $1) }) {
            let target = try SteamRuntimeFiles.destination(SteamRuntimeFiles.relativeRoot + "/" + name, under: drive)
            if fm.fileExists(atPath: target.path) { continue }
            try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            try fm.moveItem(at: stage.appendingPathComponent(name), to: target)
        }
        // The installed games stay where Dock looks for them: steamapps moves from the renamed folder into the new client folder.
        if let renamedClient, switchingFrom == nil {
            SteamLog.event(SteamRuntimeFiles.moveSteamapps(from: renamedClient, into: root) ? "[dock-client] steamapps moved into the new client folder"
                                                                                              : "[dock-client] steamapps stays in \(renamedClient.lastPathComponent)")
        } else if let renamedClient {
            // Round 660 (M139): between two supported builds the player's saves and settings move along with the games.
            for folder in SteamRuntimeFiles.playerFolders {
                SteamLog.event(SteamRuntimeFiles.moveFolder(folder, from: renamedClient, into: root) ? "[dock-client] \(folder) moved into the new client folder"
                                                                                                     : "[dock-client] \(folder) stays in \(renamedClient.lastPathComponent)")
            }
        }
        await progress("Done. The client components are in place.")
    }

    private static func hash(_ data: Data) -> String { SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() }
}
#endif
