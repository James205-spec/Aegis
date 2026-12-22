import CryptoKit
import Foundation

/// Versionsnummer nach Semantic Versioning („v0.3.1“, „0.4.0-beta.2“).
struct SemanticVersion: Comparable, CustomStringConvertible {
    let major: Int
    let minor: Int
    let patch: Int
    let prerelease: [String]

    init?(_ raw: String) {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.hasPrefix("v") || text.hasPrefix("V") { text.removeFirst() }
        if let plus = text.firstIndex(of: "+") { text = String(text[..<plus]) }
        var pre: [String] = []
        if let dash = text.firstIndex(of: "-") {
            pre = text[text.index(after: dash)...].split(separator: ".", omittingEmptySubsequences: false).map(String.init)
            text = String(text[..<dash])
            if pre.isEmpty || pre.contains(where: { $0.isEmpty }) { return nil }
        }
        let parts = text.split(separator: ".", omittingEmptySubsequences: false)
        guard (1...3).contains(parts.count) else { return nil }
        var numbers: [Int] = []
        for part in parts {
            guard !part.isEmpty, part.allSatisfy({ $0.isASCII && $0.isNumber }), let value = Int(part) else { return nil }
            numbers.append(value)
        }
        while numbers.count < 3 { numbers.append(0) }
        major = numbers[0]
        minor = numbers[1]
        patch = numbers[2]
        prerelease = pre
    }

    var description: String {
        let core = "\(major).\(minor).\(patch)"
        return prerelease.isEmpty ? core : core + "-" + prerelease.joined(separator: ".")
    }

    static func < (lhs: SemanticVersion, rhs: SemanticVersion) -> Bool {
        if lhs.major != rhs.major { return lhs.major < rhs.major }
        if lhs.minor != rhs.minor { return lhs.minor < rhs.minor }
        if lhs.patch != rhs.patch { return lhs.patch < rhs.patch }
        // Eine Vorabversion ist älter als die fertige Version
        if lhs.prerelease.isEmpty != rhs.prerelease.isEmpty { return !lhs.prerelease.isEmpty }
        for (a, b) in zip(lhs.prerelease, rhs.prerelease) where a != b {
            switch (Int(a), Int(b)) {
            case let (x?, y?): return x < y
            case (.some, nil): return true
            case (nil, .some): return false
            default: return a < b
            }
        }
        return lhs.prerelease.count < rhs.prerelease.count
    }

    static func == (lhs: SemanticVersion, rhs: SemanticVersion) -> Bool {
        !(lhs < rhs) && !(rhs < lhs)
    }
}

struct ReleaseAsset: Equatable {
    let name: String
    let apiURL: URL
    let downloadURL: URL
    let size: Int
    /// SHA-256 als Hex, wie GitHub sie selbst für jede hochgeladene Datei berechnet („digest“).
    let sha256: String?
}

struct ReleaseInfo {
    let tag: String
    let version: SemanticVersion
    let title: String
    let notes: String
    let pageURL: URL?
    let publishedAt: Date?
    let asset: ReleaseAsset?
    let checksumAsset: ReleaseAsset?
}

enum UpdateDecision: Equatable {
    case upToDate
    case available
    case skipped
}

enum UpdateError: LocalizedError, Equatable {
    case needsAccess
    case invalidToken
    case noAccessWithToken
    case rateLimited
    case server(Int)
    case malformedRelease
    case noPackageForThisMac(String)
    case checksumMissing
    case checksumMismatch(expected: String, actual: String)
    case badArchive(String)
    case wrongBundle(String)
    case signatureInvalid(String)
    case translocated
    case network(String)

