// SPDX-License-Identifier: GPL-3.0-only
// Portions copyright 2026 le0-VV: live logs over the local Wi-Fi, from thebcd69/bcd-games pull request #71 and #85 (strict path match; BCD kept the key mandatory and added Keychain persistence)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Darwin
import dnssd
import Foundation
import Network
import Security

/// Serves the current raw log without depending on the UI log reader or its filters.
final class BCDLiveLogServer: @unchecked Sendable {
    typealias StatusHandler = @Sendable (Result<URL, Error>) -> Void

    struct IPv4Network: Equatable {
        let address: IPv4Address
        let netmask: IPv4Address

        func contains(_ peer: IPv4Address) -> Bool {
            zip(zip(address.rawValue, peer.rawValue), netmask.rawValue).allSatisfy { addresses, mask in
                (addresses.0 & mask) == (addresses.1 & mask)
            }
        }
    }

    private final class Client: @unchecked Sendable {
        let connection: NWConnection
        var request = Data()
        var file: FileHandle?

        init(_ connection: NWConnection) { self.connection = connection }
    }

    private struct IPv4Lookup {
        var addresses: Set<IPv4Address> = []
        var moreComing = true
        var failed = false
    }

    private static let endOfHeaders = Data("\r\n\r\n".utf8)
    private static let requestLimit = 4096
    static let defaultPort = NWEndpoint.Port(rawValue: BCDLiveLogPreferences.defaultPort)!
    private let queue = DispatchQueue(label: "bcd.live-logs", qos: .utility)
    private let logURL: URL
    let network: IPv4Network
    let interface: NWInterface?
    private var listener: NWListener
    private var replayBytes: UInt64
    private var registration: NWEndpoint?
    private var hostname: String?
    private var clients: [ObjectIdentifier: Client] = [:]
    private var stopped = false
    /// madeira-bcd: the key every request must carry (`/api/log?k=<key>`), new for each listener by default or reused from Keychain when opted in.
    /// Anyone on the same Wi-Fi can reach the port, and the raw log holds account names and paths: only the URL the Settings row copies reads it.
    let key: String

    init(logURL: URL, network: IPv4Network, interface: NWInterface?, port: NWEndpoint.Port = BCDLiveLogServer.defaultPort,
         replayBytes: UInt64 = BCDLiveLogPreferences().historyBytes, key: String = BCDLiveLogServer.newKey(),
         status: @escaping StatusHandler) throws {
        self.logURL = logURL
        self.network = network
        self.interface = interface
        self.replayBytes = replayBytes
        self.key = key
        var retryIfBusy = port != .any
        do {
            listener = try Self.makeListener(network.address, interface: interface, port: port)
        } catch NWError.posix(.EADDRINUSE) where retryIfBusy {
            listener = try Self.makeListener(network.address, interface: interface, port: .any)
            retryIfBusy = false
        }
        startListener(listener, retryIfBusy: retryIfBusy, status: status)
    }

