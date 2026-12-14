// SPDX-License-Identifier: GPL-3.0-or-later
// Madeira Converter Exception: see LICENSE-EXCEPTION.md

import Foundation

/// Codable messages shared by Madeira and its JIT helper extension. Each travels as JSON
/// in an extension request's item (userInfo[itemKey]), to the helper and back.
struct MadeiraJITRequest: Codable, Sendable {
    static let itemKey = "madeira-jit-request"

    enum Operation: String, Codable, Sendable {
        case prepare
        case enable
        case resetDDI
        /// Holds the WireGuard loopback UDP peer in the helper extension process while an
        /// external debugger (StikDebug) suspends the main app's threads.
        case wgRelay
    }

    let operation: Operation
    let targetPID: Int32?
    let pairingData: Data?
    let scriptBase64: String?
    /// Built-in WireGuard loopback responder handoff (build/rppairing-ios/src/loopback.rs):
    /// when non-nil on an `.enable` or `.wgRelay` request, the helper takes over 127.0.0.1:51820
    /// while the debugger stops the main app's threads, initiating a handshake to this WireGuard
    /// peer socket ("127.0.0.1:port", or "" if none was seen yet). Optional for backward compatibility.
    var wgPeer: String? = nil
    /// Loopback TCP port (`127.0.0.1:<port>`) owned by the main app for `.wgRelay`: the helper
    /// connects and waits for EOF (or `relaySeconds`), releasing 127.0.0.1:51820 as soon as the
    /// main app closes the control socket after the debugger detaches (or if the main app exits).
    var relayControlPort: UInt16? = nil
    /// Maximum lifetime in seconds for `.wgRelay` (safety cap if control socket stays open).
    var relaySeconds: Int? = nil

    static func prepare(pairingData: Data) -> MadeiraJITRequest {
        MadeiraJITRequest(operation: .prepare, targetPID: nil,
                          pairingData: pairingData, scriptBase64: nil)
    }

    static func enable(targetPID: Int32, pairingData: Data,
                       scriptBase64: String) -> MadeiraJITRequest {
        MadeiraJITRequest(operation: .enable, targetPID: targetPID,
                          pairingData: pairingData, scriptBase64: scriptBase64)
    }

    static var resetDDI: MadeiraJITRequest {
        MadeiraJITRequest(operation: .resetDDI, targetPID: nil,
                          pairingData: nil, scriptBase64: nil)
    }

    static func wgRelay(targetPID: Int32, wgPeer: String, controlPort: UInt16,
                        maxSeconds: Int = 900) -> MadeiraJITRequest {
        MadeiraJITRequest(operation: .wgRelay, targetPID: targetPID,
                          pairingData: nil, scriptBase64: nil,
                          wgPeer: wgPeer, relayControlPort: controlPort,
                          relaySeconds: maxSeconds)
    }

    struct Response: Codable, Sendable {
        static let itemKey = "madeira-jit-response"
        let success: Bool
        let message: String
        let txmPresent: Bool?
    }
}