    var errorDescription: String? {
        switch self {
        case .needsAccess:
            return tr("Ægis braucht einen Lesezugriff auf das GitHub-Repository, um nach Updates zu suchen.", "Ægis needs read access to the GitHub repository to look for updates.")
        case .invalidToken:
            return tr("Der hinterlegte GitHub-Token ist ungültig oder abgelaufen.", "The stored GitHub token is invalid or has expired.")
        case .noAccessWithToken:
            return tr("Mit dem hinterlegten Token ist keine Version sichtbar. Entweder wurde noch keine veröffentlicht, oder der Token hat keinen Lesezugriff auf das Repository („Contents: Read-only“).", "No version is visible with the stored token. Either none has been published yet, or the token has no read access to the repository (“Contents: Read-only”).")
        case .rateLimited:
            return tr("GitHub hat zu viele Anfragen gezählt. Ægis versucht es später noch einmal.", "GitHub counted too many requests. Ægis tries again later.")
        case .server(let status):
            return tr("GitHub antwortet mit Fehler \(status).", "GitHub answers with error \(status).")
        case .malformedRelease:
            return tr("Die Versionsangaben von GitHub sind unvollständig.", "The version details from GitHub are incomplete.")
        case .noPackageForThisMac(let name):
            return tr("Die neue Version enthält kein Paket für diesen Mac (\(name) fehlt).", "The new version has no package for this Mac (\(name) is missing).")
        case .checksumMissing:
            return tr("Für das Update gibt es keine Prüfsumme. Aus Sicherheitsgründen wird es nicht installiert.", "There is no checksum for the update. For safety it is not installed.")
        case .checksumMismatch:
            return tr("Die heruntergeladene Datei stimmt nicht mit der Prüfsumme überein. Das Update wurde verworfen.", "The downloaded file does not match the checksum. The update was discarded.")
        case .badArchive(let reason):
            return tr("Das Update-Paket ist beschädigt: \(reason)", "The update package is damaged: \(reason)")
        case .wrongBundle(let reason):
            return tr("Das Update-Paket ist keine passende Ægis-App: \(reason)", "The update package is not a matching Ægis app: \(reason)")
        case .signatureInvalid(let reason):
            return tr("Die Signatur der neuen App ist ungültig: \(reason)", "The signature of the new app is invalid: \(reason)")
        case .translocated:
            return tr("Ægis läuft aus einem schreibgeschützten Ort. Bitte die App in den Ordner „Programme“ verschieben und neu öffnen.", "Ægis is running from a read-only place. Please move the app to the “Applications” folder and open it again.")
        case .network(let reason):
            return tr("Keine Verbindung zu GitHub: \(reason)", "No connection to GitHub: \(reason)")
        }
    }
}

enum UpdateCore {
    /// Name des Pakets im GitHub-Release, je nach Prozessor.
    static func assetName(arch: String = currentArchitecture) -> String { "Aegis-macOS-\(arch).zip" }

    static var currentArchitecture: String {
        #if arch(arm64)
        return "arm64"
        #else
        return "x86_64"
        #endif
    }

    private static let isoFormatter = ISO8601DateFormatter()

