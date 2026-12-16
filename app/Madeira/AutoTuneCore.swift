// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
// Portions copyright 2026 Taala2: the [prev-end] skip and the exits of a system32 program Wine could not start, from thebcd69/bcd-games pull request #64
//
//  AutoTuneCore.swift
//  Madeira
//
//  madeira-bcd: auto-tune's logic (docs/AUTO-TUNE.md). Foundation only:
//  no UI, no app state, nothing that lives past a call. tests/host/check-autotune.py
//  compiles it alone with the rule table and replays real session logs through it.
//
//  Auto-tune never runs while a game runs. A session log is read after the session
//  ended (or at the next start, after a killed run), as a stream of 64 KB chunks
//  with fixed-size state, so a 50 MB log costs no more memory than a 3 MB one.
//

import Foundation

// MARK: - Rules

/// One thing to look for in a session log: every string of `has` on one line.
struct AutoTuneSignal: Codable, Hashable {
    var has: [String]
    /// At least this many such lines (1 when absent).
    var count: Int?
    /// madeira-bcd (round 630): counted only from the last game launch ("[bcd] library launch") on. One app run can hold several games
    /// (KJTS7S: Ultimate Chicken Horse drew with Direct3D 11, then The Binding of Isaac found no OpenGL), and a line of the first game
    /// must not speak for the last one. Absent: the whole log, as before.
    var sinceLaunch: Bool?
}

/// One known fix: the lines an attempt adds when a session failed with these signals.
/// The table is generated from build/tools/autotune_rules.py
/// (AutoTuneRules.generated.swift); Documents/autotune-rules.json may add rules or
/// replace built-in ones of the same id.
struct AutoTuneRule: Codable {
    var id: String
    /// "key = value" each.
    var lines: [String]
    /// Lower is tried first among the rules one session matches.
    var priority: Int
    var all: [AutoTuneSignal]
    var any: [AutoTuneSignal]?
    var none: [AutoTuneSignal]?
    /// The failures it answers; every failure when absent.
    var outcomes: [String]?
    /// "library" (a direct start) or "dock" (a Steam game through Madeira Dock); both when absent.
    var session: String?
    /// "d3d11" or "d3d12"; either when absent.
    var api: String?
    var ramMinMB: Int?
    var ramMaxMB: Int?
    /// How far the session got (AutoTuneLogFacts.stage).
    var minStage: Int?
    var maxStage: Int?
    /// Round 1006: the session's build ("build N") was at least this, and the log must carry one. Pairs with maxBuild when an older
    /// fixedIn rule and a newer open/fixedIn rule share the same signal (e.g. SocialClubHelper.exe or BASS NtProtectVirtualMemory).
    var minBuild: Int?
    /// Round 668 (merge N056): the session's build (the log's "build N") was at most this; a log without a build passes. For a rule whose
    /// signals mean something else once a later build changed a default (the Mono chunk rules: MADEIRA_MZ_VIEW_CHECK is on from build 652).
    var maxBuild: Int?
    /// The largest image that got no JIT-pool copy ("[jit-pool] EXHAUSTED (image BASE+SIZE)") was at most this many
    /// MiB. A session whose log has no such line passes (an anonymous allocation that failed, or no pool failure).
    /// pool-split-exhausted uses it: no region of a split pool takes an image of 300 MiB or more after the 100-190 MiB of
    /// Wine copies that are already placed, so the attempt cannot help (Stellar Blade Demo, FINAL FANTASY RESONANCE DEMO).
    var imageMaxMB: Int?
    /// The session's main program (the image at 0x140000000 whose relocations are stripped, "ml985: map_image_view size=0x...") was at most
    /// this many MiB. A log with no such line passes. exe-window-fixed-base uses it: its line asks for a 512 MB window, which cannot hold
    /// a program of 512 MiB or more (Persona 4 Golden's 888 MiB), and no window is larger than the free run below the system's thread stacks.
    var exeMaxMB: Int?
    /// The main program (as exeMaxMB reads it) was at least this many MiB, and the log has to have such a line. exe-window-fixed-base-large uses
    /// it for the programs the 512 MB window of exe-window-fixed-base cannot hold (Resident Evil Requiem's 575 MiB, round 591).
    var exeMinMB: Int?
    /// The last footprint line was at least this many percent of the memory limit the marker or the log names; a session with no footprint line
    /// or no limit passes. The swap rules for a memory kill use it: a kill with 2 GB of an 8 GB limit used is not iOS closing the game for memory
    /// (Albino Lullaby 41D565, round 591).
    var memoryMinPct: Int?
    /// madeira-bcd (round 630, agent T2 S12): the swap file reached its cap in the session: the last "[swap] ml1077 stats" line counts a
    /// disk-full refusal, or its disk use is 90 % of the cap or more. A rule with true is skipped when the stats line says the cap was far
    /// (a larger file changes nothing: the memory that filled the limit was not the guest's); a log without the stats line passes.
    var swapCapHit: Bool?
    /// A late log from JIT-pool setup may already contain an answer to the last debugger request.
    var unansweredJITPoolRequest: Bool?
    /// Wine prints an eight-digit instruction address for a fault in a 32-bit process.
    var requires32BitFaultPC: Bool?
    /// An address-window setting cannot work when every measured refusal had less VA than it needs.
    var wowFreeVAMinMB: Int?
    var requiresObservedFrames: Bool?
    var requiresQwaveLoaderThread: Bool?
    var requiresRepeatedShortAudioPasses: Bool?
    /// May replace a line auto-tune kept earlier with the same key (a larger swap file
    /// after the first was not enough). Never a key the user sets.
    var upgrade: Bool?
    /// The failure comes back the same on every start (the JIT pool filling up while DLLs
    /// load): when it matches, the unchanged retry is skipped and the first line is tried at once.
    var noRetry: Bool?
    /// After a `killed` verdict this rule's lines may replace the recommended list's own lines, but only with a larger number
    /// (the 12 GB tier's swap-mb = 6144 over GTA V Enhanced's list line swap-mb = 3072): the list's file entries are otherwise as good as the
    /// user's own and keep a rule out. Never a user's key, and never a lower or equal value.
    var listUpgrade: Bool?
    /// Round 625 (owner's item 21, agent E1 S13-c; Hogwarts Legacy GBQRKH): with `listUpgrade`, a crashed or exited-early verdict may
    /// raise the list's number too, not only a memory kill; the larger-number test still applies, and never a user's key.
    var listUpgradeFailure: Bool?
    /// One sentence the app shows with the attempt.
    var reason: String
    /// Fixture names and notes the rule was taken from.
    var evidence: [String]?
    /// A failure only a change in Madeira fixes: the build that fixed it. Such a rule has no
    /// lines; when it is the best match, auto-tune stops and says so instead of spending
    /// attempts on lines that cannot help (Warcraft III's 16-bit back buffer, build 560).
    var fixedIn: Int?
    /// A failure no setting changes and no build is known to fix: Valve's client said the game's program cannot be prepared on this device
    /// (CEG result 55), or a bug of BCD's that is open (a Metal texture released twice). Like fixedIn, the rule has no lines and, when it is
    /// the best match, auto-tune stops at once (status "known") instead of spending a retry; its `reason` says what it is, and the advice does
    /// not promise a build.
    var noFix: Bool?
    /// madeira-bcd (round 624, RETRO-2 RQ1): a noFix rule that is also evaluated for a session scored "ran" or "quit": the session looked
    /// played (the clock raised its stage, or the player quit), yet the rule's signals say why it was none (Forza Horizon 4 waiting 314 s
    /// with no frame, Diablo II: Resurrected inside its loader's protection, Porsche's Direct3D 7 box). Only a noFix rule may carry it, and
    /// it only changes the verdict's text ("known"): nothing is tried.
    var evaluateWhenRan: Bool?
    /// madeira-bcd (round 624, Fallout 4 voices, WRSNC8): an evaluateWhenRan rule that speaks ONLY for a session that played: its signals are
    /// the game's own side effect (a missing audio decoder), never the reason a failed session failed, so a crash keeps its own verdict.
    var ranOnly: Bool?
    /// Round 670 (owner 2026-11-18, engine review I1: "yavaş ama çalışan oyunlara da"): a rule for a session that PLAYED, whose signals say the
    /// game ran slowly or sounded wrong for a reason its lines change (millions of emulated stores into a managed runtime's code memory, an
    /// audio stream too short for iOS's passes). It never matches a failed session, and its lines are only SUGGESTED (AutoTuneState.suggestion):
    /// the player is asked every time, whatever "Ask before trying a fix" says, and a start before the yes runs exactly as before. The start
    /// with the lines keeps them only if it played again and the rule's signals are gone; otherwise they go and the game is where it was.
    var whenPlayed: Bool?
    /// Night round 2026-11-11 (agent T3 S1; PEAK XVABPA, N0F74Y, W8T71S): the rule may run although the player's own bcd.cfg or game file sets
    /// swap-mb: the attempt then carries the rule's other lines and leaves that key out (the player's number and cap stay). Only when swap-mb is
    /// the ONLY key of the rule the player set; any other user key still keeps the rule out. The swap tiers carry it (a global swap-mb = 4096
    /// with the default coverage backs nothing, [swap] ml1077 stats 0 MB; swap-mode = 2 is what makes the file take Unity-sized allocations).
    var partialUserKeys: Bool?
    /// Night round 2026-11-11 (agent T3 S2; Oxygen Not Included S1P30G, Poppy Playtime RBCWQH, Thief Simulator 3 S02ESM, WolfQuest 9W3TW7): the
    /// game's block-compressed textures (the last "[bc-census] ml653   TOTAL logical BC bytes" line) were at least this percent of the memory
    /// limit; the log has to have the census and the limit. Sibling of memoryMinPct.
    var bcCensusMinPct: Int?
    /// Night round 2026-11-11 (agent G10 S4; Binding of Isaac on gl-backend = gles, KJYCYC): the words that start the advice of a "known" stop
    /// instead of "No setting changes this" / "A crash in BCD itself, not a setting": a noFix rule whose answer IS a setting that auto-tune may
    /// not change by itself (the player's own key) says what to choose. Optional: a rule without it speaks as before.
    var lead: String?
}

enum AutoTuneRules {
    /// The built-in table, then the override file's rules (a rule with a built-in id
    /// replaces it; "lines": [] in an override disables it). Decoded for one analysis.
    static func load(builtIn: String, override: URL?) -> [AutoTuneRule] {
        let decoder = JSONDecoder()
        var rules = (try? decoder.decode([AutoTuneRule].self, from: Data(builtIn.utf8))) ?? []
        if let override, let data = try? Data(contentsOf: override),
           let extra = try? decoder.decode([AutoTuneRule].self, from: data) {
            for rule in extra {
                rules.removeAll { $0.id == rule.id }
                if !rule.lines.isEmpty || rule.fixedIn != nil || rule.noFix == true { rules.append(rule) }
            }
        }
        return rules
    }

    /// The key of a "key = value" line.
    static func key(_ line: String) -> String {
        (line.split(separator: "=", maxSplits: 1).first.map(String.init) ?? line)
            .trimmingCharacters(in: .whitespaces)
    }
    /// The value of a "key = value" line (empty when there is none).
    static func value(_ line: String) -> String {
        let parts = line.split(separator: "=", maxSplits: 1)
        return parts.count == 2 ? parts[1].trimmingCharacters(in: .whitespaces) : ""
    }
}

// MARK: - Log scan

