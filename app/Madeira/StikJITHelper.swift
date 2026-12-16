// Portions copyright 2026 Bogdan Seniuc: code taken from https://github.com/thebcd69/bcd-games (pull request #55 by bogsen)
// under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.
// Portions copyright 2026 wamei: code taken from https://github.com/willfaust/Madeira (commits bbe0b12 and 20c5218)
// under GPL-3.0-or-later and modified for BCD in October and November 2026. See THIRD-PARTY-NOTICES.md.
import UIKit

/// Helper to enable JIT via StikDebug/StikJIT URL scheme.
/// Opens StikDebug with Madeira's bundled script, polls for CS_DEBUGGED,
/// then allocates JIT memory and detaches the debugger.
enum StikJITHelper {

    // madeira-jit.js in Copy Bundle Resources is the only script source.

    enum RequestError: LocalizedError {
        case scriptMissing
        case invalidRequest
        case unavailable
        case timedOut
        /// madeira-bcd ios18-jit: a debugger attached and left without BCD's script, and this
        /// device cannot build the pool without one (JITNoDebuggerPool).
        case attachedAndLeft

        var errorDescription: String? {
            switch self {
            case .scriptMissing:
                return "This copy of BCD is missing its JIT script. Install BCD again to restore it."
            case .invalidRequest:
                return "BCD couldn't build the link that opens StikDebug."
            case .unavailable:
                return "StikDebug couldn't be opened. Install it, or set up Built-in StikJIT instead."
            case .timedOut:
                return "After 90 seconds, StikDebug still hadn't attached to BCD. Make sure StikDebug has a pairing file and LocalDevVPN is connected, then try again."
            case .attachedAndLeft:
                return JITNoDebuggerPool.leftAdvice
            }
        }
    }

    /// The script in Copy Bundle Resources is the single source used by both
    /// StikDebug and Built-in StikJIT.
    static var scriptData: Data? {
        guard let url = Bundle.main.url(forResource: "madeira-jit", withExtension: "js") else { return nil }
        return try? Data(contentsOf: url)
    }

    /// Check whether StikDebug is installed. `stikdebug` is its canonical scheme;
    /// the older `stikjit` alias remains declared for compatibility.
    /// madeira-bcd ios18-jit: inside LiveContainer (LC_HOME_PATH set) canOpenURL is
    /// LiveContainer's, whose LSApplicationQueriesSchemes lack stikdebug, so it always
    /// said no. There the open itself decides: enableJIT maps a failed open to
    /// `.unavailable` (docs/research/ios18-2026-10-18/runtime.md §2.5.6).
    static var isAvailable: Bool {
        guard let url = URL(string: "stikdebug://enable-jit") else { return false }
        if getenv("LC_HOME_PATH") != nil { return true }
        return UIApplication.shared.canOpenURL(url)
    }

    /// Open StikDebug with our JIT script embedded in the URL.
    /// PID targets this running process rather than asking StikDebug to launch a
    /// replacement instance by bundle ID.
    static func enableJIT(completion: @escaping (Result<Void, Error>) -> Void) {
        guard let bundleID = Bundle.main.bundleIdentifier,
              let scriptData else {
            completion(.failure(RequestError.scriptMissing))
            return
        }
        var components = URLComponents()
        components.scheme = "stikdebug"
        components.host = "enable-jit"
        components.queryItems = [
            URLQueryItem(name: "bundle-id", value: bundleID),
            URLQueryItem(name: "pid", value: String(getpid())),
            URLQueryItem(name: "script-data", value: scriptData.base64EncodedString()),
        ]
        guard let url = components.url else {
            LogStore.shared.log("Failed to build StikJIT URL", level: .error)
            completion(.failure(RequestError.invalidRequest))
            return
        }

        LogStore.shared.log("Opening StikDebug to enable JIT...")

        UIApplication.shared.open(url, options: [:]) { success in
            if !success {
                LogStore.shared.log("Failed to open StikDebug. Is it installed?", level: .error)
                completion(.failure(RequestError.unavailable))
                return
            }
            waitForDebugger(completion: completion)
        }
    }

    /// ml1235 (local, 2026-10-02) is folded in here: upstream's waitForDebugger
    /// waits for `ready` (CS_DEBUGGED and a live debugger), which is what ml1235's
    /// pollForJIT did; the flag-only poll reported success at once in the
    /// flagged-without-debugger state. `ready` reads the flag silently (below).
    /// Opening a URL only proves iOS accepted it. Readiness requires both the
    /// sticky CS_DEBUGGED flag and a live debugger that can answer Madeira's BRK.
    /// madeira-bcd ios18-jit: a debugger that attaches and leaves (StikDebug without BCD's
    /// script) ends the wait with what to do, not with the 90 s timeout: after 3 s of
    /// CS_DEBUGGED with no debugger attached, when CS_DEBUGGED appeared during this wait or a
    /// debugger was seen attached in it. Where BCD builds the pool without a debugger
    /// (JITNoDebuggerPool) `ready` is already true by then.
    @discardableResult
    static func waitForDebugger(timeout: TimeInterval = 90,
                                completion: @escaping (Result<Void, Error>) -> Void) -> Timer {
        let deadline = Date().addingTimeInterval(timeout)
        let flaggedAtStart = SigningStatus.current.debugged
        var sawTraced = false
        var leftSince: Date?
        let timer = Timer(timeInterval: 0.5, repeats: true) { timer in
            let traced = isDebuggerTraced()
            sawTraced = sawTraced || traced
            let poll = attachPoll(ready: ready, flaggedAtStart: flaggedAtStart,
                                  flagged: SigningStatus.current.debugged, traced: traced, sawTraced: sawTraced)
            if poll == .ready {
                timer.invalidate()
                if traced { debuggerAttachedAt = ProcessInfo.processInfo.systemUptime }   // round 630 (G3 S1): the attach's age at the pool request
                LogStore.shared.log(traced || !JITNoDebuggerPool.usable ? "JIT enabled and debugger attached."
                                    : "JIT enabled: CS_DEBUGGED is set and BCD builds its JIT memory without a debugger "
                                      + "(\(JITNoDebuggerPool.current.reason)).", level: .success)
                completion(.success(()))
                return
            }
            leftSince = poll == .attachedAndLeft ? (leftSince ?? Date()) : nil
            if let since = leftSince, Date().timeIntervalSince(since) >= 3 {
                timer.invalidate()
                LogStore.shared.log("[jit-debugger] a debugger attached and left without BCD's script, and this device "
                    + "cannot build the JIT memory without one (\(JITNoDebuggerPool.current.reason)). "
                    + RequestError.attachedAndLeft.localizedDescription, level: .error)
                completion(.failure(RequestError.attachedAndLeft))
            } else if Date().timeIntervalSinceReferenceDate >= deadline.timeIntervalSinceReferenceDate {
                timer.invalidate()
                // JIT came on at some point but nothing is attached now: most likely StikDebug ran
                // without the script (an attach this short can fall between two polls).
                let failure: RequestError = SigningStatus.current.debugged && !isDebuggerTraced() ? .attachedAndLeft : .timedOut
                LogStore.shared.log(failure.localizedDescription, level: .error)
                completion(.failure(failure))
            }
        }
        RunLoop.main.add(timer, forMode: .common)
        return timer
    }

    /// One poll of waitForDebugger (pure; tests/host/check-jit-no-debugger.py). XNU sets
    /// P_TRACED at ptrace attach before cs_allow_invalid sets CS_DEBUGGED and clears it at
    /// detach, so CS_DEBUGGED without P_TRACED means a debugger has left. It counts only when
    /// CS_DEBUGGED appeared during this wait or a debugger was seen attached in it: a flag from
    /// before the wait (JIT once enabled from StikDebug's app list) is no news while StikDebug
    /// is still on its way.
    enum AttachPoll: Equatable { case ready, waiting, attachedAndLeft }
    static func attachPoll(ready: Bool, flaggedAtStart: Bool, flagged: Bool, traced: Bool, sawTraced: Bool) -> AttachPoll {
        if ready { return .ready }
        if flagged && !traced && (!flaggedAtStart || sawTraced) { return .attachedAndLeft }
        return .waiting
    }

    /// Allocate a JIT memory pool via BRK #0xf00d, then detach the debugger.
    /// Call this after CS_DEBUGGED is confirmed.
    /// Returns the allocated RX base address and RW mapping, or nil on failure.
    static func allocateAndDetach(poolSize: Int = 128 * 1024 * 1024) -> (rx: UnsafeMutableRawPointer, rw: UnsafeMutableRawPointer, size: Int)? {
        guard let result = allocatePool(poolSize: poolSize) else { return nil }
        // Don't detach yet — Wine needs the debugger to prepare PE DLL code pages.
        // Detach will happen later via detachDebugger().
        return result
    }

    /// Why the last allocatePool() returned nil, in words for the person playing
    /// (the library shows it); nil after a success.
    private(set) static var poolFailure: String?
    /// madeira-bcd (round 580): the game's `exe-window-mb` (in MB) when this run tried to widen the executable window
    /// and could not (something already held the range above it, DBKP8Z: a libmalloc region inside the range); nil
    /// when it was not asked or it worked. A program that needs the wider window then ends with c0000018 (0xC0000018,
    /// "failed to create main module"); a program that fits in 128 MB runs (Darksiders II, FFRS demo, builds 576:
    /// the line was there and the window stayed 128 MB), so the session is never held back. Text only: the library
    /// says so when the game ends with that status (LibraryModel.exitReport).
    private(set) static var exeWindowWidenFailedMB: Int?
    /// JIT is on (CS_DEBUGGED) but nothing can make the pool: what to do on this device
    /// (madeira-bcd ios18-jit: StikDebug's Always Run Scripts where it treats the device as
    /// non-TXM, Built-in on iOS 26 TXM devices; iOS 27 keeps the text it had).
    static var noDebuggerMessage: String { JITNoDebuggerPool.flaggedAdvice }
    /// The same after a pool request found no debugger: BCD runs one Wine session per app
    /// run, so this run cannot start the game any more (ContentView.wineSequenceStarted).
    static var poolNoDebuggerMessage: String {
        noDebuggerMessage + " This launch can't be repeated in the same run: quit BCD (swipe it away in the app "
            + "switcher) and open it again first."
    }

    /// madeira-bcd (round 630, agent G3 S1; Rotfront NKMBSV, TITAN 9202VT, Tomb Raider RGRQCJ, Trackmania S6JC0R and 20 archive logs):
    /// a debugger that was attached at the pool request and did not answer it. Over the archive, 14 of 27 requests made 45 s or more after
    /// an attach failed, against 4 of 331 under 30 s; the old words ("no debugger is attached") sent the player to the wrong setting.
    static func poolStaleDebuggerMessage(ageSeconds: Int) -> String {
        "StikDebug was attached to BCD but did not answer when the game started (it had been attached for \(ageSeconds) seconds; "
            + "an attach that old often goes quiet on iOS 26 and later). This launch can't be repeated in the same run: quit BCD "
            + "(swipe it away in the app switcher), open it, tap Enable JIT and start the game within half a minute."
    }

