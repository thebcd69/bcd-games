// SPDX-License-Identifier: GPL-3.0-only
// Copyright 2026 thebcd69 (BCD)
// BCD Material: additional terms under GPL-3.0 section 7 apply; see LICENSE-BCD.md.

import Foundation

enum BCDCompatibilityVerdict: String, Codable, CaseIterable, Identifiable {
    case works, issues, fails

    var id: Self { self }
    var title: String {
        switch self {
        case .works: return "Runs well"
        case .issues: return "Runs with issues"
        case .fails: return "Doesn’t start"
        }
    }
    var symbol: String {
        switch self {
        case .works: return "checkmark.circle"
        case .issues: return "exclamationmark.circle"
        case .fails: return "xmark.circle"
        }
    }
}

/// Public product coordinates. Local library UUIDs and user-entered names stay on the device.
struct BCDCompatibilityProduct: Codable, Hashable {
    let store: String
    let product: String

    init?(gameID: String, store: String) {
        guard gameID.hasPrefix(store + ".") else { return nil }
        self.store = store
        product = String(gameID.dropFirst(store.count + 1))
        guard isValid else { return nil }
    }

    var gameID: String { store + "." + product }
    var isValid: Bool {
        switch store {
        case "steam", "gog", "itch":
            guard let numeric = UInt64(product), numeric > 0, product == String(numeric) else { return false }
            return store != "steam" || numeric <= UInt32.max
        case "epic", "ea", "amazon":
            return (1...96).contains(product.utf8.count) && product.utf8.allSatisfy {
                asciiLetter($0) || asciiDigit($0) || [45, 46, 58, 95].contains($0)
            } && product.utf8.contains(where: asciiLetter)
        default:
            return false
        }
    }
}

private func asciiDigit(_ byte: UInt8) -> Bool { (48...57).contains(byte) }
private func asciiLetter(_ byte: UInt8) -> Bool { (65...90).contains(byte) || (97...122).contains(byte) }

struct BCDCompatibilityContext: Codable, Equatable, Hashable {
    let model: String
    let ios: String
    let build: Int

    /// Apple model identifiers from the matching Xcode device profiles. Unknown models keep their identifier.
    var deviceName: String { Self.deviceNames[model] ?? model }
    private static let deviceNames = [
        "iPhone14,2": "iPhone 13 Pro", "iPhone14,3": "iPhone 13 Pro Max",
        "iPhone16,1": "iPhone 15 Pro", "iPhone16,2": "iPhone 15 Pro Max",
        "iPhone17,1": "iPhone 16 Pro", "iPhone17,2": "iPhone 16 Pro Max",
        "iPhone18,1": "iPhone 17 Pro", "iPhone18,2": "iPhone 17 Pro Max",
        "iPhone19,4": "iPhone Duo",
        "iPad15,7": "iPad (A16)", "iPad16,2": "iPad mini (A17 Pro)",
        "iPad16,9": "11-inch iPad Air (M4)", "iPad16,11": "13-inch iPad Air (M4)",
        "iPad17,2": "11-inch iPad Pro (M5)", "iPad17,4": "13-inch iPad Pro (M5)",
    ]

    var isPhysicalDevice: Bool {
        model.range(of: #"^(iPhone|iPad)[0-9]{1,3},[0-9]{1,3}$"#, options: .regularExpression) != nil
    }

    var isValid: Bool {
        guard isPhysicalDevice || model == "Simulator" || model == "Unknown device",
              (1...999_999).contains(build) else { return false }
        let parts = ios.split(separator: ".", omittingEmptySubsequences: false)
        return parts.count == 3 && parts.allSatisfy { (1...3).contains($0.utf8.count) && $0.utf8.allSatisfy(asciiDigit) }
    }
}

/// An observation from actual guest Present intervals. Generated output has its own count.
struct BCDCompatibilityTiming: Codable, Equatable {
    let method: Int
    let targetSeconds: Int
    let measuredSeconds: Int
    let intervals: UInt64
    let averageFPS: Double
    let low1FPS: Double?
    let high1FPS: Double?
    let generated: UInt64
    let lost: UInt64
    let excludedGaps: UInt64
    let partial: Bool
    /// The launch preference when the measurement started, if it names a fixed resolution.
    let requestedResolution: String?

    static func checkedResolution(_ value: String) -> String? {
        let parts = value.lowercased().split(separator: "x", omittingEmptySubsequences: false)
        guard parts.count == 2, parts.allSatisfy({
            (2...5).contains($0.utf8.count) && $0.utf8.allSatisfy(asciiDigit)
                && (Int($0).map { (64...16384).contains($0) } ?? false)
        }) else { return nil }
        return parts.joined(separator: "x")
    }

