// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Darwin
import Foundation

struct BCDGame {}   // Only the file backend runs in this test.

@main enum CheckBCDModPackages {
    static func check(_ message: String, _ condition: @autoclosure () throws -> Bool) throws {
        guard try condition() else { throw BCDModFailure("FAIL: \(message)") }
        print("ok \(message)")
    }

    static func rejects(_ message: String, _ body: () throws -> Void) throws {
        do { try body() }
        catch { print("ok \(message)"); return }
        throw BCDModFailure("FAIL: \(message) accepted")
    }

    static func main() throws {
        let temp = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let fm = FileManager.default
        let root = temp.appendingPathComponent("game")
        let vault = temp.appendingPathComponent("vault")
        let base = root.appendingPathComponent("Data")
        let originals = Data("original game file".utf8)
        let vanilla = base.appendingPathComponent("Vanilla.txt")
        try fm.createDirectory(at: base, withIntermediateDirectories: true)
        try originals.write(to: vanilla)
        let packages = BCDModPackages(root: root, vault: vault)
        let zip = temp.appendingPathComponent("archives/good.zip")
        let scratch = temp.appendingPathComponent("imports")
        let draft = try BCDModImport.read(zip, scratch: scratch)
        try check("real ZIP decompressed and checked", draft.isFolder && draft.allFilePaths == ["data/example.txt"] && draft.totalBytes == 5)
        let largeZip = temp.appendingPathComponent("archives/over-32mib.zip")
        let largeDraft = try BCDModImport.read(largeZip, scratch: scratch)
        try check("over-32 MiB texture ZIP streams cleanly", largeDraft.isFolder && largeDraft.allFilePaths == ["textures/hd_4k.bin"] && largeDraft.totalBytes == UInt64(40 << 20))
        try packages.install(largeDraft, parent: "Data", name: "LargeTex")
        let installedTex = base.appendingPathComponent("LargeTex/textures/hd_4k.bin")
        try check("40 MiB mod installed via disk staging", (try FileManager.default.attributesOfItem(atPath: installedTex.path)[.size] as? UInt64) == UInt64(40 << 20))
        if let largeID = try packages.list().first(where: { $0.name == "LargeTex" })?.id {
            try packages.remove(largeID)
        }
        try check("40 MiB mod removed cleanly", !fm.fileExists(atPath: base.appendingPathComponent("LargeTex").path))
        for fixture in ["unsafe-path", "special-file", "duplicate", "bad-crc", "over-limit", "fomod"] {
            try rejects("rejects \(fixture)") {
                _ = try BCDModImport.read(temp.appendingPathComponent("archives/\(fixture).zip"), scratch: scratch)
            }
        }
        try rejects("existing case-variant path") { try packages.install(draft, parent: "Data", name: "vanilla.txt") }
        try rejects("no implicit shared directory creation") { try packages.install(draft, parent: "Missing/Folder", name: "Maps") }
        try rejects("Windows device names refused") { try packages.install(draft, parent: "Data", name: "COM1.txt") }
        try fm.createSymbolicLink(at: root.appendingPathComponent("Linked"), withDestinationURL: base)
        try rejects("linked game subfolder refused") { try packages.install(draft, parent: "Linked", name: "Maps") }

        try packages.install(draft, parent: "Data", name: "Maps")
        let active = try packages.list()[0]
        let maps = base.appendingPathComponent("Maps")
        let payload = maps.appendingPathComponent("data/example.txt")
        try check("whole new subtree installed, original unchanged", active.presence == .enabled && Data(contentsOf: payload) == Data("hello".utf8) && Data(contentsOf: vanilla) == originals)
        let reopened = BCDModPackages(root: root, vault: vault)
        try check("restart infers enabled from filesystem", reopened.list()[0].presence == .enabled)
        try reopened.setEnabled(active.id, false)
        try check("disable detaches one subtree and is restart safe", reopened.list()[0].presence == .disabled && !fm.fileExists(atPath: maps.path))
        try fm.createDirectory(at: maps, withIntermediateDirectories: false)
        try rejects("enable rejects replacement directory") { try reopened.setEnabled(active.id, true) }
        try check("replacement directory untouched", fm.contentsOfDirectory(atPath: maps.path).isEmpty)
        try fm.removeItem(at: maps)
        try reopened.setEnabled(active.id, true)
        let extra = maps.appendingPathComponent("game-created")
        try fm.createDirectory(at: extra, withIntermediateDirectories: false)
        try rejects("remove keeps an extra empty directory") { try reopened.remove(active.id) }
        try fm.removeItem(at: extra)
        try Data("player-modified".utf8).write(to: payload)
        try rejects("remove preserves changed content") { try reopened.remove(active.id) }
        try reopened.setEnabled(active.id, false)
        try reopened.setEnabled(active.id, true)
        try check("disable and enable keep changed content", Data(contentsOf: payload) == Data("player-modified".utf8))
        try Data("hello".utf8).write(to: payload)
        try reopened.remove(active.id)
        try check("remove only verified imported data", reopened.list().isEmpty && !fm.fileExists(atPath: maps.path) && Data(contentsOf: vanilla) == originals)

        let file = temp.appendingPathComponent("Standalone.txt")
        try Data("separate file".utf8).write(to: file)
        let lone = try BCDModImport.read(file, scratch: scratch)
        try packages.install(lone, parent: "", name: lone.name)
        let entry = try packages.list()[0]
        let live = root.appendingPathComponent(lone.name)
        let linked = root.appendingPathComponent("hard-link")
        guard link(live.path, linked.path) == 0 else { throw POSIXError(.EIO) }
        try check("hard-linked payload fails closed", packages.list()[0].presence == .needsAttention)
        try rejects("disable leaves hard-linked item alone") { try packages.setEnabled(entry.id, false) }
        try fm.removeItem(at: linked)
        try packages.setEnabled(entry.id, false)
        let previousRoot = temp.appendingPathComponent("previous-game")
        try fm.moveItem(at: root, to: previousRoot)
        try fm.createDirectory(at: root, withIntermediateDirectories: false)
        try rejects("parked mod cannot enter a different install root") { try packages.setEnabled(entry.id, true) }
        try check("original game data survived relocated root", Data(contentsOf: previousRoot.appendingPathComponent("Data/Vanilla.txt")) == originals)
        try packages.remove(entry.id)
        try check("parked unmodified mod can be removed after reinstall", packages.list().isEmpty)
    }
}