    /// madeira-bcd (round 630, agent G3 S1): when this run's Enable JIT saw the debugger attach (system uptime); nil when it was already
    /// attached when BCD started (from StikDebug's own list) or never was.
    private(set) static var debuggerAttachedAt: TimeInterval?
    /// How long the debugger has been attached and how it came: "enable-jit" (this run's Enable JIT) or "at-start" (before BCD started:
    /// counted from the process start). Nil when the process start cannot be read.
    static func attachAge() -> (seconds: Int, source: String)? {
        if let at = debuggerAttachedAt { return (max(0, Int(ProcessInfo.processInfo.systemUptime - at)), "enable-jit") }
        var info = kinfo_proc()
        var size = MemoryLayout<kinfo_proc>.stride
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, getpid()]
        guard sysctl(&mib, UInt32(mib.count), &info, &size, nil, 0) == 0 else { return nil }
        let start = info.kp_proc.p_un.__p_starttime
        let started = Double(start.tv_sec) + Double(start.tv_usec) / 1_000_000
        guard started > 0 else { return nil }
        return (max(0, Int(Date().timeIntervalSince1970 - started)), "at-start")
    }

    /// This app run's pool exists. The debugger detaches right after the pool is
    /// made, by design, so from then on "no debugger attached" is the normal state.
    private(set) static var poolTaken = false
    /// Wine Linux: set by Wine Linux before its pool request: its arena needs one region.
    static var contiguousOnly = false
    /// madeira-bcd ios18-jit: this run's pool was built without a debugger (JITNoDebuggerPool);
    /// there is no debugger to detach.
    private(set) static var poolWithoutDebugger = false
    /// The pool request in progress builds its regions without a debugger.
    private static var noDebugger = false
    /// The debugger-less regions of that request: RX base -> memory entry (for the RW alias),
    /// released when allocatePool returns (the views keep the memory).
    private static var noDebuggerEntries: [vm_address_t: (entry: mach_port_t, size: vm_size_t)] = [:]

    /// madeira-bcd split pool (`pool-split = 1`): the pool offsets [off, end) that
    /// lie between its two debugger regions (the main thread's stack and our
    /// PROT_NONE placeholders). ContentView exports it as WINE_IOS_JIT_HOLE; ntdll
    /// never hands it out. nil for a pool of one region.
    private(set) static var poolHole: (off: Int, end: Int)?

    /// madeira-bcd pool-mid (`pool-mid = 1` with pool-split; off by default, so GTA's
    /// pool is untouched): a free run of 64MB or more between the split pool's two regions, taken
    /// as a third debugger region M in the same span. RDR2 on build 470: a 71MB
    /// mapping sat in the band at image load, the pool came out as 285 + 319MB around
    /// a 291MB hole holding 213MB of free space, and the image copies ran it dry
    /// (d3dcompiler_47.dll, ERR_GFX_INIT). With M, poolHole is the part below M and
    /// poolHole2 the part above it (the stack); ContentView exports it as
    /// WINE_IOS_JIT_HOLE2. nil without M.
    private(set) static var poolHole2: (off: Int, end: Int)?
    private static var poolMid: (base: vm_address_t, size: vm_address_t)?

    /// madeira-bcd pool-low (`pool-low = 1`): region C, a third debugger region below
    /// the executable window whose RW alias sits at the pool's RX->RW distance. It is
    /// not part of the pool span; ntdll carves FEX's code buffers from it first.
    /// ContentView exports it as WINE_IOS_JIT_TAIL_REGION. nil without it.
    private(set) static var poolLow: (rx: Int, size: Int)?

    /// madeira-bcd Social Club layout 2 (`env.MADEIRA_SC_PA_POOLS = 2` in the game's
    /// file or bcd.cfg; virtual_ios.c, ios_sc2_boot_holds): the RW alias goes to
    /// 0x7900000000 and [0x7000000000, +4 GB) is held PROT_NONE before anything can
    /// land there, for libcef.dll's PartitionAlloc pools; ntdll takes the hold over.
    /// The alias holds no guest pointers, so its address is free (ml1037).
    static let scLayout2Alias: vm_address_t = 0x7900000000
    private static let scLayout2Hold: vm_address_t = 0x7000000000
    private static let scLayout2HoldSize: vm_size_t = 0x100000000
    private static var scHoldTaken = false

    /// The RW alias hint: 0x7900000000 with the hold taken for layout 2, else the
    /// usual 0x7000000000.
    private static func rwAliasHint() -> vm_address_t {
        if scHoldTaken { return scLayout2Alias }
        let v = (MadeiraConfig.gameValue("env.MADEIRA_SC_PA_POOLS") ?? MadeiraConfig.get("env.MADEIRA_SC_PA_POOLS") ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard v.hasPrefix("2") else { return 0x7000000000 }
        var a = scLayout2Hold
        let kr = vm_allocate(mach_task_self_, &a, scLayout2HoldSize, 0 /* VM_FLAGS_FIXED */)
        guard kr == KERN_SUCCESS, a == scLayout2Hold else {
            if kr == KERN_SUCCESS { vm_deallocate(mach_task_self_, a, scLayout2HoldSize) }
            // Name the occupant: the first region at or above the hold.
            var ra = scLayout2Hold
            var rs: vm_size_t = 0
            var info = vm_region_basic_info_data_64_t()
            var cnt = mach_msg_type_number_t(MemoryLayout<vm_region_basic_info_data_64_t>.size / MemoryLayout<Int32>.size)
            var obj: mach_port_t = 0
            let rkr = withUnsafeMutablePointer(to: &info) {
                $0.withMemoryRebound(to: Int32.self, capacity: Int(cnt)) {
                    vm_region_64(mach_task_self_, &ra, &rs, VM_REGION_BASIC_INFO_64, $0, &cnt, &obj)
                }
            }
            LogStore.shared.log(String(format: "[sc-cef] layout 2: [0x%lx,+4GB) is not free (kr=%d; first region 0x%lx+0x%lx prot=%d/%d, region kr=%d) -- usual RW alias placement",
                                       Int(scLayout2Hold), kr, Int(ra), Int(rs), Int(info.protection), Int(info.max_protection), rkr),
                                level: .error)
            return 0x7000000000
        }
        _ = vm_protect(mach_task_self_, a, scLayout2HoldSize, 0, VM_PROT_NONE)
        scHoldTaken = true
        LogStore.shared.log(String(format: "[sc-cef] layout 2: [0x%lx,+4GB) held for libcef.dll's pools; RW alias hint 0x%lx",
                                   Int(scLayout2Hold), Int(scLayout2Alias)))
        return scLayout2Alias
    }

    /// Layout 2 only if the alias landed exactly at 0x7900000000; otherwise the hold
    /// goes back and the caller maps the alias the usual way (ntdll then uses layout 1).
    private static func rwAliasKeep(_ rw: vm_address_t) -> Bool {
        guard scHoldTaken, rw != scLayout2Alias else { return true }
        vm_deallocate(mach_task_self_, scLayout2Hold, scLayout2HoldSize)
        scHoldTaken = false
        LogStore.shared.log(String(format: "[sc-cef] layout 2: the RW alias landed at 0x%lx, not 0x%lx -- hold released, usual placement",
                                   Int(rw), Int(scLayout2Alias)), level: .error)
        return false
    }

    /// Layout 2's FIXED alias mapping failed: give the hold back (ntdll then uses layout 1).
    private static func rwAliasDrop(_ kr: kern_return_t) {
        guard scHoldTaken else { return }
        vm_deallocate(mach_task_self_, scLayout2Hold, scLayout2HoldSize)
        scHoldTaken = false
        LogStore.shared.log(String(format: "[sc-cef] layout 2: the RW alias could not be mapped at 0x%lx (kr=%d) -- hold released, usual placement",
                                   Int(scLayout2Alias), kr), level: .error)
    }

    // 0 treats JIT as ready whenever CS_DEBUGGED is set, as before, without asking whether a debugger is attached.
    private static let attachCheck = MadeiraConfig.flag("MADEIRA_JIT_ATTACH_CHECK")

    /// JIT can serve a launch: CS_DEBUGGED is set, and either a debugger is
    /// attached to answer the pool request or this run's pool exists already.
    /// CS_DEBUGGED alone is not enough: it stays set after a debugger leaves, which
    /// is the state StikDebug's own app list (attach, then detach) leaves behind.
    /// ml1235: the flag is read without jit_check_debugged's log line; the library
    /// polls this every 2 s for the whole app run (and waitForDebugger every 0.5 s).
    /// madeira-bcd ios18-jit (2026-10-18): "attached" is P_TRACED (isDebuggerTraced), as
    /// upstream's 9584f0e meant it. It read isDebuggerAttached(), which this fork's badge fix
    /// b0ab3a3 had made true whenever CS_DEBUGGED is set, so `ready` was CS_DEBUGGED alone and
    /// the attach-and-leave state started launches that died on the pool request
    /// (docs/research/ios18-2026-10-18/runtime.md §2.3). The badge keeps isDebuggerAttached();
    /// poolTaken keeps JIT on after the early detach, b0ab3a3's case. Also ready where BCD
    /// builds the pool without a debugger (JITNoDebuggerPool: iOS 18, iOS 26 without TXM).
    static var ready: Bool {
        guard SigningStatus.current.debugged else { return false }
        return readiness(attachCheck: attachCheck, poolTaken: poolTaken, traced: isDebuggerTraced(),
                         noDebuggerPool: JITNoDebuggerPool.usable)
    }

    /// `ready` with CS_DEBUGGED set (pure; tests/host/check-jit-no-debugger.py).
    static func readiness(attachCheck: Bool, poolTaken: Bool, traced: Bool, noDebuggerPool: Bool) -> Bool {
        !attachCheck || poolTaken || traced || noDebuggerPool
    }

    /// CS_DEBUGGED is set but nothing can answer a pool request: JIT has to be
    /// enabled again, through Madeira, before a game can start.
    static var flaggedWithoutDebugger: Bool { SigningStatus.current.debugged && !ready }

    /// ml1234: the early pool placeholder is unmapped once per app run. A launch that
    /// fails without a debugger now leaves the app up, and a second pool request
    /// unmapped the placeholder's range again, under whatever had been mapped there
    /// since (malloc, Metal, IOSurface).
    private static var earlyPoolReleased = false

    /// madeira-bcd exe-window-auto (on by default from round 677; `exe-window-auto = 0` in the game's file or bcd.cfg turns it off): the
    /// window a game's own fixed-base exe needs, measured from its PE header before the session starts (fixedBaseWindowMB:
    /// ContentView.startDock for a BCD Dock start, BCDLaunch.applyLibrary for a library start). 0: not asked, or nothing larger than the
    /// 128MB window was found. Read once by the next allocatePool, then cleared, so it never carries over to another game.
    /// An `exe-window-mb` in the game's file (a list row's, auto-tune's or the player's) wins over it.
    static var exeWindowAutoMB = 0

    /// Round 677 (the owner, 2026-11-19, from agent S1's S1-S2): exe-window-auto is on unless the value says off. Every fixed-base program
    /// above the 128 MB window failed its first start with c0000018 (P5R, MMBN, Far Cry Primal, Demon Slayer 2 in round 677) until a list
    /// row or auto-tune's second start gave it a window; the measure gives it at the first start. It only acts when a program in the
    /// game's folder is fixed-base, based at 0x140000000 and larger than 128 MB, which cannot load today without a wider window.
    static func exeWindowAutoWanted(_ value: String?) -> Bool {
        let v = (value ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return !["0", "off", "false", "no"].contains(v)
    }

    /// madeira-bcd: the largest executable window (MB, 16MB steps) that an exe
    /// under `folder` needs: one whose relocations are stripped (or that has no
    /// relocation directory), based in [0x140000000, 0x180000000), ending above
    /// the 128MB window. Only the first 4KB of each exe are read. nil when none
    /// needs more than 128MB.
    /// Round 669 (S9): the window an `exe-window-mb` request can still have when a mapping lies inside the range it asked for: the
    /// largest 16 MB multiple below that mapping, if it is at least exeWindowFallbackFloorMB. nil when the mapping is not inside the
    /// wanted range, when the room is smaller, or when the request is under 256 MB (a program that size needs the whole of it).
    static func exeWindowFallbackMB(wantMB: Int, haveMB: Int, windowBase: UInt, firstMappedBase: UInt, needMB: Int = 0) -> Int? {
        guard wantMB >= 256, haveMB > 0, wantMB > haveMB,
              firstMappedBase > windowBase + (UInt(haveMB) << 20),
              firstMappedBase < windowBase + (UInt(wantMB) << 20) else { return nil }
        let room = Int((firstMappedBase - windowBase) >> 20) & ~15
        return room >= exeWindowFallbackFloorMB(wantMB: wantMB, haveMB: haveMB, needMB: needMB) ? room : nil
    }

    /// The smallest fallback window: 64 MB more than the window had, and three quarters of the size asked for.
    /// Round 714 (agent F1 S8a; DRAGON BALL FighterZ 1RM2SS): when the program's own measured need (exe-window-auto: 192 MB for a 184 MB program)
    /// is below that floor (the request was auto-tune's 512), the room only has to hold the program.
    static func exeWindowFallbackFloorMB(wantMB: Int, haveMB: Int, needMB: Int = 0) -> Int {
        let old = max(haveMB + 64, wantMB * 3 / 4)
        return needMB > haveMB && needMB < old ? needMB : old
    }

    static func fixedBaseWindowMB(in folder: URL) -> (mb: Int, exe: String)? {
        let winBase: UInt64 = 0x140000000, ceiling: UInt64 = 0x180000000
        guard let walker = FileManager.default.enumerator(at: folder, includingPropertiesForKeys: nil,
                                                          options: [.skipsHiddenFiles, .skipsPackageDescendants]) else { return nil }
        var best: (end: UInt64, exe: String)? = nil
        var seen = 0
        var walked = 0
        for case let url as URL in walker {
            // Round 677: the measure runs on every start now; a folder of more than 60,000 entries is not walked further.
            walked += 1
            if walked > 60_000 { break }
            guard url.pathExtension.lowercased() == "exe" else { continue }
            seen += 1
            if seen > 256 { break }
            guard let fh = try? FileHandle(forReadingFrom: url) else { continue }
            let head = (try? fh.read(upToCount: 4096)) ?? Data()
            try? fh.close()
            let b = [UInt8](head)
            func u16(_ o: Int) -> UInt64 { o >= 0 && o + 2 <= b.count ? UInt64(b[o]) | UInt64(b[o + 1]) << 8 : 0 }
            func u32(_ o: Int) -> UInt64 { u16(o) | u16(o + 2) << 16 }
            func u64(_ o: Int) -> UInt64 { u32(o) | u32(o + 4) << 32 }
            guard b.count >= 0x40, b[0] == 0x4d, b[1] == 0x5a else { continue }
            let pe = Int(u32(0x3c))
            guard pe > 0, pe + 24 + 160 <= b.count, u32(pe) == 0x4550 else { continue }
            let characteristics = u16(pe + 22)
            let opt = pe + 24
            guard u16(opt) == 0x20b else { continue }              // PE32+ only
            let imageBase = u64(opt + 24)
            let sizeOfImage = u32(opt + 56)
            let relocSize = u32(opt + 112 + 5 * 8 + 4)
            guard characteristics & 0x1 != 0 || relocSize == 0 else { continue }
            guard imageBase >= winBase, imageBase < ceiling else { continue }
            let end = imageBase + sizeOfImage
            if end > winBase + (128 << 20) && end > (best?.end ?? 0) {
                best = (end: end, exe: url.lastPathComponent)
            }
        }
        guard let found = best else { return nil }
        let mb = Int((found.end - winBase + (16 << 20) - 1) >> 24) * 16
        return (mb: mb, exe: found.exe)
    }

    /// Allocate a JIT memory pool via BRK #0xf00d WITHOUT detaching the debugger.
    /// The debugger stays attached so Wine can use BRK to prepare PE code pages.
    static func allocatePool(poolSize requestedPoolSize: Int = 128 * 1024 * 1024) -> (rx: UnsafeMutableRawPointer, rw: UnsafeMutableRawPointer, size: Int)? {
        var poolSize = requestedPoolSize      // ml1036: may shrink to fit, see the hole census below
        guard !taggedRestartRequired else {
            poolFailure = "Tagged JIT preparation or cleanup failed. Quit BCD before trying again."
            return nil
        }
        poolFailure = nil
        exeWindowWidenFailedMB = nil
        let exeWindowAuto = exeWindowAutoMB      // madeira-bcd exe-window-auto: this request's, then cleared (it never reaches another game)
        exeWindowAutoMB = 0
        // madeira-bcd ios18-jit (2026-10-18): P_TRACED, not CS_DEBUGGED, says whether anything
        // can answer the pool request's BRK. With no debugger attached the pool is built without
        // one where TXM does not police code (JITNoDebuggerPool, after its one-page self-test);
        // elsewhere the request still goes to the debugger protocol, and the trap fallback below
        // turns an unanswered one into a clean refusal.
        let debuggerAttached = isDebuggerTraced()
        taggedPool = (MadeiraConfig.gameValue("pool-tagged") ?? MadeiraConfig.get("pool-tagged")) == "1"
        if taggedPool && !debuggerAttached {
            poolFailure = "The experimental tagged JIT pool needs an attached debugger. Enable JIT and try again."
            return nil
        }
        if taggedPool { LogStore.shared.log("[pool-tagged] normally charged backing; placement and requested sizes unchanged") }
        noDebugger = !debuggerAttached && SigningStatus.current.debugged && JITNoDebuggerPool.takeForPool()
        defer { releaseNoDebuggerEntries() }
        LogStore.shared.log("Allocating \(poolSize / 1024 / 1024)MB JIT pool " + (noDebugger ? "without a debugger..." : "via debugger..."))
        if debuggerAttached { LogStore.shared.log("[jit-pool] path: debugger (attached at the pool request; it makes every region)") }
        // madeira-bcd Social Club layout 2: take the [0x7000000000, +4 GB) hold
        // FIRST. Taken at alias time it lost the race on build 348 (GTA log
        // 2026-10-03 08:00: "is not free (kr=3)", the RW alias then landed at
        // 0x7014f68000 and libcef.dll's 32 GB pools had no slot -> int3): the
        // kernel hands out 0x7000000000 to the first large ANYWHERE request
        // (the debugger's pool regions, ml78/ml596). rwAliasHint() is
        // idempotent once the hold is taken; a no-op without layout 2.
        _ = rwAliasHint()

        LogStore.shared.log("[jit-debugger] attached=\(debuggerAttached ? 1 : 0) at the pool request")
        // Round 630 (agent G3 S1): how old the attach is when the request goes out (log only).
        let attachAgeAtRequest = debuggerAttached ? attachAge() : nil
        // Night round 2026-11-11 (M7, A2 S1): the method and the heat state ride on the same line, so the next archive scan needs no joins.
        if let age = attachAgeAtRequest { LogStore.shared.log("[jit-age] attach age=\(age.seconds)s source=\(age.source)" + JITRequestRules.ageLineTail(method: requestMethod, thermal: ProcessInfo.processInfo.thermalState.rawValue)) }
        // With no debugger attached, a JIT request fails the launch with a message; 0 lets it crash the app as before.
        // CS_DEBUGGED stays set after a debugger detaches (JIT enabled by a tool
        // that attaches and leaves, or without Madeira's script), and the pool
        // request below is a BRK only a debugger can answer: with nobody attached
        // it killed the app (EXC_BREAKPOINT in jit26_prepare_region). P_TRACED says
        // whether a debugger is attached now. The handler cannot take a BRK away
        // from an attached debugger, which sees the exception first, so a wrong
        // reading costs nothing.
        if !debuggerAttached && !noDebugger && MadeiraConfig.flag("MADEIRA_JIT_TRAP_FALLBACK") {
            jit_arm_trap_fallback()
            LogStore.shared.log("[jit-debugger] no debugger is attached although CS_DEBUGGED is set: "
                + "an unanswered pool request now fails the launch instead of crashing the app", level: .error)
        }
        // madeira-bcd pool-floor and pool-reserve (Modified by BCD (thebcd69), 2026-10-18): see PoolReserve.
        let floorOff = PoolReserve.floorOff()
        let reservePlan = PoolReserve.planForPool(wanted: poolSize, floor: floorOff ? 0x100000000 : 0x119000000)

        // iOS-Madeira: FEX's dispatcher emit has a position-dependent encoding
        // bug — only works when the JIT pool lands at a high enough address
        // (empirically ≥ 0x119000000, so dispatcher at +0x7ffc130 has top byte
        // 0x12). When iOS allocates 0x114-0x117xxx the dispatcher's literal-
        // pool fixups silently break and execution branches to zero memory
        // before the first compiled block runs. Pre-claim ~96MB of low address
        // space to push the next ANYWHERE allocation up.
        //
        // We keep these allocations alive for the lifetime of the process —
        // freeing them could let iOS reuse them and cause aliasing issues.
        var pinChunks: [vm_address_t] = []
        let chunkSize = 16 * 1024 * 1024  // 16 MB per chunk
        // Pin until the allocation frontier crosses the mode-A threshold
        // (0x119000000) instead of a fixed 96MB. A fixed count loses the
        // ASLR lottery whenever the base slide is low (observed 2026-07-03:
        // 6 chunks ended at 0x118790000, pool landed 8.4MB short of the
        // threshold and the run fast-failed). vm_allocate is zero-fill
        // reserve-only, so extra chunks don't add resident footprint.
        // The BAD POOL check below stays as the safety net for non-
        // sequential placements.
        let pinTarget: vm_address_t = 0x119000000
        let maxChunks = floorOff ? 0 : 32  // safety cap (512 MB of reservation); none with pool-floor = 0
        if floorOff { LogStore.shared.log("[pool-floor] pool-floor = 0: no mode-A pin chunks, no 0x119000000 floor") }
        for i in 0..<maxChunks {
            var addr: vm_address_t = 0
            let kr = vm_allocate(mach_task_self_, &addr, vm_size_t(chunkSize), VM_FLAGS_ANYWHERE)
            if kr == KERN_SUCCESS {
                // ml1036: if the frontier is ALREADY past the threshold this chunk
                // pins nothing useful and costs 16MB of the scarcest VA we have
                // (the low gap must hold the pool AND the 0x140000000 window).
                if addr >= pinTarget {
                    releasePoolMapping(addr, vm_size_t(chunkSize))
                    LogStore.shared.log(String(format: "JIT-pool frontier already at 0x%lx — no pin needed", Int(addr)))
                    break
                }
                pinChunks.append(addr)
                LogStore.shared.log(String(format: "JIT-pool pin chunk %d at 0x%lx (16MB)", i, Int(addr)))
                if addr + vm_address_t(chunkSize) >= pinTarget { break }
            } else {
                LogStore.shared.log("JIT-pool pin chunk \(i) FAILED kr=\(kr)", level: .error)
                break
            }
        }

        // Ask debugger to allocate RX pages (x0=0 triggers _M allocation).
        // With pin chunks claimed, this should land at a higher address.
        //
        // Two placement constraints (violating either bricks the session):
        // - LOW BOUND: FEX has a position-dependent emit bug below
        //   0x119000000 (mode A: dispatcher branches to zero memory before
        //   block 0 runs; higher-address mode B is runtime-patched in
        //   signal_arm64_ios.c init_syscall_frame).
        // - GUEST WINDOW (ml78, 2026-07-13): with the 896MB pool the kernel
        //   often places the region at 0x7000000000 — inside the guest
        //   x86-64 64GB window [0x70,0x80)G where Wine packs PE images and
        //   the fault handlers classify PCs as guest addresses. Executing
        //   pool code there hangs the first pool call silently (black
        //   screen / wallpaper-only desktop).
        // Reject bad placements and re-roll: a bad region is freed when the
        // kernel allows, otherwise kept alive as a pin.
        // ⚠️ ml596: the old claim that the next pick "must land elsewhere" is FALSE.
        // ml595 freed and re-requested three times and the kernel handed back the
        // SAME 0x7000000000 hole each time, so the retry loop is not a strategy —
        // it is three identical attempts. Failure is therefore deterministic within
        // a launch and the caller must abort rather than run without a pool. A real
        // fix needs explicit placement (hinted allocation / reserve-and-carve),
        // not a re-roll; simply pinning the bad region to force a different address
        // costs another 896MB against the 4096MB jetsam ceiling.
        // ml1034: HOLD THE EXECUTABLE WINDOW BEFORE ALLOCATING RX.
        //
        // ml977 reserved [0x140000000,0x150000000) only AFTER the RX pool was
        // allocated, so on the iPhone 18 Pro the pool got there first and the
        // reservation could only report the loss:
        //
        //   ml977: could NOT reserve the executable window (kr=3)
        //   ml977: RX pool overlaps the executable window -- RX placement, not RW,
        //          would need changing
        //   ml977: RX=[0x122000000,0x142000000)          <- contains 0x140000000
        //   ml985: preferred base 0x140000000+0x70000 REFUSED status=0xc0000018
        //
        // RDR2.exe has BASERELOC rva=0 size=0, so it CANNOT be relocated: moved
        // to 0x146a90000, every absolute pointer in it stayed behind. Its TLS
        // AddressOfCallBacks still read 0x1432ba978 (relocated it would be
        // 0x14954a978), call_tls_callbacks walked that stale array and called
        // garbage:
        //
        //   CompileBlock: REFUSING low/invalid RIP=0x170
        //   [redeliv] 2000 identical redeliveries pc=0x0 -- unrecoverable host
        //             fault misdelivered to guest -> terminating
        //
        // The diagnosis was already in our own log; only the ORDER was wrong. So
        // reserve first: the debugger's allocator cannot hand back a range that
        // is already mapped, which removes the collision without naming an RX
        // address ourselves. Failure is still never fatal -- we log and continue
        // exactly as before, and MADEIRA_NO_EXE_WINDOW=1 skips it.
        let exeWinBase: vm_address_t = 0x140000000
        // ml1037: 128MB, not 256MB. The census on the iPhone 18 Pro read
        //   0x12067c000+505MB | [window 256MB] | 0x150000000+500MB | 0x16fa24000+261MB
        // i.e. the window itself was what split the low gap into pieces too small
        // for the pool, and the 496MB pool that did fit ran out mid-load
        // ("EXEC ALLOC FAILED ... JIT pool exhausted", exit 0xc000012d: 406MB of
        // image copies + 64MB of live code buffers). Halving the window gives the
        // hole above it ~628MB contiguous. The largest fixed-base image we ship
        // against ends at +117MB; ntdll hands the window to the first fixed map
        // of >=64MB that fits, and reads the size from WINE_IOS_EXE_WINDOW.
        var exeWinSize: vm_address_t = 0x8000000           // 128MB (exe-window-mb may widen it, below)
        func overlapsExeWindow(_ base: vm_address_t, _ len: vm_address_t) -> Bool {
            return base < exeWinBase + exeWinSize && base + len > exeWinBase
        }
        let skipWindow = (ProcessInfo.processInfo.environment["MADEIRA_NO_EXE_WINDOW"].map { $0 != "0" } ?? false)
        var windowHeld = false
        if !skipWindow && madeira_early_window_base == UInt(exeWinBase) && madeira_early_window_size == UInt(exeWinSize) {
            // ml1040: already held since image load (JITAllocator.c constructor).
            windowHeld = true
            setenv("WINE_IOS_EXE_WINDOW", String(format: "%lx:%lx", Int(exeWinBase), Int(exeWinSize)), 1)
            LogStore.shared.log("ml1040: executable window [0x140000000,+128MB) held since image load", level: .success)
        } else if !skipWindow {
            var winAddr: vm_address_t = exeWinBase
            let krWin = vm_allocate(mach_task_self_, &winAddr, vm_size_t(exeWinSize), 0 /* VM_FLAGS_FIXED */)
            if krWin == KERN_SUCCESS && winAddr == exeWinBase {
                windowHeld = true
                setenv("WINE_IOS_EXE_WINDOW", String(format: "%lx:%lx", Int(exeWinBase), Int(exeWinSize)), 1)
                LogStore.shared.log("ml1034: reserved executable window [0x140000000,0x150000000) BEFORE "
                    + "RX allocation - a fixed-base main image can now load where it must; "
                    + "ntdll releases it on demand", level: .success)
            } else {
                if krWin == KERN_SUCCESS { releasePoolMapping(winAddr, vm_size_t(exeWinSize)) }
                LogStore.shared.log("ml1034: could NOT reserve the executable window (kr=\(krWin)) BEFORE "
                    + "RX. A fixed-base executable may be unable to use its preferred address.", level: .error)
                // ml1097: NAME the occupant. The ml1095 build hit this on every launch
                // (0x140000000+88MB taken before the image-load constructor ran)
                // and nothing said what it was.
                var pa = vm_address_t(exeWinBase)
                var ps: vm_size_t = 0
                var pinfo = vm_region_basic_info_data_64_t()
                var pcnt = mach_msg_type_number_t(MemoryLayout<vm_region_basic_info_data_64_t>.size / MemoryLayout<Int32>.size)
                var pobj: mach_port_t = 0
                let pkr = withUnsafeMutablePointer(to: &pinfo) {
                    $0.withMemoryRebound(to: Int32.self, capacity: Int(pcnt)) {
                        vm_region_64(mach_task_self_, &pa, &ps, VM_REGION_BASIC_INFO_64, $0, &pcnt, &pobj)
                    }
                }
                // vm_region_64 can return the next region after an empty address.
                if pkr == KERN_SUCCESS, ps > 0, pa < exeWinBase + exeWinSize,
                   pa >= exeWinBase || ps > exeWinBase - pa {
                    let probe = max(pa, exeWinBase)
                    var depth: natural_t = 0
                    var sinfo = vm_region_submap_info_data_64_t()
                    var scnt = mach_msg_type_number_t(MemoryLayout<vm_region_submap_info_data_64_t>.size / MemoryLayout<Int32>.size)
                    var sa = probe
                    var ss: vm_size_t = 0
                    _ = withUnsafeMutablePointer(to: &sinfo) {
                        $0.withMemoryRebound(to: Int32.self, capacity: Int(scnt)) {
                            vm_region_recurse_64(mach_task_self_, &sa, &ss, &depth, $0, &scnt)
                        }
                    }
                    var dl = Dl_info()
                    let named = dladdr(UnsafeRawPointer(bitPattern: probe), &dl) != 0
                    let image = named && dl.dli_fname != nil ? String(cString: dl.dli_fname) : "(no dyld image)"
                    LogStore.shared.log(String(format: "ml1097: executable window intersects region 0x%lx+%lu bytes at offset 0x%lx "
                                               + "prot=%d/%d user_tag=%u share=%d resident=%u pages; %@",
                                               Int(pa), Int(ps), Int(probe - exeWinBase), pinfo.protection, pinfo.max_protection,
                                               sinfo.user_tag, Int(sinfo.share_mode), sinfo.pages_resident, image), level: .error)
                } else {
                    LogStore.shared.log("ml1097: no intersecting region from the executable-window probe (kr=\(pkr))", level: .error)
                }
            }
        }

        let goodLow = floorOff ? 0x100000000 : 0x119000000   // madeira-bcd pool-floor = 0: the 4 GB bound only
        let guestLo = 0x7000000000
        let guestHi = 0x8000000000

        // ml1036: HOLE CENSUS, then size the pool to what can actually be placed.
        //
        // ml1034 held the window first, and the very next launch could not place
        // the pool at all: three identical "BAD POOL placement 0x7000000000"
        // and an abort. The debugger's allocator is first-fit with no address
        // hint, and on this phone the usable low gap is small -- from the slide-
        // dependent frontier (0x11ed.. to 0x1258.. observed) up to the window.
        // With the frontier at 0x1223d0000 that is 460MB: a 512MB pool does not
        // fit, so the kernel falls through to the guest window, which we refuse.
        // Before ml1034 the same launch would have "worked" by swallowing
        // 0x140000000 and then killing any fixed-base game -- so the choice is
        // between a smaller pool and a run that cannot survive. Measure the
        // holes, log them, and take the largest pool that fits.
        // ml1040: the run directly above the window has been held since image load
        // so that nothing of ours could land in it. Release it now -- the very
        // next allocation of this size is the debugger's.
        var plugs: [(vm_address_t, vm_size_t)] = []
        // madeira-bcd split pool switch (see SPLIT POOL below); the census reads it too.
        // Wine Linux: Wine Linux (ObeliskLinuxBCD.swift) maps the pool as one arena: never split it.
        let splitValue = contiguousOnly ? "0" : (MadeiraConfig.gameValue("pool-split") ?? MadeiraConfig.get("pool-split") ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        // Opt-in: keep page-sized remainders in A/B instead of discarding up to
        // 16MB from each free run. The requested A+B budget and region C stay unchanged.
        let pageFit = ["1", "on", "true", "yes"].contains(splitValue)
            && ["1", "on", "true", "yes"].contains((MadeiraConfig.gameValue("pool-page-fit")
                ?? MadeiraConfig.get("pool-page-fit") ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
        if pageFit {
            LogStore.shared.log("[pool-split] page-fit=1: A/B requests fit 16KB pages within the requested \(requestedPoolSize >> 20)MB budget; C retains pool-low-margin")
        }
        // madeira-bcd pool-pair (below): region A's run and the size the single-region
        // pool would have had, for the check after the request.
        var pairA: (base: vm_address_t, size: vm_address_t)? = nil
        var pairSingle = 0
        let earlyPoolBase = vm_address_t(madeira_early_pool_base)
        let earlyPoolSize = vm_address_t(madeira_early_pool_size)
        if reservePlan != nil || (bcd_pool_res_built != 0 && earlyPoolBase == 0) {
            // madeira-bcd pool-reserve: a reservation build that kept its reservation at image load has no
            // ml1040 placeholder; PoolReserve.planForPool logged the layout.
        } else if earlyPoolBase != 0 && earlyPoolReleased {
            LogStore.shared.log(String(format: "ml1234: the early pool placeholder 0x%lx+%luMB was released by an earlier pool request in this run; not unmapped again",
                                       Int(earlyPoolBase), Int(earlyPoolSize >> 20)))
        } else if earlyPoolBase != 0 {
            releasePoolMapping(earlyPoolBase, vm_size_t(earlyPoolSize))
            earlyPoolReleased = true
            LogStore.shared.log(String(format: "ml1040: released the early pool placeholder 0x%lx+%luMB for the debugger",
                                       Int(earlyPoolBase), Int(earlyPoolSize >> 20)))
            // madeira-bcd: what the placeholder ran into at image load. Normally the
            // main thread's stack (VM tag 30); anything else that low splits the pool.
            if madeira_early_intruder_base != 0 {
                LogStore.shared.log(String(format: "ml1135: the placeholder ended at the mapping 0x%lx+%luMB (VM tag %u, prot %u), already there at image load",
                                           Int(madeira_early_intruder_base), Int(madeira_early_intruder_size >> 20),
                                           madeira_early_intruder_tag, madeira_early_intruder_prot))
            }
        } else {
            LogStore.shared.log("ml1040: no early pool placeholder was obtained — placement is left to chance", level: .error)
            // ml1135: what was already mapped above the window at image load (user_tag
            // is the VM_MEMORY_* allocation tag; 0 = untagged anonymous memory).
            if madeira_early_intruder_base != 0 {
                LogStore.shared.log(String(format: "ml1135: the placeholder was blocked at image load by a mapping at 0x%lx+%luMB (VM tag %u, prot %u) -- this is what shrinks the JIT pool",
                                           Int(madeira_early_intruder_base), Int(madeira_early_intruder_size >> 20),
                                           madeira_early_intruder_tag, madeira_early_intruder_prot), level: .error)
            }
        }
        // madeira-bcd exe-window-mb (the game's own file): a main program with its relocations stripped
        // runs at 0x140000000 or not at all, and one larger than the 128MB window ran into the pool:
        // "failed to create main module ... c0000018" for Hogwarts Legacy (445MB),
        // Metal Gear Solid V, Stellar Blade's demo and Star Wars Galactic Racer (testers' logs, builds
        // 565-574). With the line the window grows to that size before the hole census, so the pool is
        // placed around it (it may be smaller). Without the line nothing changes.
        // exe-window-auto (off unless set; ContentView.startDock measured the game's folder): the size the largest fixed-base
        // exe there needs, used when the game's file names no exe-window-mb of its own.
        let explicitWindowMB = Int((MadeiraConfig.gameValue("exe-window-mb") ?? "").trimmingCharacters(in: .whitespaces))
        let windowFromAuto = explicitWindowMB == nil && exeWindowAuto > 128
        if windowFromAuto && exeWindowAuto > 960 {
            LogStore.shared.log("[exe-window] measured \(exeWindowAuto)MB; exe-window-auto can reserve at most 960MB")
        }
        if windowHeld, reservePlan == nil,
           let mb = explicitWindowMB ?? (windowFromAuto ? min(exeWindowAuto, 960) : nil),
           mb > Int(exeWinSize >> 20), mb <= 1024 {
            let setting = windowFromAuto ? "exe-window-auto" : "exe-window-mb"
            let want = vm_address_t(mb) << 20
            var extra: vm_address_t = exeWinBase + exeWinSize
            let kr = vm_allocate(mach_task_self_, &extra, vm_size_t(want - exeWinSize), 0 /* VM_FLAGS_FIXED */)
            if kr == KERN_SUCCESS && extra == exeWinBase + exeWinSize {
                exeWinSize = want
                setenv("WINE_IOS_EXE_WINDOW", String(format: "%lx:%lx", Int(exeWinBase), Int(exeWinSize)), 1)
                LogStore.shared.log("[exe-window] executable window widened to [0x140000000,+\(mb)MB) for this game (\(setting))", level: .success)
            } else {
                if kr == KERN_SUCCESS { releasePoolMapping(extra, vm_size_t(want - exeWinSize)) }
                exeWindowWidenFailedMB = mb
                // Round 669 (S9; Hogwarts Legacy 6EW662, EAQKAS, build 665): one small mapping iOS had put above the window (a 1 MB
                // malloc region at 0x15dd00000 / 0x159d00000) made the whole request fail (kr=3), the window stayed 128 MB and the 371.5 MiB
                // program stopped with c0000018. Take the free part below the first mapping when it can still hold a large program
                // (exeWindowFallbackMB); this runs only where the old path failed with certainty.
                let haveMB = Int(exeWinSize >> 20)
                var firstMapped: vm_address_t = exeWinBase + exeWinSize
                var regionSize: vm_size_t = 0
                var regionInfo = vm_region_basic_info_data_64_t()
                var regionCount = mach_msg_type_number_t(MemoryLayout<vm_region_basic_info_data_64_t>.size / MemoryLayout<Int32>.size)
                var regionObject: mach_port_t = 0
                let regionKr = withUnsafeMutablePointer(to: &regionInfo) {
                    $0.withMemoryRebound(to: Int32.self, capacity: Int(regionCount)) {
                        vm_region_64(mach_task_self_, &firstMapped, &regionSize, VM_REGION_BASIC_INFO_64, $0, &regionCount, &regionObject)
                    }
                }
                var widened = 0
                if regionKr == KERN_SUCCESS,
                   var fit = StikJITHelper.exeWindowFallbackMB(wantMB: mb, haveMB: haveMB, windowBase: UInt(exeWinBase), firstMappedBase: UInt(firstMapped),
                                                                needMB: exeWindowAuto) {
                    let floorMB = StikJITHelper.exeWindowFallbackFloorMB(wantMB: mb, haveMB: haveMB, needMB: exeWindowAuto)
                    while fit >= floorMB {
                        var again: vm_address_t = exeWinBase + exeWinSize
                        let size = (vm_address_t(fit) << 20) - exeWinSize
                        let kr2 = vm_allocate(mach_task_self_, &again, vm_size_t(size), 0 /* VM_FLAGS_FIXED */)
                        if kr2 == KERN_SUCCESS && again == exeWinBase + exeWinSize { widened = fit; break }
                        if kr2 == KERN_SUCCESS { releasePoolMapping(again, vm_size_t(size)) }
                        fit -= 16
                    }
                }
                if widened > 0 {
                    exeWindowWidenFailedMB = nil   // the exit text then compares the program with this window (ExitWords.windowTooSmall)
                    exeWinSize = vm_address_t(widened) << 20
                    setenv("WINE_IOS_EXE_WINDOW", String(format: "%lx:%lx", Int(exeWinBase), Int(exeWinSize)), 1)
                    // "[0x140000000,+NMB)" is the phrase ExitWords reads the window's size from.
                    LogStore.shared.log(String(format: "[exe-window] executable window widened to [0x140000000,+%dMB) for this game (\(setting) asked for %dMB, kr=%d; "
                        + "the mapping at 0x%lx holds the rest)", widened, mb, Int(kr), Int(firstMapped)), level: .success)
                } else {
                    LogStore.shared.log("[exe-window] could not widen the executable window to \(mb)MB (kr=\(kr)): something holds the range above it; the window stays 128MB. "
                        + "A game whose program needs more than that stops with c0000018: quit BCD and open it again for a new memory layout", level: .error)
                }
            }
        }
        var censusLargest: vm_address_t = 0   // night round 2026-11-11 (G9 S2a): the census's largest hole, for the BAD POOL step-down below
        if reservePlan == nil {   // madeira-bcd pool-reserve: no census or plugs for a pool placed in the reservation
            var holes: [(base: vm_address_t, size: vm_address_t)] = []
            var addr = vm_address_t(goodLow)
            var prevEnd = vm_address_t(goodLow)
            while addr < vm_address_t(guestLo) {
                var rsize: vm_size_t = 0
                var info = vm_region_basic_info_data_64_t()
                var cnt = mach_msg_type_number_t(MemoryLayout<vm_region_basic_info_data_64_t>.size / MemoryLayout<Int32>.size)
                var obj: mach_port_t = 0
                let kr = withUnsafeMutablePointer(to: &info) {
                    $0.withMemoryRebound(to: Int32.self, capacity: Int(cnt)) {
                        vm_region_64(mach_task_self_, &addr, &rsize, VM_REGION_BASIC_INFO_64, $0, &cnt, &obj)
                    }
                }
                if kr != KERN_SUCCESS { break }
                let start = min(addr, vm_address_t(guestLo))
                if start > prevEnd && start - prevEnd >= 64 << 20 { holes.append((prevEnd, start - prevEnd)) }
                prevEnd = max(prevEnd, addr + vm_address_t(rsize))
                addr = prevEnd
            }
            let desc = holes.map { String(format: "0x%lx+%luMB", Int($0.base), Int($0.size >> 20)) }.joined(separator: " ")
            LogStore.shared.log(String(format: "ml1036: free holes >=64MB in [0x%lx,0x7000000000) with the window held: ", goodLow)
                + (desc.isEmpty ? "NONE" : desc))
            // madeira-bcd (round 624, agent R; GTA V Legacy 71GQSA and 12 archive logs): when ml1034 could NOT hold the executable window,
            // the census above still lists the hole that contains it; the pool was sized to that hole, first-fit put it at the hole's base,
            // it covered 0x140000000 ("BAD POOL placement ... swallows the 0x140000000 executable window") and the re-roll never came back
            // (8 of 8 launches with the layout-2 hold died silently). `pool-window-cut = 1` (game file or bcd.cfg; off by default, auto-tune's
            // line after that message) cuts the window out of the holes and, below, plugs the uncut hole first-fit would still pick. Off:
            // nothing changes; with the window held nothing changes either.
            let windowCutOn = ["1", "on", "true", "yes"].contains((MadeiraConfig.gameValue("pool-window-cut")
                ?? MadeiraConfig.get("pool-window-cut") ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
            let uncutHoles = holes
            var holesCut = false
            if windowCutOn && !windowHeld {
                let cut = StikJITHelper.cutHolesAroundWindow(holes, windowBase: exeWinBase, windowSize: exeWinSize)
                if cut.count != holes.count || zip(cut, holes).contains(where: { $0.base != $1.base || $0.size != $1.size }) {
                    holes = cut
                    holesCut = true
                    let cutDesc = holes.map { String(format: "0x%lx+%luMB", Int($0.base), Int($0.size >> 20)) }.joined(separator: " ")
                    LogStore.shared.log("ml1036: pool-window-cut: the executable window was NOT held; holes cut around it: "
                        + (cutDesc.isEmpty ? "NONE" : cutDesc), level: .error)
                }
            }
            let largest = holes.map { $0.size }.max() ?? 0
            censusLargest = largest
            // madeira-bcd pool-pair (pool-split only): two runs ABOVE the window, split
            // only by the main thread's stack, can beat the largest single run when that
            // one lies BELOW the window, where the pool cannot split ("the gap would
            // hold the executable window"). GTA V build 364, 21:00 and 23:47: 470MB below
            // vs 369+331MB / 436+327MB above -> a 464MB pool and "[jit-pool] EXHAUSTED";
            // the pair gives 688 / 752MB. Region A takes the run above the window (every
            // lower run that could hold it is plugged, so first-fit lands there) and
            // takeSecondRegion then takes B exactly as for any split pool. Used only when
            // the single-region pool would land below the window and the pair is larger;
            // `pool-pair = 0` in the game's file or bcd.cfg turns it off.
            let pairOff = ["0", "off", "false", "no"].contains((MadeiraConfig.gameValue("pool-pair")
                ?? MadeiraConfig.get("pool-pair") ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
            // madeira-bcd pool-above-window (off unless `pool-above-window = 1` in the game's file or bcd.cfg): the pair is also
            // considered when the single pool lands ABOVE the window, in the higher of two runs there (takeSecondRegion only
            // looks above the pool, so the lower run was lost: The Adventures of Elliot, 480MB window, got a 288MB pool at
            // 0x16d848000 while 0x15e000000+240MB sat unused below it and FEX rebuilt its code cache 2,329 times in five
            // minutes), and region A may be any run of 128MB or more. Off, only the case above (a single run below the
            // window) is considered, with runs of 256MB or more, as every game that runs today has been placed.
            let pairHigh = ["1", "on", "true", "yes"].contains((MadeiraConfig.gameValue("pool-above-window")
                ?? MadeiraConfig.get("pool-above-window") ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
            let ceiling: vm_address_t = 0x180000000           // SHARED_REGION_BASE_ARM64, as takeSecondRegion
            let singleFit = largest < vm_address_t(poolSize)
                ? poolRunSize(available: largest, wanted: vm_address_t(poolSize), pageFit: pageFit)
                : vm_address_t(poolSize)
            if ["1", "on", "true", "yes"].contains(splitValue) && windowHeld && !pairOff && singleFit < vm_address_t(poolSize) {
                // Where the single-region request lands: first-fit, past ml1040's plugs
                // (holes below the placeholder, only when a hole above it fits).
                let steered = earlyPoolBase != 0 && holes.contains { $0.base + $0.size > earlyPoolBase && $0.size >= singleFit }
                let singleAt = holes.first(where: { $0.size >= singleFit && !(steered && $0.base + $0.size <= earlyPoolBase) })
                if let s = singleAt, pairHigh || s.base + s.size <= exeWinBase {
                    var best = singleFit
                    var bestB: (base: vm_address_t, size: vm_address_t) = (base: 0, size: 0)
                    for run in holes where run.base >= exeWinBase + exeWinSize && run.base < ceiling {
                        let aFit = min(poolRunSize(available: min(run.size, ceiling - run.base),
                                                  wanted: vm_address_t(poolSize), pageFit: pageFit), vm_address_t(poolSize))
                        guard aFit >= vm_address_t(pairHigh ? 128 : 256) << 20, aFit < vm_address_t(poolSize) else { continue }
                        // B as takeSecondRegion picks it: the largest run in [A's end, ceiling),
                        // the rest of A's own run included.
                        let aEnd = run.base + aFit
                        var bRun: (base: vm_address_t, size: vm_address_t) = (base: aEnd, size: min(run.base + run.size, ceiling) - aEnd)
                        for h in holes where h.base > run.base && h.base < ceiling && min(h.base + h.size, ceiling) - h.base > bRun.size {
                            bRun = (base: h.base, size: min(h.base + h.size, ceiling) - h.base)
                        }
                        let bFit = poolRunSize(available: bRun.size, wanted: vm_address_t(poolSize) - aFit, pageFit: pageFit)
                        if bFit >= 64 << 20 && aFit + bFit > best {
                            best = aFit + bFit
                            pairA = (base: run.base, size: aFit)
                            bestB = (base: bRun.base, size: bFit)
                        }
                    }
                    if let pa = pairA {
                        pairSingle = Int(singleFit)
                        poolSize = Int(pa.size)
                        LogStore.shared.log(String(format: "[pool-split] ml1036 pair above the window: A=0x%lx+%luMB B=0x%lx+%luMB "
                            + "total=%luMB (single best was %luMB at 0x%lx, %@; "
                            + "pool-pair = 0 turns this off)",
                            Int(pa.base), Int(pa.size >> 20), Int(bestB.base), Int(bestB.size >> 20), Int(best >> 20),
                            Int(singleFit >> 20), Int(s.base),
                            s.base + s.size <= exeWinBase ? "below the window, where the pool cannot split"
                                                          : "above the window, with a run below it the split could not reach"),
                            level: .success)
                        if best < 500 << 20 {
                            LogStore.shared.log("⚠️ SMALL JIT POOL (\(best >> 20)MB) on this launch: expect ~1 s freezes in heavy games. "
                                + "Quit and relaunch the app for a smooth session.", level: .error)
                        }
                        // The debugger allocates first-fit: plug every lower run that could
                        // hold region A (as takeSecondRegion does for B); released after the request.
                        for h in freeRuns(0x100000000, pa.base, minSize: pa.size) {
                            var a = h.base
                            if vm_allocate(mach_task_self_, &a, vm_size_t(h.size), 0 /* VM_FLAGS_FIXED */) == KERN_SUCCESS {
                                if a == h.base {
                                    plugs.append((a, vm_size_t(h.size)))
                                    LogStore.shared.log(String(format: "[pool-split] ml1036 pair: plugged lower run 0x%lx+%luMB so first-fit lands at 0x%lx",
                                                               Int(h.base), Int(h.size >> 20), Int(pa.base)))
                                } else { releasePoolMapping(a, vm_size_t(h.size)) }
                            }
                        }
                    }
                }
            }
            if pairA == nil && largest < vm_address_t(poolSize) {
                let fit = Int(poolRunSize(available: largest, wanted: vm_address_t(poolSize), pageFit: pageFit))
                if fit >= 256 << 20 {
                    LogStore.shared.log("ml1036: no hole fits a \(poolSize >> 20)MB pool — SHRINKING to \(fit >> 20)MB "
                        + "(the alternative is a pool in the guest window or on top of 0x140000000, "
                        + "both of which are fatal)", level: .error)
                    poolSize = fit
                    // ml1135: ~400MB of the pool is PE image copies, so below ~500MB FEX's
                    // code cache is starved and rolls over every few seconds in game
                    // (ph-rdr90: 432MB pool, 52 rollovers, a ~1 s freeze each).
                    if fit < 500 << 20 {
                        LogStore.shared.log("⚠️ SMALL JIT POOL (\(fit >> 20)MB) on this launch: expect ~1 s freezes in heavy games. "
                            + "Quit and relaunch the app for a smooth session.", level: .error)
                    }
                } else {
                    LogStore.shared.log("ml1036: largest hole is only \(largest >> 20)MB — cannot place a usable pool",
                                        level: .error)
                }
            }
            // madeira-bcd (round 624, pool-window-cut): the debugger does not know about the cut; an uncut hole below the target that
            // fits the pool would still win first-fit and cover the window, so plug it for the duration of the request.
            if holesCut && pairA == nil, let target = holes.first(where: { $0.size >= vm_address_t(poolSize) }) {
                for h in uncutHoles where h.base < target.base && h.size >= vm_address_t(poolSize) {
                    // madeira-bcd 2026-11-29 (HBT38J): an uncut run can contain the target after the cut.
                    // Reserve only its prefix in that case so the debugger can still land at the target.
                    let plugSize = min(h.size, target.base - h.base)
                    var a = h.base
                    let claimResult = vm_allocate(mach_task_self_, &a, vm_size_t(plugSize), 0 /* FIXED */)
                    if claimResult == KERN_SUCCESS && a == h.base {
                        plugs.append((a, vm_size_t(plugSize)))
                        LogStore.shared.log(String(format: "ml1036: pool-window-cut: plugged uncut hole 0x%lx+%luMB so first-fit lands at 0x%lx",
                                                   Int(h.base), Int(plugSize >> 20), Int(target.base)))
                    } else if a != h.base && (!taggedPool || claimResult == KERN_SUCCESS) { releasePoolMapping(a, vm_size_t(plugSize)) }
                }
            }
            // ml1040: the debugger allocates first-fit. If a LOWER hole also fits
            // the final pool size it would win and strand the pool below the
            // window again, so plug those for the duration of the request.
            // ml1097: a hole that CONTAINS or ADJOINS the released placeholder is the
            // pool's own landing site, never a "lower hole" -- when the window was not
            // held, the placeholder's run merged with the free space below it and
            // the old test plugged the only hole that fit (every launch of ml1095
            // ended in the guest window). Plug only holes ending below the placeholder.
            // madeira-bcd: plug only when a hole at or above the placeholder can
            // take the pool. On an iPhone 17 Pro Max the placeholder got 559MB,
            // the pool was shrunk to the 610MB hole BELOW the window, and that
            // hole was then plugged as a "lower hole" -- so nothing could hold
            // 608MB, all three placements fell into the guest window and the
            // app killed itself. The hole below ends under 0x140000000, so a
            // pool there is safe; steering only helps if the target fits.
            let aboveFits = holes.contains { $0.base + $0.size > earlyPoolBase && $0.size >= vm_address_t(poolSize) }
            if pairA == nil && earlyPoolBase != 0 && windowHeld && !aboveFits {
                LogStore.shared.log("ml1040: no hole above the window fits \(poolSize >> 20)MB — not plugging, the pool takes the hole below it")
            }
            if pairA == nil && earlyPoolBase != 0 && windowHeld && aboveFits {
                for h in holes where h.base + h.size <= earlyPoolBase && h.size >= vm_address_t(poolSize) {
                    var a = h.base
                    let claimResult = vm_allocate(mach_task_self_, &a, vm_size_t(h.size), 0 /* FIXED */)
                    if claimResult == KERN_SUCCESS && a == h.base {
                        plugs.append((a, vm_size_t(h.size)))
                        LogStore.shared.log(String(format: "ml1040: plugged lower hole 0x%lx+%luMB so first-fit lands above the window",
                                                   Int(h.base), Int(h.size >> 20)))
                    } else if a != h.base && (!taggedPool || claimResult == KERN_SUCCESS) { releasePoolMapping(a, vm_size_t(h.size)) }
                }
            }
        }

        // madeira-bcd pool-reserve: the pool's slice of the reservation is released right before the
        // first-fit request below; nothing under it is free, so the request lands at its start.
        if let plan = reservePlan { poolSize = PoolReserve.releaseSlice(plan) }
        var rxPtrOpt: UnsafeMutableRawPointer? = nil
        var taggedSecond: (base: vm_address_t, size: vm_address_t)? = nil
        var lowRegion: (base: vm_address_t, size: vm_address_t)? = nil
        var taggedAlias: (base: vm_address_t, size: vm_size_t)? = nil
        var taggedPublished = false
        if taggedPool { poolMid = nil }
        defer {
            if taggedPool && !taggedPublished {
                if let alias = taggedAlias { _ = releasePoolMapping(alias.base, alias.size) }
                if let low = lowRegion { _ = releasePoolMapping(low.base, vm_size_t(low.size)) }
                if let mid = poolMid { _ = releasePoolMapping(mid.base, vm_size_t(mid.size)); poolMid = nil }
                if let second = taggedSecond { _ = releasePoolMapping(second.base, vm_size_t(second.size)) }
                if let rx = rxPtrOpt { _ = releasePoolMapping(vm_address_t(bitPattern: rx), vm_size_t(poolSize)) }
                poolTaken = false
                StikJITHelper.poolLow = nil
            }
        }
        var requestUnanswered = false
        // Night round 2026-11-11 (G9 S2a, 78BPN7 and the archive's guest-window BAD POOL logs): the size of each try; a try after a placement in the
        // guest window asks for 16 MB less each time when the pool was sized to the census's hole with no slack (PoolRetryRules.stepDown).
        var attemptSize = poolSize
        for attempt in 0..<3 {
            guard let p = requestRegion(attemptSize, attempt: attempt, region: "A"), p != UnsafeMutableRawPointer(bitPattern: 0) else {
                LogStore.shared.log(noDebugger ? "BCD could not map \(poolSize >> 20)MB of JIT memory without a debugger (attempt \(attempt))"
                                               : "Debugger failed to allocate RX memory (attempt \(attempt))", level: .error)
                requestUnanswered = true
                break
            }
            let a = Int(bitPattern: p)
            let inGuestWindow = a + attemptSize > guestLo && a < guestHi
            // ml1034: a pool covering 0x140000000 displaces a non-relocatable
            // main image, which is fatal later and unrecoverable.
            let hitsExeWindow = overlapsExeWindow(vm_address_t(a), vm_address_t(attemptSize))
            if a >= goodLow && !inGuestWindow && !hitsExeWindow {
                rxPtrOpt = p
                poolSize = attemptSize   // night round 2026-11-11 (G9 S2a): the size that was placed (unchanged unless a step-down ran)
                break
            }
            LogStore.shared.log(String(format: "BAD POOL placement 0x%lx (%@) — re-rolling (attempt %d)",
                                       a,
                                       a < goodLow ? "mode A low"
                                         : (hitsExeWindow ? "swallows the 0x140000000 executable window"
                                                          : "guest 64G window"),
                                       attempt), level: .error)
            plugs.append((vm_address_t(a), vm_size_t(attemptSize)))
            LogStore.shared.log("  bad region kept as pin until loop end")
            // Night round 2026-11-11 (G9 S2a; 78BPN7, Slay the Spire 2 on an iPad16,3: the census hole was exactly the 560 MB pool, a stray mapping
            // of a few pages took part of it between the census and the request 0.4 s later, first-fit then fell to the guest window three times
            // with the same size). The archive has no start that a same-size retry recovered (21 logs with an in-run BAD POOL, none played), so
            // the retry after a guest-window placement asks for 16 MB less each time; only where the pool was sized to the hole.
            if inGuestWindow, windowHeld, pairA == nil, reservePlan == nil, attempt < 2,
               let next = PoolRetryRules.stepDown(requested: poolSize, tried: attemptSize, largestHole: Int(censusLargest), attempt: attempt) {
                LogStore.shared.log("[pool-retry] ml1036: the pool was sized to the \(Int(censusLargest) >> 20)MB hole and landed in the guest window; "
                    + "the next try asks for \(next >> 20)MB (was \(attemptSize >> 20)MB)", level: .error)
                attemptSize = next
            }
        }
        // ml1040: the plugs existed only to steer first-fit; give the VA back.
        for (a, sz) in plugs { releasePoolMapping(a, sz) }
        if taggedPool && poolFailure != nil { return nil }
        if let plan = reservePlan { PoolReserve.finish(plan, rx: rxPtrOpt, size: poolSize) }   // madeira-bcd pool-reserve: all but the window back
        // madeira-bcd pool-pair: region A must sit at the run chosen by the census and
        // region B must be taken now. Otherwise fall back to the single-region pool the
        // census would have made (pairSingle), as if pool-pair were off.
        poolMid = nil   // pool-mid: set only by takeSecondRegion (here for pool-pair, or below)
        var pairSecond: (base: vm_address_t, size: vm_address_t)? = nil
        if let pa = pairA, let p = rxPtrOpt {
            let got = vm_address_t(bitPattern: p)
            if got == pa.base {
                pairSecond = takeSecondRegion(above: got + vm_address_t(poolSize), want: requestedPoolSize - poolSize, pageFit: pageFit,
                                              exeWindow: (exeWinBase, exeWinSize))
            }
            taggedSecond = pairSecond
            if taggedPool && poolFailure != nil { return nil }
            if let second = pairSecond {
                let midNote = poolMid.map { String(format: ", region M 0x%lx+%luMB (pool-mid)", Int($0.base), Int($0.size >> 20)) } ?? ""
                LogStore.shared.log(String(format: "[pool-split] ml1036 pair placed: region A 0x%lx+%luMB, region B 0x%lx+%luMB%@, "
                    + "%luMB in all (the single-region pool would have been %luMB)",
                    Int(got), poolSize >> 20, Int(second.base), Int(second.size >> 20), midNote,
                    (poolSize + Int(second.size) + Int(poolMid?.size ?? 0)) >> 20, pairSingle >> 20), level: .success)
            } else {
                let why: String = got == pa.base
                    ? "region B was not taken"
                    : String(format: "region A landed at 0x%lx, not 0x%lx", Int(got), Int(pa.base))
                LogStore.shared.log("[pool-split] ml1036 pair FAILED: \(why) — falling back to the single-region "
                    + "\(pairSingle >> 20)MB pool", level: .error)
                if pairSingle > poolSize {
                    // A region that missed A's run may sit in the hole the single pool
                    // needs: give it back first. Region A at its run stays held until the
                    // replacement is good (it cannot be in the way: it is above the window).
                    if got != pa.base {
                        let dkr = releasePoolMapping(got, vm_size_t(poolSize))
                        LogStore.shared.log("[pool-split] ml1036 pair: region released (kr=\(dkr))")
                        if taggedPool && dkr != KERN_SUCCESS { return nil }
                        rxPtrOpt = nil
                    }
                    var replaced = false
                    if let q = requestRegion(pairSingle, region: "A-single"), q != UnsafeMutableRawPointer(bitPattern: 0) {
                        let qa = Int(bitPattern: q)
                        let qGuest = qa + pairSingle > guestLo && qa < guestHi
                        if qa >= goodLow && !qGuest && !overlapsExeWindow(vm_address_t(qa), vm_address_t(pairSingle)) {
                            if let old = rxPtrOpt {
                                let dkr = releasePoolMapping(vm_address_t(bitPattern: old), vm_size_t(poolSize))
                                if taggedPool && dkr != KERN_SUCCESS {
                                    _ = releasePoolMapping(vm_address_t(bitPattern: q), vm_size_t(pairSingle))
                                    return nil
                                }
                            }
                            rxPtrOpt = q
                            poolSize = pairSingle
                            replaced = true
                        } else {
                            let dkr = releasePoolMapping(vm_address_t(qa), vm_size_t(pairSingle))
                            LogStore.shared.log(String(format: "BAD POOL placement 0x%lx for the %luMB fallback — released (kr=%d)",
                                                       qa, pairSingle >> 20, dkr), level: .error)
                        }
                    } else {
                        LogStore.shared.log("Debugger failed to allocate RX memory (pool-pair fallback, \(pairSingle >> 20)MB)", level: .error)
                    }
                    if replaced {
                        LogStore.shared.log("[pool-split] ml1036 pair fallback: the pool is \(poolSize >> 20)MB in one region, "
                            + "as without pool-pair")
                    } else if rxPtrOpt != nil {
                        LogStore.shared.log("[pool-split] ml1036 pair fallback failed: keeping region A alone (\(poolSize >> 20)MB)",
                                            level: .error)
                    } else {
                        LogStore.shared.log("[pool-split] ml1036 pair fallback failed: no pool region", level: .error)
                    }
                }
            }
        }
        if taggedPool && poolFailure != nil { return nil }
        guard let rxPtr = rxPtrOpt else {
            // madeira-bcd ios18-jit (2026-10-18): every way out here refuses the launch and leaves
            // BCD up with the reason (ContentView shows it). The old BAD POOL path called exit(0)
            // 10 s later, far from the tap that caused it, so it read as a random crash, and it
            // was also where an unanswered request ended while CS_DEBUGGED stood in for "attached".
            if noDebugger {
                poolFailure = "BCD couldn't map its JIT memory. Quit BCD (swipe it away in the app switcher), open it "
                    + "again, and start the game first."
                LogStore.shared.log("[jit-pool] the pool could not be built without a debugger (see the [jit-nodebug] and "
                    + "BAD POOL lines above): the game is not started", level: .error)
                return nil
            }
            if requestUnanswered && !isDebuggerTraced() {
                // Nothing answered the BRK: there is no pool and no placement to
                // re-roll, so the app stays up and says what to do.
                poolFailure = poolNoDebuggerMessage
                // Round 630 (agent G3 S1): a debugger WAS attached at the request and went away without answering it.
                if debuggerAttached, let age = attachAgeAtRequest {
                    poolFailure = poolStaleDebuggerMessage(ageSeconds: age.seconds)
                    LogStore.shared.log("[jit-debugger] unanswered: traced at the request=1, traced now=0, attach age=\(age.seconds)s "
                                        + "source=\(age.source)", level: .error)
                }
                LogStore.shared.log("[jit-debugger] the pool request was not answered: no debugger is attached. "
                    + "Enable JIT with BCD's Enable JIT button, so that StikDebug attaches with BCD's "
                    + "script and stays attached until the game starts.", level: .error)
                return nil
            }
            poolFailure = requestUnanswered
                ? "The debugger couldn't reserve the JIT memory. Quit BCD (swipe it away in the app switcher), open it again, enable JIT, and give it another try."
                : "The JIT memory ended up at an address BCD can't work with. Quit BCD (swipe it away in the app switcher), open it again, enable JIT, and give it another try."
            LogStore.shared.log("BAD POOL: no valid placement after retries. The game is not started; BCD stays open "
                + "(quit it and open it again for another try).", level: .error)
            return nil
        }
        let rxAddr = Int(bitPattern: rxPtr)
        LogStore.shared.log("RX pool at \(String(format: "%p", rxAddr))")

        // Create RW mapping via vm_remap
        var rwAddr: vm_address_t = 0
        var curProt: vm_prot_t = 0
        var maxProt: vm_prot_t = 0

        // task #35: place the RW alias BELOW the 64GB carveout floor.
        // With VM_FLAGS_ANYWHERE the kernel picks the first free address above
        // the GPU carveout [64G,448G) — which is 0x7000000000 exactly. That is
        // the base of a 16GB jumbo slot, so this 896MB data-only mapping was
        // sterilizing a whole slot that CEF's PartitionAlloc needs. The top
        // window [448G,512G) holds only four such slots and CEF wants at least
        // four pools, so we cannot afford to spend one on ourselves.
        // Data-only (never executed — exec always goes through the RX alias),
        // so placement is unconstrained; fall back to ANYWHERE if all candidates
        // are taken, which restores the previous behaviour exactly.
        // ml91: six hand-picked candidates (8/12/16/24/32/48G) ALL failed —
        // sub-64G is far more crowded than assumed. Sweep the whole region on a
        // 1GB stride instead of guessing. Each failed vm_remap(FIXED) is cheap,
        // so ~58 probes at startup costs nothing and finds any real hole.
        // ml92 measured the real map: there is NO sub-64G space at all. The only
        // "free" region down there (0..0x102454000) is __PAGEZERO, and 4G-64G is
        // fully reserved (malloc xzone) — 58 probes on a 1GB stride found nothing.
        // Usable VA is exactly one ~63GB window, 0x7038000000..0x7fffdf0000.
        //
        // That window holds four 16GB-aligned slots (448/464/480/496G) and CEF's
        // PartitionAlloc wants one pool per slot. Landing here at 0x7000000000
        // spends the 448G slot on an 896MB mapping. Slot 496G is ALREADY ruined
        // by Wine furniture (PE images at ~0x7e874c0000 = 505.8G), so parking at
        // the very top costs nothing that isn't already lost and hands 448G back
        // to PartitionAlloc intact.
        // ml91/ml92/ml93: relocating this alias was tried and REVERTED. The map
        // says usable VA is a single ~63GB window (0x7038000000..0x7fffdf0000);
        // sub-64G is __PAGEZERO plus a fully-reserved 4G-64G band, so 58 probes
        // on a 1GB stride found nothing (ml92). Parking at the top of space
        // instead (0x7fc8000000) DID place, but Wine allocates its furniture
        // top-down — the TEB landed 1.25MB below us at 0x7fc7ec0000, pool copies
        // came out zero-filled, and libarm64ecfex died on 8 exec faults before
        // CEF was even reached (ml93). There is nowhere to put an 896MB mapping
        // that does not cost either a 16GB PartitionAlloc slot or Wine's own
        // furniture. The kernel pick (0x7000000000, base of the window) is the
        // least harmful: it spends the 448G slot but leaves the top — where Wine
        // clusters — alone.
        // ml96 census: CEF needs THREE 16GB pools (48GB), not the 144GB a naive
        // sum suggested — #3/#4/#5 are one pool re-rolling its hint, and the two
        // 32GB requests are that same pool over-reserving for 16GB ALIGNMENT.
        // 48GB fits in the 63GB window, so the third pool fails only because no
        // 16GB-ALIGNED slot is left: 464G and 480G are taken, 496G is broken by
        // Wine furniture, and 448G is spent on this 896MB alias.
        //
        // Freeing 448G should let pool 3 land. ml93 tried that and failed by
        // parking at 0x7fc8000000 — the extreme top, exactly where Wine
        // allocates its furniture top-down (the TEB landed 1.25MB below us and
        // pool copies came back zeroed). The map says 0x7c00000000..0x7e874c0000
        // is free, so take the BOTTOM of the already-broken 496G slot instead
        // and leave the top for Wine.
        // DO NOT relocate this alias without new evidence. Three placements were
        // measured against the default kernel pick (0x7000000000, which the
        // kernel picks because it is the first free address above the GPU
        // carveout):
        //   0x7000000000 (default)  ml94=8, ml96=1  exec faults, reaches libcef
        //   0x7fc8000000 (top)      ml93=8          exec faults, dies before CEF
        //   0x7c00000000 (496G)     ml97=16, ml98=16 exec faults, dies before CEF
        // Same fault class in every case (pool page loses content/exec, on a
        // recycled range) — relocation makes an EXISTING intermittent bug worse
        // rather than introducing a new one. Two mechanisms were proposed and
        // BOTH disproven: Wine furniture collision (ml93) and the reclaim-recover
        // band claiming the alias (ml97; the band exclusion landed in
        // signal_arm64_ios.c and did NOT change the count). Whatever couples the
        // alias base to pool stability is still unidentified.
        //
        // Cost of staying here: the alias occupies the base of the 448G slot, so
        // PartitionAlloc gets only two of the three 16GB-aligned pools it needs
        // (see the ml96 [jumbo#N] census). Freeing that slot is worth doing —
        // but by moving WINE's furniture out of 496G, not by moving this.
        // ml977: RESERVE the x64 executable window, then let the kernel place RW.
        //
        // Every x64 Windows executable defaults to ImageBase 0x140000000, and an
        // image with no relocation directory MUST have it. RDR2.exe is exactly
        // that (ImageBase 0x140000000, BASERELOC rva=0 size=0, DYNAMIC_BASE
        // clear). In rdr40/rdr41 the kernel placed this RW alias adjacent to the
        // RX pool -- RX=0x119eb0000, RW=RX+512MB -- so the alias covered
        // 0x140000000, the loader's no-clobber fixed map failed, the exe was
        // placed elsewhere WITHOUT relocations, and its TLS AddressOfCallBacks
        // stayed 0x1432ba978: an address inside this alias. call_tls_callbacks
        // then read its callback list out of pool backing memory.
        //
        // ml976 tried a list of FIXED candidates (0x150000000 upward) and every
        // one returned KERN_NO_SPACE (=3): those ranges are occupied, so a
        // non-overwriting remap correctly refused. ml976 then returned nil,
        // which aborted pool allocation and stopped Wine from starting at all --
        // "JIT pool allocation FAILED". A placement experiment must never brick
        // the launch; that was the bug, not the refusal.
        //
        // So invert it: RESERVE [0x140000000, +256MB) up front, then ask for RW
        // with VM_FLAGS_ANYWHERE exactly as before. The kernel cannot choose a
        // range that overlaps a mapping we already hold, so adjacency is ruled
        // out without naming any address ourselves, and the reservation also
        // stops unrelated allocations and earlier relocatable images from taking
        // the window first. rwAddr is seeded with 0x150000000 as a floor hint so
        // the search starts just above the window rather than jumping far away
        // (a large alias offset is legal -- FEX derives DualMap::WriteOffset from
        // the real RW-RX distance -- but a near placement stays closest to the
        // measured-good configuration).
        //
        // Failure is never fatal here: if the window cannot be reserved we log it
        // and continue with the kernel's choice, which is the pre-ml976 behaviour.
        // MADEIRA_NO_EXE_WINDOW=1 skips the reservation entirely.
        // ml1034: the reservation and the RX overlap rejection both happen before
        // the pool is allocated now (see above). This is a post-hoc assertion: if
        // it fires, the debugger handed back a range covering a window we held,
        // which should be impossible.
        let rxAddrV = vm_address_t(bitPattern: rxPtr)
        if overlapsExeWindow(rxAddrV, vm_address_t(poolSize)) {
            LogStore.shared.log("ml1034: RX pool STILL overlaps the executable window despite reserving "
                + "it first (windowHeld=\(windowHeld)) — a non-relocatable main image will be displaced",
                level: .error)
        }

        // madeira-bcd POOL-LOW: `pool-low = 1` in the game's own file or in bcd.cfg.
        // Off by default; nothing below runs without it.
        //
        // Every GTA V log has a 416-476MB free run BELOW the executable window (the
        // ml1036 census above), while the pool above it ran its head dry (build 374,
        // 2026-10-04 09:25: 557 of 560MB below the hole, 112MB of the pool spent on
        // FEX code buffers). That run cannot join the pool's span -- the window would
        // then lie inside [RX, RX+size), which ntdll and FEX treat as pool memory --
        // so it becomes a third debugger region, region C, outside the span, with its
        // RW alias at the pool's RX->RW distance (one reservation for C and the pool,
        // mapLowAlias). ntdll carves FEX's code buffers from C first
        // (WINE_IOS_JIT_TAIL_REGION) and the whole pool span is left to the PE image
        // copies. `pool-low-margin` MB (128 by default) of the run stay free for the
        // children's relocatable main exes. Costs C's size in footprint, like region B.
        poolLow = nil
        let lowValue = (MadeiraConfig.gameValue("pool-low") ?? MadeiraConfig.get("pool-low") ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()

        if ["1", "on", "true", "yes"].contains(lowValue) {
            lowRegion = takeLowRegion(poolRx: rxAddrV, exeWindow: (exeWinBase, exeWinSize), pageFit: pageFit)
        }
        if taggedPool && poolFailure != nil { return nil }
        // Region C is taken and its alias failed: give it back, the pool works as without it.
        func dropLowRegion(_ why: String) {
            guard let low = lowRegion else { return }
            let dkr = releasePoolMapping(low.base, vm_size_t(low.size))
            LogStore.shared.log("[pool-low] \(why) -- region C released (kr=\(dkr)); code buffers stay in the pool",
                                level: .error)
            if !taggedPool || dkr == KERN_SUCCESS { lowRegion = nil }
        }
        // The pool and C are mapped: say so and keep C for ContentView.
        func lowReady(_ rwBase: vm_address_t, _ low: (base: vm_address_t, size: vm_address_t), _ rw: vm_address_t) {
            let exemptC = poolExemption(UnsafeMutableRawPointer(bitPattern: rwBase)!, Int(low.size),
                                                       "pool-RW-alias-low")
            LogStore.shared.log(String(format: "[pool-low] region C RX [0x%lx,0x%lx) %luMB, RW [0x%lx,0x%lx) at the pool's "
                + "distance 0x%lx (one RW reservation from 0x%lx); FEX code buffers come from C first, the pool span is "
                + "left to the image copies (no-footprint %@)",
                Int(low.base), Int(low.base + low.size), Int(low.size >> 20), Int(rwBase), Int(rwBase + low.size),
                Int(rw) - Int(rxAddrV), Int(rwBase), taggedPool ? "not requested; normally charged" : (exemptC ? "applied" : "REFUSED")),
                level: exemptC ? .success : .error)
            StikJITHelper.poolLow = (rx: Int(low.base), size: Int(low.size))
        }

        // madeira-bcd SPLIT POOL: `pool-split = 1` in the game's own file or in
        // bcd.cfg. Off by default; nothing below runs without it.
        //
        // Executable memory can only come from the debugger and can only live in
        // the low band under the dyld shared region (0x180000000): everything from
        // there to 0x7000000000 is the shared region, the kernel's reserved range
        // and the GPU carveout, and [0x7000000000, 0x8000000000) is the guest
        // window. Above the 128MB executable window that band holds
        // [0x148000000, 0x180000000) = 896MB, but iOS puts the main thread's stack
        // in it, so the largest run is 560-631MB (2026-10-02: GTA V Enhanced
        // 624/608/592MB, God of War 560MB) and the census above shrinks the pool
        // to it. GTA's Social Club then cannot get the 240MB copy of libcef.dll.
        // The run above the stack (258-325MB in the same logs) is taken here as a
        // second debugger region and both are aliased as ONE pool span with one
        // RX->RW distance, so ntdll and FEX keep a single [RX, RX+size) range;
        // WINE_IOS_JIT_HOLE tells ntdll never to hand out the part in between.
        // Costs the second region's size in footprint (debugger-blessed pages are
        // dirty from birth) -- the total stays within the requested pool size.
        // (splitValue is read before the hole census, which uses it for pool-pair.)
        poolHole = nil
        poolHole2 = nil
        if ["1", "on", "true", "yes"].contains(splitValue) {
            if poolSize >= requestedPoolSize {
                LogStore.shared.log("[pool-split] the pool got its full \(poolSize >> 20)MB in one region — no split needed")
            } else if let second = pairSecond ?? takeSecondRegion(above: rxAddrV + vm_address_t(poolSize), want: requestedPoolSize - poolSize, pageFit: pageFit,
                                                                  exeWindow: (exeWinBase, exeWinSize)) {
                taggedSecond = second
                if taggedPool && poolFailure != nil { return nil }
                if pageFit {
                    LogStore.shared.log("[pool-split] page-fit A=\(poolSize >> 10)KB B=\(second.size >> 10)KB usable=\((vm_address_t(poolSize) + second.size + (poolMid?.size ?? 0)) >> 10)KB budget=\(requestedPoolSize >> 10)KB; native mappings retained")
                }
                // madeira-bcd pool-low: C, A (pool-mid: M) and B in one RW reservation (C first)
                if let low = lowRegion {
                    var lowRegions: [(rx: vm_address_t, size: vm_address_t)] = [(rx: low.base, size: low.size),
                                                                                (rx: rxAddrV, size: vm_address_t(poolSize))]
                    if let mid = poolMid { lowRegions.append((rx: mid.base, size: mid.size)) }
                    lowRegions.append((rx: second.base, size: second.size))
                    if let rwLow = mapLowAlias(lowRegions) {
                        taggedAlias = (rwLow, vm_size_t(second.base + second.size - low.base))
                        let span = Int(second.base + second.size - rxAddrV)
                        let holeEnd = Int(second.base - rxAddrV)
                        let rw = rwLow + (rxAddrV - low.base)
                        let rwPtr = UnsafeMutableRawPointer(bitPattern: rw)!
                        LogStore.shared.log("ml977: RX=[\(String(format: "%p", Int(rxAddrV))),\(String(format: "%p", Int(rxAddrV) + span))) "
                            + "RW=[\(String(format: "%p", Int(rw))),\(String(format: "%p", Int(rw) + span))) "
                            + "offset=0x\(String(Int(rw) - Int(rxAddrV), radix: 16)) windowHeld=\(windowHeld) rwOverlap=false",
                            level: .success)
                        guard prepareTaggedPool(lowRegions, aliasBase: rwLow) else { return nil }
                        let exemptA = poolExemption(rwPtr, poolSize, "pool-RW-alias")
                        let exemptB = poolExemption(rwPtr + holeEnd, Int(second.size), "pool-RW-alias-2")
                        let exemptM = poolMid.map { poolExemption(rwPtr + Int($0.base - rxAddrV), Int($0.size), "pool-RW-alias-mid") } ?? true
                        LogStore.shared.log(taggedPool ? "[pool-tagged] normally charged; no exemption requested" : "[no-footprint] pool applied=\(exemptA && exemptB && exemptM)", level: exemptA && exemptB && exemptM ? .success : .error)
                        splitHoles(aSize: poolSize, bOff: holeEnd, rxBase: rxAddrV)
                        if poolMid == nil {
                        LogStore.shared.log(String(format: "[pool-split] JIT pool = RX [0x%lx,0x%lx) %luMB + [0x%lx,0x%lx) %luMB as one "
                            + "%luMB span; pool offsets [0x%lx,0x%lx) (%luMB, the main thread's stack) are never handed out",
                            Int(rxAddrV), Int(rxAddrV) + poolSize, poolSize >> 20,
                            Int(second.base), Int(second.base + second.size), Int(second.size >> 20),
                            (poolSize + Int(second.size)) >> 20, poolSize, holeEnd, (holeEnd - poolSize) >> 20),
                            level: .success)
                        } else {
                            LogStore.shared.log(midLayoutText(rxA: rxAddrV, sizeA: poolSize, second: second), level: .success)
                        }
                        lowReady(rwLow, low, rw)
                        LogStore.shared.log(poolReadyText, level: .success)
                        poolTaken = true
                        poolWithoutDebugger = noDebugger
                        guard taggedPool || floorAliasChecked(floorOff, rx: rxPtr, rw: rwPtr, size: span) else { return nil }   // madeira-bcd pool-floor
                        taggedPublished = true
                        return (rx: rxPtr, rw: rwPtr, size: span)
                    }
                    if taggedPool && poolFailure != nil { return nil }
                    dropLowRegion("no RW alias for the split pool with region C")
                    if taggedPool && poolFailure != nil { return nil }
                }
                // pool-mid: A, M and B in one RW reservation; without M (or if that
                // mapping fails, M then given back) the two-region alias as before
                var rwSplit: vm_address_t? = nil
                if let mid = poolMid {
                    rwSplit = mapLowAlias([(rx: rxAddrV, size: vm_address_t(poolSize)), (rx: mid.base, size: mid.size),
                                           (rx: second.base, size: second.size)], tag: "[pool-mid]")
                    if taggedPool && poolFailure != nil { return nil }
                    if rwSplit == nil {
                        let dkr = releasePoolMapping(mid.base, vm_size_t(mid.size))
                        if taggedPool && dkr != KERN_SUCCESS { return nil }
                        poolMid = nil
                        LogStore.shared.log("[pool-split] pool-mid: no RW alias for three regions — third region released (kr=\(dkr))",
                                            level: .error)
                    }
                }
                if rwSplit == nil {
                    rwSplit = mapSplitAlias(rxA: rxAddrV, sizeA: vm_address_t(poolSize), rxB: second.base, sizeB: second.size)
                }
                if taggedPool && poolFailure != nil { return nil }
                if let rw = rwSplit {
                    taggedAlias = (rw, vm_size_t(second.base + second.size - rxAddrV))
                    let span = Int(second.base + second.size - rxAddrV)
                    let holeEnd = Int(second.base - rxAddrV)
                    let rwPtr = UnsafeMutableRawPointer(bitPattern: rw)!
                    LogStore.shared.log("ml977: RX=[\(String(format: "%p", Int(rxAddrV))),\(String(format: "%p", Int(rxAddrV) + span))) "
                        + "RW=[\(String(format: "%p", Int(rw))),\(String(format: "%p", Int(rw) + span))) "
                        + "offset=0x\(String(Int(rw) - Int(rxAddrV), radix: 16)) windowHeld=\(windowHeld) rwOverlap=false",
                        level: .success)
                    // one exemption request per region: they are separate VM objects
                    var acceptedRegions: [(rx: vm_address_t, size: vm_address_t)] = [(rxAddrV, vm_address_t(poolSize))]
                    if let mid = poolMid { acceptedRegions.append((mid.base, mid.size)) }
                    acceptedRegions.append((second.base, second.size))
                    guard prepareTaggedPool(acceptedRegions, aliasBase: rw) else { return nil }
                    let exemptA = poolExemption(rwPtr, poolSize, "pool-RW-alias")
                    let exemptB = poolExemption(rwPtr + holeEnd, Int(second.size), "pool-RW-alias-2")
                    let exemptM = poolMid.map { poolExemption(rwPtr + Int($0.base - rxAddrV), Int($0.size), "pool-RW-alias-mid") } ?? true
                    LogStore.shared.log(taggedPool ? "[pool-tagged] normally charged; no exemption requested" : "[no-footprint] pool applied=\(exemptA && exemptB && exemptM)", level: exemptA && exemptB && exemptM ? .success : .error)
                    splitHoles(aSize: poolSize, bOff: holeEnd, rxBase: rxAddrV)
                    if poolMid == nil {
                    LogStore.shared.log(String(format: "[pool-split] JIT pool = RX [0x%lx,0x%lx) %luMB + [0x%lx,0x%lx) %luMB as one "
                        + "%luMB span; pool offsets [0x%lx,0x%lx) (%luMB, the main thread's stack) are never handed out",
                        Int(rxAddrV), Int(rxAddrV) + poolSize, poolSize >> 20,
                        Int(second.base), Int(second.base + second.size), Int(second.size >> 20),
                        (poolSize + Int(second.size)) >> 20, poolSize, holeEnd, (holeEnd - poolSize) >> 20),
                        level: .success)
                    } else {
                        LogStore.shared.log(midLayoutText(rxA: rxAddrV, sizeA: poolSize, second: second), level: .success)
                    }
                    LogStore.shared.log(poolReadyText, level: .success)
                    poolTaken = true
                    poolWithoutDebugger = noDebugger
                    guard taggedPool || floorAliasChecked(floorOff, rx: rxPtr, rw: rwPtr, size: span) else { return nil }   // madeira-bcd pool-floor
                    taggedPublished = true
                    return (rx: rxPtr, rw: rwPtr, size: span)
                }
                let dkr = releasePoolMapping(second.base, vm_size_t(second.size))
                if taggedPool && dkr != KERN_SUCCESS { return nil }
                taggedSecond = nil
                LogStore.shared.log("[pool-split] no RW alias for the split pool — second region released (kr=\(dkr)); "
                    + "the pool stays \(poolSize >> 20)MB in one region", level: .error)
                if let mid = poolMid {   // pool-mid: the third region goes with it
                    let dkr = releasePoolMapping(mid.base, vm_size_t(mid.size))
                    if taggedPool && dkr != KERN_SUCCESS { return nil }
                    poolMid = nil
                }
            }
        }

        // madeira-bcd pool-low: C and the one-region pool in one RW reservation (C first)
        if let low = lowRegion {
            if let rwLow = mapLowAlias([(rx: low.base, size: low.size), (rx: rxAddrV, size: vm_address_t(poolSize))]) {
                taggedAlias = (rwLow, vm_size_t(rxAddrV + vm_address_t(poolSize) - low.base))
                let rw = rwLow + (rxAddrV - low.base)
                let rwPtr = UnsafeMutableRawPointer(bitPattern: rw)!
                LogStore.shared.log("ml977: RX=[\(String(format: "%p", Int(rxAddrV))),\(String(format: "%p", Int(rxAddrV) + poolSize))) "
                    + "RW=[\(String(format: "%p", Int(rw))),\(String(format: "%p", Int(rw) + poolSize))) "
                    + "offset=0x\(String(Int(rw) - Int(rxAddrV), radix: 16)) windowHeld=\(windowHeld) rwOverlap=false",
                    level: .success)
                guard prepareTaggedPool([(low.base, low.size), (rxAddrV, vm_address_t(poolSize))], aliasBase: rwLow) else { return nil }
                let exempt = poolExemption(rwPtr, poolSize, "pool-RW-alias")
                LogStore.shared.log(taggedPool ? "[pool-tagged] normally charged; no exemption requested" : "[no-footprint] pool applied=\(exempt)", level: exempt ? .success : .error)
                lowReady(rwLow, low, rw)
                LogStore.shared.log(poolReadyText, level: .success)
                poolTaken = true
                poolWithoutDebugger = noDebugger
                guard taggedPool || floorAliasChecked(floorOff, rx: rxPtr, rw: rwPtr, size: poolSize) else { return nil }   // madeira-bcd pool-floor
                taggedPublished = true
                return (rx: rxPtr, rw: rwPtr, size: poolSize)
            }
            if taggedPool && poolFailure != nil { return nil }
            dropLowRegion("no RW alias for the pool with region C")
            if taggedPool && poolFailure != nil { return nil }
        }
        // ml1037: the hint used to be 0x150000000 ("just above the window"), and
        // the alias duly took the 500MB hole there -- the very hole the RX pool
        // now needs. The alias has no placement requirement of its own (FEX
        // derives WriteOffset from the real distance), so send it high, where it
        // lived in every run before ml977, and keep the scarce low gap for RX.
        rwAddr = rwAliasHint()   // 0x7000000000, or 0x7900000000 for Social Club layout 2
        // Layout 2 maps the alias FIXED: an ANYWHERE hint at 0x7900000000 is not
        // honoured (build 338, 2026-10-02 19:33: it landed at 0x7100000000).
        let rwFixed = rwAddr == scLayout2Alias
        // madeira-bcd ios18-jit: remapRW is this vm_remap for a debugger's region (copy = false,
        // VM_INHERIT_NONE); a debugger-less region maps its memory entry a second time instead.
        var kr1 = remapRW(&rwAddr, vm_size_t(poolSize), rwFixed ? 0 /* VM_FLAGS_FIXED */ : VM_FLAGS_ANYWHERE,
                          rx: vm_address_t(bitPattern: rxPtr), &curProt, &maxProt)
        if rwFixed && kr1 != KERN_SUCCESS {
            rwAliasDrop(kr1)
            rwAddr = 0x7000000000
            kr1 = remapRW(&rwAddr, vm_size_t(poolSize), VM_FLAGS_ANYWHERE, rx: vm_address_t(bitPattern: rxPtr),
                          &curProt, &maxProt)
        } else if kr1 == KERN_SUCCESS && !rwAliasKeep(rwAddr) {
            let dkr = releasePoolMapping(rwAddr, vm_size_t(poolSize))
            if taggedPool && dkr != KERN_SUCCESS { return nil }
            rwAddr = 0x7000000000
            kr1 = remapRW(&rwAddr, vm_size_t(poolSize), VM_FLAGS_ANYWHERE, rx: vm_address_t(bitPattern: rxPtr),
                          &curProt, &maxProt)
        }

        // A process without the extended-virtual-addressing entitlement has a map
        // that ends at 0xfc0000000 (63 GB). The 0x7000000000 hint is past its end,
        // and an ANYWHERE search that starts past the end of the map does not
        // wrap: every alias failed with KERN_NO_SPACE although ~50 GB was free.
        // Upstream (ba3ab26) then retries once with no hint. The kernel's choice
        // is the LOWEST hole that fits: with a pool small enough for the hole
        // below the executable window, ml1040's plug there is released just
        // before this remap, so a hint-less alias would take [0x11e800000,..),
        // where Wine later maps sub-floor x64 images. So ask just above the RX
        // pool first (0x300000000 on the device's 2026-10-02 census), and only
        // then take the kernel's choice. On a 512 GB map the first request
        // (above: the high hint, or layout 2's fixed alias) succeeds as before.
        // Places the JIT pool's RW alias lower when the 0x7000000000 hint is past the end of the address map (63 GB maps): just above the RX pool, then where the kernel chooses; 0 fails at the hint as before.
        let aliasRetry = MadeiraConfig.flag("MADEIRA_RW_ALIAS_RETRY")
        if kr1 == KERN_NO_SPACE && aliasRetry {
            for hint in [rxAddrV + vm_address_t(poolSize), 0] {
                rwAddr = hint
                kr1 = remapRW(&rwAddr, vm_size_t(poolSize), VM_FLAGS_ANYWHERE, rx: vm_address_t(bitPattern: rxPtr),
                              &curProt, &maxProt)
                LogStore.shared.log(String(format: "[rw-alias] high hint out of reach; %@ kr=%d RW=0x%lx",
                                           hint == 0 ? "kernel placement" : String(format: "above the RX pool (hint 0x%lx)", Int(hint)),
                                           kr1, Int(rwAddr)), level: kr1 == KERN_SUCCESS ? .info : .error)
                if kr1 != KERN_NO_SPACE { break }
            }
        }

        guard kr1 == KERN_SUCCESS else {
            LogStore.shared.log("vm_remap failed: \(kr1)", level: .error)
            poolFailure = "Mapping the JIT memory failed (vm_remap error \(kr1)). Quit and reopen BCD to try again. "
                + "If the problem comes back, please share the diagnostic log."
            return nil
        }

        let rwOverlaps = overlapsExeWindow(rwAddr, vm_address_t(poolSize))
        LogStore.shared.log("ml977: RX=[\(String(format:"%p",Int(rxAddrV))),"
            + "\(String(format:"%p",Int(rxAddrV + vm_address_t(poolSize))))) "
            + "RW=[\(String(format:"%p",Int(rwAddr))),"
            + "\(String(format:"%p",Int(rwAddr + vm_address_t(poolSize))))) "
            + "offset=0x\(String(Int(rwAddr) - Int(rxAddrV), radix: 16)) "
            + "windowHeld=\(windowHeld) rwOverlap=\(rwOverlaps)",
            level: rwOverlaps ? .error : .success)

        taggedAlias = (rwAddr, vm_size_t(poolSize))
        // Set RW protection
        let kr2 = vm_protect(mach_task_self_, rwAddr, vm_size_t(poolSize), 0, VM_PROT_READ | VM_PROT_WRITE)
        guard kr2 == KERN_SUCCESS else {
            LogStore.shared.log("vm_protect(RW) failed: \(kr2)", level: .error)
            if !taggedPool { _ = releasePoolMapping(rwAddr, vm_size_t(poolSize)) }
            poolFailure = "The JIT memory couldn't be made writable (vm_protect error \(kr2)). Quit and reopen BCD to try again. "
                + "If the problem comes back, please share the diagnostic log."
            return nil
        }

        let rwPtr = UnsafeMutableRawPointer(bitPattern: rwAddr)!
        LogStore.shared.log("RW mapping at \(String(format: "%p", Int(bitPattern: rwPtr)))")

        // ml358: the pool has NEVER been jetsam-exempt. jit_region_create()
        // applies NO_FOOTPRINT, but this path takes its RX pages from the
        // debugger and vm_remaps the RW alias, so every written pool page has
        // counted against phys_footprint in full — which is what killed ml357
        // ("Terminated due to memory issue" with 848MB of pool written). Apply
        // the ledger exemption to the shared object now that both aliases
        // exist; the helper logs footprint either side, so the next log says
        // whether the kernel honoured it. Non-fatal if refused.
        // ml360: the entry must be made over the RW ALIAS, not the RX view —
        // ml360's run showed mach_make_memory_entry_64(READ|WRITE) over the
        // debugger's RX pages fails with KERN_PROTECTION_FAILURE. Same vm
        // object either way; the RW alias actually permits the access.
        guard prepareTaggedPool([(rxAddrV, vm_address_t(poolSize))], aliasBase: rwAddr) else { return nil }
        let exempt = poolExemption(rwPtr, poolSize, "pool-RW-alias")
        // ml359: log the verdict through LogStore.log (which appends to the
        // file) — the ml358 run lost it because the jit_log callback only fed
        // the UI view. Detail (kr / footprint delta) is in the jit_log lines.
        LogStore.shared.log(taggedPool ? "[pool-tagged] normally charged; no exemption requested" : "[no-footprint] pool applied=\(exempt)", level: exempt ? .success : .error)

        LogStore.shared.log(poolReadyText, level: .success)
        poolTaken = true
        poolWithoutDebugger = noDebugger

        guard taggedPool || floorAliasChecked(floorOff, rx: rxPtr, rw: rwPtr, size: poolSize) else { return nil }   // madeira-bcd pool-floor
        taggedPublished = true
        return (rx: rxPtr, rw: rwPtr, size: poolSize)
    }

    /// madeira-bcd pool-floor (P1.3; Modified by BCD (thebcd69), 2026-10-18): with pool-floor = 0 the pool
    /// may sit under 0x119000000, where FEX's dispatcher once broke ("mode A"). That holds only while FEX
    /// writes its code through the RW alias, so a word written through RW must read back through RX, or the
    /// launch is refused. Without pool-floor = 0 nothing runs.
    private static func floorAliasChecked(_ floorOff: Bool, rx: UnsafeMutableRawPointer, rw: UnsafeMutableRawPointer,
                                          size: Int) -> Bool {
        guard !taggedPool || poolFailure == nil else { return false }
        guard floorOff || taggedPool else { return true }
        var detail = [CChar](repeating: 0, count: 160)
        let ok = bcd_pool_rw_rx_selftest(rx, rw, UInt(size), &detail, UInt(detail.count)) != 0
        LogStore.shared.log("[pool-floor] RW->RX self-test " + (ok ? "passed: " : "FAILED: ") + String(cString: detail)
            + String(format: " (pool RX 0x%lx, RW 0x%lx)", Int(bitPattern: rx), Int(bitPattern: rw)), level: ok ? .success : .error)
        if !ok {
            if taggedPool { taggedRestartRequired = true }
            poolTaken = false
            poolFailure = taggedPool ? "The tagged JIT memory failed its sharing check. Disable pool-tagged, quit BCD and try again."
                : "BCD's JIT memory failed its check (pool-floor = 0). Remove pool-floor = 0 from this game's "
                    + "settings, then quit BCD (swipe it away in the app switcher) and open it again."
        }
        return ok
    }

    /// Default requests retain the 16MB rounding. The page-fit opt-in never
    /// rounds a request up; A/B stay within their budget and C keeps its margin.
    private static func poolRunSize(available: vm_address_t, wanted: vm_address_t,
                                    pageFit: Bool) -> vm_address_t {
        let granule: vm_address_t = pageFit ? 0x4000 : 16 << 20
        let request: vm_address_t
        if pageFit {
            request = wanted & ~(granule - 1)
        } else {
            guard wanted <= vm_address_t.max - (granule - 1) else { return 0 }
            request = (wanted + granule - 1) & ~(granule - 1)
        }
        return min(available & ~(granule - 1), request)
    }

    /// madeira-bcd (round 624, pool-window-cut): free holes with the executable window cut out; a piece shorter than 64 MB is dropped,
    /// as the census drops such holes. A hole that does not touch the window is returned unchanged.
    static func cutHolesAroundWindow(_ holes: [(base: vm_address_t, size: vm_address_t)],
                                     windowBase: vm_address_t, windowSize: vm_address_t) -> [(base: vm_address_t, size: vm_address_t)] {
        let wLo = windowBase, wHi = windowBase + windowSize
        var out: [(base: vm_address_t, size: vm_address_t)] = []
        for h in holes {
            let lo = h.base, hi = h.base + h.size
            if hi <= wLo || lo >= wHi { out.append(h); continue }
            if wLo > lo && wLo - lo >= 64 << 20 { out.append((base: lo, size: wLo - lo)) }
            if hi > wHi && hi - wHi >= 64 << 20 { out.append((base: wHi, size: hi - wHi)) }
        }
        return out
    }

    /// madeira-bcd split pool: the free runs of at least `minSize` in [lo, hi).
    private static func freeRuns(_ lo: vm_address_t, _ hi: vm_address_t,
                                 minSize: vm_address_t) -> [(base: vm_address_t, size: vm_address_t)] {
        var runs: [(base: vm_address_t, size: vm_address_t)] = []
        var prevEnd = lo
        while prevEnd < hi {
            var addr = prevEnd
            var rsize: vm_size_t = 0
            var info = vm_region_basic_info_data_64_t()
            var cnt = mach_msg_type_number_t(MemoryLayout<vm_region_basic_info_data_64_t>.size / MemoryLayout<Int32>.size)
            var obj: mach_port_t = 0
            let kr = withUnsafeMutablePointer(to: &info) {
                $0.withMemoryRebound(to: Int32.self, capacity: Int(cnt)) {
                    vm_region_64(mach_task_self_, &addr, &rsize, VM_REGION_BASIC_INFO_64, $0, &cnt, &obj)
                }
            }
            let start = kr == KERN_SUCCESS ? min(addr, hi) : hi
            if start > prevEnd && start - prevEnd >= minSize { runs.append((prevEnd, start - prevEnd)) }
            if kr != KERN_SUCCESS || addr >= hi || rsize == 0 { break }
            prevEnd = max(prevEnd, addr + vm_address_t(rsize))
        }
        return runs
    }

    /// madeira-bcd split pool: the pool offsets ntdll never hands out, from region A's
    /// size and region B's offset. One hole [A's end, B); with pool-mid's region M the
    /// part below M becomes poolHole and the part above it poolHole2 (an empty part is
    /// no hole: then the other one is poolHole alone).
    private static func splitHoles(aSize: Int, bOff: Int, rxBase: vm_address_t) {
        poolHole2 = nil
        guard let mid = poolMid else {
            poolHole = bOff > aSize ? (off: aSize, end: bOff) : nil
            return
        }
        let mOff = Int(mid.base - rxBase)
        let mEnd = mOff + Int(mid.size)
        let below: (off: Int, end: Int)? = mOff > aSize ? (off: aSize, end: mOff) : nil
        let above: (off: Int, end: Int)? = bOff > mEnd ? (off: mEnd, end: bOff) : nil
        poolHole = below ?? above
        poolHole2 = below == nil ? nil : above
    }

    /// madeira-bcd pool-mid: the "[pool-split] JIT pool = ..." line for three regions.
    private static func midLayoutText(rxA: vm_address_t, sizeA: Int,
                                      second: (base: vm_address_t, size: vm_address_t)) -> String {
        var text = String(format: "[pool-split] JIT pool = RX [0x%lx,0x%lx) %luMB", Int(rxA), Int(rxA) + sizeA, sizeA >> 20)
        var total = sizeA + Int(second.size)
        if let mid = poolMid {
            text += String(format: " + [0x%lx,0x%lx) %luMB (pool-mid)", Int(mid.base), Int(mid.base + mid.size), Int(mid.size >> 20))
            total += Int(mid.size)
        }
        text += String(format: " + [0x%lx,0x%lx) %luMB as one %luMB span; pool offsets", Int(second.base),
                       Int(second.base + second.size), Int(second.size >> 20), total >> 20)
        if let h = poolHole {
            text += String(format: " [0x%lx,0x%lx) (%luMB, the mapping below the third region)", h.off, h.end, (h.end - h.off) >> 20)
        }
        if let h = poolHole2 {
            text += String(format: " and [0x%lx,0x%lx) (%luMB, the main thread's stack)", h.off, h.end, (h.end - h.off) >> 20)
        }
        return text + " are never handed out"
    }

    /// madeira-bcd split pool: the second debugger region. It is the largest free
    /// run between the first region and the dyld shared region (0x180000000), at
    /// most `want` (rounded up to 16MB by default, down to 16KB with page-fit)
    /// and at least 64MB. The debugger allocates
    /// first-fit, so every lower run that could take it is plugged for the request,
    /// as ml1040 does for the first region. The part between the two regions (the
    /// main thread's stack) gets PROT_NONE placeholders in its free gaps, so
    /// nothing else lands inside the pool's span. Returns nil, holding nothing,
    /// when no run qualifies or the region landed anywhere else.
    private static func takeSecondRegion(above aEnd: vm_address_t, want: Int, pageFit: Bool,
                                         exeWindow: (base: vm_address_t, size: vm_address_t))
        -> (base: vm_address_t, size: vm_address_t)? {
        guard want > 0 else { return nil }
        let ceiling: vm_address_t = 0x180000000           // SHARED_REGION_BASE_ARM64
        let runs = freeRuns(aEnd, ceiling, minSize: 64 << 20)
        let desc = runs.map { String(format: "0x%lx+%luMB", Int($0.base), Int($0.size >> 20)) }.joined(separator: " ")
        guard let best = runs.max(by: { $0.size < $1.size }) else {
            LogStore.shared.log("[pool-split] no free run of 64MB or more between the pool and 0x180000000 — the pool stays "
                + "one region", level: .error)
            return nil
        }
        let size = poolRunSize(available: best.size, wanted: vm_address_t(want), pageFit: pageFit)
        // The part between the regions must never hold the executable window:
        // the fixed-base main image would then sit inside the pool's span.
        let gapHitsWindow = aEnd < exeWindow.base + exeWindow.size && best.base > exeWindow.base
        guard size >= 64 << 20, !gapHitsWindow else {
            LogStore.shared.log("[pool-split] free runs above the pool: \(desc) — "
                + (gapHitsWindow ? "the gap would hold the executable window" : "none fits 64MB")
                + "; the pool stays one region", level: .error)
            return nil
        }
        // madeira-bcd pool-split-retry (OPT-IN; thebcd69/bcd-games#16 by le0-VV, Minecraft Dungeons II, modified 2026-10-24): the debugger
        // allocates first-fit, and the free runs can change while it does (another thread frees a block below). With
        // `pool-split-retry = 1` a second region that lands outside the safe range is released and requested again, up to three times in
        // all, every lower run plugged afresh each time; the other outcomes (no region, a failed release) and the last miss end as
        // before, with the pool in one region. Without the line there is one attempt: the code and the log lines of before.
        let retryText = (MadeiraConfig.gameValue("pool-split-retry") ?? MadeiraConfig.get("pool-split-retry") ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let attempts = ["1", "on", "true", "yes"].contains(retryText) ? 3 : 1
        var placed: UnsafeMutableRawPointer?
        for attempt in 0..<attempts {
            var plugs: [(vm_address_t, vm_size_t)] = []
            for h in freeRuns(0x100000000, best.base, minSize: size) {
                var a = h.base
                if vm_allocate(mach_task_self_, &a, vm_size_t(h.size), 0 /* VM_FLAGS_FIXED */) == KERN_SUCCESS {
                    if a == h.base { plugs.append((a, vm_size_t(h.size))) } else { releasePoolMapping(a, vm_size_t(h.size)) }
                }
            }
            let got = requestRegion(Int(size), region: "B")
            for (a, sz) in plugs { releasePoolMapping(a, sz) }
            if taggedPool && poolFailure != nil {
                if let p = got { _ = releasePoolMapping(vm_address_t(bitPattern: p), vm_size_t(size)) }
                return nil
            }
            guard let p = got, p != UnsafeMutableRawPointer(bitPattern: 0) else {
                LogStore.shared.log("[pool-split] the debugger did not allocate the second region (\(size >> 20)MB) — the pool "
                    + "stays one region", level: .error)
                return nil
            }
            let b = vm_address_t(bitPattern: p)
            if b < aEnd || b + size > ceiling || (aEnd < exeWindow.base + exeWindow.size && b > exeWindow.base) {
                let dkr = releasePoolMapping(b, vm_size_t(size))
                if dkr == KERN_SUCCESS && attempt + 1 < attempts {
                    LogStore.shared.log(String(format: "[pool-split] attempt %d: the second region landed at 0x%lx, not in the run at 0x%lx — "
                        + "released; checking the lower free runs again (pool-split-retry = 1)", attempt + 1, Int(b), Int(best.base)),
                        level: .error)
                    continue
                }
                LogStore.shared.log(String(format: "[pool-split] the second region landed at 0x%lx, not in the run at 0x%lx — "
                    + "released (kr=%d); the pool stays one region", Int(b), Int(best.base), dkr), level: .error)
                return nil
            }
            placed = p
            break
        }
        guard let p = placed else { return nil }
        let b = vm_address_t(bitPattern: p)
        // madeira-bcd pool-mid: the largest free run between the regions, when the
        // budget leaves 64MB for it, as a third debugger region M (see poolHole2).
        // Placed first-fit like B, every lower run that could take it plugged.
        poolMid = nil
        let midText = contiguousOnly ? "0" : (MadeiraConfig.gameValue("pool-mid") ?? MadeiraConfig.get("pool-mid") ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let midBudget = want - Int(size)
        if ["1", "on", "true", "yes"].contains(midText) && midBudget >= 64 << 20,
           let run = freeRuns(aEnd, b, minSize: 64 << 20).max(by: { $0.size < $1.size }) {
            let msize = poolRunSize(available: run.size, wanted: vm_address_t(midBudget), pageFit: pageFit)
            if msize >= 64 << 20 {
                var mplugs: [(vm_address_t, vm_size_t)] = []
                for h in freeRuns(0x100000000, run.base, minSize: msize) {
                    var a = h.base
                    if vm_allocate(mach_task_self_, &a, vm_size_t(h.size), 0 /* VM_FLAGS_FIXED */) == KERN_SUCCESS {
                        if a == h.base { mplugs.append((a, vm_size_t(h.size))) } else { releasePoolMapping(a, vm_size_t(h.size)) }
                    }
                }
                let mgot = requestRegion(Int(msize), region: "B-mid")
                for (a, sz) in mplugs { releasePoolMapping(a, sz) }
                if taggedPool && poolFailure != nil {
                    if let p = mgot { _ = releasePoolMapping(vm_address_t(bitPattern: p), vm_size_t(msize)) }
                    _ = releasePoolMapping(b, vm_size_t(size))
                    return nil
                }
                if let mp = mgot, mp != UnsafeMutableRawPointer(bitPattern: 0) {
                    let m = vm_address_t(bitPattern: mp)
                    if m >= run.base && m + msize <= run.base + run.size {
                        poolMid = (base: m, size: msize)
                        LogStore.shared.log(String(format: "[pool-split] pool-mid: third debugger region 0x%lx+%luMB in the free run "
                            + "0x%lx+%luMB between the regions (pool-mid = 1)",
                            Int(m), Int(msize >> 20), Int(run.base), Int(run.size >> 20)), level: .success)
                    } else {
                        let dkr = releasePoolMapping(m, vm_size_t(msize))
                        LogStore.shared.log(String(format: "[pool-split] pool-mid: the third region landed at 0x%lx, not in the run "
                            + "at 0x%lx — released (kr=%d)", Int(m), Int(run.base), dkr), level: .error)
                    }
                } else {
                    LogStore.shared.log("[pool-split] pool-mid: the debugger did not allocate the third region (\(msize >> 20)MB)",
                                        level: .error)
                }
            }
        }
        // PROT_NONE placeholders over the free gaps between the regions.
        var held = 0
        for g in freeRuns(aEnd, b, minSize: 0x4000) {
            var a = g.base
            if vm_allocate(mach_task_self_, &a, vm_size_t(g.size), 0 /* VM_FLAGS_FIXED */) == KERN_SUCCESS {
                if a == g.base {
                    _ = vm_protect(mach_task_self_, a, vm_size_t(g.size), 1, VM_PROT_NONE)
                    held += Int(g.size)
                } else { releasePoolMapping(a, vm_size_t(g.size)) }
            }
        }
        LogStore.shared.log(String(format: "[pool-split] second debugger region 0x%lx+%luMB (free runs above the pool: %@); "
            + "between the regions: %luKB, %luKB of it free and now held PROT_NONE",
            Int(b), Int(size >> 20), desc, Int(b - aEnd) >> 10, held >> 10))
        return (b, size)
    }

    /// madeira-bcd pool-low: region C, the third debugger region. It is a free run in
    /// [0x119000000, the executable window) less `pool-low-margin` MB (128 by default)
    /// left free at the run's bottom, where Wine maps the children's relocatable main
    /// exes (PlayGTAV.exe 0x122c20000, Launcher.exe 0x129340000, RockstarService.exe
    /// 0x12ac20000 in the GTA V logs), in 16MB steps by default or 16KB with page-fit,
    /// and at least 64MB; it takes the run's TOP, next to the window. A run with a
    /// free run of the margin's size below it keeps no margin of its own: the children
    /// load bottom-up and find that run first (build 437: 134 + 184 MB, Launcher.exe at
    /// the bottom of the 134 MB run; with the margin counted inside each run neither
    /// qualified, the code buffers went to the pool tail and the image copies ran out).
    /// Of the runs, the one that leaves the largest C is taken. The debugger allocates
    /// first-fit, so the margin and every lower run that could take C are plugged for
    /// the request, as takeSecondRegion does. Only when the pool lies above the
    /// window: C must never be inside the pool's span. Returns nil, holding nothing,
    /// when no run qualifies or the region landed anywhere else.
    private static func takeLowRegion(poolRx: vm_address_t,
                                      exeWindow: (base: vm_address_t, size: vm_address_t),
                                      pageFit: Bool)
        -> (base: vm_address_t, size: vm_address_t)? {
        let lowFloor: vm_address_t = 0x119000000            // the pool's own low bound (mode A, see above)
        let marginText = (MadeiraConfig.gameValue("pool-low-margin") ?? MadeiraConfig.get("pool-low-margin") ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let marginMB = max(0, min(Int(marginText) ?? 128, 4096))
        let margin = vm_address_t(marginMB) << 20
        guard poolRx >= exeWindow.base + exeWindow.size else {
            LogStore.shared.log(String(format: "[pool-low] the pool starts at 0x%lx, not above the executable window -- "
                + "no region C (the free run below the window is the pool's own)", Int(poolRx)), level: .error)
            return nil
        }
        let runs = freeRuns(lowFloor, exeWindow.base, minSize: 64 << 20)
        let desc = runs.map { String(format: "0x%lx+%luMB", Int($0.base), Int($0.size >> 20)) }.joined(separator: " ")
        // The margin a run keeps at its bottom: none when a lower run alone holds it.
        let ownMargin = { (r: (base: vm_address_t, size: vm_address_t)) -> vm_address_t in
            runs.contains(where: { $0.base < r.base && $0.size >= margin }) ? 0 : margin
        }
        let fits = runs.map { r -> (run: (base: vm_address_t, size: vm_address_t), keep: vm_address_t, size: vm_address_t) in
            let keep = ownMargin(r)
            let available = r.size > keep ? r.size - keep : 0
            return (r, keep, poolRunSize(available: available, wanted: available, pageFit: pageFit))
        }
        let pick = fits.max(by: { $0.size < $1.size })
        let best = pick?.run
        let size = pick?.size ?? 0
        guard let best = best, size >= 64 << 20 else {
            LogStore.shared.log("[pool-low] free runs below the window: \(desc.isEmpty ? "none of 64MB" : desc) -- none "
                + "leaves 64MB after the \(marginMB)MB margin (pool-low-margin); no region C", level: .error)
            return nil
        }
        let target = best.base + best.size - size        // the run's top; the margin stays at its bottom
        var plugs: [(vm_address_t, vm_size_t)] = []
        var plugRuns = freeRuns(0x100000000, best.base, minSize: size)
        if target > best.base { plugRuns.append((base: best.base, size: target - best.base)) }
        for h in plugRuns {
            var a = h.base
            if vm_allocate(mach_task_self_, &a, vm_size_t(h.size), 0 /* VM_FLAGS_FIXED */) == KERN_SUCCESS {
                if a == h.base { plugs.append((a, vm_size_t(h.size))) } else { releasePoolMapping(a, vm_size_t(h.size)) }
            }
        }
        let got = requestRegion(Int(size), region: "C")
        for (a, sz) in plugs { releasePoolMapping(a, sz) }
        if taggedPool && poolFailure != nil {
            if let p = got { _ = releasePoolMapping(vm_address_t(bitPattern: p), vm_size_t(size)) }
            return nil
        }
        guard let p = got, p != UnsafeMutableRawPointer(bitPattern: 0) else {
            LogStore.shared.log("[pool-low] the debugger did not allocate region C (\(size >> 20)MB) -- code buffers stay "
                + "in the pool", level: .error)
            return nil
        }
        let c = vm_address_t(bitPattern: p)
        if c < lowFloor || c + size > exeWindow.base || c + size > poolRx {
            let dkr = releasePoolMapping(c, vm_size_t(size))
            LogStore.shared.log(String(format: "[pool-low] region C landed at 0x%lx, not below the window in the run at 0x%lx -- "
                + "released (kr=%d); code buffers stay in the pool", Int(c), Int(best.base), dkr), level: .error)
            return nil
        }
        LogStore.shared.log(String(format: "[pool-low] region C 0x%lx+%luMB (free runs below the window: %@; %luMB of the "
            + "run left free for the low images, pool-low-margin = %ld%@)%@",
            Int(c), Int(size >> 20), desc, Int((best.size - size) >> 20), marginMB,
            (pick?.keep == 0 && margin > 0 ? ", held by a lower run" : "") as String,
            c == target ? "" : String(format: " -- not at the run's top 0x%lx, a plug failed", Int(target))))
        if pageFit {
            LogStore.shared.log("[pool-low] page-fit C=\(size >> 10)KB; run remainder=\((best.size - size) >> 10)KB, pool-low-margin=\(margin >> 10)KB")
        }
        return (c, size)
    }

    /// madeira-bcd pool-low: ONE RW reservation from region C's RX base to the pool's
    /// end, each region aliased at its own RX offset in it, so C and the pool share
    /// the pool's RX->RW distance (FEX has one DualMap::WriteOffset for every code
    /// buffer). `regions` ascend by RX address, C first; the parts between them (the
    /// executable window, the main thread's stack) stay reserved PROT_NONE. Placement
    /// as mapSplitAlias: 0x7000000000 ANYWHERE, or FIXED at 0x7900000000 for Social
    /// Club layout 2 (the reservation then starts there; ntdll reads its base from C).
    /// Returns the reservation's base, or nil with nothing left mapped.
    private static func mapLowAlias(_ regions: [(rx: vm_address_t, size: vm_address_t)],
                                    tag: String = "[pool-low]") -> vm_address_t? {
        guard !taggedRestartRequired && (!taggedPool || poolFailure == nil) else { return nil }
        guard let first = regions.first, let last = regions.last, regions.count >= 2 else { return nil }
        let span = last.rx + last.size - first.rx
        var rw: vm_address_t = rwAliasHint()
        let rwFixed = rw == scLayout2Alias
        var kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), rwFixed ? 0 /* VM_FLAGS_FIXED */ : VM_FLAGS_ANYWHERE)
        if rwFixed && kr != KERN_SUCCESS {
            rwAliasDrop(kr)
            rw = 0x7000000000
            kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), VM_FLAGS_ANYWHERE)
        } else if kr == KERN_SUCCESS && !rwAliasKeep(rw) {
            let dkr = releasePoolMapping(rw, vm_size_t(span))
            if taggedPool && dkr != KERN_SUCCESS { return nil }
            rw = 0x7000000000
            kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), VM_FLAGS_ANYWHERE)
        }
        if kr == KERN_NO_SPACE && MadeiraConfig.flag("MADEIRA_RW_ALIAS_RETRY") {
            rw = 0
            kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), VM_FLAGS_ANYWHERE)
        }
        guard kr == KERN_SUCCESS else {
            LogStore.shared.log("\(tag) could not reserve \(span >> 20)MB for the RW alias (kr=\(kr))", level: .error)
            return nil
        }
        var curProt: vm_prot_t = 0
        var maxProt: vm_prot_t = 0
        var failed: String? = nil
        for r in regions {
            let want = rw + (r.rx - first.rx)
            var a = want
            let krMap = remapRW(&a, vm_size_t(r.size), 0 /* VM_FLAGS_FIXED */ | VM_FLAGS_OVERWRITE, rx: r.rx,
                                &curProt, &maxProt)
            let krRW = krMap == KERN_SUCCESS
                ? vm_protect(mach_task_self_, a, vm_size_t(r.size), 0, VM_PROT_READ | VM_PROT_WRITE)
                : krMap
            let coherent = !taggedPool || (krMap == KERN_SUCCESS && krRW == KERN_SUCCESS && a == want &&
                (maxProt & (VM_PROT_READ | VM_PROT_WRITE)) == (VM_PROT_READ | VM_PROT_WRITE))
            if krMap != KERN_SUCCESS || krRW != KERN_SUCCESS || a != want || !coherent {
                failed = String(format: "region 0x%lx+%luMB: remap %d, protect %d, at 0x%lx not 0x%lx",
                                Int(r.rx), Int(r.size >> 20), krMap, krRW, Int(a), Int(want))
                break
            }
        }
        if let why = failed {
            releasePoolMapping(rw, vm_size_t(span))
            LogStore.shared.log(String(format: "%@ RW alias at 0x%lx failed (%@)", tag, Int(rw), why), level: .error)
            return nil
        }
        // the parts between the regions are not pool memory: reserved, never accessible
        for i in 1..<regions.count {
            let gapLo = regions[i - 1].rx + regions[i - 1].size
            if regions[i].rx > gapLo {
                let krHole = vm_protect(mach_task_self_, rw + (gapLo - first.rx), vm_size_t(regions[i].rx - gapLo), 1, VM_PROT_NONE)
                if taggedPool && krHole != KERN_SUCCESS {
                    poolFailure = "BCD couldn't protect a gap in tagged JIT memory. Quit BCD before trying again."
                    _ = releasePoolMapping(rw, vm_size_t(span))
                    return nil
                }
            }
        }
        return rw
    }

    /// madeira-bcd split pool: ONE RW alias for both regions at the same RX->RW
    /// distance, so the pool is a single span for ntdll and FEX. The alias of the
    /// part between them stays reserved and PROT_NONE. Returns the alias base, or
    /// nil with nothing left mapped.
    private static func mapSplitAlias(rxA: vm_address_t, sizeA: vm_address_t,
                                      rxB: vm_address_t, sizeB: vm_address_t) -> vm_address_t? {
        guard !taggedRestartRequired && (!taggedPool || poolFailure == nil) else { return nil }
        let span = rxB + sizeB - rxA
        // ml1037: the alias goes high, where it always lived (0x7000000000);
        // 0x7900000000 for Social Club layout 2 (rwAliasHint).
        var rw: vm_address_t = rwAliasHint()
        // Layout 2: FIXED at 0x7900000000 (an ANYWHERE hint there is not honoured).
        let rwFixed = rw == scLayout2Alias
        var kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), rwFixed ? 0 /* VM_FLAGS_FIXED */ : VM_FLAGS_ANYWHERE)
        if rwFixed && kr != KERN_SUCCESS {
            rwAliasDrop(kr)
            rw = 0x7000000000
            kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), VM_FLAGS_ANYWHERE)
        } else if kr == KERN_SUCCESS && !rwAliasKeep(rw) {
            let dkr = releasePoolMapping(rw, vm_size_t(span))
            if taggedPool && dkr != KERN_SUCCESS { return nil }
            rw = 0x7000000000
            kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), VM_FLAGS_ANYWHERE)
        }
        if kr == KERN_NO_SPACE && MadeiraConfig.flag("MADEIRA_RW_ALIAS_RETRY") {
            rw = 0
            kr = vm_allocate(mach_task_self_, &rw, vm_size_t(span), VM_FLAGS_ANYWHERE)
        }
        guard kr == KERN_SUCCESS else {
            LogStore.shared.log("[pool-split] could not reserve \(span >> 20)MB for the RW alias (kr=\(kr))", level: .error)
            return nil
        }
        var curProt: vm_prot_t = 0
        var maxProt: vm_prot_t = 0
        var a = rw
        let krA = remapRW(&a, vm_size_t(sizeA), 0 /* VM_FLAGS_FIXED */ | VM_FLAGS_OVERWRITE, rx: rxA, &curProt, &maxProt)
        var b = rw + (rxB - rxA)
        let krB = krA == KERN_SUCCESS
            ? remapRW(&b, vm_size_t(sizeB), 0 /* VM_FLAGS_FIXED */ | VM_FLAGS_OVERWRITE, rx: rxB, &curProt, &maxProt)
            : krA
        let krHole = vm_protect(mach_task_self_, rw + sizeA, vm_size_t(rxB - rxA - sizeA), 1, VM_PROT_NONE)
        let krRW = krB == KERN_SUCCESS
            ? max(vm_protect(mach_task_self_, rw, vm_size_t(sizeA), 0, VM_PROT_READ | VM_PROT_WRITE),
                  vm_protect(mach_task_self_, b, vm_size_t(sizeB), 0, VM_PROT_READ | VM_PROT_WRITE))
            : krB
        let coherent = !taggedPool || (krA == KERN_SUCCESS && krB == KERN_SUCCESS && krRW == KERN_SUCCESS &&
            a == rw && b == rw + (rxB - rxA) && krHole == KERN_SUCCESS &&
            (maxProt & (VM_PROT_READ | VM_PROT_WRITE)) == (VM_PROT_READ | VM_PROT_WRITE))
        guard krA == KERN_SUCCESS, krB == KERN_SUCCESS, krRW == KERN_SUCCESS, a == rw, b == rw + (rxB - rxA), coherent else {
            releasePoolMapping(rw, vm_size_t(span))
            LogStore.shared.log(String(format: "[pool-split] RW alias at 0x%lx failed (remap %d/%d, protect %d, hole %d)",
                                       Int(rw), krA, krB, krRW, krHole), level: .error)
            return nil
        }
        return rw
    }

    // MARK: madeira-bcd ios18-jit (2026-10-18): the debugger-less pool's plumbing

    private static var poolReadyText: String {
        noDebugger ? "JIT pool ready (built without a debugger)." : "JIT pool ready (debugger still attached)."
    }

    // Final successful alias topology only. No layout fallback after this point.
    private static func prepareTaggedPool(_ regions: [(rx: vm_address_t, size: vm_address_t)], aliasBase: vm_address_t) -> Bool {
        guard taggedPool else { return true }
        func failed() -> Bool {
            taggedRestartRequired = true
            poolFailure = "Tagged JIT preparation failed. Quit BCD before trying again."
            return false
        }
        guard !taggedRestartRequired, poolFailure == nil, let first = regions.first,
              regions.count <= 4, aliasBase != 0, aliasBase & 0x3fff == 0 else { return failed() }
        var previousEnd = first.rx
        for r in regions {
            guard r.rx != 0, r.rx & 0x3fff == 0, r.size != 0, r.size & 0x3fff == 0,
                  r.size <= vm_address_t(Int.max), r.rx >= previousEnd,
                  r.rx < 0x1000000000, r.size <= 0x1000000000 - r.rx else { return failed() }
            previousEnd = r.rx + r.size
        }
        let span = previousEnd - first.rx
        guard span <= vm_address_t.max - aliasBase,
              aliasBase + span <= first.rx || aliasBase >= previousEnd else { return failed() }
        // Validate every region before preparing any: no hole or dropped tuple.
        for r in regions {
            let rw = aliasBase + (r.rx - first.rx)
            BCDBrkTrail.begin(site: #line, size: Int(r.size), attempt: nil, region: "tagged-final")
            let prepared = jit_tagged_prepare_owned_region(UnsafeMutableRawPointer(bitPattern: r.rx)!,
                                                           UnsafeMutableRawPointer(bitPattern: rw)!, Int(r.size))
            BCDBrkTrail.end()
            guard prepared else { return failed() }
        }
        for r in regions {
            let rw = aliasBase + (r.rx - first.rx)
            guard floorAliasChecked(true, rx: UnsafeMutableRawPointer(bitPattern: r.rx)!,
                                    rw: UnsafeMutableRawPointer(bitPattern: rw)!, size: Int(r.size)) else {
                return failed()
            }
        }
        return true
    }

    private static var taggedPool = false
    private static var taggedRestartRequired = false

    @discardableResult private static func releasePoolMapping(_ base: vm_address_t, _ size: vm_size_t) -> kern_return_t {
        let result = vm_deallocate(mach_task_self_, base, size)
        if taggedPool && result != KERN_SUCCESS {
            taggedRestartRequired = true
            poolFailure = "BCD couldn't release tagged JIT memory (error \(result)). Quit BCD before trying again."
        }
        return result
    }

    private static func poolExemption(_ address: UnsafeMutableRawPointer, _ size: Int, _ label: UnsafePointer<CChar>) -> Bool {
        if taggedPool { return true } // Deliberately skipped; caller logs normal charging.
        return jit_make_region_no_footprint(address, size, label)
    }

    /// One RX region of `size` bytes where the kernel's first fit puts it: the debugger's
    /// `_M` (BRK #0xf00d, x16 = 1, answered by madeira-jit.js), or for the debugger-less pool
    /// a memory entry BCD maps RX itself (jit_nodebug_region), so the census and its plugs
    /// steer both the same way. nil when neither gave one.
    private static func requestRegion(_ size: Int, attempt: Int? = nil, region: String, site: Int = #line) -> UnsafeMutableRawPointer? {
        guard !taggedRestartRequired && (!taggedPool || poolFailure == nil) else { return nil }
        guard noDebugger else {
            // madeira-bcd (round 624, agent R S2): the process stops inside this BRK until the debugger answers and may be killed there;
            // the record is on disk first (BCDBrkTrail, BCDSessionRecorderLive.swift). `site` is the caller's line (#line as a default).
            let watch = StikJITHelper.requestWatchBegin(region: region, size: size, attempt: attempt)   // night round 2026-11-11 (M7): a line before, one after, a 30 s note
            defer { StikJITHelper.requestWatchEnd(watch) }
            BCDBrkTrail.begin(site: site, size: size, attempt: attempt, region: region)
            defer { BCDBrkTrail.end() }
            if taggedPool {
                var cleanup: Int32 = 0
                let result = jit_tagged_region(size, &cleanup)
                if cleanup != 0 {
                    taggedRestartRequired = true
                    poolFailure = "BCD couldn't clean up tagged JIT memory (error \(cleanup)). Quit BCD before trying again."
                    return nil
                }
                return result
            }
            return jit26_prepare_region(nil, size)
        }
        var entry: mach_port_t = 0
        guard let p = jit_nodebug_region(size, &entry) else { return nil }
        let base = vm_address_t(bitPattern: p)
        if let old = noDebuggerEntries[base] { jit_nodebug_release(old.entry) }   // a region given back at this base
        noDebuggerEntries[base] = (entry: entry, size: vm_size_t(size))
        return p
    }

    /// The RW alias of the pool region at `rx`: vm_remap of the debugger's region, exactly
    /// as before; a debugger-less region maps its memory entry a second time instead (no
    /// vm_remap of unsigned RX pages).
    private static func remapRW(_ address: inout vm_address_t, _ size: vm_size_t, _ flags: Int32, rx: vm_address_t,
                                _ cur: inout vm_prot_t, _ max: inout vm_prot_t) -> kern_return_t {
        if taggedPool && poolFailure != nil { return KERN_FAILURE }
        if let region = noDebuggerEntries[rx] {
            return jit_nodebug_map_alias(region.entry, &address, Int(min(size, region.size)), flags)
        }
        return vm_remap(mach_task_self_, &address, size, 0, flags, mach_task_self_, rx, 0, &cur, &max, VM_INHERIT_NONE)
    }

    /// allocatePool's end: the entries' ports go; the views keep their memory.
    private static func releaseNoDebuggerEntries() {
        for region in noDebuggerEntries.values { jit_nodebug_release(region.entry) }
        noDebuggerEntries.removeAll()
    }

    /// The SIGTRAP fallback at start-up (ContentView.onAppear): also when CS_DEBUGGED is set
    /// already, so no pool request can die on its BRK. env.MADEIRA_JIT_TRAP_FALLBACK = 0
    /// gives an app started debugged none, as before.
    static func installTrapHandler() {
        jit_install_trap_handler(MadeiraConfig.flag("MADEIRA_JIT_TRAP_FALLBACK"))
    }

    /// The pool size (MB) for a measured memory limit (pure; tests/host/check-jit-no-debugger.py):
    /// `standard` (896, the size every working game ran with) from a 6 GB limit, then 640 from
    /// 4 GB, 512 from 3 GB, and 384 below that (ml668's direct-game size). A debugger's pool is
    /// dirty from birth, so its size is what it costs against the limit.
    static func poolMB(forLimitMB limit: Int, standard: Int) -> Int {
        if limit >= 6144 { return standard }
        if limit >= 4096 { return min(standard, 640) }
        if limit >= 3072 { return min(standard, 512) }
        return min(standard, 384)
    }

    /// This launch's pool size before bcd.cfg `pool` (which still wins): `standard`, or with
    /// env.MADEIRA_POOL_FROM_LIMIT = 1 poolMB(forLimitMB:) for the limit measured now
    /// (phys_footprint + os_proc_available_memory).
    static func launchPoolMB(standard: Int) -> Int {
        // Sizes the JIT pool from the memory limit measured at launch (896 MB from 6 GB, 640 from 4 GB, 512 from 3 GB, else 384) instead of the same size on every device; bcd.cfg pool still wins. Off by default.
        guard MadeiraConfig.flag("MADEIRA_POOL_FROM_LIMIT", fallback: false) else { return standard }
        let limitMB = Int((jit_phys_footprint() + jit_available_memory()) >> 20)
        let mb = poolMB(forLimitMB: limitMB, standard: standard)
        LogStore.shared.log("[pool-size] env.MADEIRA_POOL_FROM_LIMIT: memory limit \(limitMB)MB -> \(mb)MB JIT pool "
            + "(\(standard)MB otherwise)")
        if limitMB < 3072 {
            LogStore.shared.log("[pool-size] the memory limit is under 3 GB: large games are likely to run out of memory "
                + "on this device", level: .error)
        }
        return mb
    }

    /// Detach the debugger. Call this after Wine is done loading PE DLLs.
    /// madeira-bcd ios18-jit: only when one is attached (P_TRACED). The request is a BRK only
    /// a debugger answers; with none (it left, or this run's pool was built without one) there
    /// is nothing to detach, and the BRK could only be skipped by a handler or end the app.
    /// MADEIRA_DETACHED is set either way.
    static func detachDebugger() {
        guard isDebuggerTraced() else {
            setenv("MADEIRA_DETACHED", "1", 1)
            LogStore.shared.log("Debugger detach skipped: no debugger is attached"
                + (poolWithoutDebugger ? " (this run's JIT pool was built without one)." : "."))
            return
        }
        LogStore.shared.log("Detaching debugger...")
        jit26_detach()
        // task #34: signal in-process waiters (share-probe poller). CS_DEBUGGED
        // is sticky post-detach, so an env flag is the reliable signal.
        setenv("MADEIRA_DETACHED", "1", 1)
        LogStore.shared.log("Debugger detached.", level: .success)
    }
}

/// madeira-bcd pool-reserve and pool-floor (Modified by BCD (thebcd69), 2026-10-18;
/// docs/research/open-fork-2026-10-18/playport.md §3 P1.2 and P1.3, as a method only; JITAllocator.c,
/// "THE JIT POOL'S ADDRESS RANGE RESERVED AT EXEC TIME").
///
/// A build made with BCD_POOL_BSS_MB carries a zero-fill segment that the kernel maps with the image,
/// before any start-up mapping can take the pool's range. Unless bcd.cfg says pool-bss = 0 it stays held
/// until the pool request. A game with pool-bss = 1 (its own file wins) then gets its pool at the
/// reservation's start: the slice is released right before the first-fit request (the debugger's _M or
/// the debugger-less pool's memory entry, both through requestRegion), and afterwards everything but the
/// executable window goes back. Any other game gets everything but the window back first and its pool
/// placed as before. The default build has no reservation: there this only says so when pool-bss is set.
///
/// With the mode-A floor the slice starts at 0x119000000 (at most 624 MB below the window); pool-floor = 0
/// starts it at the reservation's start (about 870-950 MB below the window, by the slide).
extension StikJITHelper {
    enum PoolReserve {
        static let slack: UInt = 64 << 20       // a small mapping made at the slice's start meanwhile still leaves room
        static let minPool: UInt = 256 << 20    // the census's own minimum

        /// pool-floor = 0 for this launch; the game's own file wins over bcd.cfg.
        static func floorOff() -> Bool {
            // 0 drops the JIT pool's 0x119000000 floor (mode-A pin chunks and placement check): FEX writes its code through the RW alias, and an RW-write/RX-read self-test refuses the launch if that fails. Unset keeps the floor.
            let v = (MadeiraConfig.gameValue("pool-floor") ?? MadeiraConfig.get("pool-floor") ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return ["0", "off", "no", "false"].contains(v)
        }

        /// pool-bss = 1 for this launch; the game's own file wins over bcd.cfg.
        static func requested() -> Bool {
            let v = (MadeiraConfig.gameValue("pool-bss") ?? MadeiraConfig.get("pool-bss") ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return ["1", "on", "true", "yes"].contains(v)
        }

        static func stateName(_ s: Int32) -> String {
            switch s {
            case BCD_POOL_RES_HELD: return "held since image load"
            case BCD_POOL_RES_RELEASED: return "given back at image load (\(String(cString: bcd_pool_res_refusal)))"
            case BCD_POOL_RES_REFUSED: return "given back at image load: \(String(cString: bcd_pool_res_refusal))"
            case BCD_POOL_RES_USED: return "used by an earlier pool request in this run"
            case BCD_POOL_RES_DROPPED: return "given back by an earlier pool request in this run"
            case BCD_POOL_RES_STUCK: return "a release left a mapping behind"
            default: return "none"
            }
        }

        /// The pool request, before anything else is placed: the plan when the held reservation takes
        /// this launch's pool; nil otherwise, everything but the window given back first.
        static func planForPool(wanted: Int, floor: UInt) -> bcd_pool_res_plan_t? {
            let built = UInt(bcd_pool_res_built)
            let on = requested()
            guard built != 0 else {
                if on {
                    LogStore.shared.log("[pool-bss] pool-bss = 1, but this build has no reservation (it was made without "
                        + "BCD_POOL_BSS_MB): the pool is placed as before", level: .error)
                }
                return nil
            }
            let base = UInt(bcd_pool_res_base)
            let stackLo = UInt(bcd_pool_res_stack_lo), stackHi = UInt(bcd_pool_res_stack_hi), imageEnd = UInt(bcd_pool_res_image_end)
            let room = stackLo > imageEnd ? Int((stackLo - imageEnd) >> 20) : -1
            LogStore.shared.log(String(format: "[pool-bss] this build holds a JIT pool reservation [0x%lx,0x%lx) %luMB "
                + "(BCD_POOL_BSS_MB); image end 0x%lx, main thread stack [0x%lx,0x%lx), %ldMB between them; %@",
                base, base + built, built >> 20, imageEnd, stackLo, stackHi, room, stateName(bcd_pool_res_state)),
                level: room >= 0 && room < 64 ? .error : .info)
            guard bcd_pool_res_state == BCD_POOL_RES_HELD else { return nil }
            guard on else {
                let bad = bcd_pool_res_give_back(0, 0, BCD_POOL_RES_DROPPED)
                LogStore.shared.log("[pool-bss] pool-bss is not 1 for this game: the reservation goes back but the "
                    + "executable window, and the pool is placed as before" + (bad != 0 ? " (\(bad) part(s) did NOT come free)" : ""),
                    level: bad != 0 ? .error : .info)
                return nil
            }
            // The largest free run in the low band now, outside the reservation: what the pool would have had.
            let runs = StikJITHelper.freeRuns(0x100000000, 0x180000000, minSize: 0x4000)
            let largest = runs.max(by: { $0.size < $1.size })
            var plan = bcd_pool_res_plan_t()
            guard bcd_pool_res_plan(base, built, BCD_POOL_RES_WIN, BCD_POOL_RES_WIN_SIZE, floor, UInt(wanted), slack, minPool, &plan) != 0 else {
                let bad = bcd_pool_res_give_back(0, 0, BCD_POOL_RES_DROPPED)
                LogStore.shared.log(String(format: "[pool-bss] no slice of %luMB or more from 0x%lx below the window: the "
                    + "reservation goes back but the window, and the pool is placed as before%@", minPool >> 20, max(base, floor),
                    bad != 0 ? " (some parts did NOT come free)" : ""), level: .error)
                return nil
            }
            LogStore.shared.log(String(format: "[pool-bss] pool-bss = 1: slice [0x%lx,0x%lx) for a %luMB pool%@ (%luMB of "
                + "slack); largest free run outside the reservation 0x%lx+%luMB; floor 0x%lx%@",
                plan.slice_base, plan.slice_base + plan.slice_size, plan.pool_size >> 20,
                plan.pool_size < UInt(wanted) ? String(format: ", shrunk from %luMB", UInt(wanted) >> 20) : "",
                (plan.slice_size - plan.pool_size) >> 20, UInt(largest?.base ?? 0), UInt(largest?.size ?? 0) >> 20, floor,
                floor > base ? " (pool-floor = 0 starts the slice at the reservation's start)" : ""),
                level: .success)
            return plan
        }

        /// Right before the first-fit request: the slice comes free. Returns the pool size to request.
        static func releaseSlice(_ plan: bcd_pool_res_plan_t) -> Int {
            let r = bcd_pool_res_release(plan.slice_base, plan.slice_size)
            if r != 0 {
                LogStore.shared.log(String(format: "[pool-bss] releasing the slice [0x%lx,0x%lx) failed (%d): the request "
                    + "lands where first fit puts it", plan.slice_base, plan.slice_base + plan.slice_size, r), level: .error)
            }
            return Int(plan.pool_size)
        }

        /// After the request: where the pool landed, and everything but the window given back.
        static func finish(_ plan: bcd_pool_res_plan_t, rx: UnsafeMutableRawPointer?, size: Int) {
            let at = UInt(bitPattern: rx.map { Int(bitPattern: $0) } ?? 0)
            let inside = at >= plan.slice_base && at + UInt(size) <= plan.slice_base + plan.slice_size
            let bad = bcd_pool_res_give_back(plan.slice_base, plan.slice_size, rx == nil ? BCD_POOL_RES_DROPPED : BCD_POOL_RES_USED)
            let rest = " The rest of the reservation went back but the executable window [0x140000000,+128MB)"
                + (bad != 0 ? "; \(bad) part(s) did NOT come free." : ".")
            if rx == nil {
                LogStore.shared.log("[pool-bss] no pool region was placed." + rest, level: .error)
            } else {
                LogStore.shared.log(String(format: "[pool-bss] the pool landed %@ the reservation: RX 0x%lx+%luMB%@.%@",
                    inside ? "inside" : "OUTSIDE", at, UInt(size) >> 20,
                    inside ? String(format: " (+%luMB from the slice's start)", (at - plan.slice_base) >> 20) : "", rest),
                    level: inside && bad == 0 ? .success : .error)
            }
        }
    }
}

/// madeira-bcd ios18-jit (2026-10-18): BCD's JIT memory without a debugger, where TXM does
/// not police code (docs/research/ios18-2026-10-18/runtime.md §2.5.3; JITAllocator.c, "JIT
/// MEMORY WITHOUT A DEBUGGER").
///
/// A debugger that attaches and leaves sets CS_DEBUGGED for good. On iOS 18, and on iOS 26 on
/// a device without TXM, that flag alone lets BCD map its own executable memory, so the pool
/// needs no debugger there. That state used to be a dead end: the pool request's BRK had
/// nobody to answer it, so BCD quit itself 10 s later or crashed. On a TXM device (iOS 26
/// with TXM, every iOS 27 device) nothing here runs and the pool comes from the debugger as
/// before. The decision is pure (`gate`) so the host check can walk its table.
enum JITNoDebuggerPool {
    /// Where this device stands, before the setting and the self-test.
    enum Gate: Equatable {
        case allowed(String)
        case refused(String)
        var allowed: Bool { if case .allowed = self { return true }; return false }
        var reason: String { switch self { case .allowed(let r), .refused(let r): return r } }
    }

    /// StikDebug's own rule for running a script (StikDebug 3.1.15, ProcessInfo+TXM.swift's
    /// hasTXM without its manual override): iOS 27, every device but iPad8,11 and iPad8,12;
    /// iOS 26, an iPhone from 14,2 and an iPad from 14,5, read as a decimal ("iPad14,10" is
    /// 14.1); before 26, never. Where it says no, StikDebug attaches and leaves without BCD's
    /// script unless its Always Run Scripts is on.
    static func stikDebugRunsScript(osMajor: Int, machine: String) -> Bool {
        if osMajor >= 27 { return machine != "iPad8,11" && machine != "iPad8,12" }
        guard osMajor >= 26, let version = modelVersion(machine) else { return false }
        return machine.hasPrefix("iPad") ? version >= 14.5 : version >= 14.2
    }

    /// StikDebug's deviceVersion: "iPhone14,2" -> 14.2, "iPad14,10" -> 14.1; nil for anything else.
    static func modelVersion(_ machine: String) -> Double? {
        for prefix in ["iPhone", "iPad"] where machine.hasPrefix(prefix) {
            let parts = machine.dropFirst(prefix.count).split(separator: ",", omittingEmptySubsequences: false)
            guard parts.count == 2, let major = Int(parts[0]), let minor = Int(parts[1]), major >= 0, minor >= 0 else { return nil }
            var divisor = 1.0
            for _ in String(minor) { divisor *= 10 }
            return Double(major) + Double(minor) / divisor
        }
        return nil
    }

    /// The decision for one device. `deviceTreeTXM` is jit_txm_in_device_tree() (1 listed,
    /// 0 not listed, -1 unknown), asked on iOS 26 only. iOS 26 needs both StikDebug's model
    /// rule and the device tree (when it answers) to say "no TXM": there, executing a page TXM
    /// never blessed can end the process.
    static func gate(osMajor: Int, machine: String, onMac: Bool, simulator: Bool, deviceTreeTXM: Int) -> Gate {
        if simulator { return .refused("the simulator") }
        if onMac { return .refused("an iPhone or iPad app running on a Mac") }
        if osMajor >= 27 { return .refused("iOS \(osMajor): every device is a TXM device") }
        if osMajor >= 26 {
            if stikDebugRunsScript(osMajor: osMajor, machine: machine) { return .refused("iOS 26 on \(machine), a TXM device") }
            if deviceTreeTXM == 1 { return .refused("iOS 26 on \(machine): its device tree lists TXM") }
            return .allowed("iOS 26 on \(machine), no TXM (StikDebug's model rule; device tree "
                + (deviceTreeTXM == 0 ? "agrees)" : "unknown)"))
        }
        return .allowed("iOS \(osMajor): TXM restricts JIT memory only from iOS 26")
    }

    static let osMajor = ProcessInfo.processInfo.operatingSystemVersion.majorVersion

    static let machine: String = {
        var info = utsname()
        uname(&info)
        return withUnsafePointer(to: &info.machine) {
            $0.withMemoryRebound(to: CChar.self, capacity: 1) { String(cString: $0) }
        }
    }()

    /// This device's gate, once per app run (the device tree is read on iOS 26 only, never on 27).
    static let current: Gate = {
#if targetEnvironment(simulator)
        let simulator = true
#else
        let simulator = false
#endif
        let onMac = ProcessInfo.processInfo.isiOSAppOnMac
        let tree = osMajor == 26 && !simulator && !onMac ? Int(jit_txm_in_device_tree()) : -1
        return gate(osMajor: osMajor, machine: machine, onMac: onMac, simulator: simulator, deviceTreeTXM: tree)
    }()

    // Builds the JIT pool without a debugger after one attached and left, where TXM does not police code (iOS 18; iOS 26 without TXM), after a one-page self-test; 0: only a debugger makes the pool, as before. Read at start-up and at each launch.
    static let settingAtStart = MadeiraConfig.flag("MADEIRA_JIT_NO_DEBUGGER_POOL")

    /// The self-test's verdict in this app run; nil until a pool request ran it.
    private(set) static var selfTest: Bool?

    /// `ready` may count on it: allowed here, switched on, and no failed self-test.
    static var usable: Bool { current.allowed && settingAtStart && selfTest != false }

    /// The [jit-nodebug] start-up line.
    static var startupLine: String {
        "debugger-less JIT pool: " + (current.allowed ? "allowed" : "not here") + " (\(current.reason)); "
            + "env.MADEIRA_JIT_NO_DEBUGGER_POOL=\(settingAtStart ? 1 : 0)"
    }

    /// The pool request with CS_DEBUGGED set and no debugger attached: true to build the pool
    /// without one. Reads the setting again, runs the self-test once per app run, and logs the
    /// path taken.
    static func takeForPool() -> Bool {
        guard case .allowed(let why) = current else {
            LogStore.shared.log("[jit-pool] path: none -- no debugger is attached and the pool cannot be built without "
                + "one here (\(current.reason)); the request stays the debugger's and fails cleanly", level: .error)
            return false
        }
        guard MadeiraConfig.flag("MADEIRA_JIT_NO_DEBUGGER_POOL") else {
            LogStore.shared.log("[jit-pool] path: none -- no debugger is attached and env.MADEIRA_JIT_NO_DEBUGGER_POOL = 0 "
                + "(\(why))", level: .error)
            return false
        }
        if selfTest == nil {
            var detail = [CChar](repeating: 0, count: 192)
            selfTest = jit_nodebug_selftest(&detail, detail.count)
        }
        guard selfTest == true else {
            LogStore.shared.log("[jit-pool] path: none -- the self-test of a page mapped without a debugger failed (\(why)); "
                + "see [jit-nodebug] self-test above", level: .error)
            return false
        }
        LogStore.shared.log("[jit-pool] path: no debugger -- CS_DEBUGGED is set, none is attached, \(why); "
            + "the self-test ran a page mapped the pool's way", level: .success)
        return true
    }

    /// JIT is on (CS_DEBUGGED), no debugger is attached, and this device cannot build the pool
    /// without one: what to do (StikJITHelper.noDebuggerMessage). iOS 27 keeps the text it had.
    static var flaggedAdvice: String { flaggedAdvice(osMajor: osMajor, machine: machine) }

    /// Enable JIT saw a debugger attach and leave without BCD's script.
    static var leftAdvice: String { leftAdvice(osMajor: osMajor) }

    private static let builtInAdvice = " Built-in JIT works as well: it always runs BCD's script."

    /// flaggedAdvice for one device (pure; tests/host/check-jit-no-debugger.py).
    static func flaggedAdvice(osMajor: Int, machine: String) -> String {
        let appList = "JIT is on, but StikDebug isn't attached to BCD, so BCD can't set up the JIT memory. "
            + "That happens when JIT is turned on from StikDebug's app list. Use Enable JIT in BCD instead: StikDebug "
            + "then attaches with BCD's script and brings you back, ready for the game."
        if osMajor >= 27 { return appList }
        if stikDebugRunsScript(osMajor: osMajor, machine: machine) { return appList + builtInAdvice }
        return "JIT is on, but StikDebug isn't attached to BCD, and BCD can't set up its JIT memory without it on this "
            + "device. StikDebug ran without BCD's script: on this iOS version it runs scripts only with Settings › Always "
            + "Run Scripts turned on. Turn that on in StikDebug, then use Enable JIT in BCD." + (osMajor >= 26 ? builtInAdvice : "")
    }

    /// leftAdvice for one iOS version (pure).
    static func leftAdvice(osMajor: Int) -> String {
        "The debugger attached to BCD and left again without running BCD's JIT script, so BCD can't set up its JIT "
            + "memory. In StikDebug, turn on Settings › Always Run Scripts, then tap Enable JIT again."
            + (osMajor >= 26 ? builtInAdvice : "")
    }
}

/// Night round 2026-11-11 (G9 S2a): the pool request's retry after a placement in the guest window (tests/host/check-pool-retry.py compiles it alone).
enum PoolRetryRules {
    /// A pool within this much of the census's largest hole was sized to that hole: there is no slack for a stray mapping.
    static let exactFitSlack = 32 << 20
    /// The step a retry takes off the size that was requested at first (16 MB, the pool's own granule).
    static let step = 16 << 20
    /// The smallest pool a retry may ask for (the census's own minimum, PoolReserve.minPool).
    static let minimum = 256 << 20

    /// The size of the next try after the try number `attempt` landed in the guest window, or nil to ask for the same size as before.
    /// `requested`: the pool's size before the loop, `tried`: the size just tried, `largestHole`: the census's largest free hole.
    static func stepDown(requested: Int, tried: Int, largestHole: Int, attempt: Int) -> Int? {
        guard largestHole >= minimum, largestHole - requested < exactFitSlack else { return nil }
        let next = requested - step * (attempt + 1)
        guard next >= minimum, next < tried else { return nil }
        return next
    }
}

// MARK: - Night round 2026-11-11 (M7: the JIT memory request that never returns)

/// Pure rules of the JIT memory request's words and log fields (tests/host/check-jit-pool-wait.py compiles this enum on its own).
///
/// Over the archive (769 starts with a `[jit-age]` line, builds 630 to 634; A2 S1, A4 S3) 25 starts ended inside a `BRK #0xf00d` that the external
/// debugger never answered: the whole process stays stopped, so nothing can be drawn or logged from inside the request. StikDebug failed 5.8 % of
/// the starts against 1.3 % for the built-in helper; an attach older than 30 s stalled 15 % against 2 %; with StikDebug a phone in a serious heat
/// state stalled 22.7 % (5 of 22). So the words go up BEFORE the request on that risky path, and a request that has not come back after 30 s puts
/// the way out on the screen when the app's main thread is still running (G10 S10: a UI line was logged 20 s into a stalled request).
enum JITRequestRules {
    /// A start whose request is likelier to stop: `ageSeconds` is the attach's age (nil unknown), `hot` the phone's heat state is serious or worse.
    struct Risk: Equatable {
        var ageSeconds: Int?
        var hot: Bool
    }

    /// Seconds of attach age from which a request counts as risky (the stalls start at 30 s; 25 keeps a margin for the seconds the start takes).
    static let riskAgeSeconds = 25
    /// Seconds a request may take before the starting screen says it did not come back (925 answered requests: median 1.1 s, p99 6.7 s, max 25.6 s).
    static let stallSeconds = 30.0

    /// The risky path: only an external debugger (StikDebug, or a debugger attached before BCD started) and only an old attach or a hot phone.
    static func risk(external: Bool, attachAgeSeconds: Int?, thermalSerious: Bool) -> Risk? {
        guard external else { return nil }
        let old = (attachAgeSeconds ?? 0) >= riskAgeSeconds
        guard old || thermalSerious else { return nil }
        return Risk(ageSeconds: attachAgeSeconds, hot: thermalSerious)
    }

    /// The starting screen's line while the request waits (before it, on the risky path).
    static let waitWords = "Waiting for StikDebug to hand over JIT memory. The screen can freeze for up to 30 seconds. Don't close BCD."
    /// The starting screen's line when the request has not come back after `stallSeconds`.
    static let stalledWords = "BCD has waited 30 seconds for JIT memory and StikDebug has not answered. Close BCD (swipe it away in the app "
        + "switcher), make sure LocalDevVPN is connected, tap Enable JIT and press Play again straight away."

    /// What `[jit-age]` gets after the age and the source.
    static func ageLineTail(method: String, thermal: Int) -> String { " method=\(method) thermal=\(thermal)" }

    /// The one line before a debugger region request: what is asked and the state it is asked in (the process stops inside the request).
    static func requestLine(region: String, sizeMB: Int, attempt: Int?, ageSeconds: Int?, source: String?, method: String) -> String {
        "[jit-pool] request \(region): size=\(sizeMB)MB attempt=\(attempt.map(String.init) ?? "-") attach-age=\(ageSeconds.map(String.init) ?? "?")s "
            + "source=\(source ?? "?") method=\(method)"
    }

    /// The trail record's extra fields (the trail's context): the next start's `[jit-brk-prev]` line carries them even when the dead run's log is lost.
    static func trailContext(method: String, ageSeconds: Int?, source: String?, liveContainer: Bool, os: String, footprintMB: Int) -> String {
        "method=\(method) attach-age=\(ageSeconds.map(String.init) ?? "?")s source=\(source ?? "?") lc=\(liveContainer ? 1 : 0) ios=\(os) foot=\(footprintMB)MB"
    }
}

extension StikJITHelper {
    /// The JIT method of this start as the library's main thread read it (JITCoordinator.resolvedMethod): "builtin" or "stikdebug"; "?" before.
    /// Set on the main thread by ContentView before the pool request goes out (reading it here would touch UIKit off the main thread).
    private(set) static var requestMethod = "?"

    static func noteRequestMethod(_ method: JITMethod) {
        requestMethod = method == .builtIn ? "builtin" : "stikdebug"
    }

    /// The caption of the risky path is up (so a stalled-request note that clears does not remove it).
    private static var captionUp = false

    /// Night round 2026-11-11 (A2 S1, A5 S8): on the risky path the starting screen says what BCD waits for BEFORE the request goes out (the request
    /// stops the whole process; nothing can be drawn from inside it). Call on the thread that makes the request, right before allocatePool; true when
    /// the line was put up (then `clearRequestCaption()` after allocatePool). Nothing happens, and nothing is shown, for the built-in helper, a
    /// fresh attach on a cool phone, or no debugger (93 % of the starts).
    @discardableResult
    static func announceRiskyRequest() -> Bool {
        guard isDebuggerTraced() else { return false }
        let age = attachAge()
        let thermal = ProcessInfo.processInfo.thermalState
        guard let risk = JITRequestRules.risk(external: requestMethod != "builtin" || age?.source == "at-start",
                                              attachAgeSeconds: age?.seconds, thermalSerious: thermal == .serious || thermal == .critical) else { return false }
        LogStore.shared.log("[jit-risk] method=\(requestMethod) attach-age=\(risk.ageSeconds.map(String.init) ?? "?")s source=\(age?.source ?? "?") "
                            + "thermal=\(thermal.rawValue) caption=1")
        captionUp = true
        DispatchQueue.main.async { LibraryModel.shared.poolWait = JITRequestRules.waitWords }
        Thread.sleep(forTimeInterval: 0.4)   // SwiftUI draws the line before the request stops the process
        return true
    }

    static func clearRequestCaption() {
        captionUp = false
        DispatchQueue.main.async { LibraryModel.shared.poolWait = nil }
    }

    /// One debugger region request in progress: when it began and the main-queue watch that says it did not come back.
    final class RequestWatch {
        let region: String
        let began = ProcessInfo.processInfo.systemUptime
        var item: DispatchWorkItem?
        /// The 30 s note went up (set on the main queue by the watch itself).
        var fired = false
        init(region: String) { self.region = region }
    }

    /// Night round 2026-11-11 (G10 S10, A5 S8): the line before the request (it is in the file before the process stops; a log that ends at it proves a
    /// request that never came back, with the state it began in) and, 30 s after it began, a note on the starting screen and a `[jit-brk-wait]` line IF
    /// the app's main thread still runs (the trail's own record, BCDBrkTrail, is the one that survives a stopped process).
    static func requestWatchBegin(region: String, size: Int, attempt: Int?) -> RequestWatch {
        let age = attachAge()
        LogStore.shared.log(JITRequestRules.requestLine(region: region, sizeMB: size >> 20, attempt: attempt, ageSeconds: age?.seconds, source: age?.source,
                                                        method: requestMethod))
        let watch = RequestWatch(region: region)
        let item = DispatchWorkItem { [weak watch] in
            guard let watch else { return }
            LogStore.shared.log("[jit-brk-wait] the JIT memory request has not come back for \(Int(JITRequestRules.stallSeconds)) s: region=\(watch.region) "
                                + "size=\(size >> 20)MB footprint=\(jit_phys_footprint() >> 20)MB")
            watch.fired = true
            LibraryModel.shared.poolWait = JITRequestRules.stalledWords
        }
        watch.item = item
        DispatchQueue.main.asyncAfter(deadline: .now() + JITRequestRules.stallSeconds, execute: item)
        return watch
    }

    static func requestWatchEnd(_ watch: RequestWatch) {
        let wasStalled = watch.fired
        watch.item?.cancel()
        let ms = Int((ProcessInfo.processInfo.systemUptime - watch.began) * 1000)
        LogStore.shared.log("[jit-pool] request \(watch.region) answered after \(ms) ms")
        if wasStalled { DispatchQueue.main.async { LibraryModel.shared.poolWait = captionUp ? JITRequestRules.waitWords : nil } }
    }

    /// The trail's context closure (set in BCDSessionRecorderLive.appStarted): the fields a trail record gets (see JITRequestRules.trailContext).
    static func brkTrailContext() -> String {
        let age = attachAge()
        let v = ProcessInfo.processInfo.operatingSystemVersion
        return JITRequestRules.trailContext(method: requestMethod, ageSeconds: age?.seconds, source: age?.source,
                                            liveContainer: getenv("LC_HOME_PATH") != nil,
                                            os: "\(v.majorVersion).\(v.minorVersion).\(v.patchVersion)", footprintMB: Int(jit_phys_footprint() >> 20))
    }
}
