#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Portions copyright 2026 le0-VV: from thebcd69/bcd-games pull request #71 (BCD added the key's cases)
# BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.
"""Check live logs over macOS loopback TCP and restoration of saved preferences."""

from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from select import select
from socket import create_connection, socket
from urllib.parse import urlsplit
import os
import re
import subprocess
import sys
import tempfile
import unittest


APP = Path(__file__).resolve().parents[2] / "app/Madeira"
SERVER = APP / "BCDLiveLogServer.swift"
TIMEOUT = 5
HARNESS = r"""
import Combine
import Foundation
import Network

func reply(_ message: String) {
    FileHandle.standardOutput.write(Data((message + "\n").utf8))
}

let logURL = URL(fileURLWithPath: CommandLine.arguments[1])

struct LogStore {
    static let shared = LogStore()
    var logFileURL: URL { logURL }
}

@MainActor func checkSavedAccess() {
    let suite = "bcd.live-log-check.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: suite)!
    defer { defaults.removePersistentDomain(forName: suite) }

    do {
        let access = BCDLiveLogAccess(defaults: defaults)
        access.restore()
        precondition(!access.state.isOn, "Live log access must default to off")
        precondition(access.preferences.requiresKey, "The key must default to required")
        precondition(access.preferences.port == 8766)
        precondition(access.preferences.historyMB == 1 && access.preferences.historyBytes == 1_000_000)
        access.setPort(9876)
        access.setHistoryMB(5)
        access.setPort(0)
        access.setHistoryMB(6)
        precondition(access.preferences.port == 9876 && access.preferences.historyMB == 5)
        access.setRequiresKey(false)
        precondition(!access.state.isOn && !access.preferences.requiresKey)
        access.setEnabled(true)
        precondition(access.state.isOn)
    }
    do {
        let access = BCDLiveLogAccess(defaults: UserDefaults(suiteName: suite)!)
        precondition(access.preferences.port == 9876)
        precondition(access.preferences.historyMB == 5 && access.preferences.historyBytes == 5_000_000)
        precondition(!access.preferences.requiresKey, "A new controller must preserve the key opt-out")
        access.restore()
        guard case .starting = access.state else {
            preconditionFailure("A new controller must start live log access after opt-in")
        }
        access.setRequiresKey(true)
        access.setEnabled(false)
        precondition(!access.state.isOn)
    }
    let access = BCDLiveLogAccess(defaults: UserDefaults(suiteName: suite)!)
    access.restore()
    precondition(!access.state.isOn, "A new controller must preserve an explicit opt-out")
    precondition(access.preferences.requiresKey, "A new controller must preserve re-enabling the key")
}

MainActor.assumeIsolated { checkSavedAccess() }

precondition(BCDLiveLogServer.defaultPort.rawValue == 8766)
let network = BCDLiveLogServer.IPv4Network(address: .loopback, netmask: IPv4Address("255.0.0.0")!)
let subnet = BCDLiveLogServer.IPv4Network(address: IPv4Address("192.168.42.65")!,
                                          netmask: IPv4Address("255.255.255.192")!)
let macAddress = IPv4Address("192.168.42.66")!
precondition(subnet.contains(macAddress))
precondition(!subnet.contains(IPv4Address("192.168.42.63")!))
precondition(!subnet.contains(IPv4Address("192.168.42.128")!))

let validateHostname = BCDLiveLogServer.validatedHostname
let hostname = "iphone.local."
precondition(validateHostname(hostname, subnet.address, [subnet.address]) == "iphone.local")
precondition(validateHostname(hostname, subnet.address, [macAddress]) == nil)
precondition(validateHostname(hostname, subnet.address, [subnet.address, macAddress]) == nil)
precondition(validateHostname(hostname, subnet.address, []) == nil)
precondition(validateHostname("iphone.example.", subnet.address, [subnet.address]) == nil)

var server: BCDLiveLogServer?
while let line = readLine() {
    let command = line.split(separator: " ")
    switch command[0] {
    case "start":
        let port = NWEndpoint.Port(rawValue: UInt16(command[1])!)!
        server = try BCDLiveLogServer(logURL: logURL, network: network, interface: nil, port: port,
                                      requiresKey: command.last != "keyless") { result in
            switch result {
            case .success(let url): reply(url.absoluteString)
            case .failure(let error): fatalError("Listener failed: \(error)")
            }
        }
    case "key":
        server!.setRequiresKey(command[1] == "required")
    case "history":
        server!.setReplayBytes(UInt64(command[1])!)
        reply("updated")
    case "stop":
        server?.stop()
        server = nil
        reply("stopped")
    default:
        fatalError("Unknown command: \(line)")
    }
}
"""


