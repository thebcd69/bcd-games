// SPDX-License-Identifier: GPL-3.0-or-later
// Madeira Converter Exception: see LICENSE-EXCEPTION.md
// Modified by BCD on 2026-12-14 to check the LocalDevVPN shortcut's prerequisites.
//
// Getting this device's own network path ready for JIT (docs/JIT.md).
//
// Built-in StikJIT and StikDebug reach this device's lockdownd through
// LocalDevVPN's loopback, which works on Wi-Fi or with no network at all but
// not over cellular data. Enable JIT first checks the loopback directly
// (LoopbackProbe, milliseconds when it works). Only when that fails, and the
// Madeira JIT shortcut is turned on, does Madeira run the shortcut to turn
// Cellular Data off (when there is no Wi-Fi) and connect LocalDevVPN; once a
// game's JIT pool is mapped and the debugger has left, it runs it again to put
// both back. Log tags: [jit-loopback], [jit-shortcut].

import Darwin
import Foundation
import Network
import UIKit

/// Whether LocalDevVPN's loopback reaches this device's lockdownd at 10.7.0.1:62078
/// (the address StikDebug uses). Two steps, neither depending on what lockdownd says
/// (over USB it answers a plain QueryType; through the tunnel it closed the connection):
/// 1. The route: the interface traffic to 10.7.0.1 would leave by, asked of the kernel
///    with an unsent UDP connect (no packets, microseconds). Not a VPN interface means
///    LocalDevVPN is not routing it, so a network that accepts any connection (a proxy;
///    the 18 Pro's Wi-Fi has one) is never asked.
///    It must also be LocalDevVPN's interface, whose address is in 10.7.0.0/16 (10.7.1.1
///    on the 18 Pro): another VPN carrying all traffic (172.19.0.1 there) also routes
///    10.7.0.1 and accepts the connection, but the JIT helper then reads "early eof".
/// 2. Through LocalDevVPN: a TCP connection, at most `timeout`. Through a working
///    tunnel it opens in milliseconds; over cellular data, where the tunnel does not
///    work, it fails. Nothing is sent, and it is closed at once.
enum LoopbackProbe {
    static let address = "10.7.0.1"
    static let port: UInt16 = 62078

    struct Result {
        let reachable: Bool
        let milliseconds: Double
        let detail: String
    }

    struct Route {
        let interface: String
        let address: String
        /// utun (packet tunnels such as LocalDevVPN), ipsec or ppp.
        var isVPN: Bool { ["utun", "ipsec", "ppp"].contains { interface.hasPrefix($0) } }
        /// A VPN interface with the expected source range. This does not identify the provider app.
        var isLocalDevVPN: Bool { isVPN && address.hasPrefix("10.7.") }
    }

    private static func target() -> sockaddr_in? {
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        return inet_pton(AF_INET, address, &addr.sin_addr) == 1 ? addr : nil
    }

    private static func connect(_ fd: Int32, _ addr: inout sockaddr_in) -> Int32 {
        withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
    }

