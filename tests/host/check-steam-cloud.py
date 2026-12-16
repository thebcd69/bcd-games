#!/usr/bin/env python3
# Portions copyright 2026 125hz: code taken from https://github.com/willfaust/Madeira (pull request #237)
# under GPL-3.0-or-later and modified for BCD in October 2026. See THIRD-PARTY-NOTICES.md.
# Portions copyright 2026 intraducine and David Brookes: code taken from https://github.com/willfaust/Madeira (pull request #464)
# under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
"""Steam Cloud sync decisions (app/Madeira/SteamCloud.swift SteamCloudPlan); no Steam runs. Compiles
the production SteamCloudEntry and SteamCloudPlan and checks what each comparison leads to against
the record of the last sync: one-sided changes are copied, two-sided ones wait for a choice, and a
save synced before that is now missing on this device is a choice whose mark keeps a new save of
that name from going up over the cloud's copy unasked (the reset-prefix case), and runs the
production comparison (SteamCloudPaths, SteamCloudAudit) over a synthetic prefix: a save folder
named with {64BitSteamID} gets a cloud name with the ID filled in, the name the cloud lists for
that file. Source checks: Steam Cloud is on unless Settings › Steam turns it off, and off stops every
check, transfer and Play prompt; turning it back on starts clean; a game not checked yet syncs before
Play, every upload that replaces a cloud file backs up the cloud's copy first, and backups are in
Documents.
"""
from pathlib import Path
import os, shutil, subprocess, sys, tempfile

root = Path(__file__).resolve().parents[2]
app = root / 'app/Madeira'
SWIFTC = os.environ.get('SWIFTC') or shutil.which('swiftc') or str(Path.home() / '.local/share/swiftly/bin/swiftc')
failures = 0


def require(condition, label):
    global failures
    print(('PASS: ' if condition else 'FAIL: ') + label)
    if not condition:
        failures += 1


cloud = (app / 'SteamCloud.swift').read_text()
owned = (app / 'SteamOwnedLibrary.swift').read_text()
compare = cloud[cloud.index('// MARK: - Where a cloud path lives in the Wine prefix'):cloud.index('// MARK: - Download')]
plan = cloud[cloud.index('// MARK: - What to do with a comparison'):cloud.index('// MARK: - Upload')]
state = cloud[cloud.index('// MARK: - State the interface shows'):]

# ------------------------------------------------------------------ static
require('SteamSignIn.flag("MADEIRA_STEAM_CLOUD", default: true)' in owned,
        'Steam Cloud is on unless turned off (env.MADEIRA_STEAM_CLOUD = 0)')
games = (app / 'SteamGames.swift').read_text()
accounts = (app / 'BCDAccountsLive.swift').read_text()
require('cloudOn: SteamCloudSetting.shared.on' in accounts and 'func setCloud(_ on: Bool) { SteamCloudSetting.shared.on = on }' in accounts,
        "BCD's Accounts settings have the Steam Cloud saves switch (SteamCloudSetting)")
require('MadeiraConfig.set("env.MADEIRA_STEAM_CLOUD", on ? nil : "0")' in games
        and 'SteamOwnedLibrary.shared.cloudTurnedOff()' in games,
        'the switch is kept in madeira.cfg and turning it off reaches the library')
hold = owned[owned.index('func cloudHold('):owned.index('// MARK: Upload and quit')]
require('guard Self.cloudEnabled else { noteCloudOff(); return nil }' in hold
        and 'guard Self.cloudPlayCheck else { return nil }' in hold,
        'off: Play neither waits nor asks')
page = (app / 'BCDGamePageLive.swift').read_text()
store = (app / 'BCDLiveStore.swift').read_text()
front = (app / 'BCDLiveFrontEnd.swift').read_text()
require('static var cloudQuitEnabled: Bool { cloudEnabled &&' in owned and 'if SteamOwnedLibrary.cloudEnabled { cloud(id, into: &d) }' in page
        and 'SteamOwnedLibrary.cloudEnabled ? SteamOwnedLibrary.shared.cloudUndecided.map(BCDLiveID.steam) : []' in store
        and 'SteamOwnedLibrary.cloudEnabled ? .cloud : nil' in front,
        "off: BCD's game page section, the library's note and the upload button are hidden")
