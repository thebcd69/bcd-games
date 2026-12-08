// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
import Foundation

@main struct Checks {
    static func require(_ c: @autoclosure () -> Bool, _ s: String) { if !c() { fatalError(s) } }
    static func entry(_ key: UInt32, _ title: String, hidden: Bool = false, group: UInt32 = 0) -> Data {
        var e = ProtobufEncoder()
        e.writeString(fieldNumber: 2, value: title)
        e.writeString(fieldNumber: 3, value: "Description")
        e.writeString(fieldNumber: 4, value: "https://cdn.cloudflare.steamstatic.com/image.jpg")
        e.writeString(fieldNumber: 5, value: "https://cdn.cloudflare.steamstatic.com/gray.jpg")
        e.writeBool(fieldNumber: 6, value: hidden)
        e.writeUInt32(fieldNumber: 8, value: key)
        e.writeUInt32(fieldNumber: 11, value: group)
        return e.data
    }
    static func state(_ key: UInt32, unlocked: Bool) -> Data {
        var e = ProtobufEncoder()
        e.writeUInt32(fieldNumber: 1, value: key)
        e.writeBool(fieldNumber: 2, value: unlocked)
        if unlocked { e.writeFixed32(fieldNumber: 3, value: 12345) }
        return e.data
    }
    static func main() throws {
        var s = ProtobufEncoder()
        s.writeSubmessage(fieldNumber: 1, value: entry(1, "First"))
        s.writeSubmessage(fieldNumber: 1, value: entry(2, "Secret", hidden: true))
        s.writeSubmessage(fieldNumber: 1, value: entry(3, "DLC", group: 9))
        var group = ProtobufEncoder()
        group.writeUInt32(fieldNumber: 1, value: 9)
        group.writeUInt32(fieldNumber: 3, value: 100)
        group.writeBool(fieldNumber: 7, value: true)
        s.writeSubmessage(fieldNumber: 3, value: group.data)
        s.writeUInt32(fieldNumber: 4, value: 42)
        var u = ProtobufEncoder()
        u.writeSubmessage(fieldNumber: 1, value: state(1, unlocked: false))
        u.writeSubmessage(fieldNumber: 1, value: state(2, unlocked: true))
        u.writeSubmessage(fieldNumber: 1, value: state(3, unlocked: true))
        u.writeUInt32(fieldNumber: 3, value: 42)
        let schema = try BCDAchievementWire.schema(s.data)
        let user = try BCDAchievementWire.user(u.data)
        var rows = try BCDAchievementWire.rows(schema: schema, user: user)
        require(rows.map(\.key) == [1, 2], "secret unlocked, unachievable DLC excluded")
        require(rows[0].unlock == .locked && rows[1].unlock == .unlocked(12345), "user states")
        var ug = ProtobufEncoder()
        ug.writeUInt32(fieldNumber: 1, value: 9)
        ug.writeBool(fieldNumber: 2, value: true)
        u.writeSubmessage(fieldNumber: 4, value: ug.data)
        rows = try BCDAchievementWire.rows(schema: schema, user: BCDAchievementWire.user(u.data))
        require(rows.map(\.key) == [1, 2, 3], "achievable DLC")
        var mismatch = user; mismatch.hash = 43
        rows = try BCDAchievementWire.rows(schema: schema, user: mismatch)
        require(rows.count == 1 && rows[0].unlock == .unknown, "mismatch hides secrets and does not invent locked")
        rows = try BCDAchievementWire.rows(schema: schema, user: nil)
        require(rows.count == 1 && rows[0].unlock == .unknown, "no state")
        require(BCDAchievementWire.imageURL("https://evil.example/image") == nil, "URL host")
        require(BCDAchievementWire.imageURL("https://cdn.cloudflare.steamstatic.com@evil.example/image") == nil, "URL credentials")
        require(BCDAchievementWire.imageURL("d3c06f9e7f9c0ab24fc9bf793932ad245c5ec4e5.jpg", appID: 35140)?.absoluteString
                == "https://shared.fastly.steamstatic.com/community_assets/images/apps/35140/d3c06f9e7f9c0ab24fc9bf793932ad245c5ec4e5.jpg", "bare achievement filename")
        require(BCDAchievementWire.imageURL("deadbeef", appID: 35140)?.absoluteString
                == "https://shared.fastly.steamstatic.com/community_assets/images/apps/35140/deadbeef.jpg", "extensionless filename gets .jpg")
        require(BCDAchievementWire.imageURL("http://cdn.cloudflare.steamstatic.com/image.jpg")?.absoluteString
                == "https://cdn.cloudflare.steamstatic.com/image.jpg", "http Steam CDN upgraded to https")
        require(BCDAchievementWire.imageURL("../evil.jpg", appID: 35140) == nil, "traversal filename rejected")
        require(BCDAchievementWire.imageURL("a/b.jpg", appID: 35140) == nil, "slash in bare filename rejected")
        let bareSchema = try BCDAchievementWire.schema({
            var e = ProtobufEncoder()
            e.writeString(fieldNumber: 2, value: "Bare")
            e.writeString(fieldNumber: 4, value: "color_icon.jpg")
            e.writeUInt32(fieldNumber: 8, value: 7)
            var s = ProtobufEncoder(); s.writeSubmessage(fieldNumber: 1, value: e.data); return s.data
        }())
        let bareRows = try BCDAchievementWire.rows(schema: bareSchema, user: nil, appID: 35140)
        require(bareRows.first?.icon?.absoluteString == "https://shared.fastly.steamstatic.com/community_assets/images/apps/35140/color_icon.jpg", "bare icon falls back from empty grayIcon")
        do { _ = try BCDAchievementWire.schema(Data([10, 5, 1])); fatalError("truncation accepted") } catch {}
        var dupe = user; dupe.items.append(user.items[0])
        do { _ = try BCDAchievementWire.rows(schema: schema, user: dupe); fatalError("duplicate accepted") } catch {}
        let expected: [UInt8] = [8, 42, 18, 7, 101, 110, 103, 108, 105, 115, 104]
        require(Array(BCDAchievementWire.schemaRequest(appID: 42, language: "english")) == expected, "schema request bytes")
        require(Array(BCDAchievementWire.userRequest(steamID: 765, appID: 42)) == [8, 253, 5, 16, 42], "user request bytes")
        print("Achievement wire synthetic checks passed")
    }
}