    /// The interface and local address traffic to 10.7.0.1 would leave by; nil without a route.
    static func route() -> Route? {
        guard var addr = target() else { return nil }
        let fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        guard connect(fd, &addr) == 0 else { return nil }
        var local = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let got = withUnsafeMutablePointer(to: &local) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
        }
        guard got == 0 else { return nil }
        var text = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
        var sin = local.sin_addr
        inet_ntop(AF_INET, &sin, &text, socklen_t(INET_ADDRSTRLEN))
        return Route(interface: interfaceName(holding: local.sin_addr.s_addr) ?? "?", address: String(cString: text))
    }

    private static func interfaceName(holding ip: in_addr_t) -> String? {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0, let first = list else { return nil }
        defer { freeifaddrs(list) }
        var cursor: UnsafeMutablePointer<ifaddrs>? = first
        while let entry = cursor {
            if let sa = entry.pointee.ifa_addr, sa.pointee.sa_family == sa_family_t(AF_INET),
               sa.withMemoryRebound(to: sockaddr_in.self, capacity: 1, { $0.pointee.sin_addr.s_addr }) == ip {
                return String(cString: entry.pointee.ifa_name)
            }
            cursor = entry.pointee.ifa_next
        }
        return nil
    }

    /// Blocks for at most `timeout`; use `check(timeout:completion:)` from the main thread.
    /// `requireVPN` is false only for host tests, whose listeners are on lo0.
    static func check(timeout: TimeInterval = 0.4, requireVPN: Bool = true) -> Result {
        let start = CFAbsoluteTimeGetCurrent()
        func done(_ ok: Bool, _ detail: String) -> Result {
            Result(reachable: ok, milliseconds: (CFAbsoluteTimeGetCurrent() - start) * 1000, detail: detail)
        }
        guard let route = route() else { return done(false, "no route") }
        if requireVPN, !route.isVPN { return done(false, "routed via \(route.interface), not a VPN") }
        if requireVPN, !route.isLocalDevVPN {
            return done(false, "routed via \(route.interface) \(route.address): unexpected local tunnel route")
        }
        guard var addr = target() else { return done(false, "bad address") }
        let fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard fd >= 0 else { return done(false, "socket: \(String(cString: strerror(errno)))") }
        defer { close(fd) }
        var one: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
        _ = fcntl(fd, F_SETFL, fcntl(fd, F_GETFL, 0) | O_NONBLOCK)
        if connect(fd, &addr) != 0 {
            guard errno == EINPROGRESS else { return done(false, String(cString: strerror(errno))) }
            var pfd = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
            let ready = poll(&pfd, 1, Int32(max(1, (start + timeout - CFAbsoluteTimeGetCurrent()) * 1000)))
            guard ready > 0 else { return done(false, ready == 0 ? "timed out via \(route.interface) \(route.address)" : String(cString: strerror(errno))) }
            var err: Int32 = 0
            var len = socklen_t(MemoryLayout<Int32>.size)
            getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &len)
            guard err == 0 else { return done(false, "\(String(cString: strerror(err))) via \(route.interface) \(route.address)") }
        }
        return done(true, "connected via \(route.interface) \(route.address)")
    }

    static func check(timeout: TimeInterval = 0.4, completion: @escaping @MainActor (Result) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let result = check(timeout: timeout)
            DispatchQueue.main.async { MainActor.assumeIsolated { completion(result) } }
        }
    }

    /// Checks again until the loopback answers or `within` seconds pass: a VPN that
    /// was just connected needs a moment before it routes.
    static func waitUntilReachable(within: TimeInterval, completion: @escaping @MainActor (Result) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let deadline = CFAbsoluteTimeGetCurrent() + within
            var result = check(timeout: 0.4)
            while !result.reachable, CFAbsoluteTimeGetCurrent() < deadline {
                Thread.sleep(forTimeInterval: 0.25)
                result = check(timeout: 0.4)
            }
            let final = result
            DispatchQueue.main.async { MainActor.assumeIsolated { completion(final) } }
        }
    }

    /// LocalDevVPN is connected: traffic to 10.7.0.1 leaves by its tunnel. Instant: no
    /// network traffic.
    static var vpnInterfaceUp: Bool { route()?.isLocalDevVPN ?? false }
}