require('guard !inSession, Self.cloudEnabled else { throw CancellationError() }' in owned
        and 'guard Self.cloudEnabled, !cloudBusy.contains(appID)' in owned,
        'off: a running transfer stops between files and no choice is applied')
turned_on = owned[owned.index('func cloudTurnedOn()'):owned.index('func cloudTurnedOff()')]
require('cloud.removeAll()' in turned_on and 'cloudAudited = false' in turned_on
        and turned_on.index('cloudBusy.isEmpty') < turned_on.index('cloud.removeAll()'),
        'turning it back on drops earlier results and syncs again once running transfers ended')
require(owned.count('"[steam-cloud] off (setting)"') == 1 and 'private var cloudOffLogged = false' in owned,
        'off is logged once per app run')
require(cloud.count('return URL(string: "https://" + host + (path.hasPrefix("/") ? path : "/" + path))') == 2
        and '(https ? "https://" : "http://")' not in cloud,
        'saves and request headers always go over https, whatever use_https says (download and upload URLs)')
require('guard let state = cloud[appID] else { return .stale }' in owned,
        'Play on a game not checked yet in this app run syncs it first, without asking')
upload = owned[owned.index('private func upload(_ appID: Int'):owned.index('// MARK: Before Play')]
require(upload.index('cloudFile(appID, entry)') < upload.index('.cloudBeginAppUploadBatch'),
        "an upload fetches the cloud's copy of every file it replaces before the batch opens")
require('appendingPathComponent("cloud", isDirectory: true)' in upload,
        "the cloud's copies go to the backup's cloud/ folder")
require('urls(for: .documentDirectory' in owned and '"Steam Cloud Backups"' in owned,
        'backups are in Documents (Files › Madeira › Steam Cloud Backups)')
require('$0.kind == .cloudOnly' in owned[owned.index('func resolveCloud'):owned.index('private func download(')],
        "keeping this device's side leaves a missing save missing instead of uploading nothing")
download = owned[owned.index('private func download('):owned.index('private func cloudFile(')]
require(download.index('let revision = cloudAccessRevision') < download.index('try await cloudFile(appID, entry)')
        < download.index('!inSession, cloudAccessRevision == revision else')
        < download.index('SteamCloudTransfer.place(file'),
        'a fetched save cannot replace a live game save after the session changes')
require(download.index('account == Self.accountKey(SteamSignIn.accountName)') < download.index('recordBaseline(appID, settled:'),
        'a stale transfer does not commit its baseline for another account')
require('prefix-profile source=\\(user.how) candidates=\\(user.candidates)' in owned,
        'when several profiles exist the save diagnostics record how the one in use was selected')
compare_path = owned[owned.index('func checkCloud('):owned.index('func syncCloud(')]
require(compare_path.index('let revision = cloudAccessRevision') < compare_path.index('await Task.detached')
        < compare_path.index('guard isCurrent() else { return nil }', compare_path.index('await Task.detached'))
        < compare_path.index('recordBaseline(appID'),
        'a completed audit checks its session revision before planning transfers')
require(download.index('changedSinceCheck') < download.index('SteamCloudTransfer.place(file'),
        'a save that appeared or changed during download is not replaced')
require(upload.index('guard sha == entry.localSHA') < upload.index('.cloudClientBeginFileUpload'),
        'only the exact bytes seen in the comparison can be uploaded')
sync = owned[owned.index('func syncCloud('):owned.index('func resolveCloud(')]
require(sync.index('await download(') < sync.index('guard cloudAccessRevision == revision') < sync.index('await upload('),
        'a mixed sync cannot upload a previous account or session plan after the download suspends')
require(sync.index('await checkCloud(appID)') < sync.index('cloudAccessRevision == revision else') < sync.index('await download('),
        'a stale comparison cannot start either transfer')