/// What one session log says, gathered with fixed-size state.
struct AutoTuneLogFacts: Codable, Equatable {
    var build: Int?
    var ramMB: Int?
    var availableMB: Int?
    /// madeira-bcd (round 624, agent D3 S5-3; Sekiro XJ8YM3, Cloudpunk F88RB4): the free storage the device reported at start, whole GB
    /// ("[device] settings: ... free-disk=2GB"); nil when it said "unknown" or the log has no such line.
    var freeDiskGB: Int?
    var dock = false
    var d3d12 = false
    /// 0 nothing, 1 Wine started, 2 the game's modules loaded, 3 first frame,
    /// 4 presenting for 20 s, 5 played on (5 minutes alive).
    var stage = 0
    var aliveSeconds = 0
    var lastFootprintMB: Int?
    var peakFootprintMB: Int?
    /// madeira-bcd (round 624, Metro 2033 Redux Y1H618/CTJQ9D): the last slow "[footprint] rev=ml358" value, and whether the newest
    /// footprint line was the fast sampler's (a jump the slow line did not see yet).
    var lastSlowFootprintMB: Int?
    var lastFootprintFast = false
    /// The memory limit the log itself names: "ml992: os_proc_available_memory=A MB + phys_footprint=B MB = L MB".
    /// A kill is told from the footprint's last line against it when the app's own marker had none (Clair Obscur
    /// A5HRFG died at 6105 of 6144 MB and was not seen as killed: the fallback below guessed 6366).
    var limitMB: Int?
    var quitRequested = false
    var returnedToLibrary = false
    var exitStatus: UInt32?
    var unhandled = 0
    var fault32BitPC = false
    var largestWOWFreeVAMB: Int?
    var qwaveLoaderFailed = false
    var repeatedShortAudioPasses: Bool?
    /// madeira-bcd (round 630, agent O2 S6; No More Room in Hell N6EG31, X8FMD9): in a Dock session, the game's window came up
    /// ("[launch-view] dismissed reason=game-window"), and the unhandled exceptions and error exits counted before it (the Dock's Steam
    /// client crashing at its start, before the game needed it): those are not the game's.
    var gameWindowSeen = false
    var unhandledBeforeWindow = 0
    var errorExitsBeforeWindow = 0
    /// The Dock's Steam client crashed: BCD refused its crash reporter ("[proc-gate] REFUSING spawn of ...steamerrorreporter64.exe").
    /// Only then is the evidence before the game's window the client's; a game's own launcher that crashes before the window (Batman:
    /// Arkham City's Mono child, Pico Park, Rift Apart) stays the game's.
    var steamClientCrashSeen = false
    /// madeira-bcd (round 626, agent T S2, Batman: Arkham City AE9TXK): Metal's "failed assertion `" was logged; the abort that follows it
    /// ("[task-exc] BREAKPOINT") then counts as an unhandled crash (the app died; the session was scored ran or inconclusive).
    var metalAssertion = false
    var runtimeErrorDialog = false
    /// madeira-bcd (round 626, agent P S3, Football Manager 27 ANXA7R): a DLL a game loads from its "\Plugins\" folder (Unity's native
    /// plugins) imports a library that was not found ("err:module:import_dll Library tbs.dll (which is needed by ...\\Plugins\\...) not
    /// found"). A program that then ends itself with exit code 1 failed to start (Unity: "Failed to init plugin"), not a quit.
    var pluginImportMissing = false
    /// madeira-bcd (round 624, Portal 2 HZE5E9, RoboCop TK6WRV): "[steam-api] steam_api found no running Steam", the game's own Steam
    /// library said no Steam client was running (the Steam IPC family, 82 archive logs).
    var steamNotFound = false
    /// madeira-bcd (round 624, agent R S29: GTA V Legacy AX6XNN, GTA IV 5T9WRM): the Rockstar Games Launcher's own error line, mirrored
    /// by [guest-log] ("[error] * Code:      113 (LAUNCHER_ERR_STEAM_FAILED)"; 58 archive logs, all 113). AX6XNN showed it, never drew a
    /// game frame and was scored "ran, ok" because the Launcher's window presented for two minutes.
    var launcherErrors = 0
    /// A Launcher error line came before the player's close (the close of a Launcher that had already failed is no play).
    var launcherErrorBeforeQuit = false
    var freezeGaps = 0
    var mainStalls = 0
    /// The highest "detach-wait: presents=N" (every 30 s while the app waits on the game;
    /// in a Madeira Dock session the only frame count the log has).
    var presentsLogged = 0
    /// Whether any "detach-wait: presents=N" line was seen at all. Only Dock sessions print it, so a
    /// zero count means "no frame" only when the counter was there.
    var presentsCounted: Bool? = nil
    /// Metal command buffers that failed ("Device error at frame"): a GPU hang or fault.
    var gpuErrors = 0
    /// What the game's own error boxes said ([win-name] texts that read like an error),
    /// at most 4, 200 characters each: Darksiders II's "resolution 1112 x 832 is not
    /// supported for fullscreen display" is the reason, not anything in Wine's lines.
    var dialogs: [String] = []
    /// A process that ended itself with an NTSTATUS error, a child the Dock saw exit with a
    /// negative code, or a DLL whose initialisation failed: in none of the logs of a session
    /// that played (2026-10-16 corpus: 16 of 16 clean), in most crashes.
    var errorExits = 0
    /// A .NET Framework program asked Wine's mscoree for Wine Mono and this device has none
    /// ("err:mscoree:CLRRuntimeInfo_GetRuntimeHost Wine Mono is not installed", Panzer Paladin,
    /// logs 5G8ZKE and AXKB2X). Only that err line counts: the "[wine-mono] ml1275 neither this
    /// build nor a download has Wine Mono" line is written at every start of a device without
    /// Mono, for games that do not need .NET too.
    var monoMissing = false
    /// The largest image in the log's "[jit-pool] EXHAUSTED (image 0xBASE+0xSIZE)" lines, in MiB (rounded down): the
    /// loader found no room in the JIT pool for that image's copy. nil when no image failed that way.
    var jitImageFailMB: Int?
    /// The largest main-program image the log maps at its fixed base 0x140000000 with its relocations stripped ("ml985: map_image_view
    /// size=0xS base=0x140000000 ... charact=0x23", printed for any image of 64 MiB or more), in MiB (rounded down). nil when there is none.
    var fixedExeMB: Int?
    /// Crash evidence already in the log when the user asked to quit: a Steam game through
    /// Madeira Dock can crash and leave the session open until the user closes it.
    var crashEvidenceAtQuit: Int?
    /// This app run was a Madeira Dock session of the one-time installs only ("[madeira-dock] app N: this session runs only
    /// the one-time installs; the host starts after a restart"): no game runs in it.
    var installsOnly = false
    /// The install batch ended ("[dock-installers] end succeeded=N failed=M of=T; the session ends, the game starts after a
    /// restart"): what the session does after that is BCD's own restart, not the game.
    var installsEnded = false
    /// The one-time installs are over and no game ran: BCD closes the session itself for a restart (Grand Theft Auto V's
    /// Rockstar installs, NM88NQ), or an installer's helper failed and the batch ended with it (Saints Row: The Third's DirectX
    /// setup, T3P8HK). Such a run is no session of the game: nothing in it is a failure of the game's settings. A batch that
    /// never ended (Batman: Arkham City's .NET setup) is not this: its hang is scored as before.
    var installsOver: Bool { installsOnly && installsEnded }
    /// The Wine process ended with exit code 0 ("[WineProc] Wine exited with code 0 (caught by longjmp)"). What the log shows after it is
    /// teardown: a worker thread that was still running when the modules were unmapped faults (Shade: Wrath of Angels, 2Y4GAX and TK5QJY, the
    /// game had presented for 75 s and the app scored a crash). Faults and error exits counted before this line stay crash evidence; after it
    /// nothing is counted (unhandled, errorExits, exitStatus) and the app's own crash status is not taken for the game's.
    var cleanMainExit = false
    /// madeira-bcd (round 624): the launcher's Wine process ended with code 0 while a child process it started still ran ("[WineProc]
    /// madeira-bcd: the main process exited but N child process(es) it started still run ... a launcher started the game"). What a child
    /// does after that line is the game's own run, not the teardown of the launcher: Control (FGTGM8) died in its child control_dx11.exe,
    /// 11 s into the start, with the launcher already at code 0, and the session was scored "exited-early" with no rule matched.
    var childrenPending = false
    /// The crash evidence counted after that line (the three counters above, kept apart): it is the session's own only when the game
    /// never presented (stage below 4, AutoTuneEngine.outcome).
    var childUnhandled = 0
    var childExitStatus: UInt32?
    var childErrorExits = 0
    /// The last "[hwinput] keyboard focus:" line said the keyboard went elsewhere because the app went inactive or the pointer left the
    /// game view: the user was away when the log ended. Final Fantasy Tactics 7QVF78 (19 s, "app inactive") and THPS 3+4 NZECAK
    /// (24 s, "pointer left the game view") were scored as the game ending early.
    var focusLeft = false
    /// Round 668 (merge N054 b; The Binding of Isaac: Rebirth 7F68HF): the library's session-end watch wrote that the game closed by itself
    /// with 0 before it showed a picture ("[exit-report] the game closed by itself before it showed a picture"): what happened after it (the
    /// player sending the app to the background, iOS ending it there) is not how the game ended.
    var closedBeforePicture = false
    /// Something printed a frame: "Game is presenting (#1", "Early detach: game presenting and settled", a "detach-wait: presents=N" with
    /// N of 1 or more, or the launch cover coming down because of a present. The stage rises with other lines too, and with the clock:
    /// the cover coming down to the desktop ("reason=show-desktop") counts as a first frame (stage 3) and five minutes alive as stage 5.
    var frameSeen = false
    /// The Dock's frame counter was in the log ("detach-wait: presents=N") and stayed at 0, and nothing else printed a frame: a run whose
    /// stage came from the clock or from the cover going to the desktop did not play (Call of Duty HQ waited 331 s with presents=0; the
    /// Rockstar launcher sessions of GTA V Legacy and GTA IV; Doom 3, which draws through OpenGL).
    var noFrames: Bool { presentsCounted == true && presentsLogged == 0 && !frameSeen }
    /// Night round 2026-11-11 (agent T1 S5; CrossCode J787P4, CS2 G7B80A, Poppy Playtime YWCX20): the Dock's launch report. Steam saw the
    /// game running ("[dock-report] launch-game-running=1"), saw it end ("launch-game-ended=1"), and the last launch result Valve's client
    /// gave ("launch-client-error=N"; 0 = it started, 19 = update required, 35 = the account plays elsewhere).
    var dockGameRunning = false
    var dockGameEnded = false
    var dockLaunchError: Int?
    /// A Dock session that never drew while Steam said the game ended, or refused the start and never ran it: it did not run, whatever the
    /// clock says (J787P4 422 s, G7B80A 301 s, YWCX20 151 s with presents=0 were "ran, ok", so no rule was evaluated), and whether or not
    /// the player then quit it (G7B80A and YWCX20 waited, then quit: "quit" counted as played).
    var dockNeverDrew: Bool {
        dock && noFrames && aliveSeconds >= 20
            && (dockGameEnded || (!dockGameRunning && (dockLaunchError ?? 0) > 0))
    }
    /// Night round 2026-11-11 (agent G5 S3; FTL PHE15B, Peggle Deluxe SF5ZDS and METSK8): "[srw-hang] ml2250 tid=... waits 30s for an SRW lock"
    /// reports, the census BCD prints when a guest thread has waited 30 s for a slim reader/writer lock. With the Dock's frame counter at 0 the
    /// game never started: a hang, like a FEX lock that is never released (fexlockStuck). 3 archive logs have the line; Spec Ops: The Line
    /// HN2342 (an SRW wait in another place) is scored a crash already and keeps that verdict.
    var srwHangs = 0
    /// Night round 2026-11-11 (agent G5 S14; Inscryption 4HZY1P): the last "[fault-cost] ml685 emulated-store faults=N" count (every 200,000 or
    /// so), the Mono-store marker "[wow-rwx] ml1279 MADEIRA_WOW_RWX_PLAIN=(unset)" and Unity's crash-handler program in the session: a 32-bit
    /// Unity game whose own code patching goes through BCD's slow store path millions of times and never draws.
    var emulatedStoreFaults = 0
    var wowRwxPlainUnset = false
    var unityCrashHandler32 = false
    var monoStoreStorm: Bool {
        emulatedStoreFaults >= 1_000_000 && wowRwxPlainUnset && unityCrashHandler32 && noFrames
    }
    /// Night round 2026-11-11 (agent T3 S2; Oxygen Not Included S1P30G, Poppy Playtime RBCWQH and QTDFHP, Thief Simulator 3 S02ESM, WolfQuest
    /// 9W3TW7): the newest "[bc-census] ml653   TOTAL logical BC bytes = NKB" (the census lines are running totals), in KB: how much of the
    /// memory limit the game's block-compressed textures take before any clamp.
    var bcCensusKB: Int?
    /// Night round 2026-11-11 (agent G2 S8; BlueField SM3JHE and VW6TV2): BCD asked the debugger for the JIT pool and none answered
    /// ("[jit-debugger] the pool request was not answered: no debugger is attached") and the app ended the start ("JIT pool allocation FAILED -
    /// not starting Wine"): Wine never started, so nothing in the session is the game's. The BAD POOL variant of that last line (a placement
    /// problem the game's rules speak for) does not count.
    var jitDebuggerUnanswered = false
    var jitPoolFailed = false
    var wineNeverStarted: Bool { jitDebuggerUnanswered && jitPoolFailed }
    var jitPoolRequestRegion: String?
    var jitPoolReplySeen: Bool?
    var jitPoolRequestAnswered: Bool { jitPoolReplySeen == true && jitPoolRequestRegion == nil }

    /// The session summary line BCD writes when a session ends, or when the app goes to the background ("[session] length=1234s play=1180s
    /// frames=71234 avg=58.7 low1=41.2 ..." in BCDSessionCore.swift): the whole numbers of the newest one in the log. A replay and the log
    /// cards show them; nothing decides by them. nil: the log has no such line (a session that was closed from outside, or an older build).
    var sessionAverageFPS: Int?
    var sessionLow1FPS: Int?
    var sessionPlaySeconds: Int?
    /// madeira-bcd (round 630, agent T2 S12): the last "[swap] ml1077 stats" line: disk use, its cap and the disk-full refusals.
    var swapDiskMB: Int?
    var swapCapMB: Int?
    var swapDiskRefusals: Int?
    /// The newest summary was the partial one written when the app went to the background (the session did not end after it).
    var sessionPartial = false
    /// madeira-bcd (round 624): "[fexlock] STUCK write-wait" lines: a thread waits for a FEX lock that is never released (R.E.P.O. AJ7RNE: the
    /// thread waits for a lock it holds itself). Counted, so a session that never presented and logged such a deadlock is a hang, not a run.
    var fexlockStuck = 0
    /// madeira-bcd (round 624, Kerbal Space Program 2G3Q3V): the last "detach-wait: presents=N" value and how many times in a row the same value
    /// came again (the line comes every 30 s), so that a frame counter which stopped can be told from one that never ran.
    var presentsLast = -1
    var presentsFlat = 0
    /// A thread waited for a FEX lock it owned ("[fexlock] STUCK") and the frame counter had not moved for three readings (90 s): the game is frozen.
    /// madeira-bcd (round 630, agent T2 S7, TerraTech VGJ1A5): "[fexlock] STUCK write-wait" lines whose own thread is the lock's owner
    /// ("E 24 [fexlock] STUCK write-wait ... owner teb=... tid=0024"): a thread waiting for a lock it holds never wakes, whatever the frame
    /// counter says (it stops being printed at the early detach, 3 s after the 40th frame).
    var fexlockSelfWait = 0
    var lockFreeze: Bool {
        fexlockStuck > 0 && ((presentsCounted == true && presentsLast > 0 && presentsFlat >= 3) || fexlockSelfWait > 0)
    }
    /// The same, as it stood when the player asked to quit (a frozen game the player closed is not one that was quit after playing).
    var lockFreezeAtQuit = false
    /// madeira-bcd (round 624, RETRO-1 R4, WRC 9 JDJ8KE/WV1P7T): "[spin] ml1140 ... look 1: x64->EC" reports (a guest thread in a tight loop).
    /// With the Dock's frame counter standing still for two readings (60 s) after frames, the game is frozen, like lockFreeze.
    var spinReports = 0
    var spinFreeze: Bool { spinReports > 0 && presentsCounted == true && presentsLast > 0 && presentsFlat >= 2 }
    /// madeira-bcd (round 630, agent T1 S25; Eiyuden Chronicle with BepInEx C2698Z, the Baldur's Gate 3 launcher YZ6WCQ): a [spin] look (a
    /// thread calling the same ntdll function millions of times a second) and the Dock's frame counter at 0 for five readings in a row (two
    /// minutes): no frame ever came. Scored by the player's button before (ran, hung or inconclusive for the same freeze).
    var spinNoFrames: Bool { spinReports > 0 && presentsCounted == true && presentsLast == 0 && presentsFlat >= 4 }
    var spinFreezeAtQuit = false
    /// madeira-bcd (round 624, RETRO-2 RQ3, Ghost of Tsushima JKJA9Q): the last error exit of a program of the session came after a frame had
    /// been seen (the game itself failing), not before the first frame (a helper such as crs-video.exe ending with an error while the game loads).
    var lastErrorExitAfterFrame = false
    /// madeira-bcd (round 624, Farming Simulator 22 on Discord): "[mach_exc] UNHANDLED #1 ... x18=0x0": a host fault in a thread with no TEB
    /// that nothing handled (the game's process stopped there while the app kept waiting).
    var machFaultNoTeb = 0

    var crashEvidence: Int { unhandled + errorExits + (runtimeErrorDialog ? 1 : 0) + (exitStatus == nil ? 0 : 1) }
}

final class AutoTuneLogScanner {
    static let chunk = 65536
    static let maxLine = 16384

    private(set) var facts = AutoTuneLogFacts()
    /// Lines that matched each signal, in the order of `signals`.
    private(set) var counts: [Int]
    /// The first line that matched each signal (at most 24 lines, 240 bytes each).
    private(set) var evidence: [String] = []
    /// Night round 2026-11-11 (agent T2 S-DL3; Dying Light WF4EHP: "matched x64-image-nocopy,pool-split-exhausted" that no log shows): the
    /// physical lines read so far (a file's line numbers, as grep -n counts them) and, in the order of `signals`, the line number of the
    /// first line that matched each signal (0: none). Text for the verdict line only; nothing decides by them.
    private(set) var lineCount = 0
    private(set) var firstLine: [Int]
    private let needles: [[[UInt8]]]
    /// 2026-11-12 (The Last of Us Part I, build 656: a 51 MB log of 357,000 lines was scanned for ~2 minutes at 70 to 100 % of an efficiency
    /// core while the next session started, "[xp-names] ... uses 100% of a core; its stack ... memmem <- AutoTuneLogScanner.find"): a filter in
    /// front of the per-signal search. A needle can only be in a line when every pair of neighbouring bytes of the needle is in the line, so
    /// each line's pairs are noted once (hashed into 4096 bits) and a signal is searched only when the pairs of all its needles are there. It
    /// never drops a match (a pair of the needle that is in the line is in the line's bits); a line that passes is searched as before.
    /// `pairStart[i] ..< pairStart[i + 1]` are signal i's entries in `pairBits` (at most `maxPairs` per needle, spread over it).
    static let maxPairs = 8
    /// False only in the host test that compares both ways (init's `pairFilter`); the app always filters.
    private let usePairs: Bool
    private let pairStart: [Int32]
    private let pairBits: [UInt16]
    private var linePairs = [UInt64](repeating: 0, count: 64)
    /// Round 668 (G1 S7; MTNBQ0 and 281 of 632 logs of builds 653-665 show the scan in "[xp-names] ... AutoTuneLogScanner.pairsPresent"):
    /// every line still asked all ~2,400 signals, about 1,000-1,800 lines a second on the device, so the verdict of a killed run landed
    /// 6-170 s after the app started and the next start missed it. A key-pair index: each signal is filed under ONE pair of its own pair
    /// list (the least crowded bucket), and a line asks only the signals filed under the pairs it holds (`keyStart[h] ..< keyStart[h + 1]`
    /// in `keyItems`), plus the few without a pair (`alwaysItems`). A signal that can match a line holds all its pairs there, its key pair
    /// too, so no match is lost; the candidates are taken in ascending order, so counts, first lines and evidence are the same.
    /// Raw pointers: no Array bounds checks in the per-line loop of an unoptimised build.
    private let keyStart: UnsafeMutablePointer<Int32>
    private let keyItems: UnsafeMutablePointer<Int32>
    private let alwaysItems: [Int32]
    private let stamp: UnsafeMutablePointer<Int>
    private let cand: UnsafeMutablePointer<Int32>
    private let signalCount: Int
    /// madeira-bcd (round 630): the signals marked sinceLaunch, whose counts start again at each game launch.
    private let sinceLaunch: [Int]
    /// Whether a signal's first line is already in `evidence` (a count that starts again does not add a second line).
    private var evidenced: [Bool]
    private var carry: [UInt8] = []
    /// madeira-bcd (2026-11-20): system32 programs Wine failed to start for want of their file (see `mSystem32StartFail`) whose
    /// NtTerminateProcess(exit_code=0xc0000135) and "child exited with code -1073741515" lines are still to come and do not count.
    private var missingProgramTerminates = 0
    private var missingProgramChildExits = 0
    private var qwaveImportThreads: Set<UInt32> = []
    private var shortAudioStreams: Set<UInt64> = []

    init(signals: [AutoTuneSignal], pairFilter: Bool = true) {
        usePairs = pairFilter
        needles = signals.map { $0.has.map { Array($0.utf8) } }
        var starts: [Int32] = [], bits: [UInt16] = []
        for list in needles {
            starts.append(Int32(bits.count))
            for n in list where n.count >= 2 {
                let pairs = n.count - 1, take = min(pairs, Self.maxPairs)
                for k in 0..<take {
                    let at = take == pairs ? k : k * (pairs - 1) / (take - 1)
                    bits.append(Self.pairHash(n[at], n[at + 1]))
                }
            }
        }
        starts.append(Int32(bits.count))
        pairStart = starts
        pairBits = bits
        // Round 668 (G1 S7): the key-pair index (see keyStart).
        let n = signals.count
        signalCount = n
        var buckets = [[Int32]](repeating: [], count: 4096)
        var always: [Int32] = []
        for i in 0..<n {
            let a = Int(starts[i]), b = Int(starts[i + 1])
            if a == b { always.append(Int32(i)); continue }
            var best = Int(bits[a])
            for k in a..<b where buckets[Int(bits[k])].count < buckets[best].count { best = Int(bits[k]) }
            buckets[best].append(Int32(i))
        }
        alwaysItems = always
        keyStart = .allocate(capacity: 4097)
        keyItems = .allocate(capacity: max(1, n))
        var at: Int32 = 0
        for h in 0..<4096 {
            keyStart[h] = at
            for i in buckets[h] { keyItems[Int(at)] = i; at += 1 }
        }
        keyStart[4096] = at
        stamp = .allocate(capacity: max(1, n))
        stamp.initialize(repeating: 0, count: max(1, n))
        cand = .allocate(capacity: max(1, n))
        counts = Array(repeating: 0, count: signals.count)
        sinceLaunch = signals.indices.filter { signals[$0].sinceLaunch == true }
        evidenced = Array(repeating: false, count: signals.count)
        firstLine = Array(repeating: 0, count: signals.count)
    }

    deinit {
        keyStart.deallocate(); keyItems.deallocate(); stamp.deallocate(); cand.deallocate()
    }

