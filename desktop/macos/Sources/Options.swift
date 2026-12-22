import Foundation

/// Startoptionen und Ablageorte der Mac-App.
///
/// Im Alltag gibt es keine Optionen: Daten liegen in `~/Library/Application Support/Aegis`, das Protokoll in
/// `~/Library/Logs/Aegis`. Die Schalter dienen den automatischen Tests (eigener Datenordner, nachgestellter
/// Update-Server, Bildschirmfotos) und werden beim Neustart nach einem Update unverändert weitergereicht.
struct Options {
    var home: URL?
    var updateAPI: URL?
    var snapshotDir: URL?
    /// Ægis-Ordner für abgelegte Dateien (sonst Einstellung bzw. `~/Documents/Ægis`) – für Tests.
    var dropDir: URL?
    var autoUpdate = false
    var updateCheckDelay: TimeInterval = 6
    /// Die Argumente, mit denen die App gestartet wurde (ohne Programmpfad) – für den Neustart nach dem Update.
    var passthrough: [String] = []

    static func parse(_ arguments: [String]) -> Options {
        var options = Options()
        var index = 1
        func value() -> String? {
            index += 1
            return index < arguments.count ? arguments[index] : nil
        }
        while index < arguments.count {
            let argument = arguments[index]
            switch argument {
            case "--home":
                if let path = value() { options.home = URL(fileURLWithPath: path, isDirectory: true); options.passthrough += [argument, path] }
            case "--update-api":
                if let raw = value(), let url = URL(string: raw) { options.updateAPI = url; options.passthrough += [argument, raw] }
            case "--snapshot-dir":
                if let path = value() { options.snapshotDir = URL(fileURLWithPath: path, isDirectory: true); options.passthrough += [argument, path] }
            case "--drop-dir":
                if let path = value() { options.dropDir = URL(fileURLWithPath: path, isDirectory: true); options.passthrough += [argument, path] }
            case "--update-check-delay":
                if let raw = value(), let seconds = TimeInterval(raw) { options.updateCheckDelay = seconds; options.passthrough += [argument, raw] }
            case "--auto-update":
                options.autoUpdate = true
                options.passthrough.append(argument)
            default:
                break // z. B. -NSDocumentRevisionsDebugMode von Xcode
            }
            index += 1
        }
        // Automatisch installieren nur gegen einen nachgestellten Update-Server (Tests)
        if options.updateAPI == nil { options.autoUpdate = false }
        return options
    }
}

struct Paths {
    let home: URL
    let data: URL
    let logs: URL
    let tokenFile: URL
    let portFile: URL
    let dropConfig: URL
    let serverFile: URL
    let isolated: Bool

    init(options: Options) {
        let fm = FileManager.default
        if let home = options.home {
            self.home = home
            logs = home.appendingPathComponent("logs", isDirectory: true)
            isolated = true
        } else {
            let support = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            home = support.appendingPathComponent("Aegis", isDirectory: true)
            let library = fm.urls(for: .libraryDirectory, in: .userDomainMask)[0]
            logs = library.appendingPathComponent("Logs/Aegis", isDirectory: true)
            isolated = false
        }
        data = home.appendingPathComponent("data", isDirectory: true)
        tokenFile = home.appendingPathComponent("github-token")
        portFile = home.appendingPathComponent("backend-port.json")
        dropConfig = home.appendingPathComponent("ablage.json")
        serverFile = home.appendingPathComponent("server.json")
    }

    func prepare() throws {
        let fm = FileManager.default
        for dir in [home, data, logs] {
            try fm.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        }
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: home.path)
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: data.path)
    }

    var backendLog: URL { logs.appendingPathComponent("backend.log") }
    var appLog: URL { logs.appendingPathComponent("app.log") }
}

enum AppInfo {
    static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.0.0"
    }
    static var bundleIdentifier: String { Bundle.main.bundleIdentifier ?? "de.aegis.desktop" }
    static var updateRepository: String {
        Bundle.main.object(forInfoDictionaryKey: "AegisUpdateRepository") as? String ?? "jamiefrenzel05-spec/Aegis"
    }
}

/// Kleines Protokoll der App selbst (Start, Updates). Das Backend schreibt in `backend.log`.
enum AppLog {
    private static let queue = DispatchQueue(label: "aegis.applog")
    private static var url: URL?
    private static let formatter: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter
    }()

    static func configure(_ url: URL) {
        queue.sync {
            if let attributes = try? FileManager.default.attributesOfItem(atPath: url.path),
               let size = attributes[.size] as? Int, size > 2_000_000 {
                try? FileManager.default.removeItem(at: url)
            }
            self.url = url
        }
    }

    static func write(_ message: String) {
        let line = "\(formatter.string(from: Date())) \(message)\n"
        queue.async {
            FileHandle.standardError.write(line.data(using: .utf8)!)
            guard let url else { return }
            if let handle = try? FileHandle(forWritingTo: url) {
                handle.seekToEndOfFile()
                handle.write(line.data(using: .utf8)!)
                try? handle.close()
            } else {
                FileManager.default.createFile(atPath: url.path, contents: line.data(using: .utf8), attributes: [.posixPermissions: 0o600])
            }
        }
    }
}
