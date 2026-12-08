// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

// Wire fields from Steam's client protocol definitions, not a guarantee that
// Steam will grant either call. The caller checks EResult for both calls.
// https://github.com/SteamTracking/SteamTracking/blob/master/Protobufs/steammessages_player.steamclient.proto
// Do not persist these per-account results across a sign-out or account switch.
enum BCDAchievementWire {
    enum Problem: Error { case invalid, tooLarge, inconsistent }
    struct Item: Equatable {
        var key: UInt32?
        var title = ""
        var description = ""
        var icon = ""
        var grayIcon = ""
        var hidden = false
        var group: UInt32 = 0
        var archived = false
    }
    struct Group {
        var id: UInt32?
        var dlc: UInt32 = 0
        var archived = false
        var developerOnly = false
        var isPublic = false
    }
    struct Schema {
        var items: [Item] = []
        var groups: [Group] = []
        var version: UInt32?
        var hash: UInt32?
    }
    struct UserItem {
        var key: UInt32?
        var unlocked = false
        var unlockTime: UInt32 = 0
    }
    struct UserGroup {
        var id: UInt32?
        var achievable = false
    }
    struct User {
        var items: [UserItem] = []
        var groups: [UserGroup] = []
        var version: UInt32?
        var hash: UInt32?
    }
    enum Unlock: Equatable { case unknown, locked, unlocked(UInt32) }
    struct Row: Equatable {
        var key: UInt32
        var title: String
        var description: String
        var icon: URL?
        var unlock: Unlock
    }