/// The Madeira JIT shortcut, two ways to add it. `iCloudLink` opens Shortcuts straight at
/// Add Shortcut, but needs a connection: iOS opens a shortcut directly only from an iCloud
/// link (its import-shortcut URL refuses any other). The bundled copy
/// (app/Madeira/Madeira JIT.shortcut, a signed export) installs with none, but only the
/// share sheet can hand a file to Shortcuts: iOS gives Shortcuts that file only when the
/// user picks it there. Shortcuts names an import after the file, "Madeira JIT".
///
/// The link lives only while the shared shortcut stays in its owner's library: deleting
/// it there breaks the link ("Shortcut Not Found"), as happened to the first one.
///
/// THE TWO MUST BE THE SAME SHORTCUT: change it, then share a new iCloud link and export
/// a new file (Share › Options › Anyone › Save to Files), and replace both here. The
/// file's signing certificate expires on 26 Oct 2027. iOS 27 and later only: it keeps the
/// previous VPN with Store Content, which iOS 26 lacks.
enum JITShortcutFile {
    static let iCloudLink = URL(string: "https://www.icloud.com/shortcuts/0cd955d14dd240e3aa3fed5fa9248a37")!
    static var url: URL? { Bundle.main.url(forResource: "Madeira JIT", withExtension: "shortcut") }
    static var supported: Bool {
        ProcessInfo.processInfo.isOperatingSystemAtLeast(OperatingSystemVersion(majorVersion: 27, minorVersion: 0, patchVersion: 0))
    }
}

/// The user's "Madeira JIT" shortcut (docs/JIT.md has its steps). Input "start",
/// with "cellular" when Madeira sees cellular data and no Wi-Fi: keep the VPN that is
/// connected (Get Current VPN into Store Content; iOS connects one VPN at a time, so
/// LocalDevVPN replaces it), turn Cellular Data off (only when asked), connect
/// LocalDevVPN, and output that VPN, which tells Madeira whether one was on. Input
/// "done", with "cellular" when "start" had it: turn Cellular Data back on; "vpn-off":
/// disconnect LocalDevVPN (no VPN was on); "vpn-restore": connect the kept VPN again.
/// Only Store Content keeps a VPN that Set VPN accepts: as text (a file, or a name
/// Madeira passed back) it is only a name, which Set VPN cannot convert ("couldn't
/// convert from Text to VPN"). Madeira runs "done" after any "start".
///
/// An app can only run a shortcut by opening the Shortcuts app, so each run leaves
/// Madeira for a moment and comes back through x-callback-url
/// (madeira://jit-network/...). Off unless Settings › JIT › Madeira JIT shortcut
/// turns it on (bcd.cfg env.MADEIRA_JIT_SHORTCUT = 1): without the shortcut the
/// Shortcuts app would only report that it is missing.
@MainActor final class JITNetworkShortcut: ObservableObject {
    static let shared = JITNetworkShortcut()
    /// The name the shortcut has in Shortcuts, which runs it by name: the bundled file and the
    /// iCloud link both carry this one, so it stays (an identifier, never shown in the interface,
    /// which says "the JIT shortcut"; 2026-10-18).
    static let name = "Madeira JIT"

    /// Settings › JIT › Madeira JIT shortcut: when LocalDevVPN's loopback does not answer,
    /// Enable JIT runs the shortcut. Off unless it is 1.
    @Published var enabled = MadeiraConfig.flag("MADEIRA_JIT_SHORTCUT", fallback: false) {
        didSet {
            guard enabled != oldValue else { return }
            MadeiraConfig.set("env.MADEIRA_JIT_SHORTCUT", enabled ? "1" : nil)
            LogStore.shared.log("[jit-shortcut] setting on=\(enabled ? 1 : 0)")
        }
    }

    var canStart: Bool {
        enabled && JITShortcutFile.supported && getenv("LC_HOME_PATH") == nil && LocalDevVPN.isInstalled
    }

    enum Outcome { case done(String), failed(String) }

    /// Cellular data is carrying traffic and there is no Wi-Fi: the case LocalDevVPN's
    /// loopback cannot work in. From the system's network path, kept current.
    var cellularOnly: Bool {
        let path = monitor.currentPath
        return path.status == .satisfied && path.usesInterfaceType(.cellular) && !path.usesInterfaceType(.wifi)
    }
    private let monitor = NWPathMonitor()

    private init() {
        monitor.start(queue: DispatchQueue(label: "madeira.jit-network.path"))
    }

