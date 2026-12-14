// SPDX-License-Identifier: GPL-3.0-or-later
// Madeira Converter Exception: see LICENSE-EXCEPTION.md
// Portions copyright 2026 alantangok: code taken from https://github.com/willfaust/Madeira (pull request #541)
// under GPL-3.0-or-later and modified for BCD in November 2026. See THIRD-PARTY-NOTICES.md.

// Madeira's JIT helper: a classic app extension that Madeira starts by its bundle ID
// (app/Madeira/JITBuiltInHost.swift), so a sideloader's renamed install still finds it.
// One MadeiraJITRequest per extension request, answered when the request completes.

import Darwin
import Foundation
// libmadeira_rppairing.a (WireGuard loopback handoff) links against Security and SystemConfiguration.
import Security
import SystemConfiguration
#if !targetEnvironment(simulator)
import StikJIT
#endif

#if targetEnvironment(simulator)
private struct DDIPaths {
    static func `default`(in directory: URL) -> DDIPaths { DDIPaths() }
}

private enum StikJIT {
    enum Script { case customBase64(String) }
    struct DeviceSecurityState { let isTXMPresent: Bool? }
    enum PreparationStage { case unavailable }
    enum JITReadiness {
        case unreachable(reason: String)
        case preparationFailed(reason: String)
        case ready(DeviceSecurityState)
    }

    static var isTXMPresent: Bool? { nil }
    static func prepareDevice(pairingFile: URL, paths: DDIPaths,
                              progress: (PreparationStage) -> Void) -> JITReadiness {
        .unreachable(reason: "Built-in JIT works only on a real device, not in the simulator.")
    }
    static func enableJIT(targetPID: Int32, pairingFile: URL, ddiPaths: DDIPaths,
                          script: Script, forceScript: Bool,
                          preparationProgress: (PreparationStage) -> Void,
                          progress: (String) -> Void) throws {
        throw NSError(domain: "MadeiraJITHelper", code: 100,
                      userInfo: [NSLocalizedDescriptionKey:
                        "Built-in JIT works only on a real device, not in the simulator."])
    }
    static func resetCachedDDI(at paths: DDIPaths) throws {}
    static func isDDIMounted(pairingFile: URL) throws -> Bool { false }
}
#endif

#if os(iOS) && !targetEnvironment(simulator)
// build/rppairing-ios/src/loopback.rs, linked from libmadeira_rppairing.a on iOS device builds.
@_silgen_name("madeira_wg_loopback_start_to")
private func madeira_wg_loopback_start_to(_ bind: UnsafePointer<CChar>?, _ peer: UnsafePointer<CChar>?) -> Int32
@_silgen_name("madeira_wg_loopback_stop")
private func madeira_wg_loopback_stop() -> Int32

/// Answers the WireGuard app's Loopback profile from the helper process while `.enable`
/// attaches a debugger (which suspends the main app's own responder thread).
private enum HelperWireGuardLoopback {
    static func begin(peer: String?) -> Bool {
        guard let peer else { return false }
        let result = madeira_wg_loopback_start_to("127.0.0.1:51820", peer.isEmpty ? nil : peer)
        NSLog("[MadeiraJIT] WireGuard loopback in helper: result=%d peer=%@", result, peer.isEmpty ? "pending" : "known")
        return result == 0
    }

    static func end() {
        _ = madeira_wg_loopback_stop()
    }