    static func schemaRequest(appID: UInt32, language: String) -> Data {
        var e = ProtobufEncoder()
        e.writeUInt32(fieldNumber: 1, value: appID)
        e.writeString(fieldNumber: 2, value: String(language.prefix(40)))
        return e.data
    }
    static func userRequest(steamID: UInt64, appID: UInt32) -> Data {
        var e = ProtobufEncoder()
        e.writeUInt64(fieldNumber: 1, value: steamID)
        e.writeUInt32(fieldNumber: 2, value: appID)
        return e.data
    }
    private static func check(_ field: UInt32, _ wire: ProtoWireType, expected: [UInt32: ProtoWireType]) throws {
        if let kind = expected[field], kind != wire { throw Problem.invalid }
    }
    private static func number(_ d: inout ProtobufDecoder) throws -> UInt32 {
        guard let n = UInt32(exactly: try d.readVarint()) else { throw Problem.invalid }
        return n
    }
    private static func text(_ d: inout ProtobufDecoder, limit: Int) throws -> String {
        let data = try d.readBytes()
        guard data.count <= limit * 4, let value = String(data: data, encoding: .utf8) else { throw Problem.invalid }
        return String(value.unicodeScalars.filter { $0.value >= 32 || $0.value == 10 }.prefix(limit).map(Character.init))
    }
    private static func bounded(_ data: Data) throws {
        guard data.count <= 4 * 1024 * 1024 else { throw Problem.tooLarge }
    }
    static func schema(_ data: Data) throws -> Schema {
        try bounded(data)
        var result = Schema(), d = ProtobufDecoder(data)
        while let t = try d.readTag() {
            try check(t.fieldNumber, t.wireType, expected: [1: .lengthDelimited, 2: .varint, 3: .lengthDelimited, 4: .varint])
            switch (t.fieldNumber, t.wireType) {
            case (1, .lengthDelimited):
                guard result.items.count < 10000 else { throw Problem.tooLarge }
                result.items.append(try item(d.readBytes()))
            case (2, .varint): result.version = try number(&d)
            case (3, .lengthDelimited):
                guard result.groups.count < 10000 else { throw Problem.tooLarge }
                result.groups.append(try group(d.readBytes()))
            case (4, .varint): result.hash = try number(&d)
            default: try d.skip(wireType: t.wireType)
            }
        }
        return result
    }
    private static func item(_ data: Data) throws -> Item {
        var v = Item(), d = ProtobufDecoder(data)
        while let t = try d.readTag() {
            try check(t.fieldNumber, t.wireType, expected: [2: .lengthDelimited, 3: .lengthDelimited, 4: .lengthDelimited, 5: .lengthDelimited, 6: .varint, 8: .varint, 11: .varint, 12: .varint])
            switch (t.fieldNumber, t.wireType) {
            case (2, .lengthDelimited): v.title = try text(&d, limit: 300)
            case (3, .lengthDelimited): v.description = try text(&d, limit: 1000)
            case (4, .lengthDelimited): v.icon = try text(&d, limit: 2048)
            case (5, .lengthDelimited): v.grayIcon = try text(&d, limit: 2048)
            case (6, .varint): v.hidden = try d.readVarint() != 0
            case (8, .varint): v.key = try number(&d)
            case (11, .varint): v.group = try number(&d)
            case (12, .varint): v.archived = try d.readVarint() != 0
            default: try d.skip(wireType: t.wireType)
            }
        }
        return v
    }
    private static func group(_ data: Data) throws -> Group {
        var v = Group(), d = ProtobufDecoder(data)
        while let t = try d.readTag() {
            try check(t.fieldNumber, t.wireType, expected: [1: .varint, 3: .varint, 4: .varint, 5: .varint, 7: .varint])
            switch (t.fieldNumber, t.wireType) {
            case (1, .varint): v.id = try number(&d)
            case (3, .varint): v.dlc = try number(&d)
            case (4, .varint): v.archived = try d.readVarint() != 0
            case (5, .varint): v.developerOnly = try d.readVarint() != 0
            case (7, .varint): v.isPublic = try d.readVarint() != 0
            default: try d.skip(wireType: t.wireType)
            }
        }
        return v
    }
    static func user(_ data: Data) throws -> User {
        try bounded(data)
        var result = User(), d = ProtobufDecoder(data)
        while let t = try d.readTag() {
            try check(t.fieldNumber, t.wireType, expected: [1: .lengthDelimited, 2: .varint, 3: .varint, 4: .lengthDelimited])
            switch (t.fieldNumber, t.wireType) {
            case (1, .lengthDelimited):
                guard result.items.count < 10000 else { throw Problem.tooLarge }
                result.items.append(try userItem(d.readBytes()))
            case (2, .varint): result.version = try number(&d)
            case (3, .varint): result.hash = try number(&d)
            case (4, .lengthDelimited):
                guard result.groups.count < 10000 else { throw Problem.tooLarge }
                result.groups.append(try userGroup(d.readBytes()))
            default: try d.skip(wireType: t.wireType)
            }
        }
        return result
    }
    private static func userItem(_ data: Data) throws -> UserItem {
        var v = UserItem(), d = ProtobufDecoder(data)
        while let t = try d.readTag() {
            try check(t.fieldNumber, t.wireType, expected: [1: .varint, 2: .varint, 3: .fixed32])
            switch (t.fieldNumber, t.wireType) {
            case (1, .varint): v.key = try number(&d)
            case (2, .varint): v.unlocked = try d.readVarint() != 0
            case (3, .fixed32): v.unlockTime = try d.readFixed32()
            default: try d.skip(wireType: t.wireType)
            }
        }
        return v
    }
    private static func userGroup(_ data: Data) throws -> UserGroup {
        var v = UserGroup(), d = ProtobufDecoder(data)
        while let t = try d.readTag() {
            try check(t.fieldNumber, t.wireType, expected: [1: .varint, 2: .varint])
            switch (t.fieldNumber, t.wireType) {
            case (1, .varint): v.id = try number(&d)
            case (2, .varint): v.achievable = try d.readVarint() != 0
            default: try d.skip(wireType: t.wireType)
            }
        }
        return v
    }
    // Accept Steam-controlled HTTPS image hosts or bare Steam icon filenames (`<appID>/<filename>`).
    static func imageURL(_ value: String, appID: UInt32 = 0) -> URL? {
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if var c = URLComponents(string: trimmed),
           let scheme = c.scheme?.lowercased(),
           (scheme == "https" || scheme == "http"),
           c.user == nil, c.password == nil, c.port == nil,
           let host = c.host?.lowercased(),
           ["cdn.cloudflare.steamstatic.com", "shared.cloudflare.steamstatic.com", "shared.akamai.steamstatic.com",
            "cdn.akamai.steamstatic.com", "cdn.fastly.steamstatic.com", "shared.fastly.steamstatic.com",
            "steamcdn-a.akamaihd.net", "steamcommunity-a.akamaihd.net", "media.steampowered.com"].contains(host) {
            if scheme == "http" { c.scheme = "https" }
            return c.url
        }
        guard appID > 0,
              trimmed.count <= 128,
              !trimmed.hasPrefix("."),
              !trimmed.contains(".."),
              trimmed.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || "._-".contains($0)) }) else {
            return nil
        }
        let filename = trimmed.contains(".") ? trimmed : trimmed + ".jpg"
        return URL(string: "https://shared.fastly.steamstatic.com/community_assets/images/apps/\(appID)/\(filename)")
    }
    static func rows(schema: Schema, user: User?, appID: UInt32 = 0) throws -> [Row] {
        var itemKeys = Set<UInt32>(), groups = [UInt32: Group]()
        for g in schema.groups {
            guard let id = g.id, groups.updateValue(g, forKey: id) == nil else { throw Problem.inconsistent }
        }
        var states = [UInt32: UserItem](), userGroups = [UInt32: UserGroup]()
        var matching = false
        if let user {
            if let a = schema.hash, let b = user.hash { matching = a == b }
            else if let a = schema.version, let b = user.version { matching = a == b }
            if matching {
                for s in user.items {
                    guard let id = s.key, states.updateValue(s, forKey: id) == nil else { throw Problem.inconsistent }
                }
                for g in user.groups {
                    guard let id = g.id, userGroups.updateValue(g, forKey: id) == nil else { throw Problem.inconsistent }
                }
            }
        }
        var out: [Row] = []
        for item in schema.items {
            guard let key = item.key, itemKeys.insert(key).inserted else { throw Problem.inconsistent }
            guard !item.archived else { continue }
            if let group = groups[item.group] {
                guard !group.archived, !group.developerOnly, group.isPublic else { continue }
                // A DLC group is included only when Steam says this account can achieve it.
                if group.dlc != 0 && userGroups[item.group]?.achievable != true { continue }
            } else if item.group != 0 { continue }
            let state: Unlock
            if let s = states[key] { state = s.unlocked ? .unlocked(s.unlockTime) : .locked }
            else { state = .unknown }
            if item.hidden && { if case .unlocked = state { return false }; return true }() { continue }
            let picture: String
            if case .unlocked = state { picture = item.icon.isEmpty ? item.grayIcon : item.icon }
            else { picture = item.grayIcon.isEmpty ? item.icon : item.grayIcon }
            out.append(Row(key: key, title: item.title.isEmpty ? "Achievement" : item.title,
                           description: item.description, icon: imageURL(picture, appID: appID), unlock: state))
        }
        return out
    }
}