    /// The "done" input owed since a "start" (see above); nil when none. Kept on disk, so
    /// a run that ends between them (Madeira closed or crashed) is put back at the next
    /// launch. Main thread.
    private static let pendingKey = "madeiraJITShortcutPendingDone"
    private var pending: String? {
        get { UserDefaults.standard.string(forKey: Self.pendingKey) }
        set { UserDefaults.standard.set(newValue, forKey: Self.pendingKey) }
    }
    private var waiting: ((Outcome) -> Void)?
    private var timeout: Timer?

    /// Runs "start". Pending from before it runs: even a "start" that fails part-way may
    /// have changed something.
    func start(completion: @escaping (Outcome) -> Void) {
        let cellular = cellularOnly
        let base = cellular ? "done cellular" : "done"
        // LocalDevVPN already connected (its tunnel just does not work over cellular
        // data): "done" leaves it. Until "start" reports the VPN, "done" leaves VPNs alone.
        let localDevVPNWasUp = LoopbackProbe.vpnInterfaceUp
        pending = base
        run(cellular ? "start cellular" : "start") { [weak self] outcome in
            if case .done(let output) = outcome, !localDevVPNWasUp {
                let vpnWasOn = !output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                self?.pending = base + (vpnWasOn ? " vpn-restore" : " vpn-off")
            }
            completion(outcome)
        }
    }

    /// Runs "done" when "start" ran since the last "done", then calls `completion`.
    func restoreIfNeeded(completion: @escaping () -> Void) {
        guard let input = pending else { completion(); return }
        pending = nil
        run(input) { _ in completion() }
    }

    /// At launch: a run that ended between "start" and "done" left the device without
    /// cellular data or its VPN; put them back.
    func restoreLeftover() {
        guard pending != nil, enabled else { return }
        LogStore.shared.log("[jit-shortcut] an earlier run ended before done: restoring now")
        restoreIfNeeded {}
    }

    /// From the launch thread, right after the debugger detached: runs "done" if
    /// needed and blocks until Madeira is back (or `timeout` passes). Nothing draws
    /// yet at that point, so the moment in the background is safe.
    nonisolated static func restoreBlocking(timeout: TimeInterval = 30) {
        LogStore.shared.log("[jit-shortcut] launch restore check begin")
        let finished = DispatchSemaphore(value: 0)
        DispatchQueue.main.async {
            MainActor.assumeIsolated { shared.restoreIfNeeded { finished.signal() } }
        }
        if finished.wait(timeout: .now() + timeout) == .timedOut {
            LogStore.shared.log("[jit-shortcut] done did not return within \(Int(timeout)) s; continuing", level: .error)
        } else {
            LogStore.shared.log("[jit-shortcut] launch restore check complete")
        }
    }