    /// Streams the whole file. bcd-log.txt holds one app run, which runs one Wine
    /// session, and its build and device lines are written before the session starts.
    static func scan(_ url: URL, signals: [AutoTuneSignal]) -> AutoTuneLogScanner? {
        guard let handle = try? FileHandle(forReadingFrom: url) else { return nil }
        defer { try? handle.close() }
        let scanner = AutoTuneLogScanner(signals: signals)
        while let data = try? handle.read(upToCount: chunk), !data.isEmpty {
            scanner.feed(data)
        }
        scanner.finish()
        return scanner
    }

    func feed(_ data: Data) {
        data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
            guard let base = raw.baseAddress else { return }
            var start = 0
            while start < raw.count {
                let rest = raw.count - start
                if let nl = memchr(base + start, 0x0A, rest) {
                    let end = start + (UnsafeRawPointer(nl) - (base + start))
                    let piece = UnsafeRawBufferPointer(start: base + start, count: end - start)
                    if carry.isEmpty {
                        line(piece)
                    } else {
                        append(piece)
                        carry.withUnsafeBytes { line($0) }
                        carry.removeAll(keepingCapacity: true)
                    }
                    start = end + 1
                } else {
                    append(UnsafeRawBufferPointer(start: base + start, count: rest))
                    break
                }
            }
        }
    }

    func finish() {
        if !carry.isEmpty {
            carry.withUnsafeBytes { line($0) }
            carry.removeAll()
        }
        if facts.aliveSeconds >= 300 { facts.stage = max(facts.stage, 5) }
    }

    /// A line longer than maxLine is kept to its first maxLine bytes.
    private func append(_ piece: UnsafeRawBufferPointer) {
        let room = Self.maxLine - carry.count
        if room > 0 { carry.append(contentsOf: piece.prefix(room)) }
    }

    private func line(_ whole: UnsafeRawBufferPointer) {
        lineCount += 1
        // The same cut whether the line came whole from one chunk or through `carry`.
        let l = whole.count > Self.maxLine ? UnsafeRawBufferPointer(rebasing: whole[0..<Self.maxLine]) : whole
        guard l.count > 4 else { return }
        // madeira-bcd (round 630, agents U S6 and G2 S0): the last lines of the previous run, which the app quotes at the top of this log
        // ("[INFO] [prev-tail] ..." after an unclean end), are that run's, not this session's: no signal and no fact reads them. 21 of the
        // 177 archive logs with such a block were scored by it (Cult of the Lamb 4DR32H "hung" from the previous run's GPU errors; Mina
        // the Hollower W6PACT matched metal-texture-double-release through it).
        if Self.find(l, Self.mPrevTail) != nil { return }
        // madeira-bcd (2026-11-19): the "[prev-end]" line after that tail (BCDSessionCore.endLine) quotes the previous run's last
        // "[freeze] alive t+", footprint and session lines, so it is that run's too. A session that exited after 6 s was scored "ran"
        // at stage 5 from the previous run's "alive t+1502s", so no early-exit rule could match.
        if Self.find(l, Self.mPrevEnd) != nil { return }
        // Night round 2026-11-11 (agents G10 S2, G1 note on 778A58): the sender's own words ("[user-comment] ..." lines at the top of a sent log,
        // LogUploadCore.commentLines) are a person's text, never the game's: Alan Wake 778A58's comment quoted a shader message and matched
        // dxmt-d3d9-vs-ps-interface ("FIX-FAILED") although the log has no such failure. The app's own live log never has these lines.
        if l.count >= Self.mUserComment.count, Self.mUserComment.indices.allSatisfy({ l[$0] == Self.mUserComment[$0] }) { return }
        if Self.find(l, Self.mLibraryLaunch) != nil {
            for i in sinceLaunch { counts[i] = 0 }
            facts.jitPoolRequestRegion = nil
            facts.jitPoolReplySeen = nil
            facts.fault32BitPC = false
            facts.largestWOWFreeVAMB = nil
            qwaveImportThreads.removeAll(keepingCapacity: true)
            facts.qwaveLoaderFailed = false
            shortAudioStreams.removeAll(keepingCapacity: true)
            facts.repeatedShortAudioPasses = nil
        }
        let filtered = usePairs
        if filtered {
            notePairs(l)
            // Round 668 (G1 S7): only the signals filed under a pair this line holds, in ascending order (see keyStart).
            var nc = 0
            linePairs.withUnsafeBufferPointer { w in
                for word in 0..<64 {
                    var bitsLeft = w[word]
                    while bitsLeft != 0 {
                        let h = word << 6 | bitsLeft.trailingZeroBitCount
                        bitsLeft &= bitsLeft &- 1
                        var k = Int(keyStart[h])
                        let end = Int(keyStart[h + 1])
                        while k < end {
                            let sig = Int(keyItems[k])
                            if stamp[sig] != lineCount { stamp[sig] = lineCount; cand[nc] = Int32(sig); nc += 1 }
                            k += 1
                        }
                    }
                }
            }
            for sig in alwaysItems where stamp[Int(sig)] != lineCount { stamp[Int(sig)] = lineCount; cand[nc] = sig; nc += 1 }
            // insertion sort: a line has a few dozen candidates
            if nc > 1 {
                for a in 1..<nc {
                    let v = cand[a]
                    var b = a - 1
                    while b >= 0 && cand[b] > v { cand[b + 1] = cand[b]; b -= 1 }
                    cand[b + 1] = v
                }
            }
            for c in 0..<nc {
                let i = Int(cand[c])
                if pairsPresent(i) && Self.hasAll(l, needles[i]) { matched(i, l) }
            }
        } else {
            for i in needles.indices where Self.hasAll(l, needles[i]) { matched(i, l) }
        }
        markers(l)
    }

    @inline(__always) private func matched(_ i: Int, _ l: UnsafeRawBufferPointer) {
        counts[i] += 1
        if firstLine[i] == 0 { firstLine[i] = lineCount }
        if !evidenced[i] && evidence.count < 24 {
            evidenced[i] = true
            evidence.append(String(decoding: l.prefix(240), as: UTF8.self))
        }
    }

    @inline(__always) private static func pairHash(_ a: UInt8, _ b: UInt8) -> UInt16 {
        UInt16(truncatingIfNeeded: (UInt32(a) &* 31 &+ UInt32(b)) & 4095)
    }

    /// The pairs of neighbouring bytes of the line, for `pairsPresent`.
    private func notePairs(_ l: UnsafeRawBufferPointer) {
        linePairs.withUnsafeMutableBufferPointer { w in
            for k in 0..<64 { w[k] = 0 }
            guard l.count >= 2 else { return }
            var prev = l[0]
            for k in 1..<l.count {
                let c = l[k], h = Int(Self.pairHash(prev, c))
                w[h >> 6] |= 1 << UInt64(h & 63)
                prev = c
            }
        }
    }

    /// False only when a needle of signal i cannot be in the line noted last.
    @inline(__always) private func pairsPresent(_ i: Int) -> Bool {
        var k = Int(pairStart[i])
        let end = Int(pairStart[i + 1])
        while k < end {
            let h = Int(pairBits[k])
            if linePairs[h >> 6] & (1 << UInt64(h & 63)) == 0 { return false }
            k += 1
        }
        return true
    }

    private static func find(_ l: UnsafeRawBufferPointer, _ needle: [UInt8]) -> Int? {
        guard let base = l.baseAddress, !needle.isEmpty, l.count >= needle.count else { return nil }
        return needle.withUnsafeBytes { n -> Int? in
            guard let hit = memmem(base, l.count, n.baseAddress!, n.count) else { return nil }
            return UnsafeRawPointer(hit) - base
        }
    }

    /// madeira-bcd (round 630): the thread of an "E <hex> ..." line (FEX's log prefix), if the line starts so.
    private static func leadingThread(_ l: UnsafeRawBufferPointer) -> UInt64? {
        guard l.count > 3, l[0] == 0x45, l[1] == 0x20 else { return nil }
        var i = 2, value: UInt64 = 0, digits = 0
        while i < l.count, digits < 8 {
            let c = l[i], d: UInt64
            if c >= 0x30 && c <= 0x39 { d = UInt64(c - 0x30) }
            else if c >= 0x61 && c <= 0x66 { d = UInt64(c - 0x61 + 10) }
            else if c >= 0x41 && c <= 0x46 { d = UInt64(c - 0x41 + 10) }
            else { break }
            value = value * 16 + d
            digits += 1
            i += 1
        }
        return digits > 0 && i < l.count && l[i] == 0x20 ? value : nil
    }

    private static func hasAll(_ l: UnsafeRawBufferPointer, _ list: [[UInt8]]) -> Bool {
        for n in list where find(l, n) == nil { return false }
        return !list.isEmpty
    }

    /// The decimal number right after `marker`, if any.
    private static func number(_ l: UnsafeRawBufferPointer, after marker: [UInt8], hex: Bool = false) -> UInt64? {
        guard let at = find(l, marker) else { return nil }
        var i = at + marker.count, value: UInt64 = 0, digits = 0
        while i < l.count, digits < 16 {
            let c = l[i]
            let d: UInt64
            if c >= 0x30 && c <= 0x39 { d = UInt64(c - 0x30) }
            else if hex && c >= 0x61 && c <= 0x66 { d = UInt64(c - 0x61 + 10) }
            else if hex && c >= 0x41 && c <= 0x46 { d = UInt64(c - 0x41 + 10) }
            else { break }
            value = value * (hex ? 16 : 10) + d
            digits += 1
            i += 1
        }
        return digits > 0 ? value : nil
    }

    private static let mBuild = Array("[build] v0.1.".utf8)
    private static let mAudioPacingStream = Array("[ios_audio] ml1230 pacing stream=0x".utf8)
    private static let mAudioWritePercent = Array(" s (".utf8)
    private static let mAudioShort = Array("; device short ".utf8)
    private static let mAudioShortPassCount = Array(" ms in ".utf8)
    private static let mAudioPassCount = Array(" of ".utf8)
    private static let mAudioLargestPass = Array("(largest pass ".utf8)
    private static let mAudioRing = Array(" frames); ring ".utf8)
    private static let mAudioRingMaximum: [UInt8] = [0x2e, 0x2e]
    private static let mDevice = Array("[device] model=".utf8)
    private static let mRam = Array(" ram=".utf8)
    private static let mLaunch = Array("[device] launch:".utf8)
    private static let mAvailable = Array("available=".utf8)
    private static let mFreeDisk = Array(" free-disk=".utf8)
    private static let mDock = Array("[dock-launch]".utf8)
    /// A D3D12 game opens a command queue; a D3D11 game may only probe D3D12CreateDevice (GTA V Legacy).
    private static let mD3D12 = Array("[madeira-d3d12] command queue: type".utf8)
    private static let mWineStart = Array("[phase] wine-start".utf8)
    private static let mModule = Array("Load module ".utf8)
    private static let mX64Image = Array("[x64-image]".utf8)
    private static let mJitImageFail = Array("[jit-pool] EXHAUSTED (image 0x".utf8)
    /// "+0x" as bytes, not as an Array("...".utf8) literal: tools/autotune-fixture.py keeps every line a literal of that
    /// shape matches, and "+0x" would match far more than the pool's line.
    private static let mPlus0x: [UInt8] = [0x2B, 0x30, 0x78]
    private static let mMapImage = Array("ml985: map_image_view size=0x".utf8)
    private static let mFixedBase = Array("base=0x140000000 ".utf8)
    private static let mRelocsStripped = Array("charact=0x23 ".utf8)
    private static let mPresenting = Array("Game is presenting (#1".utf8)
    private static let mSettled = Array("Early detach: game presenting and settled".utf8)
    private static let mAlive = Array("[freeze] alive t+".utf8)
    private static let mLimitLine = Array("ml992: os_proc_available_memory=".utf8)
    /// " MB = " as bytes, not as an Array("...".utf8) literal: tools/autotune-fixture.py keeps every line a literal of that
    /// shape matches, and this one would match far more than the ml992 line.
    private static let mLimitEq: [UInt8] = [0x20, 0x4D, 0x42, 0x20, 0x3D, 0x20]
    private static let mFootprint = Array("[footprint] rev=ml358 phys=".utf8)
    /// The fast sampler's line ("[footprint] rev=ml1060 fast phys=N MB"): near the limit it is written more often than the
    /// ml358 census, so a kill's last reading is often only there (Miles Morales V4JGSJ: 8154 MB fast vs 7975 MB census).
    private static let mFootprintFast = Array("[footprint] rev=ml1060 fast phys=".utf8)
    /// madeira-bcd (round 630, agent T2 S11; ZPN4G0, DYD7EN): the same physical footprint, fresher than the [footprint] lines (every
    /// 2-3 s): a burst ("phys=") and the per-300-ms counters ("fpMB="). Not from a previous session's tail.
    private static let mMemBurst = Array("[mem-burst] rev=624 +".utf8)
    private static let mPhysEq = Array(" phys=".utf8)
    private static let mXpLine = Array("[xp] ".utf8)
    private static let mFpMB = Array(" fpMB=".utf8)
    private static let mPrevTail = Array("[prev-tail]".utf8)
    private static let mPrevEnd = Array("[prev-end]".utf8)
    /// madeira-bcd (2026-11-20): Wine starting a system32 program the bundle does not ship, `wine: failed to start
    /// L"C:\\windows\\system32\\winemenubuilder.exe": c0000135` (build/wine-i386/build.sh leaves winemenubuilder out: there is no host
    /// desktop). Shell32 starts it by itself (`winemenubuilder.exe -a`), also after the game's first frame.
    private static let mSystem32StartFail = Array("wine: failed to start L\"C:\\\\windows\\\\system32\\\\".utf8)
    private static let mStartFailNoFile = Array("\": c0000135".utf8)
    private static let mExitNoFile = Array("exit_code=0xc0000135)".utf8)
    private static let mChildExitNoFile = Array("child exited with code -1073741515".utf8)
    /// "[user-comment] " as bytes, not as an Array("...".utf8) literal: tools/autotune-fixture.py keeps every line a literal matches, and a
    /// sender's comment must never reach a fixture because of this marker.
    private static let mUserComment: [UInt8] = [0x5B, 0x75, 0x73, 0x65, 0x72, 0x2D, 0x63, 0x6F, 0x6D, 0x6D, 0x65, 0x6E, 0x74, 0x5D, 0x20]
    private static let mLibraryLaunch = Array("[bcd] library launch ".utf8)
    /// madeira-bcd (round 630, agent T2 S7): the owner of a stuck FEX lock ("| owner teb=... tid=0024").
    private static let mOwnerTid = Array("| owner teb=".utf8)
    private static let mTidEq = Array(" tid=".utf8)
    /// madeira-bcd (round 630, agent T2 S12): "[swap] ml1077 stats: ... coverage broad: disk N MB of C cap, ..., disk-full refusals R".
    private static let mSwapStats = Array("[swap] ml1077 stats".utf8)
    private static let mSwapDisk = Array("coverage broad: disk ".utf8)
    private static let mSwapOfCap = Array(" MB of ".utf8)
    private static let mSwapRefusals = Array("disk-full refusals ".utf8)
    private static let mPeak = Array("(peak ".utf8)
    private static let mQuit = Array("[frontend] graceful close requested".utf8)
    private static let mReturned = Array("[frontend] returned to library".utf8)
    private static let mExitReport = Array("[exit-report] status=0x".utf8)
    private static let mClosedBeforePicture = Array("[exit-report] the game closed by itself before it showed a picture".utf8)
    private static let mUnhandled = Array("Unhandled exception".utf8)
    private static let mWinePageFault = Array("wine: Unhandled page fault on ".utf8)
    private static let mFaultPC = Array(" at address ".utf8)
    private static let mWOWFreeVARefusal = Array("[wow-window] refused: map too small (".utf8)
    private static let mWOWFreeVAUnits = Array(" MB free VA; a window needs 4096 MB plus ".utf8)
    private static let mRootFrame = Array("ACCEPTING terminal root frame".utf8)
    /// madeira-bcd (round 626): Metal's own assertion (an API misuse it does not survive, e.g. "Command encoder released without
    /// endEncoding" after BCD ended a faulted encode thread) and the abort trap the app took after it.
    private static let mMetalAssertion = Array("failed assertion `".utf8)
    private static let mTaskExcBreakpoint = Array("[task-exc] BREAKPOINT #".utf8)
    /// madeira-bcd (build 1006, SILENT HILL f 1NGHAM/B5J5QK/WWZFFK, Witcher 2 57G029/JABVXB): a native host thread
    /// (Metal completion queue or DXMT encode thread) faulted fatally and terminated Madeira before [session] printed.
    private static let mNativeThreadDecline = Array("NATIVE-THREAD DECLINE".utf8)
    private static let mRuntimeError = Array("Runtime error!".utf8)
    /// madeira-bcd (round 624, Gal*Gun 2 B2B7BR): an Unreal Engine 4 program's own crash window ("The UE4-<project> Game has crashed and
    /// will close"), shown when the program crashed; the session had no exit status and was scored "ran".
    private static let mUE4Crash = Array("has crashed and will close".utf8)
    private static let mSteamNotFound = Array("steam_api found no running Steam".utf8)
    private static let mLauncherError = Array("(LAUNCHER_ERR_".utf8)
    private static let mFreeze = Array("cause=unexplained-FREEZE".utf8)
    private static let mMainStall = Array("[main-stall] #".utf8)
    private static let mFexlockStuck = Array("[fexlock] STUCK write-wait".utf8)
    /// madeira-bcd (round 624, RETRO-1 R4): the [spin] report's look at a guest thread in a tight loop.
    private static let mSpinLook = Array(" look 1: x64->EC ".utf8)
    /// madeira-bcd (round 624, Farming Simulator 22): an unhandled host fault in a thread with no TEB (both on one line).
    private static let mMachUnhandled1 = Array("[mach_exc] UNHANDLED #1 pc=".utf8)   // "#1 pc=": not #12400 (Watch Dogs 2's SMC traps)
    private static let mX18Zero = Array(" x18=0x0 ".utf8)
    private static let mDetachWait = Array("detach-wait: presents=".utf8)
    private static let mDockRunning = Array("[dock-report] launch-game-running=1".utf8)
    private static let mDockEnded = Array("[dock-report] launch-game-ended=1".utf8)
    private static let mDockClientError = Array("[dock-report] launch-client-error=".utf8)
    /// Night round 2026-11-11 (agents G5 S3, G5 S14, T3 S2, G2 S8): see the facts of the same names.
    private static let mSrwHang = Array("[srw-hang] ml2250 tid=".utf8)
    private static let mStoreFaults = Array("[fault-cost] ml685 emulated-store faults=".utf8)
    private static let mWowRwxPlainUnset = Array("[wow-rwx] ml1279 MADEIRA_WOW_RWX_PLAIN=(unset)".utf8)
    private static let mUnityCrashHandler32 = Array("UnityCrashHandler32.exe".utf8)
    private static let mBcCensusTotal = Array("[bc-census] ml653   TOTAL logical BC bytes = ".utf8)
    private static let mJITPoolRequest = Array("[jit-pool] request ".utf8)
    private static let mJitDebuggerUnanswered = Array("[jit-debugger] the pool request was not answered".utf8)
    private static let mJitPoolFailed = Array("JIT pool allocation FAILED".utf8)
    private static let mLaunchView = Array("[launch-view] dismissed reason=".utf8)
    private static let mLaunchViewGameWindow = Array("[launch-view] dismissed reason=game-window".utf8)
    private static let mSteamErrorReporterGate = Array("(steamerrorreporter gate)".utf8)
    private static let mCoverByPresent = Array("dismissed reason=present".utf8)
    private static let mDeviceError = Array("Device error at frame".utf8)
    /// madeira-bcd (round 624, Rise of the Tomb Raider): the game's own message (mirrored by [guest-log]) that its swapchain could not be
    /// created. It ends itself with exit 0 and never presents, and without this the session was scored "ran" or "quit" (8 Dock logs).
    private static let mSwapChainFail = Array("[SwapChain] Error occurred during creation.".utf8)
    /// madeira-bcd (round 626, agent G1 S13): WineServerBridge.m's fatal_error: the Wine server thread ended, so the session cannot play
    /// ("[Wine] FATAL: bind: Operation not permitted" in a LiveContainer install, ZJC49F, WHVV4H; ".wineserver must not be accessible by
    /// other users"). 4 of the 11 archive logs with it were scored ran from the cover button or the clock; it counts as an error exit now.
    private static let mWineFatal = Array("[Wine] FATAL: ".utf8)
    /// madeira-bcd (round 626, agent P S3): a native plugin's import that was not found (the log doubles each backslash), and the
    /// program's own exit with code 1 after it (pluginImportMissing).
    private static let mImportDllLibrary = Array("err:module:import_dll Library ".utf8)
    private static let mLoaderImport = Array("err:module:loader_init Importing dlls for".utf8)
    private static let mLoaderImportFailed = Array("failed, status c0000135".utf8)
    private static let mPluginsDir = Array("\\\\Plugins\\\\".utf8)
    private static let mNotFoundEnd = Array(") not found".utf8)
    private static let mExitOne = Array("NtTerminateProcess(handle=0xffffffffffffffff, exit_code=0x1)".utf8)
    private static let mTerminate = Array("NtTerminateProcess(".utf8)
    private static let mErrorCode = Array("exit_code=0xc".utf8)
    /// The whole Wine process finished with code 0 (the trailing " (" keeps code 0 from matching 01, 0x.. and the like).
    private static let mWineExit0 = Array("[WineProc] Wine exited with code 0 (".utf8)
    private static let mMainExitedChildren = Array("[WineProc] madeira-bcd: the main process exited but".utf8)
    private static let mFocus = Array("[hwinput] keyboard focus: ".utf8)
    private static let mFocusElsewhereInactive = Array("elsewhere (app inactive)".utf8)
    private static let mFocusElsewherePointer = Array("elsewhere (pointer left the game view)".utf8)
    /// 0x8... codes too: a breakpoint (0x80000003) or Wine's assertion exit (0x80000101).
    private static let mWarningCode = Array("exit_code=0x8".utf8)
    private static let mChildNegative = Array("child exited with code -".utf8)
    private static let mInitFailed = Array("\" failed to initialize, aborting".utf8)
    /// The whole app ended: an Objective-C exception (Warcraft III's 16-bit back buffer,
    /// 'CAMetalLayerInvalid'), or the redelivery guard ending a fault loop (Warcraft II's
    /// self-modifying code). Both leave a killed run whose log says why.
    private static let mObjCException = Array("*** Terminating app due to uncaught exception".utf8)
    private static let mRedelivKill = Array("[redeliv] terminating process".utf8)
    private static let mMscoreeErr = Array("err:mscoree:".utf8)
    private static let mMonoMissing = Array("Wine Mono is not installed".utf8)
    private static let mWinName = Array("[win-name] #".utf8)
    private static let mText = Array(" text=\"".utf8)
    /// The app's own words for a Madeira Dock session that runs only the one-time installs: in the "[madeira-dock] app N: ..." line
    /// and again in the "[dock-installers] app=N ..." line, once per such session and in no other.
    /// The session summary line (BCDSessionCore.swift), not the line that says a session did not end cleanly.
    private static let mSession = Array("[session] length=".utf8)
    private static let mSessionAverage: [UInt8] = [0x20, 0x61, 0x76, 0x67, 0x3D]   // " avg=" as bytes: tools/autotune-fixture.py keeps every line a literal matches
    private static let mSessionLow1: [UInt8] = [0x20, 0x6C, 0x6F, 0x77, 0x31, 0x3D]   // " low1=" as bytes: tools/autotune-fixture.py keeps every line a literal matches
    private static let mSessionPlay: [UInt8] = [0x20, 0x70, 0x6C, 0x61, 0x79, 0x3D]   // " play=" as bytes: tools/autotune-fixture.py keeps every line a literal matches
    private static let mSessionPartial: [UInt8] = [0x20, 0x70, 0x61, 0x72, 0x74, 0x69, 0x61, 0x6C, 0x3D, 0x31, 0x20]   // " partial=1 " as bytes: tools/autotune-fixture.py keeps every line a literal matches
    private static let mInstallsOnly = Array("this session runs only the one-time installs".utf8)
    private static let mInstallsEnded = Array("[dock-installers] end succeeded=".utf8)
    /// Window titles that read like an error and are not one. GameMaker's runner creates a hidden form named "Error Messages"
    /// at start, long before the game's own window (Hotline Miami, logs 339R82 and 1VPXSG, lines 1913 and 1919 of 12,400);
    /// counted as the game's error box it made a game that ended itself with exit 0 a "crash".
    /// madeira-bcd (round 626, agent G1 S12): BioWare's configuration utility (DAOriginsConfig.exe; Mass Effect's shares the page) has a
    /// group box titled "Error Log"; counted as the game's error box it made the first-run settings screen a crash (Dragon Age: Origins
    /// 6E2BH0). In 2,589 archive logs that title is in this one only.
    private static let notDialogs: Set<String> = ["Error Messages", "Error Log"]
    private static let errorWords = ["error", "Error", "ERROR", "could not", "Could not", "Could Not", "failed", "Failed",
                                     "not supported", "unable", "Unable", "cannot", "Cannot", "Fatal", "fatal"].map { Array($0.utf8) }

    /// Modified by BCD (2026-12-02): distinguish sustained short passes on one audio stream
    /// from occasional short passes in otherwise healthy pacing windows.
    private func observeAudioPacing(_ line: UnsafeRawBufferPointer, stream: UInt64) {
        typealias S = AutoTuneLogScanner
        guard let at = S.find(line, S.mAudioShort) else { return }
        let device = UnsafeRawBufferPointer(rebasing: line[at...])
        guard let short = S.number(device, after: S.mAudioShortPassCount),
              let passes = S.number(device, after: S.mAudioPassCount),
              let largest = S.number(device, after: S.mAudioLargestPass),
              let ringAt = S.find(device, S.mAudioRing),
              let padding = S.number(UnsafeRawBufferPointer(rebasing: device[ringAt...]), after: S.mAudioRingMaximum),
              let written = S.number(line, after: S.mAudioWritePercent),
              passes >= 100, short <= passes, short * 10 >= passes * 9,
              padding > 0, padding < largest, written >= 25 else {
            shortAudioStreams.remove(stream)
            return
        }
        if shortAudioStreams.contains(stream) { facts.repeatedShortAudioPasses = true }
        else if shortAudioStreams.count < 64 { shortAudioStreams.insert(stream) }
    }

    private func markers(_ l: UnsafeRawBufferPointer) {
        typealias S = AutoTuneLogScanner
        if facts.repeatedShortAudioPasses != true,
           let stream = S.number(l, after: S.mAudioPacingStream, hex: true) {
            observeAudioPacing(l, stream: stream)
        }
        if S.find(l, S.mSession) != nil {
            facts.sessionPartial = S.find(l, S.mSessionPartial) != nil
            facts.sessionAverageFPS = S.number(l, after: S.mSessionAverage).map { Int($0) }
            facts.sessionLow1FPS = S.number(l, after: S.mSessionLow1).map { Int($0) }
            facts.sessionPlaySeconds = S.number(l, after: S.mSessionPlay).map { Int($0) }
        }
        if facts.build == nil, let v = S.number(l, after: S.mBuild) { facts.build = Int(v) }
        if facts.ramMB == nil, S.find(l, S.mDevice) != nil, let v = S.number(l, after: S.mRam) { facts.ramMB = Int(v) }
        if facts.availableMB == nil, S.find(l, S.mLaunch) != nil, let v = S.number(l, after: S.mAvailable) {
            facts.availableMB = Int(v)
        }
        if facts.freeDiskGB == nil, S.find(l, S.mFreeDisk) != nil, let v = S.number(l, after: S.mFreeDisk) { facts.freeDiskGB = Int(v) }
        if !facts.dock, S.find(l, S.mDock) != nil { facts.dock = true }
        if !facts.d3d12, S.find(l, S.mD3D12) != nil { facts.d3d12 = true }
        if facts.stage < 1, S.find(l, S.mWineStart) != nil { facts.stage = 1 }
        if facts.stage < 2, S.find(l, S.mModule) != nil || S.find(l, S.mX64Image) != nil { facts.stage = 2 }
        if facts.stage < 3, S.find(l, S.mPresenting) != nil { facts.stage = 3 }
        if facts.stage < 4, S.find(l, S.mSettled) != nil { facts.stage = 4 }
        if !facts.frameSeen, S.find(l, S.mPresenting) != nil || S.find(l, S.mSettled) != nil { facts.frameSeen = true }
        if let at = S.find(l, S.mJitImageFail),
           let size = S.number(UnsafeRawBufferPointer(rebasing: l[at...]), after: S.mPlus0x, hex: true) {
            facts.jitImageFailMB = max(facts.jitImageFailMB ?? 0, Int(min(size >> 20, 1 << 20)))
        }
        if S.find(l, S.mMapImage) != nil, S.find(l, S.mFixedBase) != nil, S.find(l, S.mRelocsStripped) != nil,
           let size = S.number(l, after: S.mMapImage, hex: true) {
            facts.fixedExeMB = max(facts.fixedExeMB ?? 0, Int(min(size >> 20, 1 << 20)))
        }
        if let v = S.number(l, after: S.mAlive) { facts.aliveSeconds = max(facts.aliveSeconds, Int(v)) }
        if facts.limitMB == nil, let at = S.find(l, S.mLimitLine),
           let v = S.number(UnsafeRawBufferPointer(rebasing: l[at...]), after: S.mLimitEq), v >= 1024, v <= 65536 {
            facts.limitMB = Int(v)
        }
        if let v = S.number(l, after: S.mFootprint) {
            facts.lastFootprintMB = Int(v)
            facts.lastSlowFootprintMB = Int(v)
            facts.lastFootprintFast = false
            if let p = S.number(l, after: S.mPeak) { facts.peakFootprintMB = max(facts.peakFootprintMB ?? 0, Int(p)) }
        } else if let v = S.number(l, after: S.mFootprintFast) {
            facts.lastFootprintMB = Int(v)
            facts.lastFootprintFast = true
            facts.peakFootprintMB = max(facts.peakFootprintMB ?? 0, Int(v))
        } else if let v = S.find(l, S.mMemBurst) != nil ? S.number(l, after: S.mPhysEq)
                        : S.find(l, S.mXpLine) != nil ? S.number(l, after: S.mFpMB) : nil, v >= 64 {
            // madeira-bcd (round 630, agent T2 S11): a fresher sample of the same footprint, as the fast sampler's; a [footprint] line
            // after it takes over again. ZPN4G0 ended 6649 MB (burst) of 6656 when the last [footprint] said 6330; DYD7EN 8076 (fpMB) of
            // 8191 against 7671: both "killed" now, and the swap rules can answer.
            facts.lastFootprintMB = Int(v)
            facts.lastFootprintFast = true
            facts.peakFootprintMB = max(facts.peakFootprintMB ?? 0, Int(v))
        }
        if let at = S.find(l, S.mSwapStats) {
            let tail = UnsafeRawBufferPointer(rebasing: l[at...])
            if let d = S.find(tail, S.mSwapDisk) {
                let rest = UnsafeRawBufferPointer(rebasing: tail[d...])
                facts.swapDiskMB = S.number(rest, after: S.mSwapDisk).map { Int($0) }
                facts.swapCapMB = S.number(rest, after: S.mSwapOfCap).map { Int($0) }
                facts.swapDiskRefusals = S.number(rest, after: S.mSwapRefusals).map { Int($0) }
            }
        }
        if S.find(l, S.mQuit) != nil {
            if !facts.quitRequested {
                // madeira-bcd (round 630, agent T1 S30; Marvel's Spider-Man: Miles Morales 569HA2): a helper's error exit before the first frame
                // (crs-video.exe, c0000135) in a session that reached stage 4 is not the game's crash at the quit either; outcome() already
                // exempts it (helperExitOnly), the quit's snapshot did not, and 13.6 minutes at 49 FPS were scored "hung".
                let helperOnlyNow = facts.errorExits > 0 && facts.frameSeen && facts.stage >= 4 && !facts.lastErrorExitAfterFrame
                // round 630 (agent O2 S6): nor the Dock's Steam client crashing before the game's window came up
                let beforeWindowNow = facts.gameWindowSeen ? facts.unhandledBeforeWindow + (helperOnlyNow ? 0 : facts.errorExitsBeforeWindow) : 0
                facts.crashEvidenceAtQuit = facts.crashEvidence - (helperOnlyNow ? facts.errorExits : 0) - beforeWindowNow
                facts.launcherErrorBeforeQuit = facts.launcherErrors > 0
                facts.lockFreezeAtQuit = facts.lockFreeze
                facts.spinFreezeAtQuit = facts.spinFreeze
            }
            facts.quitRequested = true
        }
        if S.find(l, S.mReturned) != nil { facts.returnedToLibrary = true }
        if !facts.cleanMainExit, S.find(l, S.mWineExit0) != nil { facts.cleanMainExit = true }
        if S.find(l, S.mFocus) != nil {
            facts.focusLeft = S.find(l, S.mFocusElsewhereInactive) != nil || S.find(l, S.mFocusElsewherePointer) != nil
        }
        if facts.cleanMainExit, !facts.childrenPending, S.find(l, S.mMainExitedChildren) != nil { facts.childrenPending = true }
        if !facts.closedBeforePicture, S.find(l, S.mClosedBeforePicture) != nil { facts.closedBeforePicture = true }
        if let v = S.number(l, after: S.mExitReport, hex: true) {
            if !facts.cleanMainExit { facts.exitStatus = UInt32(truncatingIfNeeded: v) }
            else if facts.childrenPending { facts.childExitStatus = UInt32(truncatingIfNeeded: v) }
        }
        if S.find(l, S.mUnhandled) != nil || S.find(l, S.mRootFrame) != nil {
            if !facts.cleanMainExit { facts.unhandled += 1 } else if facts.childrenPending { facts.childUnhandled += 1 }
        }
        if !facts.fault32BitPC, S.find(l, S.mWinePageFault) != nil,
           let address = S.find(l, S.mFaultPC) {
            // kernelbase prints ExceptionAddress with %p, padded to the faulting process's pointer width.
            let start = address + S.mFaultPC.count
            let end = start + 8
            facts.fault32BitPC = l.count > end && l[end] == 0x20 && l[start..<end].allSatisfy {
                (0x30...0x39).contains($0) || (0x41...0x46).contains($0) || (0x61...0x66).contains($0)
            }
        }
        if S.find(l, S.mWOWFreeVAUnits) != nil,
           let free = S.number(l, after: S.mWOWFreeVARefusal).flatMap(Int.init(exactly:)) {
            facts.largestWOWFreeVAMB = max(facts.largestWOWFreeVAMB ?? 0, free)
        }
        if !facts.metalAssertion, S.find(l, S.mMetalAssertion) != nil { facts.metalAssertion = true }
        else if facts.metalAssertion, facts.unhandled == 0, S.find(l, S.mTaskExcBreakpoint) != nil { facts.unhandled = 1 }
        if !facts.cleanMainExit, S.find(l, S.mNativeThreadDecline) != nil { facts.unhandled += 1 }
        if S.find(l, S.mRuntimeError) != nil || S.find(l, S.mUE4Crash) != nil { facts.runtimeErrorDialog = true }
        if S.find(l, S.mSteamNotFound) != nil { facts.steamNotFound = true }
        if S.find(l, S.mLauncherError) != nil { facts.launcherErrors += 1 }
        if S.find(l, S.mFreeze) != nil { facts.freezeGaps += 1 }
        if S.find(l, S.mMainStall) != nil { facts.mainStalls += 1 }
        if S.find(l, S.mFexlockStuck) != nil {
            facts.fexlockStuck += 1
            // madeira-bcd (round 630, agent T2 S7): the line's own thread ("E 24 [fexlock] ...") is the owner it waits for.
            if let owner = S.find(l, S.mOwnerTid).flatMap({ S.number(UnsafeRawBufferPointer(rebasing: l[$0...]), after: S.mTidEq, hex: true) }),
               let me = S.leadingThread(l), owner == me {
                facts.fexlockSelfWait += 1
            }
        }
        if S.find(l, S.mSpinLook) != nil { facts.spinReports += 1 }
        if S.find(l, S.mMachUnhandled1) != nil, S.find(l, S.mX18Zero) != nil { facts.machFaultNoTeb += 1 }
        if !facts.cleanMainExit, S.find(l, S.mSwapChainFail) != nil { facts.errorExits += 1; facts.lastErrorExitAfterFrame = facts.frameSeen }
        if !facts.cleanMainExit, S.find(l, S.mWineFatal) != nil { facts.errorExits += 1; facts.lastErrorExitAfterFrame = facts.frameSeen }
        if !facts.pluginImportMissing, S.find(l, S.mImportDllLibrary) != nil, S.find(l, S.mPluginsDir) != nil, S.find(l, S.mNotFoundEnd) != nil {
            facts.pluginImportMissing = true
        }
        if !facts.qwaveLoaderFailed {
            // The Discord plug-in's missing qwave can be harmless. Attribute a loader failure
            // only to the thread that actually reported that missing import.
            if let at = S.find(l, S.mImportDllLibrary), at > 0, l[at - 1] == 0x3a,
               S.find(l, S.mNotFoundEnd) != nil,
               let tid = UInt32(String(decoding: l[..<(at - 1)], as: UTF8.self), radix: 16),
               String(decoding: l[(at + S.mImportDllLibrary.count)...].prefix(10), as: UTF8.self)
                 .lowercased().hasPrefix("qwave.dll ") {
                qwaveImportThreads.insert(tid)
            } else if !qwaveImportThreads.isEmpty, let at = S.find(l, S.mLoaderImport), at > 0, l[at - 1] == 0x3a,
                      S.find(l, S.mLoaderImportFailed) != nil,
                      let tid = UInt32(String(decoding: l[..<(at - 1)], as: UTF8.self), radix: 16),
                      qwaveImportThreads.contains(tid) {
                facts.qwaveLoaderFailed = true
            }
        }
        if facts.pluginImportMissing, !facts.cleanMainExit, S.find(l, S.mExitOne) != nil {
            facts.errorExits += 1; facts.lastErrorExitAfterFrame = facts.frameSeen
        }
        if let v = S.number(l, after: S.mDetachWait) {
            facts.presentsCounted = true
            facts.presentsLogged = max(facts.presentsLogged, Int(v))
            if Int(v) == facts.presentsLast { facts.presentsFlat += 1 } else { facts.presentsLast = Int(v); facts.presentsFlat = 0 }
            if v >= 1 { facts.stage = max(facts.stage, 3); facts.frameSeen = true }
            if v >= 600 { facts.stage = max(facts.stage, 4) }   // about 20 s of frames
        }
        if facts.stage < 3, S.find(l, S.mLaunchView) != nil { facts.stage = 3 }
        if !facts.dockGameRunning, S.find(l, S.mDockRunning) != nil { facts.dockGameRunning = true }
        if !facts.dockGameEnded, S.find(l, S.mDockEnded) != nil { facts.dockGameEnded = true }
        if let v = S.number(l, after: S.mDockClientError), v < 1_000_000 { facts.dockLaunchError = Int(v) }
        // Night round 2026-11-11 (agents G5 S3, G5 S14, T3 S2, G2 S8).
        if S.find(l, S.mSrwHang) != nil { facts.srwHangs += 1 }
        if let v = S.number(l, after: S.mStoreFaults) { facts.emulatedStoreFaults = Int(min(v, 1 << 40)) }
        if !facts.wowRwxPlainUnset, S.find(l, S.mWowRwxPlainUnset) != nil { facts.wowRwxPlainUnset = true }
        if !facts.unityCrashHandler32, S.find(l, S.mUnityCrashHandler32) != nil { facts.unityCrashHandler32 = true }
        if let v = S.number(l, after: S.mBcCensusTotal), v > 0 { facts.bcCensusKB = Int(min(v, 1 << 40)) }
        // madeira-bcd 2026-11-29 (FRBZJT): distinguish an answered request and a later stop during mapping.
        // A reply to A cannot settle a later request for B.
        if let marker = S.find(l, S.mJITPoolRequest) {
            let start = marker + S.mJITPoolRequest.count
            let fields = String(decoding: l[start...], as: UTF8.self).split(separator: " ", maxSplits: 1)
            if fields.count == 2 {
                let region = fields[0]
                if region.hasSuffix(":"), fields[1].hasPrefix("size=") {
                    facts.jitPoolRequestRegion = String(region.dropLast())
                } else if fields[1].hasPrefix("answered after "),
                          facts.jitPoolRequestRegion == nil || facts.jitPoolRequestRegion == String(region) {
                    facts.jitPoolRequestRegion = nil
                    facts.jitPoolReplySeen = true
                }
            }
        }
        if !facts.jitDebuggerUnanswered, S.find(l, S.mJitDebuggerUnanswered) != nil { facts.jitDebuggerUnanswered = true }
        if !facts.jitPoolFailed, S.find(l, S.mJitPoolFailed) != nil { facts.jitPoolFailed = true }
        if !facts.steamClientCrashSeen, S.find(l, S.mSteamErrorReporterGate) != nil { facts.steamClientCrashSeen = true }
        if !facts.gameWindowSeen, facts.dock, S.find(l, S.mLaunchViewGameWindow) != nil {
            facts.gameWindowSeen = true
            if facts.steamClientCrashSeen {
                facts.unhandledBeforeWindow = facts.unhandled
                facts.errorExitsBeforeWindow = facts.errorExits
            }
        }
        if S.find(l, S.mLaunchView) != nil, S.find(l, S.mCoverByPresent) != nil { facts.frameSeen = true }
        if S.find(l, S.mDeviceError) != nil { facts.gpuErrors += 1 }
        // madeira-bcd (2026-11-20): a system32 program Wine could not start because the bundle has no file for it is not the game failing.
        // Its pseudo-process ends with NtTerminateProcess(exit_code=0xc0000135) and "child exited with code -1073741515" (0xc0000135):
        // after the first frame those two scored a session that played 105 s and went to the background "crashed" instead of "ran".
        // One of each per such start; any other error exit, and a c0000135 the game's own start or a DLL gives, still count.
        if S.find(l, S.mSystem32StartFail) != nil, S.find(l, S.mStartFailNoFile) != nil {
            missingProgramTerminates += 1
            missingProgramChildExits += 1
        }
        if missingProgramTerminates > 0, S.find(l, S.mTerminate) != nil, S.find(l, S.mExitNoFile) != nil {
            missingProgramTerminates -= 1
        } else if missingProgramChildExits > 0, S.find(l, S.mChildExitNoFile) != nil {
            missingProgramChildExits -= 1
        } else if (S.find(l, S.mTerminate) != nil && (S.find(l, S.mErrorCode) != nil || S.find(l, S.mWarningCode) != nil))
            || S.find(l, S.mChildNegative) != nil || S.find(l, S.mInitFailed) != nil
            || S.find(l, S.mObjCException) != nil || S.find(l, S.mRedelivKill) != nil {
            if !facts.cleanMainExit { facts.errorExits += 1; facts.lastErrorExitAfterFrame = facts.frameSeen }
            else if facts.childrenPending { facts.childErrorExits += 1 }
        }
        if !facts.monoMissing, S.find(l, S.mMscoreeErr) != nil, S.find(l, S.mMonoMissing) != nil { facts.monoMissing = true }
        if !facts.installsOnly, S.find(l, S.mInstallsOnly) != nil { facts.installsOnly = true }
        if !facts.installsEnded, S.find(l, S.mInstallsEnded) != nil { facts.installsEnded = true }
        if facts.dialogs.count < 4, S.find(l, S.mWinName) != nil, let t = S.find(l, S.mText) {
            let start = t + S.mText.count
            var end = start
            while end < l.count, l[end] != 0x22 { end += 1 }      // the closing quote
            let text = String(decoding: UnsafeRawBufferPointer(rebasing: l[start..<min(end, start + 200)]), as: UTF8.self)
            // A caption alone ("Critical error") says less than the box's own line; keep both, once each.
            if S.errorWords.contains(where: { S.find(UnsafeRawBufferPointer(rebasing: l[start..<end]), $0) != nil }),
               !S.notDialogs.contains(text), !facts.dialogs.contains(text) { facts.dialogs.append(text) }
        }
    }
}

