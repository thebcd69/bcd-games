#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright 2026 thebcd69 (BCD)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Host checks for BCDDriveFolderCleaner (fast permanent drive_c folder deletion)."""
import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

R = Path(__file__).resolve().parents[2]
APP = R / "app/Madeira"

ap = argparse.ArgumentParser()
ap.add_argument("--require-swift", action="store_true")
args = ap.parse_args()

failures = 0


def check(cond, label, detail=""):
    global failures
    print(("PASS: " if cond else "FAIL: ") + label + (f"\n      {detail}" if detail and not cond else ""))
    if not cond:
        failures += 1


HEADER = (
    "// SPDX-License-Identifier: GPL-3.0-only\n"
    "// Copyright 2026 thebcd69 (BCD)\n"
    "// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.\n"
)

cleaner_src = (APP / "BCDDriveFolderCleaner.swift").read_text()
pbx = (R / "app/Madeira.xcodeproj/project.pbxproj").read_text()
settings_live = (APP / "BCDSettingsLive.swift").read_text()
page_live = (APP / "BCDGamePageLive.swift").read_text()
sections = (APP / "BCDSettingsSections.swift").read_text()

check(cleaner_src.startswith(HEADER), "BCDDriveFolderCleaner.swift keeps BCD's licence header")
check("import UIKit" not in cleaner_src and "import SwiftUI" not in cleaner_src,
      "BCDDriveFolderCleaner.swift stays Foundation/Darwin-only")
check(pbx.count("/* BCDDriveFolderCleaner.swift in Sources */") == 2
      and pbx.count("path = BCDDriveFolderCleaner.swift;") == 1,
      "project.pbxproj builds BCDDriveFolderCleaner.swift")
check("wine_process_is_running() != 0" in settings_live
      and "wineserver_is_running() != 0" in settings_live
      and "GameMover.shared.moving != nil" in settings_live
      and "SteamOwnedLibrary.shared.hasStorageWork" in settings_live
      and "BCDContentQueue.shared.hasWork" in settings_live
      and "storageBusyReason()" in page_live,
      "both surfaces check runtime idle lock (wine, wineserver, GameMover, Steam, ContentQueue)")
check("focusCancel: true" in sections and "BCDDriveFolderEntry" in sections,
      "Settings > Storage confirms permanent deletion with Cancel focused")