    private func run(_ input: String, completion: @escaping (Outcome) -> Void) {
        finish(.failed("a newer run replaced it"))
        var c = URLComponents()
        c.scheme = "shortcuts"
        c.host = "x-callback-url"
        c.path = "/run-shortcut"
        c.queryItems = [
            URLQueryItem(name: "name", value: Self.name),
            URLQueryItem(name: "input", value: "text"),
            URLQueryItem(name: "text", value: input),
            URLQueryItem(name: "x-success", value: "bcd://jit-network/success"),
            URLQueryItem(name: "x-error", value: "bcd://jit-network/error"),
            URLQueryItem(name: "x-cancel", value: "bcd://jit-network/cancel")
        ]
        guard let url = c.url else { completion(.failed("the Shortcuts link could not be built")); return }
        LogStore.shared.log("[jit-shortcut] run input=\(input)")
        waiting = completion
        timeout = Timer.scheduledTimer(withTimeInterval: 60, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.finish(.failed("no reply from Shortcuts within 60 s")) }
        }
        UIApplication.shared.open(url) { [weak self] opened in
            if !opened { MainActor.assumeIsolated { self?.finish(.failed("the Shortcuts app didn't open")) } }
        }
    }

    /// madeira://jit-network/{success|error|cancel}, from Shortcuts' x-callback-url.
    @discardableResult
    func handle(_ url: URL) -> Bool {
        guard url.scheme == "bcd" || url.scheme == "madeira", url.host == "jit-network" else { return false }
        let query = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
        let value = { (name: String) in query.first { $0.name == name }?.value ?? "" }
        switch url.path {
        case "/success": finish(.done(value("result")))
        case "/error":   finish(.failed(value("errorMessage").isEmpty ? "Shortcuts reported an error" : value("errorMessage")))
        default:         finish(.failed("it was canceled"))
        }
        return true
    }

    private func finish(_ outcome: Outcome) {
        timeout?.invalidate()
        timeout = nil
        guard let waiting else { return }
        self.waiting = nil
        switch outcome {
        case .done(let result): LogStore.shared.log("[jit-shortcut] returned output=\(result.isEmpty ? "none" : "a VPN name")")
        // Round 660 (M103; VZR5FW): a shortcut that is not installed is not an error of the run (the session went on with the built-in way);
        // Shortcuts' own words for it, in English, get an INFO line that says so. Every other failure stays an error.
        case .failed(let why) where why.lowercased().contains("could not find the shortcut"):
            LogStore.shared.log("[jit-shortcut] not installed (\(why)); the start goes on without it")
        case .failed(let why):  LogStore.shared.log("[jit-shortcut] failed: \(why)", level: .error)
        }
        waiting(outcome)
    }
}

/// Built-in WireGuard loopback responder (build/rppairing-ios/src/loopback.rs;
/// portions derived from emrah1818/Madeira commits 571b7740 and 1e1cac5c).
///
/// Opt-in and OFF by default (`env.MADEIRA_WG_LOOPBACK = 1` in bcd.cfg, toggled from
/// Settings › JIT › Local connection) so existing LocalDevVPN and StikDebug users are
/// completely unaffected. When enabled, BCD answers the official App Store WireGuard
/// app's Loopback profile strictly on `127.0.0.1:51820` and hands ownership of that
/// socket to `MadeiraJITHelper` while the debugger attaches (which freezes the main app).
/// Log tag: [jit-wg].
@MainActor final class WireGuardLoopback: ObservableObject {
    static let shared = WireGuardLoopback()
    static let bind = "127.0.0.1:51820"
    static let configKey = "env.MADEIRA_WG_LOOPBACK"
    static let appStoreURL = URL(string: "https://apps.apple.com/app/id1441195209")!

    /// Minimal loopback-only WireGuard profile compatible with the App Store WireGuard app
    /// and standard SideStore.conf keys. Routes ONLY 10.7.0.1/32 to 127.0.0.1:51820; leaves
    /// internet routing and system DNS untouched.
    static let loopbackConfig = """
        [Interface]
        PrivateKey = AIIeeUDvk3NeAFJ9BWCQvPJize/9WZibMnGJ/0rt5k4=
        Address = 10.7.0.10/24

        [Peer]
        PublicKey = kHDoekeYhBvfW9a9UQ+UCmpbG423eejTjcjW+DT+JF0=
        AllowedIPs = 10.7.0.1/32
        Endpoint = 127.0.0.1:51820
        PersistentKeepalive = 25
        """

    @Published var enabled = MadeiraConfig.flag("MADEIRA_WG_LOOPBACK", fallback: false) {
        didSet {
            guard enabled != oldValue else { return }
            MadeiraConfig.set(Self.configKey, enabled ? "1" : nil)
            LogStore.shared.log("[jit-wg] setting on=\(enabled ? 1 : 0)")
            if enabled {
                _ = ensure()
            } else {
                stop()
            }
        }
    }

    /// True while BCD's own responder thread is bound to 127.0.0.1:51820 and alive.
    @Published private(set) var running = false
    /// True when 127.0.0.1:51820 is already held by another app (such as SideStore).
    @Published private(set) var portBusy = false
    /// True while MadeiraJITHelper is holding 127.0.0.1:51820 on behalf of an external debugger (StikDebug).
    @Published private(set) var relayActive = false

