// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Darwin
import Foundation

struct BCDGame {}   // Only the core/installer backends run in this host test.

@main enum CheckBCDAspectRatioMods {
    static func check(_ message: String, _ condition: @autoclosure () throws -> Bool) throws {
        guard try condition() else { throw BCDAspectRatioFailure("FAIL: \(message)") }
        print("ok \(message)")
    }

    static func rejects(_ message: String, _ body: () throws -> Void) throws {
        do { try body() }
        catch { print("ok \(message)"); return }
        throw BCDAspectRatioFailure("FAIL: \(message) unexpectedly succeeded")
    }

    static func main() throws {
        let work = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let catalogURL = URL(fileURLWithPath: CommandLine.arguments[2])
        let fm = FileManager.default

        // 1. Parse and validate the full bundled 208-mod catalog.
        let catalogData = try Data(contentsOf: catalogURL)
        let catalog = try BCDAspectRatioCatalog.parse(catalogData)
        try check("catalog has 208 hosted mods + 1 author download", catalog.mods.count == 208 && catalog.authorDownloads.count == 1)
        try check("appID 0 is ignored on Steam lookup", catalog.mod(forSteamAppID: 0) == nil)

        guard let hk = catalog.mod(forSteamAppID: 367520) else { throw BCDAspectRatioFailure("Missing Hollow Knight (367520)") }
        try check("Hollow Knight matched with safe non-graphics overrides", hk.id == "hollow-knight-ultra-wide" && !hk.isGraphicsProxy)

        guard let gow = catalog.mod(forSteamAppID: 1593500) else { throw BCDAspectRatioFailure("Missing God of War (1593500)") }
        try check("God of War flagged as dxgi graphics proxy", gow.isGraphicsProxy && gow.graphicsProxyDLLs == ["dxgi"])

        guard let kh3 = catalog.mod(id: "kingdom-hearts-iii-keyblade-masters-ultrawide") else { throw BCDAspectRatioFailure("Missing KH3") }
        try check("KH3 flagged as d3d11 graphics proxy", kh3.isGraphicsProxy && kh3.graphicsProxyDLLs == ["d3d11"])

        guard let er = catalog.mod(id: "elden-ring-ultrawide-fix") else { throw BCDAspectRatioFailure("Missing Elden Ring") }
        try check("Elden Ring flagged offline-only + launcher_replacement", er.isOfflineOnly && er.launcherReplacement != nil)

        guard let ut = catalog.mod(forSteamAppID: 391540) else { throw BCDAspectRatioFailure("Missing Undertale") }
        try check("Undertale legacy backup_file normalized", ut.effectiveBackups == [BCDAspectRatioBackupEntry(target: "data.win", backup: "data.win.bak")])

        guard let ffx = catalog.mod(forSteamAppID: 359870) else { throw BCDAspectRatioFailure("Missing FFX/X-2") }
        try check("FFX/X-2 recognized as external author_download", ffx.isAuthorDownload)

        for mod in catalog.mods {
            let map = try mod.sourceFileMap()
            guard map.count == mod.files.count else { throw BCDAspectRatioFailure("sourceFileMap count mismatch for \(mod.id)") }
            if mod.source.kind == "archive" {
                guard let path = mod.source.path, let sha = mod.source.sha256, sha.count == 64,
                      BCDAspectRatioCatalog.pinnedRawURL(for: path) != nil else {
                    throw BCDAspectRatioFailure("Invalid archive metadata for \(mod.id)")
                }
            } else if mod.source.kind == "directory" {
                guard let dir = mod.source.path, let hashes = mod.source.fileHashes, hashes.count == mod.files.count,
                      BCDAspectRatioCatalog.pinnedRawURL(for: dir + "/" + mod.files[0]) != nil else {
                    throw BCDAspectRatioFailure("Invalid directory metadata for \(mod.id)")
                }
            }
        }
        print("ok all 208 catalog entries validate sourceFileMap, SHA-256 presence, and pinned URLs")

        // 2. INI Resolution Rewriter tests (pixels, ratio, pixels_string, pixels_string_auto, BOM/CRLF/comments).
        let bomCRLF = Data("\u{FEFF}[Resolution]\r\nWidth = 1920 ; user width\r\nHeight = 1080 # user height\r\nOther = keep\r\n".utf8)
        let pixOut = try BCDAspectRatioINI.rewrite(bomCRLF, width: 1408, height: 648, rules: [
            BCDAspectRatioIniRule(section: "Resolution", widthKey: "Width", heightKey: "Height", kind: .pixels),
        ])
        let pixStr = String(decoding: pixOut.data, as: UTF8.self)
        try check("INI pixels preserves BOM, CRLF, inline comments",
                  pixOut.changed == 2 && pixStr == "\u{FEFF}[Resolution]\r\nWidth = 1408 ; user width\r\nHeight = 648 # user height\r\nOther = keep\r\n")

        let ratioIni = Data("[Aspect]\nRatioW = 16.0\nRatioH = 9.00\n".utf8)
        let ratioOut = try BCDAspectRatioINI.rewrite(ratioIni, width: 1408, height: 648, rules: [
            BCDAspectRatioIniRule(section: "aspect", widthKey: "ratiow", heightKey: "ratioh", kind: .ratio),
        ])
        try check("INI ratio reduces by GCD and preserves decimal places",
                  ratioOut.changed == 2 && String(decoding: ratioOut.data, as: UTF8.self) == "[Aspect]\nRatioW = 176.0\nRatioH = 81.00\n")

        let autoIni = Data("[UserSettings]\nResolution = \"auto\"\n".utf8)
        let autoOut = try BCDAspectRatioINI.rewrite(autoIni, width: 1568, height: 720, rules: [
            BCDAspectRatioIniRule(section: "UserSettings", widthKey: "Resolution", heightKey: "", kind: .pixelsStringAuto),
        ])
        try check("INI pixelsStringAuto rewrites quoted auto preserving quotes",
                  autoOut.changed == 1 && String(decoding: autoOut.data, as: UTF8.self) == "[UserSettings]\nResolution = \"1568x720\"\n")

        let strIni = Data("[UserSettings]\nResolution = '2560x1440'\n".utf8)
        let strOut = try BCDAspectRatioINI.rewrite(strIni, width: 1408, height: 648, rules: [
            BCDAspectRatioIniRule(section: "UserSettings", widthKey: "Resolution", heightKey: "", kind: .pixelsString),
        ])
        try check("INI pixelsString rewrites single-quoted WxH preserving quotes",
                  strOut.changed == 1 && String(decoding: strOut.data, as: UTF8.self) == "[UserSettings]\nResolution = '1408x648'\n")

        try rejects("INI rewriter rejects files > 256 KiB") {
            _ = try BCDAspectRatioINI.rewrite(Data(repeating: 0x41, count: 300_000), width: 1408, height: 648, rules: [])
        }

        // 3. Surgical WINEDLLOVERRIDES merge & revert tests.
        let parsedMulti = BCDAspectRatioOverrides.parseCatalogOverrides(["dinput8,d3d11=n,b", "dinput8=n,b"])
        try check("parseCatalogOverrides deduplicates comma-separated native-first entries", parsedMulti == ["dinput8", "d3d11"])

        let merge1 = try BCDAspectRatioOverrides.apply(dlls: ["dinput8", "version"], to: "galaxy64=;version=n,b")
        try check("overrides merge preserves switched-off and pre-existing native-first",
                  merge1.added == ["dinput8"] && merge1.line == "galaxy64=;version,dinput8=n,b")
        let revert1 = BCDAspectRatioOverrides.revert(added: merge1.added, from: merge1.line)
        try check("overrides revert removes ONLY mod-added DLL", revert1 == "galaxy64=;version=n,b")

        let mergeEmpty = try BCDAspectRatioOverrides.apply(dlls: ["winhttp"], to: nil)
        try check("overrides apply on empty line", mergeEmpty.added == ["winhttp"] && mergeEmpty.line == "winhttp=n,b")
        try check("overrides revert back to empty", BCDAspectRatioOverrides.revert(added: mergeEmpty.added, from: mergeEmpty.line).isEmpty)

        try rejects("overrides refuses DLL explicitly switched off") {
            _ = try BCDAspectRatioOverrides.apply(dlls: ["dinput8"], to: "dinput8=")
        }

        // 4. Archive installer: destination + mirror + INI sync + ASI log cleanup + clean remove.
        let archives = work.appendingPathComponent("archives", isDirectory: true)
        func archiveSHA(_ name: String) throws -> String {
            try String(contentsOf: archives.appendingPathComponent("\(name).sha256"), encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        }

        let gameA = work.appendingPathComponent("game-a", isDirectory: true)
        let vaultA = work.appendingPathComponent("vault-a", isDirectory: true)
        try fm.createDirectory(at: gameA.appendingPathComponent("AT/Binaries/Win64"), withIntermediateDirectories: true)
        try fm.createDirectory(at: gameA.appendingPathComponent("dlc/Remaster/AT/Binaries/Win64"), withIntermediateDirectories: true)

        let kakarotMod = BCDAspectRatioModEntry(
            id: "kakarot-test", name: "Kakarot Test", steamAppId: "851850",
            installDir: "Kakarot", executable: "AT/Binaries/Win64/AT.exe", executableAlternatives: nil,
            source: BCDAspectRatioSourceSpec(
                kind: "archive", path: "kakarot-sample.zip", sha256: try archiveSHA("kakarot-sample"),
                destination: "AT/Binaries/Win64", archiveRoot: nil, fileHashes: nil, page: nil
            ),
            files: ["AT/Binaries/Win64/winhttp.dll", "AT/Binaries/Win64/DBZK_ARFix.asi", "AT/Binaries/Win64/DBZK_ARFix.ini"],
            backups: nil, backupFile: nil,
            iniFile: "AT/Binaries/Win64/DBZK_ARFix.ini",
            iniResolution: [BCDAspectRatioIniResolutionEntry(section: "Resolution", width: "Width", height: "Height", kind: "pixels")],
            iniResolutionStrings: nil, wineDllOverrides: ["winhttp=n,b"],
            credits: nil, displayTags: nil, offlineOnly: nil, launcherReplacement: nil,
            mirrorDestinations: ["dlc/Remaster/AT/Binaries/Win64"], manual: nil
        )

        let installerA = BCDAspectRatioInstaller(root: gameA, vault: vaultA)
        let recA = try installerA.installFromArchive(
            mod: kakarotMod,
            archiveURL: archives.appendingPathComponent("kakarot-sample.zip"),
            resolution: (1408, 648),
            addedDllOverrides: ["winhttp"]
        )
        try check("archive install writes primary + mirrored files and manifest",
                  recA.installedFiles.count == 6 && recA.iniFiles.count == 2 && installerA.hasAnyInstalledMod())
        let primaryIni = try String(contentsOf: gameA.appendingPathComponent("AT/Binaries/Win64/DBZK_ARFix.ini"), encoding: .utf8)
        let mirrorIni = try String(contentsOf: gameA.appendingPathComponent("dlc/Remaster/AT/Binaries/Win64/DBZK_ARFix.ini"), encoding: .utf8)
        try check("primary and mirrored INI rewritten to 1408x648",
                  primaryIni.contains("Width = 1408") && primaryIni.contains("Height = 648") && mirrorIni == primaryIni)

        _ = try installerA.syncResolution(mod: kakarotMod, width: 1568, height: 720)
        let syncedPrimary = try String(contentsOf: gameA.appendingPathComponent("AT/Binaries/Win64/DBZK_ARFix.ini"), encoding: .utf8)
        let syncedMirror = try String(contentsOf: gameA.appendingPathComponent("dlc/Remaster/AT/Binaries/Win64/DBZK_ARFix.ini"), encoding: .utf8)
        try check("syncResolution updates primary + mirrored INI to 1568x720",
                  syncedPrimary.contains("Width = 1568") && syncedMirror.contains("Height = 720"))

        // Simulate ASI loader log written during gameplay.
        let fakeLog = gameA.appendingPathComponent("AT/Binaries/Win64/DBZK_ARFix.log")
        try Data("asi log".utf8).write(to: fakeLog)
        let revertedA = try installerA.remove(mod: kakarotMod)
        try check("remove deletes mod files + ASI log + manifest and returns added overrides",
                  revertedA == ["winhttp"] && !installerA.hasAnyInstalledMod()
                  && !fm.fileExists(atPath: fakeLog.path)
                  && !fm.fileExists(atPath: gameA.appendingPathComponent("AT/Binaries/Win64/winhttp.dll").path)
                  && !fm.fileExists(atPath: gameA.appendingPathComponent("dlc/Remaster/AT/Binaries/Win64/winhttp.dll").path))

        // 5. Legacy backup_file replacement (Undertale data.win) + missing backup refusal.
        let gameB = work.appendingPathComponent("game-b", isDirectory: true)
        let vaultB = work.appendingPathComponent("vault-b", isDirectory: true)
        try fm.createDirectory(at: gameB, withIntermediateDirectories: true)
        let vanillaDataWin = Data("VANILLA_UNDERTALE_DATA".utf8)
        let dataWinURL = gameB.appendingPathComponent("data.win")
        let dataBakURL = gameB.appendingPathComponent("data.win.bak")
        try vanillaDataWin.write(to: dataWinURL)

        let undertaleMod = BCDAspectRatioModEntry(
            id: "undertale-test", name: "Undertale Test", steamAppId: "391540",
            installDir: "Undertale", executable: "UNDERTALE.exe", executableAlternatives: nil,
            source: BCDAspectRatioSourceSpec(
                kind: "archive", path: "undertale-sample.zip", sha256: try archiveSHA("undertale-sample"),
                destination: nil, archiveRoot: nil, fileHashes: nil, page: nil
            ),
            files: ["data.win"], backups: nil, backupFile: "data.win.bak",
            iniFile: nil, iniResolution: nil, iniResolutionStrings: nil, wineDllOverrides: [],
            credits: nil, displayTags: nil, offlineOnly: nil, launcherReplacement: nil,
            mirrorDestinations: nil, manual: nil
        )
        let installerB = BCDAspectRatioInstaller(root: gameB, vault: vaultB)
        _ = try installerB.installFromArchive(mod: undertaleMod, archiveURL: archives.appendingPathComponent("undertale-sample.zip"), resolution: nil, addedDllOverrides: [])
        try check("backup_file replaces data.win and backs up exact original",
                  (try Data(contentsOf: dataWinURL)) == Data("MODDED_WIDESCREEN_DATA_WIN".utf8)
                  && (try Data(contentsOf: dataBakURL)) == vanillaDataWin)

        // Move backup aside and confirm remove refuses safely.
        let savedBak = work.appendingPathComponent("saved.bak")
        try fm.moveItem(at: dataBakURL, to: savedBak)
        try rejects("remove refuses when original .bak is missing") {
            _ = try installerB.remove(mod: undertaleMod)
        }
        try fm.moveItem(at: savedBak, to: dataBakURL)
        _ = try installerB.remove(mod: undertaleMod)
        try check("remove restores vanilla data.win byte-for-byte and removes .bak",
                  (try Data(contentsOf: dataWinURL)) == vanillaDataWin && !fm.fileExists(atPath: dataBakURL.path))

        // 6. Launcher replacement (Elden Ring style).
        let gameC = work.appendingPathComponent("game-c", isDirectory: true)
        let vaultC = work.appendingPathComponent("vault-c", isDirectory: true)
        try fm.createDirectory(at: gameC.appendingPathComponent("Game"), withIntermediateDirectories: true)
        let vanillaLauncher = Data("EAC_PROTECTED_LAUNCHER".utf8)
        let launcherURL = gameC.appendingPathComponent("Game/start_protected_game.exe")
        let launcherBakURL = gameC.appendingPathComponent("Game/start_protected_game-old.exe")
        try vanillaLauncher.write(to: launcherURL)

        let eldenMod = BCDAspectRatioModEntry(
            id: "elden-test", name: "Elden Test", steamAppId: "1245620",
            installDir: "ELDEN RING", executable: "Game/eldenring.exe", executableAlternatives: nil,
            source: BCDAspectRatioSourceSpec(
                kind: "archive", path: "elden-sample.zip", sha256: try archiveSHA("elden-sample"),
                destination: nil, archiveRoot: nil, fileHashes: nil, page: nil
            ),
            files: ["Game/dinput8.dll", "Game/start_game_in_offline_mode.exe"],
            backups: nil, backupFile: nil, iniFile: nil, iniResolution: nil, iniResolutionStrings: nil,
            wineDllOverrides: ["dinput8=n,b"], credits: nil, displayTags: nil, offlineOnly: true,
            launcherReplacement: BCDAspectRatioLauncherReplacement(
                source: "Game/start_game_in_offline_mode.exe",
                target: "Game/start_protected_game.exe",
                backup: "Game/start_protected_game-old.exe"
            ),
            mirrorDestinations: nil, manual: nil
        )
        let installerC = BCDAspectRatioInstaller(root: gameC, vault: vaultC)
        _ = try installerC.installFromArchive(mod: eldenMod, archiveURL: archives.appendingPathComponent("elden-sample.zip"), resolution: nil, addedDllOverrides: ["dinput8"])
        try check("launcher replacement backs up EAC launcher and places offline launcher",
                  (try Data(contentsOf: launcherURL)) == Data("OFFLINE_LAUNCHER_BYTES".utf8)
                  && (try Data(contentsOf: launcherBakURL)) == vanillaLauncher)
        _ = try installerC.remove(mod: eldenMod)
        try check("launcher replacement remove restores original launcher and deletes offline launcher + dinput8",
                  (try Data(contentsOf: launcherURL)) == vanillaLauncher
                  && !fm.fileExists(atPath: launcherBakURL.path)
                  && !fm.fileExists(atPath: gameC.appendingPathComponent("Game/start_game_in_offline_mode.exe").path)
                  && !fm.fileExists(atPath: gameC.appendingPathComponent("Game/dinput8.dll").path))

        // 7. Directory-source mod (Ninja Gaiden Sigma 2 style) + hash verification.
        let dirModRoot = work.appendingPathComponent("dir-mod", isDirectory: true)
        let dirHashes = try JSONDecoder().decode([String: String].self, from: Data(contentsOf: dirModRoot.appendingPathComponent("hashes.json")))
        let gameD = work.appendingPathComponent("game-d", isDirectory: true)
        let vaultD = work.appendingPathComponent("vault-d", isDirectory: true)
        try fm.createDirectory(at: gameD, withIntermediateDirectories: true)
        let dirMod = BCDAspectRatioModEntry(
            id: "ng2-test", name: "NG2 Test", steamAppId: "1580790",
            installDir: "NG2", executable: "NG2.exe", executableAlternatives: nil,
            source: BCDAspectRatioSourceSpec(
                kind: "directory", path: "Ninja Gaiden Sigma 2/NG2 Aspect Ratio", sha256: nil,
                destination: nil, archiveRoot: nil, fileHashes: dirHashes, page: nil
            ),
            files: ["dinput8.dll", "NinjaGaidenMCFix.asi", "NinjaGaidenMCFix.ini"],
            backups: nil, backupFile: nil, iniFile: "NinjaGaidenMCFix.ini",
            iniResolution: [BCDAspectRatioIniResolutionEntry(section: "Custom Resolution", width: "Width", height: "Height", kind: "pixels")],
            iniResolutionStrings: nil, wineDllOverrides: ["dinput8=n,b"],
            credits: nil, displayTags: nil, offlineOnly: nil, launcherReplacement: nil, mirrorDestinations: nil, manual: nil
        )
        let installerD = BCDAspectRatioInstaller(root: gameD, vault: vaultD)
        let localDirMap = [
            "dinput8.dll": dirModRoot.appendingPathComponent("dinput8.dll"),
            "NinjaGaidenMCFix.asi": dirModRoot.appendingPathComponent("NinjaGaidenMCFix.asi"),
            "NinjaGaidenMCFix.ini": dirModRoot.appendingPathComponent("NinjaGaidenMCFix.ini"),
        ]
        _ = try installerD.installFromDirectoryFiles(mod: dirMod, downloadedFiles: localDirMap, resolution: (1408, 648), addedDllOverrides: ["dinput8"])
        let ngIni = try String(contentsOf: gameD.appendingPathComponent("NinjaGaidenMCFix.ini"), encoding: .utf8)
        try check("directory-source mod verifies per-file SHA-256 and rewrites INI", ngIni.contains("Width = 1408") && ngIni.contains("Height = 648"))
        _ = try installerD.remove(mod: dirMod)
        try check("directory-source mod removes cleanly", !fm.fileExists(atPath: gameD.appendingPathComponent("dinput8.dll").path))

        // 8. Security & conflict rejections.
        let gameSec = work.appendingPathComponent("game-sec", isDirectory: true)
        let vaultSec = work.appendingPathComponent("vault-sec", isDirectory: true)
        try fm.createDirectory(at: gameSec.appendingPathComponent("AT/Binaries/Win64"), withIntermediateDirectories: true)
        let installerSec = BCDAspectRatioInstaller(root: gameSec, vault: vaultSec)

        try rejects("bad SHA-256 rejected before unpack") {
            let bad = BCDAspectRatioModEntry(
                id: "bad-sha", name: "Bad", steamAppId: "1", installDir: "G", executable: "g.exe", executableAlternatives: nil,
                source: BCDAspectRatioSourceSpec(kind: "archive", path: "kakarot-sample.zip", sha256: String(repeating: "0", count: 64), destination: nil, archiveRoot: nil, fileHashes: nil, page: nil),
                files: ["winhttp.dll"], backups: nil, backupFile: nil, iniFile: nil, iniResolution: nil, iniResolutionStrings: nil,
                wineDllOverrides: [], credits: nil, displayTags: nil, offlineOnly: nil, launcherReplacement: nil, mirrorDestinations: nil, manual: nil
            )
            _ = try installerSec.installFromArchive(mod: bad, archiveURL: archives.appendingPathComponent("kakarot-sample.zip"), resolution: nil, addedDllOverrides: [])
        }

        try rejects("zip-slip archive rejected") {
            let slip = BCDAspectRatioModEntry(
                id: "slip", name: "Slip", steamAppId: "1", installDir: "G", executable: "g.exe", executableAlternatives: nil,
                source: BCDAspectRatioSourceSpec(kind: "archive", path: "zip-slip.zip", sha256: try archiveSHA("zip-slip"), destination: nil, archiveRoot: nil, fileHashes: nil, page: nil),
                files: ["../outside.dll"], backups: nil, backupFile: nil, iniFile: nil, iniResolution: nil, iniResolutionStrings: nil,
                wineDllOverrides: [], credits: nil, displayTags: nil, offlineOnly: nil, launcherReplacement: nil, mirrorDestinations: nil, manual: nil
            )
            _ = try installerSec.installFromArchive(mod: slip, archiveURL: archives.appendingPathComponent("zip-slip.zip"), resolution: nil, addedDllOverrides: [])
        }

        try rejects("symlink inside ZIP rejected") {
            let sym = BCDAspectRatioModEntry(
                id: "sym", name: "Sym", steamAppId: "1", installDir: "G", executable: "g.exe", executableAlternatives: nil,
                source: BCDAspectRatioSourceSpec(kind: "archive", path: "symlink-zip.zip", sha256: try archiveSHA("symlink-zip"), destination: nil, archiveRoot: nil, fileHashes: nil, page: nil),
                files: ["evil.dll"], backups: nil, backupFile: nil, iniFile: nil, iniResolution: nil, iniResolutionStrings: nil,
                wineDllOverrides: [], credits: nil, displayTags: nil, offlineOnly: nil, launcherReplacement: nil, mirrorDestinations: nil, manual: nil
            )
            _ = try installerSec.installFromArchive(mod: sym, archiveURL: archives.appendingPathComponent("symlink-zip.zip"), resolution: nil, addedDllOverrides: [])
        }

        // Pre-existing conflicting file (not in backups) must NOT be overwritten.
        let existingDll = gameSec.appendingPathComponent("AT/Binaries/Win64/winhttp.dll")
        try Data("OTHER_USER_MOD_DLL".utf8).write(to: existingDll)
        try rejects("unknown pre-existing file conflict refused without overwriting") {
            _ = try installerSec.installFromArchive(mod: kakarotMod, archiveURL: archives.appendingPathComponent("kakarot-sample.zip"), resolution: (1408, 648), addedDllOverrides: ["winhttp"])
        }
        try check("conflicting user DLL stayed completely intact", (try Data(contentsOf: existingDll)) == Data("OTHER_USER_MOD_DLL".utf8))

        // Symlink pre-planted in game folder must be rejected.
        try fm.removeItem(at: existingDll)
        try fm.createSymbolicLink(atPath: existingDll.path, withDestinationPath: "/tmp")
        try rejects("symlink inside game folder rejected") {
            _ = try installerSec.installFromArchive(mod: kakarotMod, archiveURL: archives.appendingPathComponent("kakarot-sample.zip"), resolution: (1408, 648), addedDllOverrides: ["winhttp"])
        }

        print("PASS: all aspect ratio mod checks passed")
    }
}