    /// Runs the WireGuard loopback responder in this helper process for StikDebug until the
    /// main app closes its loopback TCP control socket on `controlPort` (after debugger detach,
    /// failure, or app exit), or `maxSeconds` elapses. Staying blocked on `poll`/`recv` keeps
    /// the tunnel alive even while StikDebug suspends all threads in the main app.
    static func relay(peer: String?, controlPort: UInt16?, maxSeconds: Int) -> MadeiraJITRequest.Response {
        let clampedSeconds = max(5, min(maxSeconds, 1800))
        guard let controlPort, controlPort > 0 else {
            return .init(success: false, message: "WireGuard relay is missing its control port.", txmPresent: nil)
        }
        guard begin(peer: peer ?? "") else {
            return .init(success: false, message: "The JIT helper couldn't bind the WireGuard loopback port.", txmPresent: nil)
        }
        defer { end() }

        let fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard fd >= 0 else {
            return .init(success: false, message: "WireGuard relay couldn't open its control socket.", txmPresent: nil)
        }
        defer { close(fd) }

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = controlPort.bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let connected = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard connected == 0 else {
            NSLog("[MadeiraJIT] WireGuard relay control connect failed: errno=%d", errno)
            return .init(success: false, message: "WireGuard relay stopped before the app connected.", txmPresent: nil)
        }

        NSLog("[MadeiraJIT] WireGuard relay active (max %ds)", clampedSeconds)
        let deadline = CFAbsoluteTimeGetCurrent() + Double(clampedSeconds)
        var byte: UInt8 = 0
        while CFAbsoluteTimeGetCurrent() < deadline {
            let remainingMs = Int32(max(1, min(1000, (deadline - CFAbsoluteTimeGetCurrent()) * 1000)))
            var pfd = pollfd(fd: fd, events: Int16(POLLIN | POLLHUP | POLLERR), revents: 0)
            let ready = poll(&pfd, 1, remainingMs)
            if ready > 0 {
                let got = recv(fd, &byte, 1, 0)
                if got <= 0 { break }   // EOF or reset: main app finished or exited
            } else if ready < 0, errno != EINTR {
                break
            }
        }
        NSLog("[MadeiraJIT] WireGuard relay ended cleanly")
        return .init(success: true, message: "WireGuard loopback relay finished.", txmPresent: nil)
    }
}
#endif

private enum MadeiraJITWork {
    /// One request at a time, as the XPC handler ran them before.
    static let queue = DispatchQueue(label: "com.willfaust.madeora.jit-helper")
    /// Dedicated queue for long-lived `.wgRelay` requests so they never block `.prepare`/`.enable`/`.resetDDI`.
    static let relayQueue = DispatchQueue(label: "com.willfaust.madeora.jit-helper.wg-relay")

    /// Another preparation may install the cryptex after StikJIT's initial check
    /// ("system: cryptex already exists", com.apple.security.cryptex 17).
    /// Verify that it is now mounted, then retry the normal operation just once.
    static func retryInstalledCryptex<T>(verifyMounted: () throws -> Bool,
                                        operation: () throws -> T) throws -> T {
        do { return try operation() }
        catch {
            let message = error.localizedDescription.lowercased()
            guard message.contains("cryptexd("), message.contains("routine: \"install\""),
                  message.contains("system: cryptex already exists:"),
                  message.contains("com.apple.security.cryptex: 17)"),
                  (try? verifyMounted()) == true else { throw error }
            NSLog("[MadeiraJIT] DDI cryptex already installed and mounted; retrying once")
            return try operation()
        }
    }