    private var activeHelperHandoffs = 0
    private var reclaimGeneration = 0
    private var relayControl: WireGuardRelayControl?
    private var relayBackgroundTask: UIBackgroundTaskIdentifier = .invalid

    var isHandedOff: Bool { activeHelperHandoffs > 0 }

    private init() {}

    /// Starts the local WireGuard loopback responder if enabled and not currently handed
    /// off to MadeiraJITHelper. Cheap and idempotent; safe at launch and on foreground.
    @discardableResult
    func ensure() -> Bool {
        guard enabled else {
            if running || madeira_wg_loopback_running() == 1 { stop() }
            return false
        }
        guard activeHelperHandoffs == 0 else { return false }
        if madeira_wg_loopback_running() == 1 {
            if !running || portBusy {
                running = true
                portBusy = false
            }
            return true
        }
        _ = madeira_wg_loopback_stop()
        let result = madeira_wg_loopback_start(Self.bind)
        switch result {
        case 0:
            running = true
            portBusy = false
            LogStore.shared.log("[jit-wg] answering the WireGuard Loopback profile on \(Self.bind)")
        case -3:
            running = false
            portBusy = true
            LogStore.shared.log("[jit-wg] \(Self.bind) is already in use by another app")
        default:
            running = false
            portBusy = false
            LogStore.shared.log("[jit-wg] could not start (\(result))", level: .error)
        }
        return result == 0
    }

    /// Stops BCD's responder synchronously and releases 127.0.0.1:51820.
    func stop() {
        stopRelay()
        reclaimGeneration &+= 1
        if madeira_wg_loopback_running() == 1 || running {
            _ = madeira_wg_loopback_stop()
            LogStore.shared.log("[jit-wg] stopped")
        }
        running = false
        portBusy = false
    }

    /// Transfers 127.0.0.1:51820 to MadeiraJITHelper before an `.enable` request.
    /// Returns the WireGuard app's last loopback socket ("127.0.0.1:port", or "" if
    /// no packet has arrived yet), or nil when WireGuard loopback is off, already handed
    /// off, or answered by another app.
    func handOff() -> String? {
        guard enabled, activeHelperHandoffs == 0 else { return nil }
        if madeira_wg_loopback_running() != 1 { _ = ensure() }
        guard madeira_wg_loopback_running() == 1 else { return nil }
        var buffer = [CChar](repeating: 0, count: 64)
        let length = madeira_wg_loopback_peer(&buffer, buffer.count)
        _ = madeira_wg_loopback_stop()
        activeHelperHandoffs += 1
        reclaimGeneration &+= 1
        running = false
        portBusy = false
        let peer = length > 0 ? String(cString: buffer) : ""
        LogStore.shared.log("[jit-wg] handed off to the JIT helper (peer=\(peer.isEmpty ? "pending" : "known"))")
        return peer
    }