    var isValid: Bool {
        guard method == 1, (7200...14400).contains(targetSeconds),
              (1...targetSeconds).contains(measuredSeconds), (1...100_000_000).contains(intervals),
              generated <= 100_000_000, lost <= 100_000_000, excludedGaps <= intervals + 10_000,
              (0.1...6000).contains(averageFPS), lost == 0 || partial,
              partial || measuredSeconds == targetSeconds,
              requestedResolution.map({ Self.checkedResolution($0) == $0 }) ?? true else { return false }
        if let low1FPS, let high1FPS {
            // The percentiles use the middle of a 0.1 ms bucket. Compare intervals so
            // the allowance stays half a bucket even at high frame rates.
            let meanInterval = 1 / averageFPS
            let bucketTolerance = 0.000_050_001
            return intervals >= 100 && (0.1...20_000).contains(low1FPS) && (0.1...20_000).contains(high1FPS)
                && low1FPS <= high1FPS && 1 / low1FPS + bucketTolerance >= meanInterval
                && 1 / high1FPS - bucketTolerance <= meanInterval
        }
        return low1FPS == nil && high1FPS == nil
    }
}

struct BCDCompatibilityReport: Codable, Equatable, Identifiable {
    let id: UUID
    let product: BCDCompatibilityProduct
    let context: BCDCompatibilityContext
    let verdict: BCDCompatibilityVerdict
    let timing: BCDCompatibilityTiming?

    var isValid: Bool {
        product.isValid && context.isPhysicalDevice && context.isValid && (timing?.isValid ?? true)
    }

    static let feedbackPrefix = "[compatibility-v1]"

    /// Only the reviewed, fixed fields leave the device, in an existing private Feedback message.
    func feedbackText() throws -> String {
        guard isValid else { throw BCDCompatibilityError.invalidReport }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return Self.feedbackPrefix + "\n" + String(decoding: try encoder.encode(self), as: UTF8.self)
    }

    static func parseFeedback(_ text: String) throws -> Self {
        let prefix = feedbackPrefix + "\n"
        guard text.utf8.count <= 4000, text.hasPrefix(prefix) else { throw BCDCompatibilityError.invalidReport }
        let value = try JSONDecoder().decode(Self.self, from: Data(text.dropFirst(prefix.count).utf8))
        guard value.isValid else { throw BCDCompatibilityError.invalidReport }
        return value
    }
}

enum BCDCompatibilityError: LocalizedError {
    case invalidReport, invalidCatalog, olderCatalog, invalidSignature, unavailable

    var errorDescription: String? {
        switch self {
        case .invalidReport: return "This compatibility result is incomplete."
        case .invalidCatalog: return "The compatibility list could not be read."
        case .olderCatalog: return "This list is older than the one on this device."
        case .invalidSignature: return "BCD couldn’t verify the compatibility list."
        case .unavailable: return "A community list is not available yet."
        }
    }
}

/// A game already reported running in the public README, without a device result.
struct BCDDocumentedCompatibility: Codable, Equatable {
    let title: String
    var aliases: [String]? = nil
    var product: BCDCompatibilityProduct? = nil
    var note: String? = nil

    static func titleKey(_ title: String) -> String {
        let folded = title.folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive],
                                   locale: Locale(identifier: "en_US_POSIX"))
        return String(folded.unicodeScalars.filter(CharacterSet.alphanumerics.contains))
    }

    var titleKeys: Set<String> { Set(([title] + (aliases ?? [])).map(Self.titleKey)) }

    var isValid: Bool {
        let names = [title] + (aliases ?? [])
        return names.count <= 9 && names.allSatisfy {
            Self.validText($0, limit: 180) && !Self.titleKey($0).isEmpty
        } && (product?.isValid ?? true) && (note.map { Self.validText($0, limit: 240) } ?? true)
    }

    private static func validText(_ text: String, limit: Int) -> Bool {
        (1...limit).contains(text.utf8.count)
            && text == text.trimmingCharacters(in: .whitespacesAndNewlines)
            && text.rangeOfCharacter(from: .controlCharacters) == nil
    }
}

/// The moderated list is separate from saved tests and from the list that applies game settings.
struct BCDCompatibilityCatalog: Codable, Equatable {
    static let maxBytes = 512 * 1024
    static let maxReports = 1000
    static let maxDocumentedGames = 1000
    static let format = "bcd.compatibility.v1"
    let schema: String
    let revision: Int
    let reports: [BCDCompatibilityReport]
    var documentedGames: [BCDDocumentedCompatibility]? = nil

    static func parse(_ data: Data) throws -> Self {
        guard data.count <= maxBytes else { throw BCDCompatibilityError.invalidCatalog }
        let value = try JSONDecoder().decode(Self.self, from: data)
        guard value.schema == format, (1...999_999_999).contains(value.revision),
              value.reports.count <= maxReports, value.reports.allSatisfy(\.isValid),
              Set(value.reports.map(\.id)).count == value.reports.count else {
            throw BCDCompatibilityError.invalidCatalog
        }
        if let games = value.documentedGames {
            let products = games.compactMap(\.product)
            let names = games.flatMap { $0.titleKeys }
            guard games.count <= maxDocumentedGames && games.allSatisfy(\.isValid),
                  Set(products).count == products.count, Set(names).count == names.count else {
                throw BCDCompatibilityError.invalidCatalog
            }
        }
        return value
    }

    static func verdictText(_ verdicts: Set<BCDCompatibilityVerdict>) -> String? {
        switch verdicts.count {
        case 0: return nil
        case 1: return verdicts.first?.title
        default: return "Mixed results"
        }
    }
}
