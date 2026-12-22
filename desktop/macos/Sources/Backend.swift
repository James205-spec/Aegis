import Foundation
import Security

enum BackendError: LocalizedError {
    case runtimeMissing
    case couldNotStart(String)
    case exited(code: Int32, logTail: String)
    case timeout(logTail: String)
    case alreadyRunning

    var errorDescription: String? {
        switch self {
        case .runtimeMissing:
            return tr("Die Python-Laufzeit fehlt im App-Paket. Bitte Ægis neu installieren.", "The Python runtime is missing in the app package. Please install Ægis again.")
        case .couldNotStart(let reason):
            return tr("Das Ægis-Backend ließ sich nicht starten: \(reason)", "The Ægis backend could not be started: \(reason)")
        case .exited(let code, let tail):
            return tr("Das Ægis-Backend wurde unerwartet beendet (Code \(code)).\n\n\(tail)", "The Ægis backend quit unexpectedly (code \(code)).\n\n\(tail)")
        case .timeout(let tail):
            return tr("Das Ægis-Backend hat nicht rechtzeitig geantwortet.\n\n\(tail)", "The Ægis backend did not answer in time.\n\n\(tail)")
        case .alreadyRunning:
            return tr("Ægis läuft bereits mit diesen Daten – vermutlich ist noch ein anderes Ægis-Fenster offen.", "Ægis is already running with this data – another Ægis window is probably still open.")
        }
    }
}

/// Startet und stoppt das Python-Backend. Es lebt genau so lange wie die App.
///
/// * lauscht nur auf 127.0.0.1 (Port wird vom Backend gemeldet),
/// * jede Anfrage braucht den Zugangsschlüssel `token`, der bei jedem Start neu erzeugt wird,
/// * beendet sich selbst, falls die App abstürzt (Überwachung der Eltern-PID im Backend).
final class Backend {
    static let exitAlreadyRunning: Int32 = 3

    let paths: Paths
    let token: String
    private(set) var port: Int = 0
    private(set) var process: Process?
    private var logHandle: FileHandle?
    private var starting = false
    private var stopping = false
    private var pollTimer: Timer?

    /// Wird aufgerufen, wenn das Backend nach erfolgreichem Start unerwartet endet.
    var onUnexpectedExit: ((BackendError) -> Void)?

    init(paths: Paths) {
        self.paths = paths
        token = Backend.randomToken()
    }

    var isRunning: Bool { process?.isRunning ?? false }
    var pid: Int32 { process?.processIdentifier ?? 0 }
    var baseURL: URL { URL(string: "http://127.0.0.1:\(port)/")! }

    static func randomToken() -> String {
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        precondition(status == errSecSuccess, "Kein Zufall verfügbar")
        return bytes.map { String(format: "%02x", $0) }.joined()
    }

    private var pythonURL: URL? {
        if let override = ProcessInfo.processInfo.environment["AEGIS_DESKTOP_PYTHON"], !override.isEmpty {
            return URL(fileURLWithPath: override)
        }
        return Bundle.main.resourceURL?.appendingPathComponent("python/bin/python3")
    }

    private var preferredPort: Int {
        if paths.isolated { return 0 }
        let stored = UserDefaults.standard.integer(forKey: "BackendPort")
        if (1024...65535).contains(stored) { return stored }
        let port = Int.random(in: 49_200...64_900)
        UserDefaults.standard.set(port, forKey: "BackendPort")
        return port
    }

    func start(completion: @escaping (Result<Int, BackendError>) -> Void) {
        guard !starting, !isRunning else { return }
        guard let python = pythonURL, FileManager.default.isExecutableFile(atPath: python.path) else {
            completion(.failure(.runtimeMissing))
            return
        }
        starting = true
        stopping = false
        port = 0
        try? FileManager.default.removeItem(at: paths.portFile)
        rotateLog()

        let process = Process()
        process.executableURL = python
        // -I: isoliert (keine Benutzerpakete, kein aktuelles Verzeichnis), -B: nichts ins App-Paket schreiben,
        // -u: Protokoll sofort schreiben
        process.arguments = ["-I", "-B", "-u", "-m", "aegis.desktop"]
        process.currentDirectoryURL = paths.home
        var environment: [String: String] = [
            "AEGIS_DATA_DIR": paths.data.path,
            "AEGIS_DESKTOP_TOKEN": token,
            "AEGIS_PORT": String(preferredPort),
            "AEGIS_DESKTOP_PORT_FILE": paths.portFile.path,
            "AEGIS_DROP_CONFIG": paths.dropConfig.path,
            "AEGIS_PARENT_PID": String(getpid()),
            "HOME": NSHomeDirectory(),
            "TMPDIR": NSTemporaryDirectory(),
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin",
            "LANG": "de_DE.UTF-8",
        ]
        // Optional: eigener Hauptschlüssel o. Ä. für Fortgeschrittene – nur ausgewählte Variablen
        for (key, value) in ProcessInfo.processInfo.environment where key.hasPrefix("AEGIS_") && !environment.keys.contains(key)
            && !["AEGIS_HOST", "AEGIS_DESKTOP_PYTHON", "AEGIS_DROP_DIR"].contains(key) {
            environment[key] = value
        }
        process.environment = environment
        if let handle = logHandle {
            process.standardOutput = handle
            process.standardError = handle
        }
        process.standardInput = FileHandle.nullDevice
        process.terminationHandler = { [weak self] finished in
            DispatchQueue.main.async { self?.handleExit(finished, completion: completion) }
        }
        do {
            try process.run()
        } catch {
            starting = false
            completion(.failure(.couldNotStart(error.localizedDescription)))
            return
        }
        self.process = process
        AppLog.write("Backend gestartet (PID \(process.processIdentifier))")
        waitUntilReady(deadline: Date().addingTimeInterval(120), completion: completion)
    }