DRIVER = r'''
import Foundation

var failures = 0
func check(_ ok: Bool, _ label: String) {
    print((ok ? "PASS: " : "FAIL: ") + label)
    if !ok { failures += 1 }
}
func rejects(_ label: String, _ body: () throws -> Void) {
    do { try body(); check(false, label) } catch { check(true, label) }
}

let fm = FileManager.default
let tmp = fm.temporaryDirectory.appendingPathComponent("bcd-cleaner-" + UUID().uuidString)
try fm.createDirectory(at: tmp, withIntermediateDirectories: true)
defer { try? fm.removeItem(at: tmp) }

let drive = tmp.appendingPathComponent("drive_c", isDirectory: true)
let outside = tmp.appendingPathComponent("outside", isDirectory: true)
try fm.createDirectory(at: outside, withIntermediateDirectories: true)
try Data("keep-outside".utf8).write(to: outside.appendingPathComponent("secret.sav"))

let dirs = [
    "windows/System32",
    "users/mobile/Documents",
    "ProgramData/BCD",
    "Program Files/Common Files",
    "Program Files/Internet Explorer",
    "Program Files (x86)/Steam/steamapps/common/Foo",
    "Program Files/Epic Games/Bar",
    "GOG Games/Tracked",
    "itch",
    "Program Files/EA Games/DeadSpace",
    "Program Files/Electronic Arts",
    "Program Files (x86)/Battle.net",
    "External/USBDrive/Game",
    "bcd-games",
    "bcd-launchers",
    "steamapps",
    "Games/StoreTrackedGame",
    "Games/MyGame/bin/win64",
    "MyRootGame",
]
for rel in dirs {
    try fm.createDirectory(at: drive.appendingPathComponent(rel), withIntermediateDirectories: true)
}
try Data("save".utf8).write(to: drive.appendingPathComponent("users/mobile/Documents/player.sav"))
try Data("exe".utf8).write(to: drive.appendingPathComponent("Games/MyGame/bin/win64/game.exe"))
try Data("exe".utf8).write(to: drive.appendingPathComponent("MyRootGame/game.exe"))
try Data("exe".utf8).write(to: drive.appendingPathComponent("foo.exe"))
try Data("exe".utf8).write(to: drive.appendingPathComponent("Games/foo.exe"))
try Data("text".utf8).write(to: drive.appendingPathComponent("Games/notadir.txt"))
try fm.createSymbolicLink(at: drive.appendingPathComponent("Games/EscapeLink"), withDestinationURL: outside)
try fm.createSymbolicLink(at: drive.appendingPathComponent("Games/SaveLink"), withDestinationURL: drive.appendingPathComponent("users/mobile/Documents"))

let extra: Set<String> = ["Games/StoreTrackedGame"]
let refused = [
    "", ".", "..", "../outside", "windows", "Windows/System32",
    "users", "users/mobile/Documents", "ProgramData", "Program Files", "Program Files (x86)",
    "Program Files/Common Files", "Program Files/Internet Explorer",
    "Program Files (x86)/Steam", "Program Files (x86)/Steam/steamapps/common/Foo",
    "Program Files/Epic Games", "Program Files/Epic Games/Bar",
    "GOG Games", "GOG Games/Tracked", "itch",
    "Program Files/EA Games", "Program Files/EA Games/DeadSpace",
    "Program Files/Electronic Arts", "Program Files (x86)/Battle.net",
    "External", "External/USBDrive/Game", "bcd-games", "bcd-launchers", "steamapps",
    "Games/StoreTrackedGame", "Games/EscapeLink", "Games/SaveLink", "Games/notadir.txt",
]
for target in refused {
    rejects("refuses \(target.debugDescription)") {
        _ = try BCDDriveFolderCleaner.deleteFolder(relativePath: target, in: drive, extraProtected: extra)
    }
}
check(fm.fileExists(atPath: outside.appendingPathComponent("secret.sav").path)
      && fm.fileExists(atPath: drive.appendingPathComponent("users/mobile/Documents/player.sav").path)
      && fm.fileExists(atPath: drive.appendingPathComponent("Games/StoreTrackedGame").path),
      "refused deletions leave protected and external files untouched")

// Scan only finds deletable user folders
let scanned = BCDDriveFolderCleaner.scanDeletableFolders(
    in: drive,
    extraProtected: extra,
    libraryEntries: [(title: "My Game", relativePath: "Games/MyGame/bin/win64/game.exe")]
)
let scannedPaths = Set(scanned.map(\.relativePath))
check(scannedPaths == Set(["Games/MyGame", "MyRootGame"]), "scan lists only safe user folders: \(scannedPaths)")
check(scanned.first(where: { $0.relativePath == "Games/MyGame" })?.linkedGames == ["My Game"], "scan links library entry to parent folder")

// Game folder resolution
check(BCDDriveFolderCleaner.gameFolder(forRelativePath: "Games/MyGame/bin/win64/game.exe", drive: drive, extraProtected: extra) == "Games/MyGame",
      "gameFolder walks up past binary folders")
check(BCDDriveFolderCleaner.gameFolder(forRelativePath: "MyRootGame/game.exe", drive: drive, extraProtected: extra) == "MyRootGame",
      "gameFolder accepts top-level game folder")
check(BCDDriveFolderCleaner.gameFolder(forRelativePath: "foo.exe", drive: drive, extraProtected: extra) == nil,
      "gameFolder refuses drive_c root executable")
check(BCDDriveFolderCleaner.gameFolder(forRelativePath: "Games/foo.exe", drive: drive, extraProtected: extra) == nil,
      "gameFolder refuses shared Games container executable")
check(BCDDriveFolderCleaner.gameFolder(forRelativePath: "windows/system32/notepad.exe", drive: drive, extraProtected: extra) == nil,
      "gameFolder refuses Windows system executable")

// 1,500-file fast permanent deletion with internal symlinks (must not traverse into outside or users/)
let big = drive.appendingPathComponent("Games/CopiedGame", isDirectory: true)
for dirIndex in 0..<15 {
    let sub = big.appendingPathComponent("sub_\(dirIndex)", isDirectory: true)
    try fm.createDirectory(at: sub, withIntermediateDirectories: true)
    for fileIndex in 0..<100 {
        try Data("payload-\(dirIndex)-\(fileIndex)".utf8).write(to: sub.appendingPathComponent("f_\(fileIndex).bin"))
    }
}
try fm.createSymbolicLink(at: big.appendingPathComponent("outside_link"), withDestinationURL: outside)
try fm.createSymbolicLink(at: big.appendingPathComponent("user_save_link"), withDestinationURL: drive.appendingPathComponent("users/mobile/Documents"))

var lastFraction = 0.0
let deleted = try BCDDriveFolderCleaner.deleteFolder(relativePath: "Games/CopiedGame", in: drive, extraProtected: extra) { _, _, f in
    lastFraction = max(lastFraction, f)
}
check(!fm.fileExists(atPath: big.path) && deleted.files == 1502 && lastFraction == 1.0,
      "deletes 1500 files + 2 internal symlinks permanently and reports 1.0 progress (got files=\(deleted.files))")
check(fm.fileExists(atPath: outside.appendingPathComponent("secret.sav").path)
      && fm.fileExists(atPath: drive.appendingPathComponent("users/mobile/Documents/player.sav").path),
      "symlink non-traversal keeps outside and users sentinel files untouched")

// Orphaned tombstone sweep cleans real tombstones and ignores symlink tombstones
let orphanDir = drive.appendingPathComponent(".bcd-deleting-orphan", isDirectory: true)
try fm.createDirectory(at: orphanDir, withIntermediateDirectories: true)
try Data("x".utf8).write(to: orphanDir.appendingPathComponent("a.bin"))
let linkTombstone = drive.appendingPathComponent(".bcd-deleting-sym")
try fm.createSymbolicLink(at: linkTombstone, withDestinationURL: outside)
BCDDriveFolderCleaner.sweepOrphanedTombstones(in: drive)
check(!fm.fileExists(atPath: orphanDir.path) && fm.fileExists(atPath: outside.appendingPathComponent("secret.sav").path),
      "tombstone sweep removes leftover tombstones without following symlinks")

exit(failures == 0 ? 0 : 1)
'''

swiftc = shutil.which("swiftc")
if sys.platform != "darwin" or not swiftc:
    check(not args.require_swift, "macOS with swiftc available")
else:
    with tempfile.TemporaryDirectory(prefix="bcd-cleaner-") as tmp:
        d = Path(tmp)
        (d / "main.swift").write_text(DRIVER)
        comp = subprocess.run([swiftc, "-swift-version", "5", "-sanitize=address",
                               str(d / "main.swift"), str(APP / "BCDDriveFolderCleaner.swift"),
                               "-o", str(d / "check")], capture_output=True, text=True)
        check(comp.returncode == 0, "BCDDriveFolderCleaner compiles on host", comp.stderr[-3000:])
        if comp.returncode == 0:
            run = subprocess.run([str(d / "check")], capture_output=True, text=True, timeout=120)
            print(run.stdout, end="")
            check(run.returncode == 0, "every cleaner host test passes", run.stderr[-2000:])

sys.exit(0 if failures == 0 else 1)