// MARK: - One session's result

/// What the app knew when the session ended (LibraryModel.finish), or what a
/// leftover session marker says about a run that never came back.
struct AutoTuneSessionEnd: Codable {
    var sawProcess = true
    var quitRequested = false
    var crashStatus: UInt32?
    var presents: Int?
    var seconds: Double = 0
    /// The app did not come back: recovered from a leftover marker at the next start.
    var killed = false
    /// After a killed run the app asks: "closed-by-itself", "froze" or "i-closed".
    var userSaid: String?
    /// Memory limit at launch (phys_footprint + available), for a likely memory kill.
    var limitMB: Int?
}

struct AutoTuneReport: Codable, Equatable {
    /// "crashed", "killed", "hung", "exited-early" (failures); "ran", "quit" (it played);
    /// "inconclusive" (never started, or the user closed the app).
    var outcome: String
    var stage: Int
    var seconds: Double
    var presents: Int
    var peakMB: Int?
    var dock: Bool
    var d3d12: Bool
    var ramMB: Int?
    /// Ids of the rules whose signals this session showed, best first.
    var matched: [String]
    var evidence: [String]
    /// The game's own error boxes (AutoTuneLogFacts.dialogs).
    var dialogs: [String] = []
    /// The Madeira build the session ran ("[build] v0.1.N").
    var build: Int?
    /// The session failed and a .NET Framework program in it found no Wine Mono
    /// (AutoTuneLogFacts.monoMissing). Optional, so that a saved state without it still loads.
    var monoMissing: Bool?
    /// The largest image that got no JIT-pool copy, in MiB (AutoTuneLogFacts.jitImageFailMB). Optional, so that a saved
    /// state without it still loads.
    var jitImageFailMB: Int?
    /// The main program's image in MiB (AutoTuneLogFacts.fixedExeMB). Optional, so that a saved state without it still loads.
    var fixedExeMB: Int?
    /// The last footprint line as a percentage of the memory limit (AutoTuneRule.memoryMinPct); nil when the log has no footprint line or
    /// neither the marker nor the log names the limit. Optional, so that a saved state without it still loads.
    var memoryPct: Int?
    /// madeira-bcd (round 624): the free storage in whole GB at the session's start (AutoTuneLogFacts.freeDiskGB); a swap attempt is sized to
    /// it. Optional, so that a saved state without it still loads.
    var freeDiskGB: Int?
    /// madeira-bcd (round 630, agent T2 S12): whether the swap file reached its cap (AutoTuneRule.swapCapHit); nil when the log has no
    /// stats line with the cap. Optional, so that a saved state without it still loads.
    var swapCapHit: Bool?
    /// Night round 2026-11-11 (agent T3 S2): the game's block-compressed textures (AutoTuneLogFacts.bcCensusKB) as a percentage of the memory
    /// limit (AutoTuneRule.bcCensusMinPct); nil when the log has no census line or no limit. Optional, so that a saved state without it still loads.
    var bcCensusPct: Int?