def swift_declaration(filename, marker):
    text = (APP / filename).read_text()
    start = text.index(marker)
    return text[start:text.index("\n}", start) + 2]


@contextmanager
def request(endpoint, target=None, host=None):
    connection = HTTPConnection(endpoint.hostname, endpoint.port, timeout=TIMEOUT)
    try:
        headers = {"Host": host} if host is not None else {}
        request_target = endpoint.path + ("?" + endpoint.query if endpoint.query else "")
        connection.request("GET", target if target is not None else request_target, headers=headers)
        with connection.getresponse() as response:
            yield response
    finally:
        connection.close()


class LiveLogServerTest(unittest.TestCase):
    def command(self, server, command):
        server.stdin.write(command + "\n")
        server.stdin.flush()
        self.assertTrue(select([server.stdout], [], [], TIMEOUT)[0], f"No reply to {command}")
        line = server.stdout.readline()
        self.assertTrue(line, f"Server exited during {command}")
        return line.strip()

    def start(self, server, port):
        endpoint = urlsplit(self.command(server, f"start {port}"))
        self.assertEqual((endpoint.scheme, endpoint.hostname, endpoint.path), ("http", "127.0.0.1", "/api/log"))
        # madeira-bcd: the copied URL carries the key, 32 hexadecimal digits, new for each start
        self.assertRegex(endpoint.query, r"^k=[0-9a-f]{32}$")
        self.assertGreater(endpoint.port, 0)
        return endpoint

    def assert_rejected(self, endpoint, status, *, target=None, host=None):
        with request(endpoint, target, host) as response:
            self.assertEqual(response.status, status)
            self.assertEqual(response.read(), b"")

    def test_lan_live_stream(self):
        self.assertIn("BCDLiveLogAccess.shared.restore()", (APP / "MadeiraApp.swift").read_text())
        with tempfile.TemporaryDirectory(prefix="bcd-live-log-") as directory:
            folder = Path(directory)
            source, binary = folder / "main.swift", folder / "live-log-server"
            source.write_text("\n".join((
                HARNESS,
                swift_declaration("BCDSettingsSections.swift", "enum BCDLiveLogState {"),
                swift_declaration("BCDSettingsSections.swift", "struct BCDLiveLogPreferences"),
                swift_declaration("BCDSettingsLive.swift", "@MainActor final class BCDLiveLogAccess:"),
            )))
            subprocess.run([os.environ.get("SWIFTC", "swiftc"), "-module-cache-path", str(folder / "modules"),
                            str(SERVER), str(source), "-o", str(binary)], check=True, timeout=120)

            log = folder / "bcd-log.txt"
            recent = b"recent log line\n" * 62_500
            history = b"older log lines\n" * 250_000 + recent
            log.write_bytes(b"outside the rolling history\n" + history)

            preferences = folder / "test-user"
            (preferences / "Library/Preferences").mkdir(parents=True)
            env = dict(os.environ, CFFIXED_USER_HOME=str(preferences))
            with subprocess.Popen([binary, log], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, env=env) as server:
                try:
                    with socket() as occupied:
                        occupied.bind(("127.0.0.1", 0))
                        occupied.listen()
                        preferred_port = occupied.getsockname()[1]
                        endpoint = self.start(server, port=preferred_port)
                        self.assertNotEqual(endpoint.port, preferred_port)
                    key = endpoint.query[2:]
                    wrong = ("0" if key[0] != "0" else "1") + key[1:]
                    self.assert_rejected(endpoint, 403, target="/api/log")
                    self.assert_rejected(endpoint, 403, target="/api/log?k=" + wrong)
                    self.assert_rejected(endpoint, 403, target="/api/log?k=" + key[:-1])
                    self.assert_rejected(endpoint, 403, target="/api/log?k=" + key + "&extra=value")
                    self.assert_rejected(endpoint, 403, target="/api/log?extra=value")
                    self.assert_rejected(endpoint, 404, target="/another-file?k=" + key)
                    self.assert_rejected(endpoint, 403, host="bad.example")
                    self.assert_rejected(endpoint, 403, host="unrelated.local")

                    with request(endpoint) as first, request(endpoint, host=endpoint.hostname) as second:
                        for stream in (first, second):
                            self.assertEqual(stream.status, 200)
                            self.assertEqual(stream.headers.get_content_type(), "text/plain")
                            self.assertEqual(stream.headers["Cache-Control"], "no-store")
                            self.assertEqual(stream.read(len(recent)), recent)

                        self.assertEqual(self.command(server, "history 5000000"), "updated")
                        with request(endpoint) as expanded:
                            self.assertEqual(expanded.status, 200)
                            self.assertEqual(expanded.read(len(history)), history)

                            appended = b"written while all three readers are connected\n"
                            with log.open("ab") as file:
                                file.write(appended)
                            for stream in (first, second, expanded):
                                self.assertEqual(stream.read(len(appended)), appended)

                        replacement = b"new log after Clear Log\n"
                        new_log = log.with_suffix(".new")
                        new_log.write_bytes(replacement)
                        new_log.replace(log)
                        for stream in (first, second):
                            self.assertEqual(stream.read(len(replacement)), replacement)

                        self.assertEqual(self.command(server, "stop"), "stopped")
                        for stream in (first, second):
                            self.assert_closed(stream)

                    with self.assertRaises(ConnectionRefusedError):
                        create_connection((endpoint.hostname, endpoint.port), timeout=TIMEOUT).close()

                    next_endpoint = self.start(server, port=preferred_port)
                    self.assertEqual(next_endpoint.port, preferred_port)
                    self.assertNotEqual(next_endpoint.query, endpoint.query, "a new start gets a new key")
                    self.assert_rejected(next_endpoint, 403, target="/api/log?" + endpoint.query)
                    with request(next_endpoint) as stream:
                        self.assertEqual(stream.status, 200)
                        self.assertEqual(stream.read(len(replacement)), replacement)
                        keyless = urlsplit(self.command(server, "key optional"))
                        self.assertEqual(keyless, next_endpoint._replace(query=""))
                        self.assert_closed(stream)

                    self.assert_rejected(keyless, 403, host="bad.example")
                    self.assert_rejected(keyless, 404, target="/api/logs")
                    with request(next_endpoint) as stream:
                        self.assertEqual(stream.status, 200, "The keyed URL also works while the key is optional")
                    with request(keyless) as stream:
                        self.assertEqual(stream.status, 200)
                        self.assertEqual(stream.read(len(replacement)), replacement)
                        rekeyed = urlsplit(self.command(server, "key required"))
                        self.assertEqual(rekeyed._replace(query=""), keyless)
                        self.assertRegex(rekeyed.query, r"^k=[0-9a-f]{32}$")
                        self.assertNotEqual(rekeyed.query, next_endpoint.query)
                        self.assert_closed(stream)
                    self.assert_rejected(rekeyed, 403, target=keyless.path)
                    self.assert_rejected(rekeyed, 403, target=next_endpoint.path + "?" + next_endpoint.query)
                    with request(rekeyed) as stream:
                        self.assertEqual(stream.status, 200)

                    self.command(server, "stop")
                    restarted = urlsplit(self.command(server, "start 0 keyless"))
                    self.assertEqual(restarted.query, "")
                    with request(restarted) as stream:
                        self.assertEqual(stream.status, 200)
                finally:
                    server.kill()

    def assert_closed(self, stream):
        try:
            self.assertEqual(stream.read(1), b"")
        except ConnectionResetError:
            pass


if __name__ == "__main__":
    if sys.platform != "darwin":
        sys.exit("This check requires macOS and Swift with Network.framework.")
    unittest.main(verbosity=2)