require(upload.index('guard isCurrent() else', upload.index('SteamCloudTransfer.send('))
        < upload.index('.cloudClientCommitFileUpload'),
        'upload blocks that finish after access changed cannot commit the stale file')

# ------------------------------------------------------------------ Swift
main = r'''
import Foundation
import CryptoKit
enum SteamAppInfo {
    struct SaveFile: Equatable { var root: String; var path: String; var pattern: String; var recursive: Bool; var platforms: [String] }
    struct RootOverride: Equatable { var root: String; var os: String; var useInstead: String; var addPath: String }
}
struct SteamCloudFile { var prefix: String; var name: String; var sha: Data; var timestamp: UInt64; var size: UInt64; var persistState: UInt32
    var path: String { prefix + name } }
struct SteamCloudListing { var changeNumber: UInt64 = 0; var files: [SteamCloudFile] = [] }

var failed = 0
func check(_ ok: Bool, _ label: String) { print((ok ? "PASS: " : "FAIL: ") + label); if !ok { failed += 1 } }

var reconnected = SteamCloudState()
reconnected.phase = .failed("storage unavailable")
reconnected.checked = Date()
reconnected.problem = "old provider error"
reconnected.conflicts = [SteamCloudEntry(path: "save.dat", kind: .cloudOnly)]
let savedConflicts = reconnected.conflicts
reconnected.retryFailedCheck()
check(reconnected.phase == .ready && reconnected.checked == nil && reconnected.problem == nil,
      "reconnected storage requires a fresh cloud audit instead of retaining its failed check")
check(reconnected.conflicts == savedConflicts, "reconnect preserves unresolved save decisions")
reconnected.phase = .uploading(done: 1, of: 2)
let uploading = reconnected
reconnected.retryFailedCheck()
check(reconnected == uploading, "reconnect does not disturb an active cloud transfer")

func sha(_ byte: UInt8) -> Data { Data(repeating: byte, count: 20) }
func hex(_ byte: UInt8) -> String { SteamCloudPlan.hex(sha(byte)) }
let path = "%WinAppDataLocalLow%Studio/Game/save.dat"
let key = path.lowercased()
func e(_ kind: SteamCloudEntry.Kind, cloud: UInt8? = nil, local: UInt8? = nil) -> SteamCloudEntry {
    var x = SteamCloudEntry(path: path, kind: kind)
    if let cloud { x.cloudSHA = sha(cloud) }
    if let local { x.localSHA = sha(local) }
    return x
}
func plan(_ x: SteamCloudEntry, _ known: String?) -> SteamCloudPlan {
    SteamCloudPlan.make(audit: SteamCloudAudit(entries: [x]), baseline: known.map { [key: $0] } ?? [:])
}
func only(_ p: SteamCloudPlan) -> String {
    p.download.count == 1 && p.upload.isEmpty && p.conflicts.isEmpty ? "download"
    : p.upload.count == 1 && p.download.isEmpty && p.conflicts.isEmpty ? "upload"
    : p.conflicts.count == 1 && p.download.isEmpty && p.upload.isEmpty ? "ask"
    : p.download.isEmpty && p.upload.isEmpty && p.conflicts.isEmpty ? "nothing" : "mixed"
}

// One-sided changes are copied; two-sided ones and no record wait for a choice.
check(only(plan(e(.differ, cloud: 1, local: 2), hex(1))) == "upload", "changed on this device only: uploaded")
check(only(plan(e(.differ, cloud: 2, local: 1), hex(1))) == "download", "changed in the cloud only: downloaded")
check(only(plan(e(.differ, cloud: 2, local: 3), hex(1))) == "ask", "changed on both sides: a choice")
check(only(plan(e(.differ, cloud: 2, local: 3), nil)) == "ask", "different with no record: a choice")
// Build 623 (upstream Madeira #472, Jelly-RayTian): a save that could not be read has no checksum; it is never uploaded or
// overwritten unasked, and a read error gives no partial digest.
check(only(plan(e(.differ, cloud: 1), hex(1))) == "ask", "an unreadable save with an unchanged cloud copy: a choice, not an upload")
check(only(plan(e(.differ, cloud: 2), hex(1))) == "ask", "an unreadable save with a changed cloud copy: a choice")
do {
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("bcd-cloud-sha-\(getpid())", isDirectory: true)
    try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    let file = dir.appendingPathComponent("save.dat")
    let big = Data((0..<(3 << 20) + 5).map { UInt8(truncatingIfNeeded: $0 &* 31) })
    try! big.write(to: file)
    let empty = dir.appendingPathComponent("empty.dat")
    try! Data().write(to: empty)
    check(SteamCloudAudit.sha1(of: file) == Data(Insecure.SHA1.hash(data: big)), "a readable save of several chunks: its whole SHA-1")
    check(SteamCloudAudit.sha1(of: empty) == Data(Insecure.SHA1.hash(data: Data())), "an empty save: the SHA-1 of nothing")
    check(SteamCloudAudit.sha1(of: dir.appendingPathComponent("missing.dat")) == nil, "a missing save: no checksum")
    check(SteamCloudAudit.sha1(of: dir) == nil, "a read error (a folder where the save should be): no checksum, not a partial digest")
    try? FileManager.default.removeItem(at: dir)
}
check(only(plan(e(.cloudOnly, cloud: 1), nil)) == "download", "new in the cloud: downloaded")
check(only(plan(e(.localOnly, local: 1), nil)) == "upload", "new on this device: uploaded")
check(only(plan(e(.localOnly, local: 1), hex(1))) == "nothing", "deleted in the cloud: not sent back")
let same = plan(e(.same, cloud: 4, local: 4), SteamCloudPlan.missingMark + hex(1))
check(only(same) == "nothing" && same.settled[key] == hex(4), "identical on both sides: recorded, replacing any mark")

// Synced before, missing on this device now: a choice, and the record is marked.
let lost = plan(e(.cloudOnly, cloud: 1), hex(1))
check(only(lost) == "ask", "synced before and missing here: a choice, not ignored")
check(lost.settled[key] == SteamCloudPlan.missingMark + hex(1), "  and the record is marked missing")
check(only(plan(e(.cloudOnly, cloud: 1), SteamCloudPlan.missingMark + hex(1))) == "ask", "  still a choice while marked")
check(plan(e(.cloudOnly, cloud: 1), SteamCloudPlan.missingMark + hex(1)).settled.isEmpty, "  the mark is not rewritten")

// The reset-prefix case: the device lost the save, the game started fresh and wrote a
// new one, and the cloud still holds the synced progress. Without the mark this was a
// change on this device only, uploaded over the cloud's progress.
check(only(plan(e(.differ, cloud: 1, local: 9), hex(1))) == "upload", "(no mark: a fresh save would go up unasked)")
check(only(plan(e(.differ, cloud: 1, local: 9), SteamCloudPlan.missingMark + hex(1))) == "ask",
      "a save that reappears after it went missing: a choice, never uploaded unasked")
check(only(plan(e(.differ, cloud: 2, local: 9), SteamCloudPlan.missingMark + hex(1))) == "ask", "  also when the cloud moved on")

// The user chose to leave it missing.
let deleted = SteamCloudPlan.deletedMark + hex(1)
check(only(plan(e(.cloudOnly, cloud: 1), deleted)) == "nothing", "left missing by choice: not asked again")
check(only(plan(e(.cloudOnly, cloud: 2), deleted)) == "download", "  the cloud's copy changed since: downloaded (nothing here to lose)")
check(only(plan(e(.differ, cloud: 1, local: 9), deleted)) == "ask", "  a new save of that name later: a choice")

// The production comparison over a prefix laid out like a game that keeps its saves in
// <install>/savedata/<64-bit Steam ID>/ (ufs path "savedata/{64BitSteamID}").
let steamID: UInt64 = 76561198000000001
let tmp = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("cloud-\(getpid())", isDirectory: true)
let drive = tmp.appendingPathComponent("drive_c", isDirectory: true)
let install = drive.appendingPathComponent("steamapps/common/Game", isDirectory: true)
let saves = install.appendingPathComponent("savedata/\(steamID)", isDirectory: true)
try! FileManager.default.createDirectory(at: saves, withIntermediateDirectories: true)
try! FileManager.default.createDirectory(at: drive.appendingPathComponent("users/player/AppData", isDirectory: true), withIntermediateDirectories: true)
let bytes = Data("progress".utf8)
try! bytes.write(to: saves.appendingPathComponent("data_0.sav"))
let paths = SteamCloudPaths(drive: drive, userFolder: drive.appendingPathComponent("users/player", isDirectory: true),
                            installFolder: install, remoteFolder: tmp.appendingPathComponent("remote", isDirectory: true),
                            steamID: steamID, overrides: [])
let ufs = [SteamAppInfo.SaveFile(root: "gameinstall", path: "savedata/{64BitSteamID}", pattern: "*", recursive: false, platforms: [])]
let name = "%GameInstall%savedata/\(steamID)/data_0.sav"
let local = try! SteamCloudAudit.run(listing: SteamCloudListing(), saveFiles: ufs, paths: paths)
check(local.entries.count == 1 && local.entries[0].kind == .localOnly, "a device-only save in a {64BitSteamID} folder is found")
check(local.entries.first?.path == name, "  its cloud name has the ID filled in (\(local.entries.first?.path ?? "-"))")
let listed = SteamCloudFile(prefix: "%GameInstall%savedata/\(steamID)/", name: "data_0.sav",
                            sha: SteamCloudAudit.sha1(of: saves.appendingPathComponent("data_0.sav"))!,
                            timestamp: 1, size: UInt64(bytes.count), persistState: 0)
let both = try! SteamCloudAudit.run(listing: SteamCloudListing(files: [listed]), saveFiles: ufs, paths: paths)
check(both.entries.count == 1 && both.entries[0].kind == .same, "  and once the cloud lists it under that name, the two are the same file")

// T161QE: Steam's four equal saves were checked under the Unix profile,
// while the game opened the separately registered Windows roaming profile.
let unixSaves = paths.userFolder.appendingPathComponent("AppData/Roaming/Balatro/1", isDirectory: true)
let wineSaves = drive.appendingPathComponent("users/wine-player/AppData/Roaming/Balatro/1", isDirectory: true)
try! FileManager.default.createDirectory(at: unixSaves, withIntermediateDirectories: true)
try! FileManager.default.createDirectory(at: wineSaves, withIntermediateDirectories: true)
let unixFile = unixSaves.appendingPathComponent("profile.jkr")
let wineFile = wineSaves.appendingPathComponent("profile.jkr")
try! bytes.write(to: unixFile)
try! Data("local progress".utf8).write(to: wineFile)
let roamingCloud = SteamCloudFile(prefix: "%WinAppDataRoaming%Balatro/1/", name: "profile.jkr",
                                 sha: SteamCloudAudit.sha1(of: unixFile)!, timestamp: 1, size: UInt64(bytes.count), persistState: 0)
let listing = SteamCloudListing(files: [roamingCloud])
let before = try! SteamCloudAudit.run(listing: listing, saveFiles: [], paths: paths)
check(before.entries.first?.kind == .same, "old path compares the cloud file with the Unix profile")
var registered = paths
registered.scopeRoamingBaseline = true
registered.registeredRoamingFolder = SteamCloudPaths.registryRoamingFolder(drive: drive, windowsPath: #"C:\users\WINE-player\AppData\Roaming"#)
check(registered.registeredRoamingFolder != nil, "Wine's registered C: profile resolves case-insensitively within drive_c")
check(SteamCloudPaths.registryRoamingFolder(drive: drive, windowsPath: #"C:\users\player\AppData\Roaming"#)?.path
        == paths.folder(root: "WinAppDataRoaming")?.resolvingSymlinksInPath().path,
      "an identical registry profile keeps its existing destination")
check(registered.folder(root: "WinAppDataLocal") == paths.folder(root: "WinAppDataLocal"), "the selected roaming root leaves other roots intact")
let legacyBaseline = [before.entries[0].key: SteamCloudPlan.hex(roamingCloud.sha)]
let after = try! SteamCloudAudit.run(listing: listing, saveFiles: [], paths: registered)
let conflicts = SteamCloudPlan.make(audit: after, baseline: legacyBaseline)
check(after.entries.first?.kind == .differ && conflicts.conflicts.count == 1 && conflicts.upload.isEmpty && conflicts.download.isEmpty,
      "a baseline from another profile cannot overwrite a different device or Steam save")
var matchingProfiles = registered
matchingProfiles.userFolder = drive.appendingPathComponent("users/wine-player", isDirectory: true)
matchingProfiles.registeredRoamingFolder = nil
let matchedRoots = try! SteamCloudAudit.run(listing: listing, saveFiles: [], paths: matchingProfiles)
let matchingPlan = SteamCloudPlan.make(audit: matchedRoots, baseline: legacyBaseline)
check(matchedRoots.entries.first?.key == after.entries.first?.key && matchingPlan.conflicts.count == 1 && matchingPlan.upload.isEmpty,
      "a new Unix profile that now agrees with the registry still cannot reuse a different profile's legacy baseline")
let alias = drive.appendingPathComponent("users/alias", isDirectory: true)
try! FileManager.default.createSymbolicLink(at: alias, withDestinationURL: paths.userFolder)
var linkedProfile = matchingProfiles
linkedProfile.userFolder = alias
let linkedBefore = try! SteamCloudAudit.run(listing: listing, saveFiles: [], paths: linkedProfile)
let linkedBaseline = SteamCloudPlan.make(audit: linkedBefore, baseline: [:]).settled
let beforeScope = linkedProfile.roamingBaselineScope
try! FileManager.default.removeItem(at: alias)
try! FileManager.default.createSymbolicLink(at: alias, withDestinationURL: matchingProfiles.userFolder)
let linkedAfter = try! SteamCloudAudit.run(listing: listing, saveFiles: [], paths: linkedProfile)
let linkedPlan = SteamCloudPlan.make(audit: linkedAfter, baseline: linkedBaseline)
check(beforeScope != linkedProfile.roamingBaselineScope && linkedPlan.conflicts.count == 1 && linkedPlan.upload.isEmpty,
      "a changed profile link cannot lend the previous profile's baseline to a different save")
try! FileManager.default.removeItem(at: wineFile)
let missing = try! SteamCloudAudit.run(listing: listing, saveFiles: [], paths: registered)
check(SteamCloudPlan.make(audit: missing, baseline: legacyBaseline).download.count == 1 && (try! Data(contentsOf: unixFile)) == bytes,
      "a missing save can be restored to the registered folder while the original copy stays in place")
check(SteamCloudPaths.registryRoamingFolder(drive: drive, windowsPath: #"C:\users\..\AppData\Roaming"#) == nil,
      "registry AppData cannot select a parent directory")
check(SteamCloudPaths.registryRoamingFolder(drive: drive, windowsPath: #"D:\users\wine-player\AppData\Roaming"#) == nil,
      "registry AppData cannot select another drive")

// An external GameInstall folder must not follow a nested link outside its library.
let externalRoot = tmp.appendingPathComponent("external")
let externalInstall = externalRoot.appendingPathComponent("steamapps/common/External Game")
let outside = tmp.appendingPathComponent("outside")
try! FileManager.default.createDirectory(at: externalInstall, withIntermediateDirectories: true)
try! FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
try! bytes.write(to: outside.appendingPathComponent("save.dat"))
try! FileManager.default.createSymbolicLink(at: externalInstall.appendingPathComponent("saves"), withDestinationURL: outside)
var externalPaths = paths
externalPaths.installFolder = externalInstall
externalPaths.externalLibraryRoot = externalRoot
let externalListed = SteamCloudFile(prefix: "%GameInstall%saves/", name: "save.dat",
                                   sha: SteamCloudAudit.sha1(of: outside.appendingPathComponent("save.dat"))!,
                                   timestamp: 1, size: UInt64(bytes.count), persistState: 0)
do {
    _ = try SteamCloudAudit.run(listing: SteamCloudListing(files: [externalListed]), saveFiles: [], paths: externalPaths)
    check(false, "external cloud: linked ancestor must fail the audit")
} catch { check(true, "external cloud: linked ancestor fails before reading an outside save") }
let externalPattern = [SteamAppInfo.SaveFile(root: "GameInstall", path: "saves", pattern: "*", recursive: true, platforms: [])]
do {
    _ = try SteamCloudAudit.run(listing: SteamCloudListing(), saveFiles: externalPattern, paths: externalPaths)
    check(false, "external cloud: linked local-only save folder must fail the audit")
} catch { check(true, "external cloud: linked local-only save folder fails before enumeration") }
try! FileManager.default.removeItem(at: externalInstall.appendingPathComponent("saves"))
try! FileManager.default.createDirectory(at: externalInstall.appendingPathComponent("Saves"), withIntermediateDirectories: true)
try! bytes.write(to: externalInstall.appendingPathComponent("Saves/save.dat"))
let externalSafe = try! SteamCloudAudit.run(listing: SteamCloudListing(files: [externalListed]), saveFiles: [], paths: externalPaths)
check(externalSafe.entries.count == 1 && externalSafe.entries[0].kind == .same,
      "external cloud: ordinary SSD save uses case-insensitive resolution and compares normally")
try! FileManager.default.createSymbolicLink(at: externalInstall.appendingPathComponent("Saves/linked.dat"), withDestinationURL: outside.appendingPathComponent("save.dat"))
do {
    _ = try SteamCloudAudit.run(listing: SteamCloudListing(), saveFiles: externalPattern, paths: externalPaths)
    check(false, "external cloud: linked file must fail local-only enumeration")
} catch { check(true, "external cloud: linked file fails before being offered for upload") }
try! FileManager.default.createSymbolicLink(at: externalInstall.appendingPathComponent("dangling"), withDestinationURL: outside.appendingPathComponent("missing"))
do {
    _ = try externalPaths.resolve(base: externalInstall, parts: ["dangling", "new.sav"])
    check(false, "external cloud: a download must not create a file through a dangling link")
} catch { check(true, "external cloud: destination validation rejects dangling links") }
externalPaths.externalLibraryID = try! ExternalStorageIdentity.register(root: externalRoot)
try! FileManager.default.removeItem(at: externalRoot.appendingPathComponent(ExternalStorageIdentity.marker))
do {
    _ = try externalPaths.resolve(base: paths.userFolder, parts: ["Documents", "save.dat"])
    check(false, "external cloud: missing identity must fail even for an internal save")
} catch { check(true, "external cloud: missing identity prevents use of a replacement drive") }
externalPaths.externalLibraryID = nil
try! FileManager.default.moveItem(at: externalRoot, to: tmp.appendingPathComponent("unplugged"))
do {
    _ = try SteamCloudAudit.run(listing: SteamCloudListing(), saveFiles: [], paths: externalPaths)
    check(false, "external cloud: missing drive must not look like an empty library")
} catch { check(true, "external cloud: a disconnected drive fails an empty audit") }
try? FileManager.default.removeItem(at: tmp)

exit(failed == 0 ? 0 : 1)
'''

with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp) / 'main.swift'
    src.write_text('import Foundation\nimport CryptoKit\n' + compare + '\n' + plan + '\n' + state + '\n' + main.replace('import Foundation\n', '', 1))
    out = Path(tmp) / 'cloud'
    build = subprocess.run([SWIFTC, '-O', str(src), str(app / 'ExternalStorage.swift'), str(app / 'SteamKeyValues.swift'), '-o', str(out)], capture_output=True, text=True)
    if build.returncode != 0:
        print(build.stderr[-3000:])
        require(False, 'the production comparison and SteamCloudPlan compile on the host')
    else:
        run = subprocess.run([str(out)], capture_output=True, text=True)
        print(run.stdout, end='')
        if run.returncode != 0:
            failures += 1

print('\n%s' % ('ALL PASS' if failures == 0 else '%d FAILURE(S)' % failures))
sys.exit(0 if failures == 0 else 1)