    var failed: Bool { ["crashed", "killed", "hung", "exited-early"].contains(outcome) }
    var played: Bool { outcome == "ran" || outcome == "quit" }
}

enum AutoTuneEngine {
    static let maxAttempts = 8

    static func outcome(_ end: AutoTuneSessionEnd, _ f: AutoTuneLogFacts) -> String {
        // madeira-bcd (round 579): an app run that only ran the one-time installs (Dock, DockInstallers.installsOnly), and whose
        // batch ended, ran no game: BCD closes it for a restart (the next start asked what happened, the user said "closed by
        // itself", and it was scored "killed ... matched swap-8gb-memory-kill": GTA V Legacy NM88NQ), or an installer's helper
        // failed (Saints Row: The Third's DirectX setup, T3P8HK, scored "crashed" and given exe-window-mb = 512 for the game).
        // Nothing to learn about the game's settings.
        if f.installsOver { return "inconclusive" }
        // Night round 2026-11-11 (agent G2 S8; BlueField SM3JHE, VW6TV2): BCD asked the debugger for the JIT pool, none answered and the start
        // ended before Wine did: nothing in this run is the game's (it was scored "inconclusive at stage 0" and the line said "kept ...").
        if f.wineNeverStarted { return "inconclusive" }
        // madeira-bcd (round 624, E1): in a Dock session an error box after the game's steam_api found no running Steam is a failure at any
        // stage (Portal 2 HZE5E9: "Engine Error: Steam is not running", a black window presenting behind it, scored "ran"). Dock only: the
        // Rockstar launcher's own probe of an Epic start prints the same line and an "Error" box and is left as it was (VX8ZZ0, YZZFYA, PA6PEB).
        // madeira-bcd (round 624, agent R S29, AX6XNN): the Rockstar Launcher said it failed (LAUNCHER_ERR_..., 113 in all 58 archive
        // logs) and no game frame came: below stage 4, or the Dock's frame counter stayed at 0 (its window presenting is no game).
        let launcherFailed = f.launcherErrors > 0 && (f.stage < 4 || (f.presentsCounted == true && f.presentsLogged == 0))
        // madeira-bcd (round 624, RETRO-2 RQ3, Ghost of Tsushima JKJA9Q): a program of the session that ended with an error before the first frame
        // (crs-video.exe, c0000135), in a session that went on to draw and reached stage 4, is a helper, not the game's crash. An error exit after
        // a frame (the game itself failing) still counts, and so do an unhandled exception, a runtime-error box and an exit report.
        let helperExitOnly = f.errorExits > 0 && f.frameSeen && f.stage >= 4 && !f.lastErrorExitAfterFrame
        let errorExitsEff = helperExitOnly ? 0 : f.errorExits - (f.gameWindowSeen ? f.errorExitsBeforeWindow : 0)
        // madeira-bcd (round 630, agent O2 S6; N6EG31, X8FMD9): in a Dock session whose game window came up, an unhandled exception before
        // that window (the Dock's Steam client, not the game) is not the game's crash.
        let unhandledEff = f.gameWindowSeen ? f.unhandled - f.unhandledBeforeWindow : f.unhandled
        // Round 707 (agent G1 S12; FINAL FANTASY TACTICS PJ43S9, build 686): a Dock session whose game showed an error box and whose frame
        // counter stayed at 0 for the whole session failed at any stage: the player sat in "Graphics card is not supported" for 352 s, the
        // clock raised the stage to 5 and the session was scored "ran, ok". A Dock game that drew frames keeps the old rule.
        let dockBoxNoFrame = f.dock && f.presentsCounted == true && f.presentsLogged == 0 && !f.dialogs.isEmpty
        let crashedInLog = unhandledEff > 0 || f.runtimeErrorDialog || f.exitStatus != nil || errorExitsEff > 0
            || (!f.dialogs.isEmpty && f.stage < 4) || (f.dock && f.steamNotFound && !f.dialogs.isEmpty) || launcherFailed || dockBoxNoFrame
        // madeira-bcd (round 624, Kerbal Space Program 2G3Q3V): the game drew 3474 frames, then the Dock's counter stayed at that number for
        // 5 minutes while a thread waited for a FEX lock it owned; the player closed the frozen game, and "quit after playing" (and "ran") hid
        // the freeze from every rule. As it stood at the quit, when the player asked to quit.
        // madeira-bcd (round 624, RETRO-1 R4, WRC 9 JDJ8KE/WV1P7T): a [spin] report with the frame counter standing still for 60 s is the same
        // freeze; the player pressed Close 75-80 s into the frozen picture and "quit" hid it.
        let frozeLocked = f.quitRequested ? (f.lockFreezeAtQuit || f.spinFreezeAtQuit) : (f.lockFreeze || f.spinFreeze)
        if end.killed {
            // Round 668 (merge N054 b; Isaac 7F68HF): the game had already ended by itself before its first picture (the library's session-end
            // watch said so) when the player sent the app away and iOS ended it: the game's end, not the app's, is the session's outcome
            // (it was scored "inconclusive" and the line its rule names, MADEIRA_WOW_JUMBO_INSIDE = 2, was never tried).
            if f.closedBeforePicture && !crashedInLog { return "exited-early" }
            // madeira-bcd (round 624, Cult of the Lamb VHRFNE): "I closed it" after a minute of nothing on screen, with a thread waiting
            // for a BCD lock it owns itself ("[fexlock] STUCK write-wait") and no frame ever drawn, is not a player leaving a game that
            // works: keep the evidence (the Dock's frame counter is there, it stayed at 0, nothing crashed or was quit).
            // Round 630 (agent T1 S25): a spin with no frame in two minutes is the same freeze.
            // Night round 2026-11-11 (agents G5 S3, G5 S14; FTL PHE15B, Peggle Deluxe SF5ZDS, Inscryption 4HZY1P): a 32-bit program whose
            // lock census says a thread waited 30 s for an SRW lock, or whose own code patching went through BCD's slow store path a
            // million times, with no frame in the whole session, is frozen as well.
            let neverDrewStuck = f.fexlockStuck > 0 || f.spinNoFrames || (f.srwHangs > 0 && f.noFrames) || f.monoStoreStorm
            let frozenWithoutFrames = neverDrewStuck && f.presentsCounted == true && f.presentsLogged == 0 && !crashedInLog
                && !f.quitRequested
            if end.userSaid == "i-closed" { return frozenWithoutFrames || (frozeLocked && !crashedInLog) ? "hung" : "inconclusive" }
            // madeira-bcd (round 591): the user asked a game that was playing to close ("graceful close requested" after the Dock counted frames
            // for 20 s or more), and the app was killed before it came back to the library: the game played, and the end is the app's, not a hang
            // (Cult of the Lamb T0K6FH at stage 5 with 8,296 frames was scored "hung" and its next start was spent on a retry; MGS Peace Walker
            // NMYVVM likewise). Not when the user said the app froze, when the app saw a freeze or a GPU error, or when the game had crashed before the
            // quit.
            let quitAfterPlay = f.quitRequested && !f.returnedToLibrary && f.stage >= 4 && f.presentsCounted == true && f.presentsLogged >= 1
                && f.freezeGaps == 0 && f.gpuErrors == 0 && (f.crashEvidenceAtQuit ?? 0) == 0 && !frozeLocked
            if end.userSaid != "froze" && quitAfterPlay { return "quit" }
            // madeira-bcd (round 624, Cloudpunk F88RB4): the player answered "it froze", but the app saw no freeze, no GPU error, no crash and no
            // quit, and the last footprint line is at the memory limit (4094 of 4095 MB 16 s after the start): iOS closed the game for memory while
            // it looked frozen to the player. Scored "hung", the swap rules never ran. A real freeze the app saw keeps "hung" below.
            if end.userSaid == "froze", f.freezeGaps == 0, f.gpuErrors == 0, !crashedInLog, !(f.quitRequested && !f.returnedToLibrary),
               let last = f.lastFootprintMB, let limit = end.limitMB ?? f.limitMB, last >= limit - max(150, limit / 50) { return "killed" }
            // madeira-bcd (round 624, Metro 2033 Redux Y1H618 and CTJQ9D on 4096 MB phones): the footprint jumped by 1.5 GB in 0.35 s before the
            // first frame and the app was gone, at 82-88 % of the limit (the last fast line; the slow one is 2 s behind). The player's "it
            // froze" scored it "hung" with no rule. Only below stage 4, with no freeze, GPU error, crash or quit, the newest footprint line the
            // fast sampler's at 80 % of the limit or more and 1.4 times the last slow line (a burst, not a plateau): 5 of 2,270 archive logs,
            // of which only these two change (the other three were already "killed").
            // Round 630 (agent G2 S19; Pseudoregalia NCKW9M, build 626: 78.2 % of the limit, 1.92 times the slow line, then the session
            // was gone): 75 %. A burst that steep is still climbing when the sampler (250 ms) last sees it.
            if f.stage <= 3, f.freezeGaps == 0, f.gpuErrors == 0, !f.quitRequested, !crashedInLog,
               let last = f.lastFootprintMB, let slow = f.lastSlowFootprintMB, f.lastFootprintFast,
               let limit = end.limitMB ?? f.limitMB, limit >= 2048,
               last * 100 >= limit * 75, last * 10 >= slow * 14 { return "killed" }
            // madeira-bcd (night round 2026-11-11, agent T1 S4; Arctic Drive Demo TJ15HX, build 634, iPad M5): one GPU error the app
            // recovered from 10 % into a 36-minute session, 67,607 frames presented, and the last footprint line at 99.4 % of the limit:
            // iOS closed the app for memory. The GPU error did not end the session (a death by a GPU error does not sit at the limit), but
            // it scored "hung" below and no memory rule ever ran. Only with at most three GPU errors and a long run of frames.
            if end.userSaid != "froze", f.freezeGaps == 0, !frozeLocked, !(f.quitRequested && !f.returnedToLibrary), !crashedInLog,
               f.gpuErrors > 0, f.gpuErrors <= 3, f.presentsLogged >= 3000,
               let last = f.lastFootprintMB, let limit = end.limitMB ?? f.limitMB, last >= limit - max(150, limit / 50) { return "killed" }
            // Round 677 (agent G1 S2; DRAGON BALL Sparking! ZERO N0Q7A9, build 665; the archive's 8BS1Z0, 8M1AYF, 4P61Y3 read the same): one or two
            // freeze gaps the watch calls unexplained, no GPU error, and the last footprint at the limit (6095 of 6144 MB, E cores only, 528 MB read
            // back in one window) are iOS's memory squeeze before the kill, not a hang of the game. Scored "hung", it matched no rule.
            if end.userSaid != "froze", f.freezeGaps > 0, f.freezeGaps <= 2, f.gpuErrors == 0, !frozeLocked,
               !(f.quitRequested && !f.returnedToLibrary), !crashedInLog,
               let last = f.lastFootprintMB, let limit = end.limitMB ?? f.limitMB, last >= limit - max(150, limit / 50) { return "killed" }
            if end.userSaid == "froze" || f.freezeGaps > 0 || f.gpuErrors > 0 || frozeLocked
                || (f.quitRequested && !f.returnedToLibrary) { return "hung" }
            // madeira-bcd 578 (lead, from ajan6-mm): a session killed at the memory limit whose only crash evidence is
            // a helper program's error exit (Miles Morales' crs-video.exe, c0000135) is a memory kill, not a crash:
            // otherwise the swap rules can never fire for such a game (V4JGSJ, VWKPTS ended at 8154 of 8192 MB).
            let onlyHelperExits = f.errorExits > 0 && f.unhandled == 0 && !f.runtimeErrorDialog && f.exitStatus == nil
                && (f.dialogs.isEmpty || f.stage >= 4)
            if onlyHelperExits, let last = f.lastFootprintMB, let limit = end.limitMB ?? f.limitMB,
               last >= limit - max(150, limit / 50) { return "killed" }
            if crashedInLog { return "crashed" }
            // The limit the marker measured, else the memory left at launch plus the app's own
            // share then; the last footprint line can be 2 s behind the kill, hence a margin.
            // Kept narrow on purpose: a kill missed here is asked about, a session wrongly
            // called a memory kill would steer the search (HFW 2026-10-13 17:10 ended at
            // 7932 MB of about 8317 and had played).
            if let last = f.lastFootprintMB {
                // The app's marker first, else the limit the log names (ml992), else the guess below.
                let known = end.limitMB ?? f.limitMB
                // Round 677 (agent G1 S2, Sparking ZERO 7ZSFAF: 5942 of 6144 MB = 96.7 %, 202 MB under the margin; agent G3 S2, DummyWar X68HC1:
                // 3929 of 4095 MB, 17 MB under it): an app ended from outside with the last footprint at 95 % of the limit or more is iOS's memory
                // kill (the app's own [prev-end] says "memory kill likely" from 95 %). Census of round 677: 21 archive files move from "inconclusive";
                // a session that ended cleanly at 94 % or more is practically absent.
                if let limit = known, last >= limit - max(150, limit / 50) || last * 100 >= limit * 95 { return "killed" }
                // madeira-bcd (round 626, agent G2 S12; The Forest EEZ6Y7 on a 3 GB iPhone with a 2098 MB budget): the newest line was the
                // slow sampler's, 1935 MB, after the compressor had taken the fast line's 2009 MB back down, 13 MB under the test above, and
                // the process was gone seconds later. The run's peak is the same evidence when the newest line is within a tenth of it and
                // the game never got to play (stage 3 or less, no freeze, no GPU error, no quit; a game that played keeps the test above).
                if let limit = known, let peak = f.peakFootprintMB, f.stage <= 3, f.freezeGaps == 0, f.gpuErrors == 0, !f.quitRequested,
                   peak >= limit - max(150, limit / 50), last * 10 >= peak * 9 { return "killed" }
                if known == nil, let avail = f.availableMB {
                    let limit = avail + 256
                    if last >= limit - max(200, limit * 3 / 100) { return "killed" }
                }
            }
            // madeira-bcd (round 624, Fallout 4 0PT2YV and WRSNC8): the game played (frames for 20 s or more, 58 FPS), the player left BCD
            // (focus elsewhere) and iOS closed the app in the background ("partial=1" summary), far below the memory limit, with nothing crashed
            // or frozen. The player's "it closed by itself" is true, but the game is fine: scored "killed", auto-tune spent starts on it.
            // Round 624 (RETRO-2 RQ2, Batman: Arkham Knight E2NZQ3): without the focus line too; "partial=1" is written only when the app went to
            // the background, and the memory test below still keeps a kill at the limit a kill.
            let playedThenLeft = f.sessionPartial && f.frameSeen && f.stage >= 4 && (f.sessionPlaySeconds ?? 0) >= 20
                && f.freezeGaps == 0 && f.gpuErrors == 0 && !crashedInLog
            if playedThenLeft, let last = f.lastFootprintMB, let limit = end.limitMB ?? f.limitMB, last < limit * 9 / 10 { return "ran" }
            // Night round 2026-11-11 (T1 S5): the app was gone after a Dock session that never drew (the player left it): not run.
            if f.dockNeverDrew && !crashedInLog { return "exited-early" }
            if end.userSaid == "closed-by-itself" { return "killed" }
            return "inconclusive"
        }
        // The app's crash status of a run whose Wine process ended with code 0 is a leftover thread's (cleanMainExit).
        let crashStatus = f.cleanMainExit ? nil : end.crashStatus
        // Round 707 (agent S1 S16; Spider-Man Remastered 2137MG, TEKKEN 7 WAD42Z, Battlefield 4 A2BNBC): the debugger answered the JIT pool
        // request but every placement was refused ("BAD POOL ... The game is not started", "JIT pool allocation FAILED"): no Wine process ever
        // ran, and the session was "inconclusive", so bad-pool-window-not-held (pool-window-cut = 1) could never act on the next start.
        // That is the start's own failure: exited-early at stage 0. An unanswered request (the debugger left) stays inconclusive above.
        if !end.sawProcess && crashStatus == nil { return f.jitPoolFailed && !f.jitDebuggerUnanswered ? "exited-early" : "inconclusive" }
        // madeira-bcd (round 624, R.E.P.O. AJ7RNE): a thread waited for a FEX lock forever ("[fexlock] STUCK write-wait") and the Dock's frame
        // counter stayed at 0 for 6.5 minutes, yet the stage the clock raises (5 after five minutes) scored the session "ran, ok" and auto-tune
        // tried nothing. Only with the Dock's counter (a game that draws without it keeps the old rule, round 580) and no crash evidence.
        // Round 630 (agent T1 S25; C2698Z, YZ6WCQ): or a spin with no frame in two minutes.
        // Night round 2026-11-11 (agents G5 S3, G5 S14): the same for the SRW-lock census (FTL PHE15B, Peggle Deluxe SF5ZDS) and the million
        // emulated stores of a 32-bit Unity game that never drew (Inscryption 4HZY1P); both need the Dock's counter at 0 and no frame line.
        if (f.fexlockStuck > 0 || f.spinNoFrames || (f.srwHangs > 0 && f.noFrames) || f.monoStoreStorm)
            && f.presentsCounted == true && f.presentsLogged == 0 && crashStatus == nil && !crashedInLog {
            return "hung"
        }
        // madeira-bcd (round 624, Farming Simulator 22 on Discord): a host fault in a thread with no TEB that nothing handled, and the Dock's frame
        // counter at 0 for a session that stayed alive two minutes or more (695 s): the game's process stopped there; the clock's stage 5 scored it
        // "ran". A session that ended soon after such a fault (MGS Ground Zeroes PFDA0D, 73 s; The Swapper 6AJPF0) keeps "exited-early".
        if f.machFaultNoTeb > 0 && f.presentsCounted == true && f.presentsLogged == 0 && f.aliveSeconds >= 120 && crashStatus == nil
            && !crashedInLog && !f.quitRequested {
            return "hung"
        }
        // madeira-bcd (round 624, Kerbal Space Program 2G3Q3V): frames, then a counter that stood still for 90 s or more with a FEX lock held.
        if frozeLocked && crashStatus == nil && !crashedInLog { return "hung" }
        // Night round 2026-11-11 (T1 S5): a Dock session that never drew while Steam ended or refused the game did not run; neither the 300 s
        // clock nor the player's quit after waiting turns it into "ran" or "quit". A crash keeps "crashed".
        if f.dockNeverDrew && crashStatus == nil && !crashedInLog { return "exited-early" }
        // The user quit a game that was on screen: whatever it logged on the way out, it played,
        // unless it had crashed before the user asked (the quit line's moment, when it is logged).
        if end.quitRequested && f.stage >= 3 && (f.crashEvidenceAtQuit ?? 0) == 0 && !(launcherFailed && f.launcherErrorBeforeQuit) { return "quit" }
        if crashStatus != nil || crashedInLog { return "crashed" }
        // madeira-bcd (round 624): a launcher's child that failed before the game ever presented (Control's control_dx11.exe, FGTGM8: the
        // launcher ended with code 0 and the child died in the game's audio start, 11 s in). Only here, after the killed and quit verdicts,
        // so that a memory kill or a quit is read as before; and only below stage 4, so that a child that played and then printed an
        // error exit is still "ran".
        if f.childrenPending && f.stage < 4 && (f.childUnhandled > 0 || f.childExitStatus != nil || f.childErrorExits > 0) { return "crashed" }
        if end.quitRequested { return "exited-early" }
        // Alive for two minutes is not playing when no frame was ever presented (No Man's Sky 4KAT5E sat 151 s at
        // stage 2 with presents=0): only a session that presented counts as having run.
        // madeira-bcd (round 577, lead): narrowed. Only the Dock's "detach-wait: presents=N" counts frames, so a session
        // without that counter (a local program, GOG) keeps the old rule; a session is "not run" only when the counter
        // was there, stayed at 0 and the game never reached the presenting stage (stage 3).
        // madeira-bcd (round 580, lead): a wider "no frames" rule was tried and left out: a game that draws without the
        // Dock's frame counter (OpenGL, GDI) would read as not run, and auto-tune would add lines to a game that plays.
        let noFrameProof = (f.presentsCounted ?? false) && f.presentsLogged == 0 && f.stage < 3
        // madeira-bcd (round 624, WRC 9 JDJ8KE/WV1P7T): alive for two minutes is not playing when the session's own summary says it played
        // 10 s or less after a few frames (32 frames, then the loading screen stayed for 100 s): "hung", not "ran". Of the 82 archive logs
        // alive 100 s or more with 15 s or less of play, only these two change.
        if f.stage <= 3, f.aliveSeconds >= 120, let play = f.sessionPlaySeconds, play <= 10, f.presentsLogged > 0 { return "hung" }
        // Round 707 (agent A1 S12; VRChat MR0CR9, build 682): the app's own exit report says the game closed by itself before it showed a
        // picture, and the session never reached the presenting stage: that is not a game that ran, however long the session lived around
        // it (the Dock's Steam client starting took the two minutes; launch.exe died 1 s after it started). Scored "ran", no rule spoke.
        if f.closedBeforePicture && f.stage < 3 { return "exited-early" }
        return f.stage >= 4 || (f.aliveSeconds >= 120 && !noFrameProof) ? "ran" : "exited-early"
    }

