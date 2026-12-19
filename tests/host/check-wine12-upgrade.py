#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Exhaustive host verification for BCDWineUpgrade (11.4 -> 12.0-rc2 zero-loss in-place upgrade)
and single-engine dual-Wine removal invariants."""
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
UPGRADE_SWIFT = ROOT / "app/Madeira/WineRuntime/BCDWineUpgrade.swift"

HARNESS = r'''
import Foundation
import Darwin

func expect(_ cond: Bool, _ msg: String) {
    if !cond {
        fputs("FAIL: \(msg)\n", stderr)
        exit(1)
    }
}

func writeFile(_ url: URL, _ text: String) throws {
    try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
    try text.write(to: url, atomically: true, encoding: .utf8)
}

func readFile(_ url: URL) -> String? {
    try? String(contentsOf: url, encoding: .utf8)
}

func lstatExists(_ url: URL) -> Bool {
    var st = stat()
    return Darwin.lstat(url.path, &st) == 0
}

let fm = FileManager.default
let root = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
    .appendingPathComponent("bcd-upgrade-test-\(UUID().uuidString)", isDirectory: true)
try fm.createDirectory(at: root, withIntermediateDirectories: true)
defer { try? fm.removeItem(at: root) }

// ---------------------------------------------------------------------------
// 1. Fresh install (no hives yet): does not create backup, marks freshPrefix,
//    then after seeding markFreshPrefixIfUnstamped writes marker -> fast path.
// ---------------------------------------------------------------------------
do {
    let base = root.appendingPathComponent("case1-fresh", isDirectory: true)
    let docs = base.appendingPathComponent("Documents", isDirectory: true)
    let supp = base.appendingPathComponent("AppSupport", isDirectory: true)
    let prefix = docs.appendingPathComponent("wine", isDirectory: true)
    try fm.createDirectory(at: docs, withIntermediateDirectories: true)
    try fm.createDirectory(at: supp, withIntermediateDirectories: true)

    let r1 = try BCDWineUpgrade.prepare(prefix: prefix, documents: docs, applicationSupport: supp)
    expect(r1.freshPrefix, "case1: expected freshPrefix=true")
    expect(r1.backupName == nil, "case1: fresh install should not create backup")
    expect(!lstatExists(prefix.appendingPathComponent(BCDWineUpgrade.backupRootName)), "case1: no backup folder")

    // Simulate madeira_seed_prefix_if_needed writing hives
    try writeFile(prefix.appendingPathComponent("system.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent("user.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent("userdef.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent(".update-timestamp"), "1700000000\n")
    BCDWineUpgrade.markFreshPrefixIfUnstamped(prefix: prefix)

    let r2 = try BCDWineUpgrade.prepare(prefix: prefix, documents: docs, applicationSupport: supp)
    expect(r2.alreadyCurrent, "case1: second launch must hit O(1) fast path")
    expect(!lstatExists(prefix.appendingPathComponent(BCDWineUpgrade.backupRootName)), "case1: still no 11.4 backup")
    print("ok   1. fresh install + fast path")
}

// ---------------------------------------------------------------------------
// 2. Real Wine 11.4 user upgrade with Steam, Epic, GOG, Local, External games,
//    saves, custom Windows user profile `mobile`, user-installed runtimes
//    (XNA/PhysX/OpenAL/DX2010), Mono, Gecko, Fonts, .bcd-setup-state.json,
//    dangling 11.4 bundle symlinks, legacy .app/Wine12/ symlinks, user symlinks,
//    and transient dock files.
// ---------------------------------------------------------------------------
do {
    let base = root.appendingPathComponent("case2-w11-upgrade", isDirectory: true)
    let docs = base.appendingPathComponent("Documents", isDirectory: true)
    let supp = base.appendingPathComponent("AppSupport", isDirectory: true)
    let prefix = docs.appendingPathComponent("wine", isDirectory: true)
    let drive = prefix.appendingPathComponent("drive_c", isDirectory: true)

    let sysReg = "WINE REGISTRY Version 2\n[Software\\\\Valve\\\\Steam]\n\"SteamPath\"=\"C:\\\\Program Files (x86)\\\\Steam\"\n"
    let usrReg = "WINE REGISTRY Version 2\n[Software\\\\CustomGame]\n\"SaveSlot\"=\"slot1\"\n"
    let defReg = "WINE REGISTRY Version 2\n"
    let setupState = "{\"managed\":{\"winver\":\"win10\"}}\n"
    try writeFile(prefix.appendingPathComponent("system.reg"), sysReg)
    try writeFile(prefix.appendingPathComponent("user.reg"), usrReg)
    try writeFile(prefix.appendingPathComponent("userdef.reg"), defReg)
    try writeFile(prefix.appendingPathComponent(".update-timestamp"), "1700000000\n")
    try writeFile(prefix.appendingPathComponent(".bcd-setup-state.json"), setupState)

    // User games, saves, configs, runtimes (MUST ALL SURVIVE BYTE-FOR-BYTE!)
    let preservedFiles: [(String, String)] = [
        ("drive_c/users/mobile/Documents/My Games/Skyrim/save1.ess", "SKYRIM_SAVE_BYTES"),
        ("drive_c/users/madeira/AppData/Roaming/EldenRing/ER0000.sl2", "ELDEN_SAVE_BYTES"),
        ("drive_c/Program Files (x86)/Steam/steamapps/common/Crysis/Crysis.exe", "STEAM_GAME"),
        ("drive_c/GOG Games/Witcher3/witcher3.exe", "GOG_GAME"),
        ("drive_c/Epic Games/Hades/Hades.exe", "EPIC_GAME"),
        ("drive_c/Games/MyLocalGame/game.exe", "LOCAL_GAME"),
        ("drive_c/ProgramData/BCD/Runtimes/status.txt", "openal=installed\nphysx=installed\ndx2010=installed\n"),
        ("drive_c/windows/system32/OpenAL32.dll", "USER_INSTALLED_OPENAL"),
        ("drive_c/windows/syswow64/d3dx9_43.dll", "USER_INSTALLED_DX2010"),
        ("drive_c/windows/Fonts/custom-user-font.ttf", "USER_FONT"),
        ("drive_c/windows/mono/mono-2.0/lib/mono/4.5/mscorlib.dll", "USER_MONO"),
        ("drive_c/windows/system32/gecko/2.47.4/wine_gecko/xul.dll", "USER_GECKO"),
        ("drive_c/windows/Installer/1234.msi", "USER_MSI"),
    ]
    for (rel, content) in preservedFiles {
        try writeFile(prefix.appendingPathComponent(rel), content)
    }
    try writeFile(docs.appendingPathComponent("bcd.cfg"), "vram = 2304\n")
    try writeFile(docs.appendingPathComponent("bcd-library.json"), "{\"version\":1,\"entries\":[]}\n")

    // Plant symlinks in Wine's DLL farms:
    let sys32 = drive.appendingPathComponent("windows/system32", isDirectory: true)
    let sysx64 = drive.appendingPathComponent("windows/sysx64", isDirectory: true)
    try fm.createDirectory(at: sys32, withIntermediateDirectories: true)
    try fm.createDirectory(at: sysx64, withIntermediateDirectories: true)

    // (a) Dangling old 11.4 bundle symlink (e.g. removed test exe) -> MUST be pruned!
    let dangling11 = sys32.appendingPathComponent("cube.exe")
    try fm.createSymbolicLink(atPath: dangling11.path,
                              withDestinationPath: "/var/containers/Bundle/Application/OLD-UUID/Madeira.app/aarch64-windows/cube.exe")
    // (b) Live legacy .app/Wine12/ symlink -> MUST be pruned!
    let fakeLegacyTarget = base.appendingPathComponent("Madeira.app/Wine12/arm64ec-windows/tftrace-x64.dll")
    try writeFile(fakeLegacyTarget, "LEGACY")
    let legacyWine12Link = sysx64.appendingPathComponent("tftrace-x64.dll")
    try fm.createSymbolicLink(atPath: legacyWine12Link.path, withDestinationPath: fakeLegacyTarget.path)
    // (c) Live current bundle symlink -> MUST be kept!
    let fakeCurrentTarget = base.appendingPathComponent("Madeira.app/arm64ec-windows/ntdll.dll")
    try writeFile(fakeCurrentTarget, "CURRENT_NTDLL")
    let currentLink = sysx64.appendingPathComponent("ntdll.dll")
    try fm.createSymbolicLink(atPath: currentLink.path, withDestinationPath: fakeCurrentTarget.path)
    // (d) User-created non-bundle symlink (even dangling, e.g. unmounted save drive) -> MUST NEVER be pruned!
    let userLink = sys32.appendingPathComponent("my-custom-mod.dll")
    try fm.createSymbolicLink(atPath: userLink.path, withDestinationPath: "/private/var/mobile/Documents/MyMods/mod.dll")

    // Transient files at drive_c root -> MUST be cleaned
    try writeFile(drive.appendingPathComponent("madeira-dock.txt"), "stale\n")
    try writeFile(drive.appendingPathComponent("rpm-poison.log"), "poison\n")

    let r = try BCDWineUpgrade.prepare(prefix: prefix, documents: docs, applicationSupport: supp)
    expect(!r.alreadyCurrent && !r.freshPrefix, "case2: expected real upgrade")
    expect(r.backupName != nil, "case2: backup must be created")
    expect(r.prunedLinks == 2, "case2: expected 2 pruned links, got \(r.prunedLinks)")
    expect(r.cleanedTransients == 2, "case2: expected 2 cleaned transients, got \(r.cleanedTransients)")

    // Verify hives stayed 100% byte-identical AND were backed up identically!
    expect(readFile(prefix.appendingPathComponent("system.reg")) == sysReg, "case2: system.reg changed")
    expect(readFile(prefix.appendingPathComponent("user.reg")) == usrReg, "case2: user.reg changed")
    expect(readFile(prefix.appendingPathComponent("userdef.reg")) == defReg, "case2: userdef.reg changed")
    expect(readFile(prefix.appendingPathComponent(".bcd-setup-state.json")) == setupState, "case2: setup-state changed")
    let bdir = prefix.appendingPathComponent(BCDWineUpgrade.backupRootName).appendingPathComponent(r.backupName!)
    expect(readFile(bdir.appendingPathComponent("system.reg")) == sysReg, "case2: backup system.reg mismatch")
    expect(readFile(bdir.appendingPathComponent("user.reg")) == usrReg, "case2: backup user.reg mismatch")
    expect(readFile(bdir.appendingPathComponent(".bcd-setup-state.json")) == setupState, "case2: backup setup-state mismatch")

    // Verify ALL user games, saves, configs, runtimes survived byte-for-byte!
    for (rel, content) in preservedFiles {
        expect(readFile(prefix.appendingPathComponent(rel)) == content, "case2: lost or corrupted \(rel)")
    }
    expect(readFile(docs.appendingPathComponent("bcd.cfg")) == "vram = 2304\n", "case2: bcd.cfg changed")
    expect(readFile(docs.appendingPathComponent("bcd-library.json")) == "{\"version\":1,\"entries\":[]}\n", "case2: library changed")

    // Verify symlink sweep precision
    expect(!lstatExists(dangling11), "case2: dangling 11.4 bundle link should be pruned")
    expect(!lstatExists(legacyWine12Link), "case2: legacy .app/Wine12 link should be pruned")
    expect(lstatExists(currentLink), "case2: live current bundle link must stay")
    expect(lstatExists(userLink), "case2: user non-bundle symlink must NEVER be pruned")
    expect(!lstatExists(drive.appendingPathComponent("madeira-dock.txt")), "case2: madeira-dock.txt not cleaned")
    expect(!lstatExists(drive.appendingPathComponent("rpm-poison.log")), "case2: rpm-poison.log not cleaned")

    // Verify marker + journal cleanup + idempotency
    expect(readFile(prefix.appendingPathComponent(BCDWineUpgrade.engineMarkerName)) == BCDWineUpgrade.engineMarkerPayload, "case2: marker missing")
    expect(!lstatExists(prefix.appendingPathComponent(BCDWineUpgrade.journalName)), "case2: journal not removed")
    let rAgain = try BCDWineUpgrade.prepare(prefix: prefix, documents: docs, applicationSupport: supp)
    expect(rAgain.alreadyCurrent, "case2: second run must be O(1) fast path")
    print("ok   2. Wine 11.4 -> 12.0-rc2 in-place upgrade (zero loss, backup, surgical symlink sweep)")
}

// ---------------------------------------------------------------------------
// 3. 0.1.1015-1018 dual-Wine tester: Library/Application Support/BCD-Wine12-Library
//    contains relative symlinks into Documents/wine/drive_c/<name>!
//    Retiring the mirror MUST unlink symlinks directly and NEVER delete a single
//    byte inside Documents/wine/drive_c!
// ---------------------------------------------------------------------------
do {
    let base = root.appendingPathComponent("case3-dual-mirror", isDirectory: true)
    let docs = base.appendingPathComponent("Documents", isDirectory: true)
    let supp = base.appendingPathComponent("Library/Application Support", isDirectory: true)
    let prefix = docs.appendingPathComponent("wine", isDirectory: true)
    let drive = prefix.appendingPathComponent("drive_c", isDirectory: true)
    let mirror = supp.appendingPathComponent("BCD-Wine12-Library", isDirectory: true)

    try writeFile(prefix.appendingPathComponent("system.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent("user.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent("userdef.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent(".update-timestamp"), "1700000000\n")

    // Real user data inside Documents/wine/drive_c
    try writeFile(drive.appendingPathComponent("Program Files (x86)/Steam/steamapps/common/RDR2/RDR2.exe"), "RDR2_GAME")
    try writeFile(drive.appendingPathComponent("users/madeira/Documents/Rockstar Games/save.dat"), "RDR2_SAVE")
    try writeFile(drive.appendingPathComponent("GOG Games/Cyberpunk/cp.exe"), "CP_GAME")
    try writeFile(drive.appendingPathComponent("Games/Indies/game.exe"), "INDIE_GAME")

    // Build exact 1015-1018 mirror structure with relative symlinks into Documents/wine/drive_c
    let mirrorDrive = mirror.appendingPathComponent("drive_c", isDirectory: true)
    let mirrorDos = mirror.appendingPathComponent("dosdevices", isDirectory: true)
    try fm.createDirectory(at: mirrorDrive.appendingPathComponent("windows/system32"), withIntermediateDirectories: true)
    try fm.createDirectory(at: mirrorDos, withIntermediateDirectories: true)
    try writeFile(mirror.appendingPathComponent("system.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(mirror.appendingPathComponent(".bcd-wine12-ready"), "bcd-shared-v1\n")
    try writeFile(mirrorDrive.appendingPathComponent("windows/system32/private.dll"), "MIRROR_PRIVATE")
    for name in ["Program Files (x86)", "users", "GOG Games", "Games"] {
        try fm.createSymbolicLink(atPath: mirrorDrive.appendingPathComponent(name).path,
                                  withDestinationPath: "../../../../Documents/wine/drive_c/\(name)")
    }
    try fm.createSymbolicLink(atPath: mirrorDos.appendingPathComponent("c:").path, withDestinationPath: "../drive_c")

    let r = try BCDWineUpgrade.prepare(prefix: prefix, documents: docs, applicationSupport: supp)
    expect(r.retiredSharedMirror, "case3: shared mirror must be retired")
    expect(!lstatExists(mirror), "case3: BCD-Wine12-Library must be removed")

    // Verify EVERY single real file in Documents/wine/drive_c is 100% untouched!
    expect(readFile(drive.appendingPathComponent("Program Files (x86)/Steam/steamapps/common/RDR2/RDR2.exe")) == "RDR2_GAME", "case3: RDR2 lost!")
    expect(readFile(drive.appendingPathComponent("users/madeira/Documents/Rockstar Games/save.dat")) == "RDR2_SAVE", "case3: RDR2 save lost!")
    expect(readFile(drive.appendingPathComponent("GOG Games/Cyberpunk/cp.exe")) == "CP_GAME", "case3: GOG game lost!")
    expect(readFile(drive.appendingPathComponent("Games/Indies/game.exe")) == "INDIE_GAME", "case3: Local game lost!")
    print("ok   3. 1015-1018 BCD-Wine12-Library symlink-safe retirement (ZERO real files touched)")
}

// ---------------------------------------------------------------------------
// 4. Legacy Documents/BCD-Wine12 (Isolated Lab):
//    (a) With user game in Games/ -> MUST BE PRESERVED UNTOUCHED!
//    (b) Empty lab with no user games and no custom bcd.cfg -> safely cleaned.
// ---------------------------------------------------------------------------
do {
    let base = root.appendingPathComponent("case4a-lab-with-game", isDirectory: true)
    let docs = base.appendingPathComponent("Documents", isDirectory: true)
    let supp = base.appendingPathComponent("AppSupport", isDirectory: true)
    let prefix = docs.appendingPathComponent("wine", isDirectory: true)
    let lab = docs.appendingPathComponent("BCD-Wine12", isDirectory: true)
    try writeFile(prefix.appendingPathComponent("system.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent(".bcd-wine-engine"), BCDWineUpgrade.engineMarkerPayload)
    try writeFile(lab.appendingPathComponent("wine/drive_c/Games/TestGame/test.exe"), "LAB_GAME")

    let r = try BCDWineUpgrade.prepare(prefix: prefix, documents: docs, applicationSupport: supp)
    expect(r.preservedLabGames && !r.cleanedEmptyLab, "case4a: lab with user games must be preserved")
    expect(readFile(lab.appendingPathComponent("wine/drive_c/Games/TestGame/test.exe")) == "LAB_GAME", "case4a: lab game deleted!")

    let baseB = root.appendingPathComponent("case4b-empty-lab", isDirectory: true)
    let docsB = baseB.appendingPathComponent("Documents", isDirectory: true)
    let suppB = baseB.appendingPathComponent("AppSupport", isDirectory: true)
    let prefixB = docsB.appendingPathComponent("wine", isDirectory: true)
    let labB = docsB.appendingPathComponent("BCD-Wine12", isDirectory: true)
    try writeFile(prefixB.appendingPathComponent("system.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefixB.appendingPathComponent(".bcd-wine-engine"), BCDWineUpgrade.engineMarkerPayload)
    try fm.createDirectory(at: labB.appendingPathComponent("wine/drive_c/Games"), withIntermediateDirectories: true)
    try writeFile(labB.appendingPathComponent("bcd-log.txt"), "old lab log\n")

    let rB = try BCDWineUpgrade.prepare(prefix: prefixB, documents: docsB, applicationSupport: suppB)
    expect(rB.cleanedEmptyLab && !rB.preservedLabGames, "case4b: empty lab should be cleaned")
    expect(!lstatExists(labB), "case4b: empty lab folder still exists")
    print("ok   4. Documents/BCD-Wine12 lab preservation (with games) & empty cleanup")
}

// ---------------------------------------------------------------------------
// 5. Crash recovery mid-upgrade: leftover .bcd-wine-upgrade.journal + .tmp
//    backup dir from a simulated power loss / kill -> recovers cleanly!
// ---------------------------------------------------------------------------
do {
    let base = root.appendingPathComponent("case5-crash-recovery", isDirectory: true)
    let docs = base.appendingPathComponent("Documents", isDirectory: true)
    let supp = base.appendingPathComponent("AppSupport", isDirectory: true)
    let prefix = docs.appendingPathComponent("wine", isDirectory: true)
    try writeFile(prefix.appendingPathComponent("system.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent("user.reg"), "WINE REGISTRY Version 2\n")
    try writeFile(prefix.appendingPathComponent(".bcd-wine-upgrade.journal"), "in-progress\n")
    let partialTmp = prefix.appendingPathComponent(".bcd-wine11-backup/20261217-120000.tmp", isDirectory: true)
    try writeFile(partialTmp.appendingPathComponent("system.reg"), "PARTIAL")

    let r = try BCDWineUpgrade.prepare(prefix: prefix, documents: docs, applicationSupport: supp)
    expect(r.backupName != nil && !r.backupName!.hasSuffix(".tmp"), "case5: must create clean backup")
    expect(!lstatExists(partialTmp), "case5: leftover .tmp backup must be cleaned")
    expect(!lstatExists(prefix.appendingPathComponent(BCDWineUpgrade.journalName)), "case5: journal must be cleared")
    expect(readFile(prefix.appendingPathComponent(BCDWineUpgrade.engineMarkerName)) == BCDWineUpgrade.engineMarkerPayload, "case5: engine marker must be written")
    print("ok   5. crash-recovery after interrupted upgrade")
}

print("ALL BCDWineUpgrade CHECKS PASSED")
'''


def check_no_dual_remnants():
    app = ROOT / "app/Madeira"
    forbidden = [
        "BCD_DUAL_WINE",
        "bcd_wine_is_experimental",
        "bcd_wine_is_shared",
        "bcd_wine_is_lab",
        "bcd_wine_select_on_launch",
        "BCDWineTrial",
        "BCDWineLibrary",
        "Wine 11.4 · Current engine",
        "Wine 12 · Shared library",
        "Isolated lab",
    ]
    hits = []
    for path in sorted(app.rglob("*")):
        if not path.is_file() or path.suffix not in (".swift", ".m", ".h", ".c"):
            continue
        if path.name in ("AutoTuneRules.generated.swift",):
            continue
        text = path.read_text(errors="ignore")
        for needle in forbidden:
            if needle in text:
                hits.append(f"{path.relative_to(ROOT)}: contains {needle!r}")
    if hits:
        sys.exit("Dual-Wine remnants found:\n  " + "\n  ".join(hits))
    print("ok   0. zero dual-Wine / Wine 11.4 UI remnants in app/Madeira")


def check_upgrade_wired():
    cv = (ROOT / "app/Madeira/ContentView.swift").read_text()
    assert "BCDWineUpgrade.prepareForLaunch()" in cv, "ContentView.swift missing BCDWineUpgrade.prepareForLaunch()"
    assert "BCDWineUpgrade.markFreshPrefixIfUnstamped(" in cv, "ContentView.swift missing markFreshPrefixIfUnstamped()"
    assert cv.index("BCDWineUpgrade.prepareForLaunch()") < cv.index("self.startWineserver()"), \
        "BCDWineUpgrade.prepareForLaunch() must run before startWineserver()"
    pbx = (ROOT / "app/Madeira.xcodeproj/project.pbxproj").read_text()
    assert "WineRuntime/BCDWineUpgrade.swift" in pbx, "BCDWineUpgrade.swift not in project.pbxproj"
    assert "BCDWineLibrary.swift" not in pbx, "Old BCDWineLibrary.swift still in project.pbxproj"
    assert "gecko-x64" in pbx, "gecko-x64 folder reference missing from project.pbxproj"
    print("ok   6. ContentView.swift & project.pbxproj wiring verified")


if __name__ == "__main__":
    check_no_dual_remnants()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        main_swift = tmp_path / "main.swift"
        exe = tmp_path / "upgrade-test"
        main_swift.write_text(HARNESS)
        subprocess.run(["swiftc", "-O", str(UPGRADE_SWIFT), str(main_swift), "-o", str(exe)], check=True)
        subprocess.run([str(exe)], check=True)
    check_upgrade_wired()
    print("PASS check-wine12-upgrade.py")