    /// 32 hexadecimal digits (128 bits) from the system's random source.
    static func newKey() -> String {
        var bytes = [UInt8](repeating: 0, count: 16)
        if SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) != errSecSuccess {
            var generator = SystemRandomNumberGenerator()
            for i in bytes.indices { bytes[i] = UInt8.random(in: 0...255, using: &generator) }
        }
        return bytes.map { String(format: "%02x", $0) }.joined()
    }

    private static let persistentKeyService = "com.bcd.livelog.key"
    private static let persistentKeyAccount = "key"

    static func savedPersistentKey() -> String? {
        let query: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: persistentKeyService,
            kSecAttrAccount: persistentKeyAccount,
            kSecReturnData: true,
            kSecMatchLimit: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data,
              let value = String(data: data, encoding: .utf8),
              value.count == 32,
              value.allSatisfy(\.isHexDigit) else { return nil }
        return value
    }

    @discardableResult
    static func savePersistentKey(_ key: String) -> Bool {
        let data = Data(key.utf8)
        let query: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: persistentKeyService,
            kSecAttrAccount: persistentKeyAccount,
        ]
        let attributes: [CFString: Any] = [
            kSecValueData: data,
            kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let updated = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if updated == errSecSuccess { return true }
        if updated == errSecItemNotFound {
            var entry = query
            entry[kSecValueData] = data
            entry[kSecAttrAccessible] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            return SecItemAdd(entry as CFDictionary, nil) == errSecSuccess
        }
        return false
    }

    static func deletePersistentKey() {
        let query: [CFString: Any] = [
            kSecClass: kSecClassGenericPassword,
            kSecAttrService: persistentKeyService,
            kSecAttrAccount: persistentKeyAccount,
        ]
        SecItemDelete(query as CFDictionary)
    }

    /// The request line's target compared with the key's in time that does not depend on where they differ.
    static func targetMatches(_ target: Substring, key: String) -> Bool {
        let expected = Array("/api/log?k=\(key)".utf8), given = Array(target.utf8)
        guard expected.count == given.count else { return false }
        var difference: UInt8 = 0
        for i in expected.indices { difference |= expected[i] ^ given[i] }
        return difference == 0
    }

    private static func makeListener(_ address: IPv4Address, interface: NWInterface?, port: NWEndpoint.Port) throws -> NWListener {
        let parameters = NWParameters.tcp
        parameters.requiredInterface = interface
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(address), port: port)
        return try NWListener(using: parameters)
    }

    private func startListener(_ listener: NWListener, retryIfBusy: Bool, status: @escaping StatusHandler) {
        if let interface {
            // A new instance name avoids reusing another device's cached service record.
            listener.service = NWListener.Service(name: "BCD Live Logs \(UUID().uuidString)", type: "_http._tcp", domain: "local.",
                                                  txtRecord: NWTXTRecord(["path": "/api/log"]))
            listener.serviceRegistrationUpdateHandler = { [weak self, weak listener] change in
                guard let self, self.listener === listener else { return }
                self.updateRegistration(change, interfaceIndex: UInt32(interface.index), status: status)
            }
        }
        listener.newConnectionHandler = { [weak self, weak listener] connection in
            guard let self, self.listener === listener else { connection.cancel(); return }
            self.accept(connection)
        }
        listener.stateUpdateHandler = { [weak self, weak listener] state in
            guard let self, !self.stopped, self.listener === listener else { return }
            switch state {
            case .ready:
                self.reportURL(status)
            case .failed(let error), .waiting(let error):
                if retryIfBusy, case .posix(.EADDRINUSE) = error {
                    self.startOnAvailablePort(status)
                } else {
                    self.closeAll()
                    status(.failure(error))
                }
            default:
                break
            }
        }
        listener.start(queue: queue)
    }

    deinit { closeAll() }

    func stop() { queue.async { self.closeAll() } }

    func setReplayBytes(_ count: UInt64) { queue.async { self.replayBytes = count } }

    private func startOnAvailablePort(_ status: @escaping StatusHandler) {
        do {
            let replacement = try Self.makeListener(network.address, interface: interface, port: .any)
            closeListener()
            listener = replacement
            startListener(replacement, retryIfBusy: false, status: status)
        } catch {
            closeAll()
            status(.failure(error))
        }
    }

    private func reportURL(_ status: StatusHandler) {
        guard let port = listener.port,
              let url = URL(string: "http://\(hostname ?? String(describing: network.address)):\(port.rawValue)/api/log?k=\(key)") else {
            closeAll()
            status(.failure(NWError.posix(.EADDRNOTAVAIL)))
            return
        }
        status(.success(url))
    }

    private func updateRegistration(_ change: NWListener.ServiceRegistrationChange, interfaceIndex: UInt32,
                                    status: @escaping StatusHandler) {
        guard !stopped else { return }
        switch change {
        case .add(let endpoint):
            registration = endpoint
            let address = network.address
            DispatchQueue.global(qos: .utility).async { [weak self] in
                guard let hostname = Self.resolveHostname(endpoint, interfaceIndex: interfaceIndex, address: address) else { return }
                self?.queue.async { [weak self] in
                    guard let self, !self.stopped, self.registration == endpoint else { return }
                    self.hostname = hostname
                    if self.listener.port != nil { self.reportURL(status) }
                }
            }
        case .remove(let endpoint):
            guard registration == endpoint else { return }
            registration = nil
            hostname = nil
            if listener.port != nil { reportURL(status) }
        @unknown default:
            break
        }
    }

    private static func resolveHostname(_ endpoint: NWEndpoint, interfaceIndex: UInt32, address: IPv4Address) -> String? {
        guard case let .service(name, type, domain, _) = endpoint else { return nil }
        var hostname: String?
        let qualifiedHostname = withUnsafeMutablePointer(to: &hostname) { result -> String? in
            var service: DNSServiceRef?
            let error = DNSServiceResolve(&service, 0, interfaceIndex, name, type, domain, { _, _, _, error, _, host, _, _, _, context in
                guard error == kDNSServiceErr_NoError, let host, let context else { return }
                context.assumingMemoryBound(to: String?.self).pointee = String(cString: host)
            }, result)
            guard error == kDNSServiceErr_NoError, let service else { return nil }
            defer { DNSServiceRefDeallocate(service) }
            return processDNSResult(service, until: .now() + .seconds(2)) ? result.pointee : nil
        }
        guard let qualifiedHostname, qualifiedHostname.lowercased().hasSuffix(".local.") else { return nil }
        return validatedHostname(qualifiedHostname, for: address,
                                 resolvedAddresses: resolveIPv4Addresses(qualifiedHostname, interfaceIndex: interfaceIndex))
    }

    static func validatedHostname(_ qualifiedHostname: String, for address: IPv4Address,
                                  resolvedAddresses: Set<IPv4Address>) -> String? {
        guard qualifiedHostname.lowercased().hasSuffix(".local."), resolvedAddresses == [address] else { return nil }
        return String(qualifiedHostname.dropLast())
    }

    private static func resolveIPv4Addresses(_ hostname: String, interfaceIndex: UInt32) -> Set<IPv4Address> {
        var lookup = IPv4Lookup()
        return withUnsafeMutablePointer(to: &lookup) { result in
            var service: DNSServiceRef?
            let error = DNSServiceGetAddrInfo(&service, 0, interfaceIndex, UInt32(kDNSServiceProtocol_IPv4), hostname, {
                _, flags, _, error, _, socket, _, context in
                guard let context else { return }
                let result = context.assumingMemoryBound(to: BCDLiveLogServer.IPv4Lookup.self)
                guard error == kDNSServiceErr_NoError, let address = BCDLiveLogServer.ipv4(socket) else {
                    result.pointee.failed = true
                    return
                }
                if flags & UInt32(kDNSServiceFlagsAdd) != 0 {
                    result.pointee.addresses.insert(address)
                } else {
                    result.pointee.addresses.remove(address)
                }
                result.pointee.moreComing = flags & UInt32(kDNSServiceFlagsMoreComing) != 0
            }, result)
            guard error == kDNSServiceErr_NoError, let service else { return [] }
            defer { DNSServiceRefDeallocate(service) }
            let deadline = DispatchTime.now() + .seconds(2)
            while result.pointee.moreComing {
                guard processDNSResult(service, until: deadline), !result.pointee.failed else { return [] }
            }
            return result.pointee.addresses
        }
    }

    private static func processDNSResult(_ service: DNSServiceRef, until deadline: DispatchTime) -> Bool {
        let now = DispatchTime.now().uptimeNanoseconds
        guard now < deadline.uptimeNanoseconds else { return false }
        let timeout = Int32((deadline.uptimeNanoseconds - now + 999_999) / 1_000_000)
        var descriptor = pollfd(fd: DNSServiceRefSockFD(service), events: Int16(POLLIN), revents: 0)
        return poll(&descriptor, 1, timeout) > 0 && descriptor.revents & Int16(POLLIN) != 0
            && DNSServiceProcessResult(service) == kDNSServiceErr_NoError
    }

    private func closeAll() {
        stopped = true
        closeListener()
    }

    private func closeListener() {
        listener.cancel()
        registration = nil
        hostname = nil
        for client in clients.values { client.connection.cancel() }
        clients.removeAll()
    }

    private func close(_ client: Client) {
        clients.removeValue(forKey: ObjectIdentifier(client.connection))
        client.connection.cancel()
    }

    private func accept(_ connection: NWConnection) {
        guard !stopped, clients.count < 4,
              case .hostPort(.ipv4(let peer), _) = connection.endpoint, network.contains(peer) else {
            connection.cancel()
            return
        }
        let client = Client(connection)
        clients[ObjectIdentifier(connection)] = client
        connection.stateUpdateHandler = { [weak self, weak client] state in
            guard let client else { return }
            if case .failed = state { self?.close(client) }
        }
        connection.start(queue: queue)
        readRequest(client)
        queue.asyncAfter(deadline: .now() + 5) { [weak self, weak client] in
            guard let client, client.file == nil else { return }
            self?.close(client)
        }
    }

    private func readRequest(_ client: Client) {
        client.connection.receive(minimumIncompleteLength: 1, maximumLength: Self.requestLimit - client.request.count) {
            [weak self, weak client] data, _, complete, error in
            guard let self, let client else { return }
            guard error == nil, let data else { self.close(client); return }
            client.request.append(data)
            if let headers = client.request.range(of: Self.endOfHeaders) {
                self.respond(to: client, headers: client.request.prefix(upTo: headers.lowerBound))
            } else if complete || client.request.count >= Self.requestLimit {
                self.reject(client, status: "400 Bad Request")
            } else {
                self.readRequest(client)
            }
        }
    }

    private func respond(to client: Client, headers: Data) {
        client.request = Data()
        let lines = String(decoding: headers, as: UTF8.self).components(separatedBy: "\r\n")
        let request = (lines.first ?? "").split(separator: " ", omittingEmptySubsequences: false)
        guard request.count == 3, request[0] == "GET", request[2] == "HTTP/1.0" || request[2] == "HTTP/1.1" else {
            reject(client, status: "400 Bad Request")
            return
        }
        let legacy = request[2] == "HTTP/1.0"
        guard request[1].prefix(while: { $0 != "?" }) == "/api/log" else {
            reject(client, status: "404 Not Found")
            return
        }
        // madeira-bcd: no key or a wrong one reads nothing (the URL the Settings row copies carries it).
        guard Self.targetMatches(request[1], key: key) else {
            reject(client, status: "403 Forbidden")
            return
        }
        let hosts = lines.dropFirst().filter { $0.lowercased().hasPrefix("host:") }
        guard (legacy && hosts.isEmpty) || (hosts.count == 1 && allowsHost(hosts[0].dropFirst(5))) else {
            reject(client, status: "403 Forbidden")
            return
        }

        do {
            let file = try FileHandle(forReadingFrom: logURL)
            let end = try file.seekToEnd()
            try file.seek(toOffset: end - min(end, replayBytes))
            client.file = file
        } catch {
            reject(client, status: "500 Internal Server Error")
            return
        }

        let response = "Content-Type: text/plain; charset=utf-8\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\n"
        send(client, data: Self.response("200 OK", headers: response))
        // A quiet log still needs to notice when the reader closes its connection.
        client.connection.receive(minimumIncompleteLength: 1, maximumLength: 1) { [weak self, weak client] _, _, _, _ in
            guard let client else { return }
            self?.close(client)
        }
    }

    private func allowsHost(_ value: Substring) -> Bool {
        // Match the listener's own addresses to block public DNS rebinding.
        let parts = value.trimmingCharacters(in: .whitespaces).lowercased().split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 1 || (parts.count == 2 && UInt16(parts[1]) == listener.port?.rawValue) else { return false }
        let host = parts[0].hasSuffix(".") ? parts[0].dropLast() : parts[0]
        return host == String(describing: network.address) || String(host) == hostname?.lowercased()
    }

    private static func response(_ status: String, headers: String) -> Data {
        Data("HTTP/1.1 \(status)\r\nConnection: close\r\nCache-Control: no-store\r\n\(headers)\r\n".utf8)
    }

    private func reject(_ client: Client, status: String) {
        client.connection.send(content: Self.response(status, headers: "Content-Length: 0\r\n"),
                               contentContext: .finalMessage, isComplete: true, completion: .contentProcessed { [weak self, weak client] _ in
            guard let client else { return }
            self?.close(client)
        })
    }

    private func send(_ client: Client, data: Data) {
        client.connection.send(content: data, completion: .contentProcessed { [weak self, weak client] error in
            guard let self, let client else { return }
            if error == nil { self.tail(client) } else { self.close(client) }
        })
    }

    private func tail(_ client: Client) {
        guard let file = client.file else { return }
        do {
            if let data = try file.read(upToCount: 32 * 1024), !data.isEmpty {
                send(client, data: data)
            } else {
                if logWasReplaced(file) { client.file = try FileHandle(forReadingFrom: logURL) }
                queue.asyncAfter(deadline: .now() + .milliseconds(250)) { [weak self, weak client] in
                    guard let client else { return }
                    self?.tail(client)
                }
            }
        } catch {
            close(client)
        }
    }

    private func logWasReplaced(_ file: FileHandle) -> Bool {
        // Settings' Clear Log replaces the file while an existing reader has it open.
        var openFile = stat(), currentFile = stat()
        return fstat(file.fileDescriptor, &openFile) == 0 && stat(logURL.path, &currentFile) == 0
            && (openFile.st_dev != currentFile.st_dev || openFile.st_ino != currentFile.st_ino)
    }

    static func ipv4Network(on interface: NWInterface) -> IPv4Network? {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0, let first = list else { return nil }
        defer { freeifaddrs(first) }
        var entry: UnsafeMutablePointer<ifaddrs>? = first
        while let current = entry?.pointee {
            entry = current.ifa_next
            guard String(cString: current.ifa_name) == interface.name,
                  let address = ipv4(current.ifa_addr), let netmask = ipv4(current.ifa_netmask),
                  netmask.rawValue.contains(where: { $0 != 0 }) else { continue }
            return IPv4Network(address: address, netmask: netmask)
        }
        return nil
    }

    private static func ipv4(_ socket: UnsafePointer<sockaddr>?) -> IPv4Address? {
        guard let socket, socket.pointee.sa_family == sa_family_t(AF_INET) else { return nil }
        let address = socket.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr }
        return withUnsafeBytes(of: address) { IPv4Address(Data($0)) }
    }
}