    static func report(_ end: AutoTuneSessionEnd, _ scanner: AutoTuneLogScanner,
                       rules: [AutoTuneRule], signals: [AutoTuneSignal]) -> AutoTuneReport {
        let f = scanner.facts
        let out = outcome(end, f)
        var stage = f.stage
        let presents = max(end.presents ?? 0, f.presentsLogged)
        if presents >= 3000 { stage = max(stage, 5) }
        // madeira-bcd (round 591): how far the memory was used. The marker's limit first, else the log's own (ml992), else the memory left at
        // launch plus 256 MB (the guess outcome() makes); nothing when the log has no footprint line.
        var memoryPct: Int?
        if let last = f.lastFootprintMB, let limit = end.limitMB ?? f.limitMB ?? f.availableMB.map({ $0 + 256 }), limit > 0 {
            memoryPct = last * 100 / limit
        }
        // madeira-bcd (round 630, agent T2 S12): the swap file reached its cap when the last stats line counts a disk-full refusal or a disk
        // use of 90 % of the cap or more; nil without a stats line that names the cap.
        var swapCapHit: Bool?
        if let cap = f.swapCapMB, cap > 0, let disk = f.swapDiskMB { swapCapHit = (f.swapDiskRefusals ?? 0) > 0 || disk * 10 >= cap * 9 }
        // Night round 2026-11-11 (agent T3 S2): the compressed textures against the limit the marker or the log names (not the guess from the
        // free memory at launch: the census share is a ratio of the real limit).
        var bcCensusPct: Int?
        if let kb = f.bcCensusKB, let limit = end.limitMB ?? f.limitMB, limit > 0 { bcCensusPct = Int(min(Int64(kb) * 100 / (Int64(limit) * 1024), 1000)) }
        let r = AutoTuneReport(outcome: out, stage: stage, seconds: max(end.seconds, Double(f.aliveSeconds)),
                               presents: presents, peakMB: f.peakFootprintMB, dock: f.dock,
                               d3d12: f.d3d12, ramMB: f.ramMB, matched: [], evidence: scanner.evidence,
                               dialogs: f.dialogs, build: f.build, jitImageFailMB: f.jitImageFailMB, fixedExeMB: f.fixedExeMB,
                               memoryPct: memoryPct, freeDiskGB: f.freeDiskGB, swapCapHit: swapCapHit, bcCensusPct: bcCensusPct)
        var report = r
        if f.monoMissing && report.failed { report.monoMissing = true }
        report.matched = rules.filter { rule in
            if rule.unansweredJITPoolRequest == true && f.jitPoolRequestAnswered { return false }
            if rule.requires32BitFaultPC == true && !f.fault32BitPC { return false }
            if let minimum = rule.wowFreeVAMinMB, let free = f.largestWOWFreeVAMB, free < minimum { return false }
            if rule.requiresObservedFrames == true && r.presents == 0 && (f.sessionPlaySeconds ?? 0) == 0 { return false }
            if rule.requiresQwaveLoaderThread == true && !f.qwaveLoaderFailed { return false }
            if rule.requiresRepeatedShortAudioPasses == true && f.repeatedShortAudioPasses != true { return false }
            return matches(rule, report: r, counts: scanner.counts, signals: signals)
        }
            .sorted { ($0.priority, $0.id) < ($1.priority, $1.id) }
            .map(\.id)
        // madeira-bcd (round 580): a run that did not get far, with no crash, no quit and no sign of any known failure, whose log ends
        // with the user away (the app inactive or the pointer off the game view), is the user leaving: it says nothing about the game's
        // settings, and as a failure it would send a line that was being tried back (Final Fantasy Tactics 7QVF78: 19 s, "app
        // inactive", judged against a memory kill) or leave the game "stuck". A session that matched a rule keeps its verdict: the
        // rule's signals are in the log whoever left.
        if report.outcome == "exited-early", f.focusLeft, !end.quitRequested, report.matched.isEmpty, !f.closedBeforePicture {
            report.outcome = "inconclusive"
        }
        return report
    }