    static func handle(_ request: MadeiraJITRequest) -> MadeiraJITRequest.Response {
        let manager = FileManager.default
        let root = manager.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("StikJIT", isDirectory: true)
        let paths = DDIPaths.default(in: root)
        #if os(iOS) && !targetEnvironment(simulator)
        let answeringWG = request.operation == .enable && HelperWireGuardLoopback.begin(peer: request.wgPeer)
        defer { if answeringWG { HelperWireGuardLoopback.end() } }
        #endif

        do {
            if request.operation == .wgRelay {
                #if os(iOS) && !targetEnvironment(simulator)
                return HelperWireGuardLoopback.relay(peer: request.wgPeer,
                                                     controlPort: request.relayControlPort,
                                                     maxSeconds: request.relaySeconds ?? 900)
                #else
                return .init(success: false,
                             message: "Built-in JIT works only on a real device, not in the simulator.",
                             txmPresent: nil)
                #endif
            }
            try manager.createDirectory(at: root, withIntermediateDirectories: true)
            if request.operation == .resetDDI {
                try StikJIT.resetCachedDDI(at: paths)
                return .init(success: true,
                             message: "The cached Developer Disk Image was cleared.",
                             txmPresent: StikJIT.isTXMPresent)
            }

            guard let pairingData = request.pairingData, !pairingData.isEmpty else {
                throw NSError(domain: "MadeiraJITHelper", code: 1,
                              userInfo: [NSLocalizedDescriptionKey: "No pairing file came with the request."])
            }
            let pairingURL = root.appendingPathComponent("pairingFile-\(UUID().uuidString).plist")
            try pairingData.write(to: pairingURL, options: .atomic)
            defer { try? manager.removeItem(at: pairingURL) }

            switch request.operation {
            case .prepare:
                let readiness = try retryInstalledCryptex(verifyMounted: {
                    try StikJIT.isDDIMounted(pairingFile: pairingURL)
                }) {
                    let state = StikJIT.prepareDevice(
                        pairingFile: pairingURL, paths: paths,
                        progress: { NSLog("[MadeiraJIT] prepare: %@", String(describing: $0)) })
                    if case .preparationFailed(let reason) = state {
                        throw NSError(domain: "MadeiraJITHelper", code: 3,
                                      userInfo: [NSLocalizedDescriptionKey: reason])
                    }
                    return state
                }
                switch readiness {
                case .ready(let security):
                    return .init(success: true,
                                 message: "All set: this device answers through the local connection, and the Developer Disk Image is ready.",
                                 txmPresent: security.isTXMPresent)
                case .unreachable(let reason), .preparationFailed(let reason):
                    return .init(success: false, message: reason,
                                 txmPresent: StikJIT.isTXMPresent)
                @unknown default:
                    return .init(success: false,
                                 message: "StikJIT reported a preparation state BCD doesn't recognize.",
                                 txmPresent: StikJIT.isTXMPresent)
                }
            case .enable:
                guard let targetPID = request.targetPID,
                      let scriptBase64 = request.scriptBase64,
                      !scriptBase64.isEmpty else {
                    throw NSError(domain: "MadeiraJITHelper", code: 2,
                                  userInfo: [NSLocalizedDescriptionKey:
                                    "The request is missing the target process or BCD's JIT script."])
                }
                // madeira-bcd: no retry here (upstream #541 retries this call too). Enable attaches a debugger to BCD, and a retry
                // that ran while another debugger session was live would attach a second one (U1 counter-review F1). The app joins
                // overlapping Enables (JITBuiltInHost.swift, MadeiraBuiltInJIT.start); a duplicate install is reported as before.
                try StikJIT.enableJIT(
                    targetPID: targetPID,
                    pairingFile: pairingURL,
                    ddiPaths: paths,
                    script: .customBase64(scriptBase64),
                    forceScript: true,
                    preparationProgress: {
                        NSLog("[MadeiraJIT] prepare: %@", String(describing: $0))
                    },
                    progress: { NSLog("[MadeiraJIT] %@", $0) })
                return .init(success: true,
                             message: "BCD detached cleanly from its built-in JIT helper.",
                             txmPresent: StikJIT.isTXMPresent)
            case .resetDDI, .wgRelay:
                preconditionFailure("Handled above")
            }
        } catch {
            return .init(success: false, message: error.localizedDescription,
                         txmPresent: StikJIT.isTXMPresent)
        }
    }
}

/// NSExtensionPrincipalClass (Info.plist). The request arrives as JSON in the first input
/// item; the response goes back as JSON in the item the request completes with. Enable
/// completes only when Madeira's script has detached, so the request, and this process,
/// last as long as the debugger does.
@objc(MadeiraJITHelperHandler)
final class MadeiraJITHelperHandler: NSObject, NSExtensionRequestHandling {
    func beginRequest(with context: NSExtensionContext) {
        let info = (context.inputItems.first as? NSExtensionItem)?.userInfo
        let data = info?[MadeiraJITRequest.itemKey] as? Data
        let decoded = data.flatMap { try? JSONDecoder().decode(MadeiraJITRequest.self, from: $0) }
        let targetQueue = decoded?.operation == .wgRelay ? MadeiraJITWork.relayQueue : MadeiraJITWork.queue
        targetQueue.async {
            let response: MadeiraJITRequest.Response
            if let request = decoded {
                response = MadeiraJITWork.handle(request)
            } else {
                response = .init(success: false, message: "The JIT helper didn't get a request from BCD.",
                                 txmPresent: nil)
            }
            let item = NSExtensionItem()
            item.userInfo = [MadeiraJITRequest.Response.itemKey: (try? JSONEncoder().encode(response)) ?? Data()]
            context.completeRequest(returningItems: [item], completionHandler: nil)
        }
    }
}