    /// Called once the helper that took the handoff finishes (on success, error, cancel,
    /// or interruption) so BCD reclaims 127.0.0.1:51820 after the helper releases it.
    func reclaimAfterHelper() {
        guard activeHelperHandoffs > 0 else { return }
        activeHelperHandoffs -= 1
        guard activeHelperHandoffs == 0, enabled else { return }
        let generation = reclaimGeneration
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in
            MainActor.assumeIsolated {
                guard let self, self.reclaimGeneration == generation,
                      self.activeHelperHandoffs == 0, self.enabled else { return }
                if !self.ensure(), self.portBusy {
                    // Helper teardown can briefly still hold :51820; retry once before giving up.
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                        MainActor.assumeIsolated {
                            guard let self, self.reclaimGeneration == generation,
                                  self.activeHelperHandoffs == 0, self.enabled else { return }
                            _ = self.ensure()
                        }
                    }
                }
            }
        }
    }

    /// Moves 127.0.0.1:51820 into MadeiraJITHelper before opening an external debugger (StikDebug),
    /// because StikDebug suspends BCD's own threads when it attaches and during JIT pool allocation.
    /// No-op (calls `ready` immediately) when WireGuard loopback is off or the helper cannot run here.
    func startRelayForExternalDebugger(maxSeconds: Int = 900, ready: @escaping () -> Void) {
        guard enabled, MadeiraBuiltInJIT.isAvailable else {
            ready()
            return
        }
        if relayActive {
            beginRelayBackgroundTask()
            ready()
            return
        }
        guard let peer = handOff() else {
            ready()
            return
        }
        guard let control = WireGuardRelayControl() else {
            LogStore.shared.log("[jit-wg] couldn't open loopback control socket for StikDebug relay", level: .error)
            reclaimAfterHelper()
            ready()
            return
        }
        beginRelayBackgroundTask()
        relayControl = control
        relayActive = true

        var proceeded = false
        let proceedOnce: @MainActor () -> Void = {
            guard !proceeded else { return }
            proceeded = true
            ready()
        }

        control.acceptHelper(timeout: 10.0) {
            // The helper binds 127.0.0.1:51820 and initiates the WireGuard handshake before
            // connecting here; allow a short loopback round-trip before switching to StikDebug.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) {
                MainActor.assumeIsolated {
                    LogStore.shared.log("[jit-wg] helper relay ready for StikDebug")
                    proceedOnce()
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) {
            MainActor.assumeIsolated {
                if !proceeded {
                    LogStore.shared.log("[jit-wg] helper relay startup wait reached 2.5 s; opening StikDebug")
                    proceedOnce()
                }
            }
        }

        MadeiraBuiltInJIT.send(
            .wgRelay(targetPID: getpid(), wgPeer: peer, controlPort: control.port, maxSeconds: maxSeconds),
            started: {},
            completion: { [weak self] result in
                guard let self else { return }
                if self.relayControl === control {
                    self.relayControl = nil
                    self.relayActive = false
                    self.endRelayBackgroundTask()
                }
                control.close()
                self.reclaimAfterHelper()
                switch result {
                case .success(let response):
                    LogStore.shared.log("[jit-wg] helper relay finished (ok=\(response.success ? 1 : 0)): \(response.message)")
                case .failure(let failure):
                    LogStore.shared.log("[jit-wg] helper relay ended: \(failure.localizedDescription)", level: .error)
                }
                proceedOnce()
            }
        )
    }

    private func beginRelayBackgroundTask() {
        endRelayBackgroundTask()
        relayBackgroundTask = UIApplication.shared.beginBackgroundTask(withName: "bcd.wg-relay") { [weak self] in
            DispatchQueue.main.async {
                MainActor.assumeIsolated { self?.endRelayBackgroundTask() }
            }
        }
    }

    /// Ends the short foreground-switch background task once StikDebug returns to BCD, while
    /// leaving the helper relay itself running until the debugger detaches.
    func endRelayBackgroundTask() {
        guard relayBackgroundTask != .invalid else { return }
        let task = relayBackgroundTask
        relayBackgroundTask = .invalid
        UIApplication.shared.endBackgroundTask(task)
    }

    /// Closes the loopback TCP control socket so MadeiraJITHelper stops relaying and releases :51820.
    func stopRelay() {
        let hadRelay = relayActive || relayControl != nil
        relayActive = false
        let control = relayControl
        relayControl = nil
        endRelayBackgroundTask()
        control?.close()
        if hadRelay {
            LogStore.shared.log("[jit-wg] stopping helper relay")
        }
    }

    /// Launch-thread hook called right after the debugger detaches (or pool allocation aborts).
    nonisolated static func stopRelayAsync() {
        DispatchQueue.main.async {
            MainActor.assumeIsolated { shared.stopRelay() }
        }
    }

    /// Writes `BCD-Loopback.conf` in the temporary directory for the iOS Share Sheet.
    func configFileURL() -> URL? {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("BCD-Loopback.conf")
        do {
            try (Self.loopbackConfig + "\n").write(to: url, atomically: true, encoding: .utf8)
            return url
        } catch {
            LogStore.shared.log("[jit-wg] couldn't write BCD-Loopback.conf: \(error.localizedDescription)", level: .error)
            return nil
        }
    }
}