    /// Night round 2026-11-11 (agent T2 S-DL3): "rule line N" for up to three matched rules: the first line of the log that showed the rule's
    /// first required signal, so that a verdict that no log reproduces can be checked against the file it read.
    static func matchedLines(_ matched: [String], rules: [AutoTuneRule], signals: [AutoTuneSignal], scanner: AutoTuneLogScanner) -> [String] {
        matched.prefix(3).compactMap { id in
            guard let rule = rules.first(where: { $0.id == id }), let sig = rule.all.first,
                  let i = signals.firstIndex(of: AutoTuneSignal(has: sig.has, sinceLaunch: sig.sinceLaunch)), i < scanner.firstLine.count,
                  scanner.firstLine[i] > 0 else { return nil }
            return "\(id) from line \(scanner.firstLine[i])"
        }
    }

    /// Every signal a rule set needs, deduplicated, in a stable order.
    static func signals(_ rules: [AutoTuneRule]) -> [AutoTuneSignal] {
        var seen = Set<AutoTuneSignal>(), list: [AutoTuneSignal] = []
        for r in rules {
            for s in r.all + (r.any ?? []) + (r.none ?? []) {
                // The count is the rule's own threshold; sinceLaunch changes what is counted, so it is part of the signal (round 630).
                let plain = AutoTuneSignal(has: s.has, sinceLaunch: s.sinceLaunch)
                if seen.insert(plain).inserted { list.append(plain) }
            }
        }
        return list
    }

    static func matches(_ rule: AutoTuneRule, report: AutoTuneReport, counts: [Int],
                        signals: [AutoTuneSignal]) -> Bool {
        func seen(_ s: AutoTuneSignal) -> Bool {
            guard let i = signals.firstIndex(of: AutoTuneSignal(has: s.has, sinceLaunch: s.sinceLaunch)) else { return false }
            return counts[i] >= (s.count ?? 1)
        }
        // madeira-bcd (round 624, RETRO-2 RQ1): a noFix rule marked evaluateWhenRan also speaks for a session scored ran/quit.
        // 2026-11-01 (Messiah 9ACRYW): so does a fixedIn rule marked evaluateWhenRan (a start that ends nothing, no crash).
        if rule.whenPlayed == true {
            // Round 670 (I1): only a session that played; a failed one keeps the failure rules it always had.
            guard report.played else { return false }
        } else {
            let ranRule = rule.evaluateWhenRan == true && (rule.noFix == true || rule.fixedIn != nil) && report.played
            guard report.failed || ranRule else { return false }
            if rule.ranOnly == true && !ranRule { return false }
            if !ranRule, let o = rule.outcomes, !o.contains(report.outcome) { return false }
        }
        if let s = rule.session, s != (report.dock ? "dock" : "library") { return false }
        if let a = rule.api, a != (report.d3d12 ? "d3d12" : "d3d11") { return false }
        if let lo = rule.ramMinMB, (report.ramMB ?? 0) < lo { return false }
        if let hi = rule.ramMaxMB, (report.ramMB ?? Int.max) > hi { return false }
        if let lo = rule.minStage, report.stage < lo { return false }
        if let hi = rule.maxStage, report.stage > hi { return false }
        if let lo = rule.minBuild, (report.build ?? 0) < lo { return false }
        if let hi = rule.maxBuild, let built = report.build, built > hi { return false }
        if let hi = rule.imageMaxMB, let image = report.jitImageFailMB, image > hi { return false }
        if let hi = rule.exeMaxMB, let exe = report.fixedExeMB, exe > hi { return false }
        if let lo = rule.exeMinMB, (report.fixedExeMB ?? 0) < lo { return false }
        if let lo = rule.memoryMinPct, let pct = report.memoryPct, pct < lo { return false }
        if rule.swapCapHit == true, report.swapCapHit == false { return false }
        if let lo = rule.bcCensusMinPct, (report.bcCensusPct ?? 0) < lo { return false }
        guard !rule.all.isEmpty, rule.all.allSatisfy(seen) else { return false }
        if let any = rule.any, !any.isEmpty, !any.contains(where: seen) { return false }
        if let none = rule.none, none.contains(where: seen) { return false }
        return true
    }

    /// Did `now` get further than `best`? `tried`: the rule whose lines this session added.
    /// Rules whose line answers the game's own start-up check (round 669, LAD-1; better()).
    static let passesOwnCheck: Set<String> = [
        "cpu-check-avx",
        "vcrt-arm64-marker",
        "vcrt-arm64-marker-current",
        "vcrt-arm64-marker-newest",
    ]

    static func better(_ now: AutoTuneReport, than best: AutoTuneReport, tried: String? = nil) -> Bool {
        if now.played != best.played { return now.played }
        // madeira-bcd (round 580): the JIT pool refusing an image is a failure at load time. A start that has no such line any more, whose
        // modules loaded (stage 2 at least) and that stopped in the game's own code got further than one that could not load, whatever the
        // stage counter and the clock say: the failing load leaves the game's error box on screen until the user closes it (RAIDOU
        // Remastered, B07FN7 without the line: 384 MiB refused, 60 s), while the start that loaded stops in the game's code after 21 s
        // (DCXTB5 with env.MADEIRA_X64_IMAGE_NOCOPY = 1, the same stage): the line was reverted and the next start failed to load again.
        if let tried, now.failed, best.failed, best.matched.contains(tried), !now.matched.contains(tried),
           best.jitImageFailMB != nil, now.jitImageFailMB == nil, now.stage >= 2 { return true }
        // madeira-bcd (round 669, agent C LAD-1; Yakuza: Like a Dragon J7657R, TRMZ21, Lost Judgment CPV6CA): a line whose rule answers the game's
        // OWN start-up check is judged by that check. With env.MADEIRA_FEX_AVX = 1 the AVX box was gone and the modules loaded, and the game
        // then stopped at a later wall that scores a lower stage than the box did (stage 2 against 3): the line was reverted and the next start
        // showed the box again. The check gone and stage 2 reached is progress.
        if let tried, Self.passesOwnCheck.contains(tried), now.failed, best.failed, best.matched.contains(tried), !now.matched.contains(tried),
           now.stage >= 2 { return true }
        if now.stage != best.stage { return now.stage > best.stage }
        // Same stage: a longer life by half again, and at least 10 s, counts.
        if now.seconds >= best.seconds * 1.5 && now.seconds - best.seconds >= 10 { return true }
        // Same stage, still failing, but the failure the line was for is gone from the log:
        // the line did its job and the game now stops on something else.
        if let tried, now.failed, best.failed, best.matched.contains(tried), !now.matched.contains(tried) { return true }
        return false
    }
}

// MARK: - One game's search

struct AutoTuneAttempt: Codable, Equatable {
    var date: Date
    /// The lines this session ran with on top of the kept ones (empty: the baseline or the retry).
    var lines: [String]
    var rule: String?
    var outcome: String
    var stage: Int
    var seconds: Double
    var presents: Int
    /// nil while undecided or for an inconclusive session.
    var kept: Bool?
    var log: String?
}

struct AutoTuneState: Codable, Equatable {
    var version = 1
    /// "baseline" (play once), "trying", "found" (it plays with the kept lines),
    /// "ok" (it played with nothing added), "stuck" (no known fix fits), "gave-up",
    /// "known" (a crash only a change in Madeira fixes: a rule with fixedIn).
    var status = "baseline"
    var kept: [String] = []
    var candidate: [String]?
    var candidateRule: String?
    var tried: [String] = []
    var retried = false
    var best: AutoTuneReport?
    var attempts: [AutoTuneAttempt] = []
    /// The game's own settings when the baseline ran; a change starts a new baseline.
    var fingerprint: String?
    /// status "known": the rule (one with fixedIn) that named a failure only Madeira can fix,
    /// its reason, the build that fixed it and the build the session ran.
    var known: String?
    var knownReason: String?
    var knownFixedIn: Int?
    var knownBuild: Int?
    /// status "known" from a rule with noFix: no build is named, and the advice says no setting changes it. Optional: a state saved
    /// before it existed still loads.
    var knownNoFix: Bool?
    /// The last session that reached a verdict failed with a .NET program finding no Wine Mono
    /// (AutoTuneReport.monoMissing); a later one that did not clears it. The game page says where
    /// to download Wine Mono, while this device has none. Optional: a state saved before it existed
    /// still loads, and a game without the problem keeps the same file as before.
    var monoMissing: Bool?
    /// madeira-bcd (round 624, agent D3 S5-3): a swap attempt was left out because the device had this many whole GB free, too little
    /// (AutoTuneEngine.swapRoomMB). Set only with the status "stuck". Optional: a state saved before it existed still loads.
    var lowDiskGB: Int?
    /// madeira-bcd (round 624, agent E1 S5b): with the status "stuck", each matched rule that was passed over and why ("rule (tried)"),
    /// for the log. Optional: a state saved before it existed still loads.
    var skippedNote: String?
    /// Night round 2026-11-11 (agent G10 S4): the words that start the advice for a "known" stop when its rule carries `lead`
    /// (AutoTuneRule.lead). Optional: a state saved before it existed still loads.
    var knownLeadText: String?
    /// Night round 2026-11-11 (agent T1 S1; Dark Souls III on a 4 GB phone): why the line tried in the session that just ended was kept or
    /// reverted, for the log ("trial <rule>: 301 s vs best 993 s, stage 4 vs 4 -> reverted"). Set only by the advance that decided a trial,
    /// text only. Optional: a state saved before it existed still loads.
    var trialNote: String?
    /// Round 670 (owner 2026-11-18, I1): a session that played matched a whenPlayed rule: its lines and id, SUGGESTED only. Nothing reaches a
    /// start until the player says yes (AutoTune.approveSuggestion turns it into the candidate); a later session that does not play, or plays
    /// without the rule's signals, takes it away. Optional: a state saved before it existed still loads.
    var suggestion: [String]?
    var suggestionRule: String?
    /// The suggestion the player put off (Not now): its rule id; the result does not ask about it again, the game's page keeps it.
    var suggestionDeclined: String?
    /// The candidate came from a suggestion: its start is judged by whether it played again without the rule's signals (advance).
    var candidatePlayed: Bool?
    /// The lines of a suggestion whose start did not play better with them: they were taken back (the result says so once).
    var suggestionReverted: [String]?
    /// Round 670 (I1): a suggestion waits and the player did not put it off: the result asks Try it next start / Not now.
    var asksSuggestion: Bool {
        guard let lines = suggestion, !lines.isEmpty, let rule = suggestionRule else { return false }
        return suggestionDeclined != rule
    }

    /// Why no swap file was tried, for "stuck" (nil unless an attempt was left out for lack of room).
    var lowDiskNote: String? {
        lowDiskGB.map { "A swap file would help this game, but it needs about 3 GB of free storage and this device has \($0) GB free. "
            + "Free some space and play again." }
    }

    /// What the search tried, for "no known fix" (the rule ids, and the unchanged retry).
    var triedSummary: String {
        var list = tried
        if retried { list.insert("the same settings once more", at: 0) }
        return list.isEmpty ? "nothing: no rule matched" : list.joined(separator: ", ")
    }

    /// The words that start the advice for a "known" failure: a crash BCD fixed in a build, or one no setting and no known build changes
    /// (Valve's copy protection refusing the game's program, an open bug of BCD's).
    var knownLead: String { knownLeadText ?? (knownNoFix == true ? "No setting changes this" : "A crash in BCD itself, not a setting") }
    /// What to tell the user about a "known" failure.
    var knownAdvice: String {
        var text = "\(knownLead): \(knownReason ?? known ?? "")"
        if knownNoFix != true, let fixed = knownFixedIn {
            if let ran = knownBuild, ran >= fixed {
                text += " Build \(fixed) fixed this crash, yet build \(ran) still showed it: export the report to send it."
            } else {
                text += " Fixed in build \(fixed): update BCD."
            }
        }
        return text
    }

    /// The layer file's lines for the next session: a candidate's key replaces a kept one.
    var layerLines: [String] { AutoTuneState.merge(kept, candidate ?? []) }
    /// madeira-bcd (round 2026-11-11, G3 S5/S6): the one key whose values add up. env.MADEIRA_OPTIN_DLLS is a list of DLL names, and a game
    /// can fail on one missing library after another (DRAGON BALL FighterZ: twinapi.appcore, then msvcp_win; Dolphin: qwave, then
    /// bluetoothapis): the second rule's line must not drop the first one's name.
    static let optinKey = "env.MADEIRA_OPTIN_DLLS"
    /// The DLL names of an env.MADEIRA_OPTIN_DLLS line (commas, semicolons and spaces separate them, as WineProcessBridge.m reads them).
    static func optinNames(_ line: String) -> [String] {
        AutoTuneRules.value(line).split(whereSeparator: { ",; ".contains($0) }).map(String.init)
    }
    /// Whether `lines` name an env.MADEIRA_OPTIN_DLLS DLL that the kept lines do not have yet (a second wall of the same kind: a try that
    /// adds something, where "a key auto-tune kept" would end the search).
    static func addsOptinNames(_ lines: [String], to kept: [String]) -> Bool {
        let have = Set(kept.filter { AutoTuneRules.key($0) == optinKey }.flatMap(optinNames).map { $0.lowercased() })
        return lines.filter { AutoTuneRules.key($0) == optinKey }.flatMap(optinNames).contains { !have.contains($0.lowercased()) }
    }
    /// Round 707 (owner 2026-11-22, decision 3; NFS: Most Wanted 2012 XP5V1Y, FIFA 22): a list row that owns env.MADEIRA_OPTIN_DLLS kept every
    /// rule that names one more DLL out ("a key of the recommended list"), so EADesktop's dxva2 never reached the EA rows. A rule whose only
    /// key the list holds is that one, and that names a DLL the list's line lacks, adds its names to the list's: the attempt's line is the
    /// list's names first, then the rule's (no name of the list is ever dropped). Nil: not such a rule.
    static func optinOverList(_ lines: [String], keys: [String], listValues: [String: String]) -> [String]? {
        guard let listed = listValues[optinKey], keys.filter({ listValues[$0] != nil }) == [optinKey] else { return nil }
        let listLine = optinKey + " = " + listed
        guard addsOptinNames(lines, to: [listLine]) else { return nil }
        return lines.map { line in AutoTuneRules.key(line) == optinKey ? merge([listLine], [line]).first { AutoTuneRules.key($0) == optinKey } ?? line : line }
    }
    /// Round 707: a launch line that holds every name of the list's env.MADEIRA_OPTIN_DLLS and more (optinOverList) replaces the list's line in
    /// the launch file's copy of the game's file, as a raised swap-mb does.
    static func supersedesListOptin(_ line: String, listValue: String?) -> Bool {
        guard AutoTuneRules.key(line) == optinKey, let listValue else { return false }
        let have = Set(optinNames(line).map { $0.lowercased() })
        let listed = Set(optinNames(optinKey + " = " + listValue).map { $0.lowercased() })
        return listed.isSubset(of: have) && have.count > listed.count
    }
    static func merge(_ kept: [String], _ add: [String]) -> [String] {
        let keys = Set(add.map(AutoTuneRules.key))
        var out = kept.filter { !keys.contains(AutoTuneRules.key($0)) }
        // The names of env.MADEIRA_OPTIN_DLLS: the kept ones first, then the candidate's that are not there yet (compared without case, as the
        // bridge lowercases them). A candidate line with no kept line before it goes in as it is.
        var names = kept.filter { AutoTuneRules.key($0) == optinKey }.flatMap(optinNames)
        for line in add {
            guard AutoTuneRules.key(line) == optinKey, !names.isEmpty else {
                out.append(line)
                if AutoTuneRules.key(line) == optinKey { names = optinNames(line) }
                continue
            }
            for name in optinNames(line) where !names.contains(where: { $0.lowercased() == name.lowercased() }) { names.append(name) }
            out.removeAll { AutoTuneRules.key($0) == optinKey }
            out.append("\(optinKey) = " + names.joined(separator: ","))
        }
        return out
    }
    var decided: Int { attempts.filter { $0.kept != nil && $0.rule != nil }.count }
}