    private func handleExit(_ finished: Process, completion: @escaping (Result<Int, BackendError>) -> Void) {
        guard finished === process else { return }
        let code = finished.terminationStatus
        AppLog.write("Backend beendet (Code \(code), Grund \(finished.terminationReason.rawValue))")
        pollTimer?.invalidate()
        process = nil
        if stopping { return }
        let error: BackendError = code == Backend.exitAlreadyRunning ? .alreadyRunning : .exited(code: code, logTail: logTail())
        if starting {
            starting = false
            completion(.failure(error))
        } else {
            onUnexpectedExit?(error)
        }
    }

    private func waitUntilReady(deadline: Date, completion: @escaping (Result<Int, BackendError>) -> Void) {
        var checking = false
        pollTimer = Timer.scheduledTimer(withTimeInterval: 0.15, repeats: true) { [weak self] timer in
            guard let self else { timer.invalidate(); return }
            guard self.starting, self.isRunning else { timer.invalidate(); return }
            if Date() > deadline {
                timer.invalidate()
                self.starting = false
                self.stop {}
                completion(.failure(.timeout(logTail: self.logTail())))
                return
            }
            if self.port == 0 {
                guard let data = try? Data(contentsOf: self.paths.portFile),
                      let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let port = json["port"] as? Int else { return }
                self.port = port
                if !self.paths.isolated { UserDefaults.standard.set(port, forKey: "BackendPort") }
            }
            guard !checking else { return }
            checking = true
            self.healthCheck { healthy in
                checking = false
                guard healthy, self.starting else { return }
                timer.invalidate()
                self.starting = false
                AppLog.write("Backend bereit auf 127.0.0.1:\(self.port)")
                completion(.success(self.port))
            }
        }
    }

    func healthCheck(_ done: @escaping (Bool) -> Void) {
        var request = URLRequest(url: baseURL.appendingPathComponent("api/health"), timeoutInterval: 2)
        request.setValue(token, forHTTPHeaderField: "X-Aegis-Desktop")
        let config = URLSessionConfiguration.ephemeral
        config.connectionProxyDictionary = [:] // nie über einen Proxy – das Backend ist lokal
        URLSession(configuration: config).dataTask(with: request) { _, response, _ in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            DispatchQueue.main.async { done(ok) }
        }.resume()
    }

    /// Beendet das Backend sanft (SIGTERM, Datenbanken werden sauber geschlossen), notfalls hart.
    func stop(completion: @escaping () -> Void) {
        pollTimer?.invalidate()
        guard let process, process.isRunning else {
            completion()
            return
        }
        stopping = true
        starting = false
        process.terminate()
        let pid = process.processIdentifier
        DispatchQueue.global(qos: .userInitiated).async {
            let deadline = Date().addingTimeInterval(8)
            while process.isRunning && Date() < deadline { usleep(50_000) }
            if process.isRunning {
                AppLog.write("Backend reagiert nicht – wird hart beendet")
                kill(pid, SIGKILL)
                process.waitUntilExit()
            }
            // Über die Run Loop statt die Hauptwarteschlange: beim Beenden wartet AppKit in einer eigenen
            // Run-Loop-Schleife, die evtl. aus einem Block der Hauptwarteschlange heraus läuft
            RunLoop.main.perform(inModes: [.common, .modalPanel, .eventTracking]) {
                try? FileManager.default.removeItem(at: self.paths.portFile)
                completion()
            }
            CFRunLoopWakeUp(CFRunLoopGetMain())
        }
    }

    private func rotateLog() {
        let fm = FileManager.default
        let log = paths.backendLog
        let previous = paths.logs.appendingPathComponent("backend.1.log")
        if fm.fileExists(atPath: log.path) {
            try? fm.removeItem(at: previous)
            try? fm.moveItem(at: log, to: previous)
        }
        fm.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600])
        try? logHandle?.close()
        logHandle = try? FileHandle(forWritingTo: log)
    }

    func logTail(lines: Int = 12) -> String {
        guard let text = try? String(contentsOf: paths.backendLog, encoding: .utf8) else { return "" }
        return text.split(separator: "\n", omittingEmptySubsequences: true).suffix(lines).joined(separator: "\n")
    }
}