/// Loopback-only TCP control listener (`127.0.0.1:0`) for MadeiraJITHelper's `.wgRelay`.
/// While the accepted connection stays open (even when StikDebug suspends BCD's threads),
/// the helper keeps answering `127.0.0.1:51820`. Calling `close()` or exiting the process
/// delivers immediate TCP EOF so the helper stops and releases `:51820`.
private final class WireGuardRelayControl: @unchecked Sendable {
    let port: UInt16
    private let lock = NSLock()
    private var listenFD: Int32
    private var clientFD: Int32 = -1
    private var closed = false

    init?() {
        let fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard fd >= 0 else { return nil }
        var one: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let bound = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bound == 0, Darwin.listen(fd, 1) == 0 else {
            Darwin.close(fd)
            return nil
        }
        var assigned = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let named = withUnsafeMutablePointer(to: &assigned) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.getsockname(fd, $0, &len)
            }
        }
        guard named == 0, assigned.sin_port != 0 else {
            Darwin.close(fd)
            return nil
        }
        _ = fcntl(fd, F_SETFL, fcntl(fd, F_GETFL, 0) | O_NONBLOCK)
        self.listenFD = fd
        self.port = UInt16(bigEndian: assigned.sin_port)
    }

    func acceptHelper(timeout: TimeInterval = 10.0, onConnected: @escaping @Sendable () -> Void) {
        let lfd: Int32 = lock.withLock { closed ? -1 : listenFD }
        guard lfd >= 0 else { return }
        DispatchQueue.global(qos: .userInitiated).async { [self] in
            defer {
                let remaining: Int32 = lock.withLock {
                    let fd = listenFD
                    listenFD = -1
                    return fd
                }
                if remaining >= 0 { Darwin.close(remaining) }
            }
            let deadline = CFAbsoluteTimeGetCurrent() + timeout
            while CFAbsoluteTimeGetCurrent() < deadline {
                if lock.withLock({ closed }) { return }
                var pfd = pollfd(fd: lfd, events: Int16(POLLIN), revents: 0)
                let ready = poll(&pfd, 1, 50)
                if ready > 0 {
                    var peer = sockaddr_in()
                    var len = socklen_t(MemoryLayout<sockaddr_in>.size)
                    let accepted = withUnsafeMutablePointer(to: &peer) {
                        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                            Darwin.accept(lfd, $0, &len)
                        }
                    }
                    if accepted >= 0 {
                        if peer.sin_addr.s_addr != inet_addr("127.0.0.1") {
                            Darwin.close(accepted)
                            continue
                        }
                        var one: Int32 = 1
                        setsockopt(accepted, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
                        let keep: Bool = lock.withLock {
                            if closed { return false }
                            clientFD = accepted
                            return true
                        }
                        if !keep {
                            Darwin.close(accepted)
                            return
                        }
                        onConnected()
                        return
                    } else if errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR {
                        return
                    }
                } else if ready < 0, errno != EINTR {
                    return
                }
            }
        }
    }

    func close() {
        let cfd: Int32 = lock.withLock {
            closed = true
            let c = clientFD
            clientFD = -1
            return c
        }
        if cfd >= 0 {
            _ = Darwin.shutdown(cfd, SHUT_RDWR)
            Darwin.close(cfd)
        }
    }

    deinit {
        close()
        let lfd: Int32 = lock.withLock {
            let l = listenFD
            listenFD = -1
            return l
        }
        if lfd >= 0 { Darwin.close(lfd) }
    }
}