extension AutoTuneEngine {
    /// A rule's lines as the attempt writes them. "{exeWindowMB}" is the window a fixed-base program needs: its size (the image's MiB,
    /// rounded down, as the scanner reads it) plus 17 and then up to a multiple of 16 (575 MiB gives 592, 379 gives 400), so the
    /// image and 16 MiB or more fit (exe-window-fixed-base-large). Without a main program in the report the line is left as it is.
    static func resolve(_ lines: [String], report: AutoTuneReport) -> [String] {
        var out = lines
        if let exe = report.fixedExeMB {
            let window = (exe + 17 + 15) / 16 * 16
            out = out.map { $0.replacingOccurrences(of: "{exeWindowMB}", with: String(window)) }
        }
        // madeira-bcd (round 624, agent D3 S5-3): a swap file is sized to the room the device has, never more than it can hold (swapRoomMB).
        if let free = report.freeDiskGB {
            out = out.map { line in
                guard AutoTuneRules.key(line) == "swap-mb", let want = Int(AutoTuneRules.value(line)) else { return line }
                return "swap-mb = \(min(want, swapRoomMB(freeGB: free)))"
            }
        }
        return out
    }

    /// madeira-bcd (round 624, Sekiro XJ8YM3 and Cloudpunk F88RB4, both with 2 GB free and a 3072 MB swap file in the attempt): the most a swap
    /// file may take of `freeGB` whole GB of free storage: all but 1.5 GB (saves, shader caches, iOS itself); 0 when less than 1 GB would be left
    /// for the file, since a swap file that small moves too little to change a memory kill.
    static func swapRoomMB(freeGB: Int) -> Int {
        let room = freeGB * 1024 - 1536
        return room < 1024 ? 0 : room
    }

    /// One session ended: decide on the line it tried and pick the next one.
    /// `userKeys`: keys the game's own file, the entry's lines or bcd.cfg set (never proposed).
    static func advance(_ state: AutoTuneState, report: AutoTuneReport, rules: [AutoTuneRule],
                        userKeys: Set<String>, fingerprint: String, log: String?, now: Date = Date(),
                        listValues: [String: String] = [:]) -> AutoTuneState {
        var s = state
        s.skippedNote = nil   // madeira-bcd (round 624, E1 S5b): this session's own, set below only for a "stuck" verdict
        s.trialNote = nil     // night round 2026-11-11 (T1 S1): this session's own, set below only when a trial was decided
        s.suggestionReverted = nil   // round 670 (I1): this session's own, set below only when a suggested line was taken back
        if s.fingerprint != fingerprint {
            // The user changed the game's settings: what follows is compared with a new baseline.
            s.fingerprint = fingerprint
            s.best = nil
            // build 1006 (Beholder DEFSXY/J9GAXZ): a candidate queued before the settings changed never ran
            // against this baseline, so remove it from s.tried instead of skipping it permanently.
            if let unrun = s.candidateRule { s.tried.removeAll { $0 == unrun } }
            s.candidate = nil
            s.candidateRule = nil
            s.candidatePlayed = nil
            s.suggestion = nil
            s.suggestionRule = nil
            if s.status != "baseline" { s.status = "baseline" }
        }
        var attempt = AutoTuneAttempt(date: now, lines: s.candidate ?? [], rule: s.candidateRule,
                                      outcome: report.outcome, stage: report.stage, seconds: report.seconds,
                                      presents: report.presents, kept: nil, log: log)
        if report.outcome == "inconclusive" {
            s.attempts.append(attempt)
            return s   // the same lines run once more
        }
        s.monoMissing = report.monoMissing == true ? true : nil
        // Round 670 (I1): a suggestion is each played session's own to make (the played branch below); any other verdict takes it away.
        s.suggestion = nil
        s.suggestionRule = nil
        var suggestedLineFailed = false
        if let best = s.best, s.candidateRule != nil {
            // Round 670 (I1): a suggested line (the game played before it) is kept only if the game played again and the rule's signals
            // are gone; better() would weigh the session's length, which says nothing about how a game that plays runs.
            let suggested = s.candidatePlayed == true
            let keep = suggested ? report.played && !report.matched.contains(s.candidateRule ?? "") : better(report, than: best, tried: s.candidateRule)
            attempt.kept = keep
            if let rule = s.candidateRule {
                s.trialNote = suggested
                    ? "trial \(rule) (suggested after a session that played): \(report.outcome) at stage \(report.stage), its signals "
                        + "\(report.matched.contains(rule) ? "still there" : "gone") -> \(keep ? "kept" : "reverted")"
                    : "trial \(rule): \(Int(report.seconds)) s at stage \(report.stage) (\(report.outcome)) vs best \(Int(best.seconds)) s at stage "
                        + "\(best.stage) (\(best.outcome)) -> \(keep ? "kept" : "reverted")"
            }
            if keep {
                s.kept = AutoTuneState.merge(s.kept, s.candidate ?? [])
                s.best = report
            } else if suggested {
                s.suggestionReverted = s.candidate
                suggestedLineFailed = !report.played
            }
            s.candidate = nil
            s.candidateRule = nil
            s.candidatePlayed = nil
        } else {
            s.best = report
        }
        s.attempts.append(attempt)
        if suggestedLineFailed {
            // Round 670 (I1): the game played without the suggested line and did not with it. The line goes and the game is where it was;
            // no failure search starts from a failure the line itself made.
            s.status = s.kept.isEmpty ? "ok" : "found"
            return s
        }

        // madeira-bcd (round 624, RETRO-2 RQ1): a session that looked played, with nothing kept, whose log carries the signals of a noFix rule
        // marked evaluateWhenRan: say what it was ("known") instead of "it played without changes". Nothing is tried.
        if report.played, s.kept.isEmpty,
           let rule = report.matched.lazy.compactMap({ id in rules.first { $0.id == id } })
               .first(where: { $0.evaluateWhenRan == true && ($0.noFix == true || $0.fixedIn != nil) }) {
            s.status = "known"
            s.known = rule.id
            s.knownReason = rule.reason
            s.knownLeadText = rule.lead
            s.knownFixedIn = rule.noFix == true ? nil : rule.fixedIn   // 2026-11-01: a fixedIn rule names its build
            s.knownNoFix = rule.noFix == true ? true : nil
            s.knownBuild = report.build
            s.candidate = nil
            s.candidateRule = nil
            return s
        }
        if report.played {
            s.status = s.kept.isEmpty ? "ok" : "found"
            suggest(&s, report: report, rules: rules, userKeys: userKeys, listValues: listValues)
            return s
        }
        // The best match is a crash only a change in Madeira fixes: no line can help, so no
        // attempt (not even the unchanged retry) is spent on it.
        // build 1006 (Stellar Blade Demo PBQPQ6): a stale fixedIn rule (report.build >= fixedIn)
        // that is not itself a memory-kill rule must not short-circuit a memory kill ("killed")
        // to "known" when an actionable memory-kill recovery rule (e.g. swap-8gb-memory-kill-sure)
        // also matched for the actual Jetsam kill.
        let matchedRules = report.matched.compactMap { id in rules.first { $0.id == id } }
        if let rule = matchedRules.first,
           rule.fixedIn != nil || rule.noFix == true {
            let staleKillWithRecovery = report.outcome == "killed"
                && rule.noFix != true
                && !(rule.outcomes?.contains("killed") ?? false)
                && rule.fixedIn.flatMap { fixed in report.build.map { $0 >= fixed } } == true
                && matchedRules.contains { $0.fixedIn == nil && $0.noFix != true && !$0.lines.isEmpty && ($0.outcomes?.contains("killed") ?? false) }
            if !staleKillWithRecovery {
                s.status = "known"
                s.known = rule.id
                s.knownReason = rule.reason
                s.knownLeadText = rule.lead
                s.knownFixedIn = rule.fixedIn
                s.knownNoFix = rule.noFix == true ? true : nil
                s.knownBuild = report.build
                s.candidate = nil
                s.candidateRule = nil
                return s
            }
        }
        if s.decided >= maxAttempts {
            s.status = "gave-up"
            return s
        }
        // A failure the first time round may be the first start after an update
        // (four such failures in the history cleared on the second start): run once unchanged.
        // Not for a failure that comes back the same every time (a rule with noRetry): Counter-Strike 2
        // filled the JIT pool on both starts, and the line that helped came only on the third.
        let firm = report.matched.contains { id in rules.first { $0.id == id }?.noRetry == true }
        // Round 670 (I1): a line suggested after a session that played is no try of a failure's fixes.
        let triedForFailures = s.tried.filter { id in rules.first { $0.id == id }?.whenPlayed != true }
        if !s.retried && s.kept.isEmpty && triedForFailures.isEmpty && !firm {
            s.retried = true
            s.candidate = []
            s.candidateRule = "retry"
            s.status = "trying"
            return s
        }
        let keptKeys = Set(s.kept.map(AutoTuneRules.key))
        // madeira-bcd (round 580): a rule that adds the very lines an earlier try of another rule added is not a new try (the NOCOPY line
        // belongs to x64-image-nocopy, x64-image-smc-nocopy and x64-image-rwx-protector-nocopy; the plain-RWX line to two more): when that
        // earlier try was reverted the same start would only be spent again.
        let triedLines = s.tried.compactMap { id in rules.first { $0.id == id }?.lines }
        var noRoom: Int?
        // madeira-bcd (round 624, agent E1 S5b; Supermarket Together 45T9YP, Hogwarts Legacy GBQRKH): why each matched rule was passed
        // over, for the [autotune] line of a "stuck" verdict (text only: the choice below is the same).
        var skipped: [String] = []
        // The lines that can take effect when a user's setting or explicit swap coverage takes precedence.
        // nil means the whole rule applies.
        var partialLines: [String]?
        // Wine uses the explicit coverage setting ahead of swap-mode (S1KVFD).
        let coverageKey = "env.MADEIRA_SWAP_COVERAGE"
        let hasExplicitCoverage = userKeys.contains(coverageKey) || listValues[coverageKey] != nil
        let next = report.matched.compactMap { id in rules.first { $0.id == id } }.first { rule in
            func skip(_ why: String) -> Bool { skipped.append("\(rule.id) (\(why))"); return false }
            if rule.fixedIn != nil || rule.noFix == true { return skip("no line fixes it") }
            // madeira-bcd (round 624, agent D3 S5-3): a swap attempt the device has no room for is no attempt (swapRoomMB); one that would not
            // raise the swap file auto-tune already kept is none either. Not when the player's own swap-mb stays (T3 S1): the rule then adds no
            // file size, and the player's number is the player's.
            if let free = report.freeDiskGB, !(rule.partialUserKeys == true && userKeys.contains("swap-mb")),
               let swap = rule.lines.first(where: { AutoTuneRules.key($0) == "swap-mb" }).flatMap({ Int(AutoTuneRules.value($0)) }) {
                let room = swapRoomMB(freeGB: free)
                let have = s.kept.first(where: { AutoTuneRules.key($0) == "swap-mb" }).flatMap { Int(AutoTuneRules.value($0)) } ?? 0
                if room == 0 || (rule.upgrade == true && min(swap, room) <= have) {
                    noRoom = free
                    return skip(room == 0 ? "no storage for a swap file" : "no larger swap file fits")
                }
            }
            let usableLines = hasExplicitCoverage
                ? rule.lines.filter { AutoTuneRules.key($0) != "swap-mode" }
                : rule.lines
            guard !usableLines.isEmpty else { return skip("swap coverage is already set") }
            var keys = usableLines.map(AutoTuneRules.key)
            if s.tried.contains(rule.id) { return skip("tried") }
            if triedLines.contains(rule.lines) { return skip("its lines were tried") }
            partialLines = usableLines == rule.lines ? nil : usableLines
            let blocked = Set(keys).intersection(userKeys)
            if !blocked.isEmpty {
                // Night round 2026-11-11 (agent T3 S1; PEAK XVABPA: "skipped swap-8gb-memory-kill-sure (a key you set)"): the player's swap-mb
                // (a global bcd.cfg line) stays and keeps its cap; the rule's other lines (swap-mode = 2, swap-min-mb = 1: what makes the
                // file back Unity-sized allocations) still are an attempt. Any other key the player set keeps the rule out, as before.
                guard rule.partialUserKeys == true, blocked == ["swap-mb"] else { return skip("a key you set") }
                let rest = usableLines.filter { !userKeys.contains(AutoTuneRules.key($0)) }
                guard !rest.isEmpty else { return skip("a key you set") }
                partialLines = rest
                keys = rest.map(AutoTuneRules.key)
            }
            // madeira-bcd (round 591): the recommended list's own lines in the game's file are as good as the user's, except for a rule that is
            // marked as an upgrade of them, after a memory kill, and only with a larger number (GTA V Enhanced's list swap-mb = 3072 kept the
            // 12 GB tier's swap-mb = 6144 out, A24ES3). A line equal to the list's is already in force; a rule with nothing new is no attempt.
            if !listValues.isEmpty {
                if rule.listUpgrade == true && (report.outcome == "killed"
                    || (rule.listUpgradeFailure == true && (report.outcome == "crashed" || report.outcome == "exited-early"))) {
                    var changes = false
                    for line in resolve(partialLines ?? rule.lines, report: report) {   // round 625: "{exeWindowMB}" as the attempt would write it
                        guard let had = listValues[AutoTuneRules.key(line)] else { changes = true; continue }
                        let value = AutoTuneRules.value(line)
                        if value == had { continue }
                        guard let new = Int(value), let old = Int(had), new > old else { return skip("the recommended list's value is larger") }
                        changes = true
                    }
                    if !changes { return skip("the recommended list has its lines") }
                } else if keys.contains(where: { listValues[$0] != nil }) {
                    // Round 707 (owner 2026-11-22): a rule that only adds DLL names to the list's env.MADEIRA_OPTIN_DLLS (optinOverList) may.
                    guard let union = AutoTuneState.optinOverList(partialLines ?? rule.lines, keys: keys, listValues: listValues) else {
                        return skip("a key of the recommended list")   // any other rule or verdict: the list's keys are the user's, as before
                    }
                    partialLines = union
                }
            }
            // An upgrade raises what auto-tune kept; anything else adds only new keys.
            if rule.upgrade == true {
                return keys.contains(where: keptKeys.contains) ? true : skip("nothing kept to raise")
            }
            // madeira-bcd (round 2026-11-11, G3 S5/S6/G7 S1: DRAGON BALL FighterZ twinapi.appcore then msvcp_win, Dolphin qwave then bluetoothapis,
            // Meccha Chameleon dbgcore then combase): env.MADEIRA_OPTIN_DLLS is a list. A rule that names a DLL auto-tune did not keep yet is a new
            // try (AutoTuneState.merge adds the names up), not "a key auto-tune kept". Every other key is as before.
            let held = keys.filter { key in
                keptKeys.contains(key) && !(key == AutoTuneState.optinKey && AutoTuneState.addsOptinNames(rule.lines, to: s.kept))
            }
            return held.isEmpty ? true : skip("a key auto-tune kept")
        }
        guard let rule = next else {
            s.status = "stuck"
            s.lowDiskGB = noRoom
            s.skippedNote = skipped.isEmpty ? nil : skipped.joined(separator: ", ")
            return s
        }
        s.lowDiskGB = nil
        s.tried.append(rule.id)
        s.candidate = resolve(partialLines ?? rule.lines, report: report)
        s.candidateRule = rule.id
        s.status = "trying"
        return s
    }

    /// Round 670 (owner 2026-11-18, I1): after a session that played, the first whenPlayed rule it matched whose lines the game can get becomes
    /// the suggestion: not tried before (by id or by the same lines), no key the player set, auto-tune kept or the recommended list has, and
    /// attempts left. Nothing else changes: the status stays "ok" or "found" and no line reaches a start until approveSuggestion.
    static func suggest(_ s: inout AutoTuneState, report: AutoTuneReport, rules: [AutoTuneRule], userKeys: Set<String>,
                        listValues: [String: String]) {
        guard s.decided < maxAttempts else { return }
        let keptKeys = Set(s.kept.map(AutoTuneRules.key))
        let triedLines = s.tried.compactMap { id in rules.first { $0.id == id }?.lines }
        let fits = report.matched.compactMap { id in rules.first { $0.id == id } }.first { rule in
            guard rule.whenPlayed == true, !rule.lines.isEmpty, !s.tried.contains(rule.id), !triedLines.contains(rule.lines) else { return false }
            return !rule.lines.map(AutoTuneRules.key).contains { userKeys.contains($0) || keptKeys.contains($0) || listValues[$0] != nil }
        }
        guard let rule = fits else { return }
        s.suggestion = resolve(rule.lines, report: report)
        s.suggestionRule = rule.id
    }

    /// Round 670 (I1): the player said yes to the suggestion: it is the next start's candidate, judged as a suggested line (advance).
    static func approveSuggestion(_ state: AutoTuneState) -> AutoTuneState {
        var s = state
        guard let lines = s.suggestion, !lines.isEmpty, let rule = s.suggestionRule else { return s }
        s.tried.append(rule)
        s.candidate = lines
        s.candidateRule = rule
        s.candidatePlayed = true
        s.status = "trying"
        s.suggestion = nil
        s.suggestionRule = nil
        s.suggestionDeclined = nil
        return s
    }
}