    static func parseRelease(_ data: Data, arch: String = currentArchitecture) throws -> ReleaseInfo {
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let tag = json["tag_name"] as? String,
              let version = SemanticVersion(tag) else {
            throw UpdateError.malformedRelease
        }
        let assets = (json["assets"] as? [[String: Any]] ?? []).compactMap(parseAsset)
        let wanted = assetName(arch: arch)
        let asset = assets.first { $0.name == wanted }
        let checksum = assets.first { $0.name == wanted + ".sha256" }
        let title = (json["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Ægis \(version)"
        return ReleaseInfo(
            tag: tag,
            version: version,
            title: title,
            notes: (json["body"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines),
            pageURL: (json["html_url"] as? String).flatMap(URL.init(string:)),
            publishedAt: (json["published_at"] as? String).flatMap { isoFormatter.date(from: $0) },
            asset: asset,
            checksumAsset: checksum
        )
    }

    static func parseAsset(_ json: [String: Any]) -> ReleaseAsset? {
        guard let name = json["name"] as? String,
              let api = (json["url"] as? String).flatMap(URL.init(string:)),
              let download = (json["browser_download_url"] as? String).flatMap(URL.init(string:)) else { return nil }
        var digest: String?
        if let raw = json["digest"] as? String, raw.lowercased().hasPrefix("sha256:") {
            digest = String(raw.dropFirst("sha256:".count)).lowercased()
        }
        return ReleaseAsset(name: name, apiURL: api, downloadURL: download, size: json["size"] as? Int ?? 0, sha256: digest)
    }

    static func decision(current: SemanticVersion, release: ReleaseInfo, skipped: String?, userInitiated: Bool) -> UpdateDecision {
        guard current < release.version else { return .upToDate }
        if !userInitiated, let skipped, SemanticVersion(skipped) == release.version { return .skipped }
        return .available
    }

    /// Ordnet eine Antwort von GitHub ein. Private Repositories antworten ohne Token mit 404.
    static func classify(status: Int, hasToken: Bool, rateLimitRemaining: String?) -> UpdateError? {
        switch status {
        case 200: return nil
        case 401: return hasToken ? .invalidToken : .needsAccess
        case 403, 429:
            if rateLimitRemaining == "0" || status == 429 { return .rateLimited }
            return hasToken ? .noAccessWithToken : .needsAccess
        case 404: return hasToken ? .noAccessWithToken : .needsAccess
        default: return .server(status)
        }
    }

    static func sha256Hex(of url: URL) throws -> String {
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        var hasher = SHA256()
        while true {
            let chunk = handle.readData(ofLength: 1 << 20)
            if chunk.isEmpty { break }
            hasher.update(data: chunk)
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    /// Liest eine Prüfsummendatei im Format von `shasum -a 256` („<hex>  <datei>“).
    static func parseChecksumFile(_ text: String, fileName: String) -> String? {
        for line in text.split(whereSeparator: \.isNewline) {
            let parts = line.split(maxSplits: 1, whereSeparator: { $0 == " " || $0 == "\t" })
            guard let hex = parts.first.map(String.init), hex.count == 64,
                  hex.allSatisfy({ $0.isHexDigit }) else { continue }
            let name = parts.count > 1 ? parts[1].trimmingCharacters(in: CharacterSet(charactersIn: " *")) : fileName
            if name == fileName { return hex.lowercased() }
        }
        return nil
    }

    static func verify(file: URL, expectedSHA256 expected: String) throws {
        let actual = try sha256Hex(of: file)
        guard actual == expected.lowercased() else {
            throw UpdateError.checksumMismatch(expected: expected, actual: actual)
        }
    }

    /// Prüft die ausgepackte App: richtige Kennung, erwartete Version, intakte Signatur.
    static func validateBundle(at appURL: URL, bundleIdentifier: String, version: SemanticVersion) throws {
        guard let bundle = Bundle(url: appURL), let info = bundle.infoDictionary else {
            throw UpdateError.wrongBundle(tr("Info.plist fehlt", "Info.plist is missing"))
        }
        guard info["CFBundleIdentifier"] as? String == bundleIdentifier else {
            throw UpdateError.wrongBundle(tr("Kennung \(info["CFBundleIdentifier"] as? String ?? "–") statt \(bundleIdentifier)", "identifier \(info["CFBundleIdentifier"] as? String ?? "–") instead of \(bundleIdentifier)"))
        }
        guard let raw = info["CFBundleShortVersionString"] as? String, let found = SemanticVersion(raw), found == version else {
            throw UpdateError.wrongBundle(tr("Version \(info["CFBundleShortVersionString"] as? String ?? "–") statt \(version)", "version \(info["CFBundleShortVersionString"] as? String ?? "–") instead of \(version)"))
        }
        guard let executable = bundle.executableURL, FileManager.default.isExecutableFile(atPath: executable.path) else {
            throw UpdateError.wrongBundle(tr("Programmdatei fehlt", "the program file is missing"))
        }
        let result = run("/usr/bin/codesign", ["--verify", "--deep", "--strict", appURL.path])
        guard result.status == 0 else { throw UpdateError.signatureInvalid(result.output.trimmingCharacters(in: .whitespacesAndNewlines)) }
    }

    /// Findet die eine `.app` in einem ausgepackten Archiv.
    static func findApp(in directory: URL) throws -> URL {
        let items = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? []
        let apps = items.filter { $0.pathExtension == "app" }
        guard apps.count == 1 else { throw UpdateError.badArchive(apps.isEmpty ? tr("keine App enthalten", "it contains no app") : tr("mehrere Apps enthalten", "it contains several apps")) }
        return apps[0]
    }

    @discardableResult
    static func run(_ tool: String, _ arguments: [String]) -> (status: Int32, output: String) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: tool)
        process.arguments = arguments
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        do { try process.run() } catch { return (-1, error.localizedDescription) }
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        return (process.terminationStatus, String(data: data, encoding: .utf8) ?? "")
    }

    /// Ein Pfad für ein Shell-Skript in einfachen Anführungszeichen.
    static func shellQuote(_ text: String) -> String {
        "'" + text.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    /// Das Austausch-Skript: wartet, bis die alte App beendet ist, ersetzt sie und startet die neue.
    /// Schlägt das Ersetzen fehl, bleibt die alte App erhalten.
    static func swapScript(target: URL, replacement: URL) -> String {
        let t = shellQuote(target.path)
        let n = shellQuote(replacement.path)
        let b = shellQuote(target.path + ".alt")
        return """
        #!/bin/sh
        set -u
        rm -rf \(b)
        mv \(t) \(b) || exit 1
        if mv \(n) \(t); then
          rm -rf \(b)
        else
          mv \(b) \(t)
          exit 1
        fi
        exit 0
        """
    }

    static func relaunchScript(pid: Int32, swapScript: URL, needsAdmin: Bool, target: URL, arguments: [String], workDir: URL) -> String {
        let swap = shellQuote(swapScript.path)
        let swapCommand: String
        if needsAdmin {
            // Nur das Austauschen braucht Administratorrechte – gestartet wird die neue App als Benutzer
            let apple = "do shell script \"/bin/sh \" & quoted form of \"\(swapScript.path)\" with administrator privileges"
            swapCommand = "/usr/bin/osascript -e \(shellQuote(apple))"
        } else {
            swapCommand = "/bin/sh \(swap)"
        }
        let args = arguments.map(shellQuote).joined(separator: " ")
        return """
        #!/bin/sh
        i=0
        while kill -0 \(pid) 2>/dev/null && [ $i -lt 600 ]; do sleep 0.1; i=$((i+1)); done
        \(swapCommand)
        /usr/bin/open -n \(shellQuote(target.path))\(args.isEmpty ? "" : " --args " + args)
        rm -rf \(shellQuote(workDir.path))
        """
    }
}
