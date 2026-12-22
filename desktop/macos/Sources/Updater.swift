import AppKit
import Foundation

/// Sucht auf GitHub nach neuen Versionen, zeigt sie an und installiert sie.
///
/// Ablauf: GitHub-Releases abfragen → neuere Version anzeigen (mit Versionshinweisen) → Paket laden →
/// SHA-256 gegen die von GitHub berechnete Prüfsumme prüfen → auspacken → Kennung, Version und Signatur
/// prüfen → App beenden (Backend stoppt sauber) → alte App gegen neue tauschen → neue App starten.
final class Updater: NSObject, URLSessionDownloadDelegate {
    static let checkInterval: TimeInterval = 6 * 60 * 60

    private let options: Options
    private let paths: Paths
    private let apiBase: URL
    private let repository: String
    private var timer: Timer?
    private var checking = false
    private var downloadSession: URLSession?
    private var progressPanel: ProgressPanel?
    private var pendingRelease: ReleaseInfo?
    private var downloadCompletion: ((Result<URL, Error>) -> Void)?
    private var workDir: URL?

    /// Fenster, an das Dialoge als Sheet gehängt werden.
    var hostWindow: () -> NSWindow? = { nil }
    /// Wird mit der geprüften neuen App aufgerufen; der AppDelegate beendet dann die App und tauscht sie aus.
    var installHandler: ((URL) -> Void)?
    /// Für Bildschirmfotos in Tests.
    var onPresentWindow: ((NSWindow, String) -> Void)?

    init(options: Options, paths: Paths) {
        self.options = options
        self.paths = paths
        apiBase = options.updateAPI ?? URL(string: "https://api.github.com")!
        repository = AppInfo.updateRepository
        super.init()
    }

    // MARK: - Zeitplan

    func scheduleAutomaticChecks() {
        DispatchQueue.main.asyncAfter(deadline: .now() + options.updateCheckDelay) { [weak self] in
            self?.check(userInitiated: false)
        }
        timer = Timer.scheduledTimer(withTimeInterval: Updater.checkInterval, repeats: true) { [weak self] _ in
            self?.check(userInitiated: false)
        }
    }

    // MARK: - Zugang (privates Repository)

    var token: String? {
        guard let text = try? String(contentsOf: paths.tokenFile, encoding: .utf8) else { return nil }
        let token = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return token.isEmpty ? nil : token
    }

    private func storeToken(_ token: String?) throws {
        let fm = FileManager.default
        guard let token else {
            try? fm.removeItem(at: paths.tokenFile)
            return
        }
        try paths.prepare()
        try? fm.removeItem(at: paths.tokenFile)
        guard fm.createFile(atPath: paths.tokenFile.path, contents: Data(token.utf8), attributes: [.posixPermissions: 0o600]) else {
            throw CocoaError(.fileWriteUnknown)
        }
    }

    var tokenCreationURL: URL {
        let owner = repository.split(separator: "/").first.map(String.init) ?? ""
        var components = URLComponents(string: "https://github.com/settings/personal-access-tokens/new")!
        components.queryItems = [
            URLQueryItem(name: "name", value: "Ægis Updater (Mac)"),
            URLQueryItem(name: "description", value: tr("Nur Lesen: Updates der Ægis-Mac-App aus \(repository)", "Read only: updates of the Ægis Mac app from \(repository)")),
            URLQueryItem(name: "target_name", value: owner),
            URLQueryItem(name: "expires_in", value: "none"),
            URLQueryItem(name: "contents", value: "read"),
        ]
        return components.url!
    }

    func showAccessSetup() {
        let alert = NSAlert()
        alert.messageText = tr("Update-Zugang einrichten", "Set up update access")
        alert.informativeText = tr("""
            Ægis holt Updates aus deinem privaten GitHub-Repository \(repository). Dafür braucht die App einmalig einen Token, der nur lesen darf.

            1. „Token anlegen …“ öffnet GitHub. Unter „Repository access“ nur „\(repository.split(separator: "/").last ?? "Aegis")“ auswählen, unter „Permissions → Contents“ „Read-only“.
            2. „Generate token“, den Token kopieren und hier einfügen.

            Der Token bleibt nur auf diesem Mac (Dateirechte nur für dich).
            """, """
            Ægis gets its updates from your private GitHub repository \(repository). For that the app needs a token once that may only read.

            1. “Create token …” opens GitHub. Under “Repository access” select only “\(repository.split(separator: "/").last ?? "Aegis")”, under “Permissions → Contents” “Read-only”.
            2. “Generate token”, copy the token and paste it here.

            The token stays on this Mac only (file permissions just for you).
            """)
        alert.icon = NSApp.applicationIconImage
        let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 380, height: 24))
        field.placeholderString = token == nil ? "github_pat_…" : tr("•••••••• (gespeichert – zum Ersetzen neu einfügen)", "•••••••• (saved – paste a new one to replace it)")
        alert.accessoryView = field
        alert.addButton(withTitle: tr("Speichern", "Save"))
        alert.addButton(withTitle: tr("Token anlegen …", "Create token …"))
        alert.addButton(withTitle: tr("Abbrechen", "Cancel"))
        if token != nil { alert.addButton(withTitle: tr("Zugang entfernen", "Remove access")) }
        alert.window.initialFirstResponder = field
        present(alert, name: "update-zugang") { [weak self] response in
            guard let self else { return }
            switch response {
            case .alertFirstButtonReturn:
                let value = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
                if value.isEmpty { return }
                self.validateAndStore(value)
            case .alertSecondButtonReturn:
                NSWorkspace.shared.open(self.tokenCreationURL)
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.showAccessSetup() }
            case NSApplication.ModalResponse(rawValue: NSApplication.ModalResponse.alertThirdButtonReturn.rawValue + 1):
                try? self.storeToken(nil)
                self.info(tr("Update-Zugang entfernt", "Update access removed"), tr("Ægis sucht ohne Token nach Updates. Bei einem privaten Repository ist dann nichts zu sehen.", "Ægis looks for updates without a token. With a private repository there is nothing to see then."))
            default:
                break
            }
        }
    }

    private func validateAndStore(_ value: String) {
        var request = apiRequest(path: "repos/\(repository)")
        request.setValue("Bearer \(value)", forHTTPHeaderField: "Authorization")
        URLSession.shared.dataTask(with: request) { [weak self] _, response, error in
            DispatchQueue.main.async {
                guard let self else { return }
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                if let error {
                    self.failure(UpdateError.network(error.localizedDescription), userInitiated: true)
                } else if status == 200 {
                    do {
                        try self.storeToken(value)
                        AppLog.write("Update-Zugang gespeichert")
                        self.check(userInitiated: true)
                    } catch {
                        self.info(tr("Token nicht gespeichert", "Token not saved"), error.localizedDescription)
                    }
                } else {
                    self.info(tr("Token funktioniert nicht", "The token does not work"),
                              status == 401 ? tr("GitHub kennt diesen Token nicht. Bitte prüfen, ob er vollständig kopiert wurde.", "GitHub does not know this token. Please check that it was copied completely.")
                                            : tr("Mit diesem Token ist das Repository \(self.repository) nicht sichtbar (Fehler \(status)). Bitte beim Anlegen das Repository auswählen und „Contents: Read-only“ setzen.", "The repository \(self.repository) is not visible with this token (error \(status)). When creating it, please select the repository and set “Contents: Read-only”."))
                }
            }
        }.resume()
    }

    // MARK: - Prüfen

    func check(userInitiated: Bool) {
        guard !checking, progressPanel == nil else { return }
        checking = true
        let hasToken = token != nil
        let request = apiRequest(path: "repos/\(repository)/releases/latest")
        AppLog.write("Suche nach Updates (\(userInitiated ? "von Hand" : "automatisch"))")
        URLSession.shared.dataTask(with: request) { [weak self] data, response, error in
            DispatchQueue.main.async {
                guard let self else { return }
                self.checking = false
                UserDefaults.standard.set(Date(), forKey: "LastUpdateCheck")
                if let error {
                    self.failure(UpdateError.network(error.localizedDescription), userInitiated: userInitiated)
                    return
                }
                let http = response as? HTTPURLResponse
                if let problem = UpdateCore.classify(status: http?.statusCode ?? 0, hasToken: hasToken,
                                                     rateLimitRemaining: http?.value(forHTTPHeaderField: "X-RateLimit-Remaining")) {
                    self.failure(problem, userInitiated: userInitiated)
                    return
                }
                do {
                    let release = try UpdateCore.parseRelease(data ?? Data())
                    self.evaluate(release, userInitiated: userInitiated)
                } catch {
                    self.failure(error, userInitiated: userInitiated)
                }
            }
        }.resume()
    }

    private func apiRequest(path: String) -> URLRequest {
        var request = URLRequest(url: apiBase.appendingPathComponent(path), cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("2022-11-28", forHTTPHeaderField: "X-GitHub-Api-Version")
        request.setValue("Aegis-Mac/\(AppInfo.version)", forHTTPHeaderField: "User-Agent")
        if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
        return request
    }

    private func evaluate(_ release: ReleaseInfo, userInitiated: Bool) {
        guard let current = SemanticVersion(AppInfo.version) else { return }
        let skipped = UserDefaults.standard.string(forKey: "SkippedVersion")
        switch UpdateCore.decision(current: current, release: release, skipped: skipped, userInitiated: userInitiated) {
        case .upToDate:
            AppLog.write("Ægis ist aktuell (\(current), neueste Version \(release.version))")
            if userInitiated { info(tr("Ægis ist aktuell", "Ægis is up to date"), tr("Du hast die neueste Version \(current).", "You have the latest version \(current).")) }
        case .skipped:
            AppLog.write("Version \(release.version) wird übersprungen")
        case .available:
            AppLog.write("Neue Version \(release.version) verfügbar")
            offer(release, current: current)
        }
    }

    private func failure(_ error: Error, userInitiated: Bool) {
        AppLog.write("Update-Prüfung: \(error.localizedDescription)")
        if let error = error as? UpdateError, error == .needsAccess {
            // Ohne Token einmal von selbst darauf hinweisen, danach nur noch auf Nachfrage
            if userInitiated || !UserDefaults.standard.bool(forKey: "AccessHintShown") {
                UserDefaults.standard.set(true, forKey: "AccessHintShown")
                showAccessSetup()
            }
            return
        }
        guard userInitiated else { return }
        info(tr("Update-Prüfung fehlgeschlagen", "Checking for updates failed"), error.localizedDescription)
    }

    // MARK: - Anzeigen

    private func offer(_ release: ReleaseInfo, current: SemanticVersion) {
        let alert = NSAlert()
        alert.icon = NSApp.applicationIconImage
        alert.messageText = tr("Ægis \(release.version) ist da", "Ægis \(release.version) is here")
        var date = ""
        if let published = release.publishedAt {
            date = tr(" vom ", " of ") + published.formatted(.dateTime.day().month(.wide).year().locale(Locale(identifier: tr("de_DE", "en_GB"))))
        }
        alert.informativeText = tr("Du hast Version \(current). Die neue Version\(date) lässt sich jetzt installieren – deine Daten bleiben erhalten, Ægis startet danach neu.", "You have version \(current). The new version\(date) can be installed now – your data stays, Ægis restarts afterwards.")
        alert.accessoryView = notesView(release)
        alert.addButton(withTitle: tr("Jetzt installieren", "Install now"))
        alert.addButton(withTitle: tr("Später", "Later"))
        alert.addButton(withTitle: tr("Diese Version überspringen", "Skip this version"))
        present(alert, name: "update-verfuegbar", autoClick: options.autoUpdate ? 0 : nil) { [weak self] response in
            guard let self else { return }
            switch response {
            case .alertFirstButtonReturn:
                self.download(release)
            case .alertThirdButtonReturn:
                UserDefaults.standard.set(release.version.description, forKey: "SkippedVersion")
            default:
                break
            }
        }
    }

    private func notesView(_ release: ReleaseInfo) -> NSView {
        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 420, height: 180))
        scroll.hasVerticalScroller = true
        scroll.borderType = .bezelBorder
        let text = NSTextView(frame: scroll.bounds)
        text.isEditable = false
        text.isSelectable = true
        text.drawsBackground = true
        text.backgroundColor = .textBackgroundColor
        text.textContainerInset = NSSize(width: 6, height: 8)
        text.autoresizingMask = [.width]
        let notes = release.notes.isEmpty ? tr("Keine Versionshinweise.", "No release notes.") : release.notes
        text.textStorage?.setAttributedString(Updater.render(markdown: notes))
        scroll.documentView = text
        return scroll
    }

    /// Versionshinweise aus GitHub (Markdown) lesbar darstellen: Überschriften, Listen, fett/kursiv, Links.
    static func render(markdown: String) -> NSAttributedString {
        let result = NSMutableAttributedString()
        let body = NSFont.systemFont(ofSize: 12)
        let paragraph = NSMutableParagraphStyle()
        paragraph.paragraphSpacing = 4
        for rawLine in markdown.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n") {
            var line = rawLine.trimmingCharacters(in: .whitespaces)
            var font = body
            var prefix = ""
            if line.hasPrefix("#") {
                line = line.drop(while: { $0 == "#" }).trimmingCharacters(in: .whitespaces)
                font = NSFont.boldSystemFont(ofSize: 13)
            } else if line.hasPrefix("- ") || line.hasPrefix("* ") {
                line = String(line.dropFirst(2))
                prefix = "•  "
            }
            let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
            let inline = (try? NSMutableAttributedString(AttributedString(markdown: line, options: options)))
                ?? NSMutableAttributedString(string: line)
            inline.enumerateAttributes(in: NSRange(location: 0, length: inline.length)) { attributes, range, _ in
                var traits: NSFontDescriptor.SymbolicTraits = []
                if let intent = attributes[.inlinePresentationIntent] as? UInt {
                    let presentation = InlinePresentationIntent(rawValue: intent)
                    if presentation.contains(.stronglyEmphasized) { traits.insert(.bold) }
                    if presentation.contains(.emphasized) { traits.insert(.italic) }
                }
                let descriptor = font.fontDescriptor.withSymbolicTraits(font.fontDescriptor.symbolicTraits.union(traits))
                inline.addAttribute(.font, value: NSFont(descriptor: descriptor, size: font.pointSize) ?? font, range: range)
            }
            let lineString = NSMutableAttributedString(string: prefix, attributes: [.font: body])
            lineString.append(inline)
            lineString.append(NSAttributedString(string: "\n"))
            lineString.addAttributes([.paragraphStyle: paragraph, .foregroundColor: NSColor.labelColor],
                                     range: NSRange(location: 0, length: lineString.length))
            result.append(lineString)
        }
        return result
    }

    private func info(_ title: String, _ message: String) {
        let alert = NSAlert()
        alert.icon = NSApp.applicationIconImage
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        present(alert, name: "update-info") { _ in }
    }

    private func present(_ alert: NSAlert, name: String, autoClick: Int? = nil, completion: @escaping (NSApplication.ModalResponse) -> Void) {
        NSApp.activate(ignoringOtherApps: true)
        // Testaufnahmen: Glas-Hintergründe lassen sich ohne Bildschirmfreigabe nicht abfotografieren – hell
        // dargestellt bleibt der Dialog auf dem Foto lesbar
        if options.snapshotDir != nil { alert.window.appearance = NSAppearance(named: .aqua) }
        if let window = hostWindow(), window.isVisible, window.attachedSheet == nil {
            alert.beginSheetModal(for: window, completionHandler: completion)
        } else {
            alert.layout()
            alert.window.center()
            alert.window.makeKeyAndOrderFront(nil)
            // Kein Fenster offen (z. B. gerade minimiert): als eigenes Dialogfenster
            let response = alert.runModal()
            completion(response)
            return
        }
        onPresentWindow?(alert.window, name)
        if let index = autoClick {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) {
                alert.buttons[index].performClick(nil)
            }
        }
    }

    // MARK: - Laden und prüfen

    private func download(_ release: ReleaseInfo) {
        guard let asset = release.asset else {
            info(tr("Update nicht möglich", "Update not possible"), UpdateError.noPackageForThisMac(UpdateCore.assetName()).localizedDescription)
            return
        }
        if Bundle.main.bundlePath.contains("/AppTranslocation/") {
            info(tr("Update nicht möglich", "Update not possible"), UpdateError.translocated.localizedDescription)
            return
        }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("aegis-update-\(UUID().uuidString)", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        } catch {
            info(tr("Update nicht möglich", "Update not possible"), error.localizedDescription)
            return
        }
        workDir = dir
        pendingRelease = release
        let panel = ProgressPanel(title: tr("Ægis \(release.version) wird geladen …", "Downloading Ægis \(release.version) …"), total: asset.size) { [weak self] in
            self?.cancelDownload()
        }
        progressPanel = panel
        panel.show(over: hostWindow())
        onPresentWindow?(panel.window, "update-laedt")

        resolveChecksum(release, asset: asset) { [weak self] checksum in
            guard let self, self.progressPanel != nil else { return }
            guard let checksum else {
                self.finishWithError(UpdateError.checksumMissing)
                return
            }
            self.downloadFile(asset) { result in
                switch result {
                case .failure(let error):
                    self.finishWithError(error)
                case .success(let zip):
                    self.progressPanel?.setStatus(tr("Wird geprüft …", "Checking …"))
                    DispatchQueue.global(qos: .userInitiated).async {
                        let outcome = Result { try self.prepare(zip: zip, checksum: checksum, release: release, in: dir) }
                        DispatchQueue.main.async {
                            switch outcome {
                            case .success(let app): self.readyToInstall(app)
                            case .failure(let error): self.finishWithError(error)
                            }
                        }
                    }
                }
            }
        }
    }

    /// Prüfsumme: bevorzugt die, die GitHub beim Hochladen selbst berechnet hat; sonst eine `.sha256`-Datei.
    private func resolveChecksum(_ release: ReleaseInfo, asset: ReleaseAsset, completion: @escaping (String?) -> Void) {
        if let digest = asset.sha256 {
            completion(digest)
            return
        }
        guard let checksumAsset = release.checksumAsset else {
            completion(nil)
            return
        }
        URLSession.shared.dataTask(with: assetRequest(checksumAsset)) { data, response, _ in
            let ok = (response as? HTTPURLResponse)?.statusCode == 200
            let text = ok ? String(data: data ?? Data(), encoding: .utf8) ?? "" : ""
            let value = UpdateCore.parseChecksumFile(text, fileName: asset.name)
            DispatchQueue.main.async { completion(value) }
        }.resume()
    }

    private func assetRequest(_ asset: ReleaseAsset) -> URLRequest {
        // Private Repositories: Datei über die API mit Token laden (GitHub leitet auf einen signierten Link um)
        var request: URLRequest
        if let token {
            request = URLRequest(url: asset.apiURL, timeoutInterval: 60)
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            request.setValue("application/octet-stream", forHTTPHeaderField: "Accept")
        } else {
            request = URLRequest(url: asset.downloadURL, timeoutInterval: 60)
        }
        request.setValue("Aegis-Mac/\(AppInfo.version)", forHTTPHeaderField: "User-Agent")
        return request
    }

    private func downloadFile(_ asset: ReleaseAsset, completion: @escaping (Result<URL, Error>) -> Void) {
        downloadCompletion = completion
        let session = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: .main)
        downloadSession = session
        session.downloadTask(with: assetRequest(asset)).resume()
    }

    private func cancelDownload() {
        AppLog.write("Update abgebrochen")
        downloadSession?.invalidateAndCancel()
        downloadSession = nil
        downloadCompletion = nil
        progressPanel?.close()
        progressPanel = nil
        if let workDir { try? FileManager.default.removeItem(at: workDir) }
    }

    private func prepare(zip: URL, checksum: String, release: ReleaseInfo, in dir: URL) throws -> URL {
        try UpdateCore.verify(file: zip, expectedSHA256: checksum)
        let extracted = dir.appendingPathComponent("neu", isDirectory: true)
        let unzip = UpdateCore.run("/usr/bin/ditto", ["-x", "-k", zip.path, extracted.path])
        guard unzip.status == 0 else { throw UpdateError.badArchive(unzip.output) }
        let app = try UpdateCore.findApp(in: extracted)
        UpdateCore.run("/usr/bin/xattr", ["-dr", "com.apple.quarantine", app.path])
        try UpdateCore.validateBundle(at: app, bundleIdentifier: AppInfo.bundleIdentifier, version: release.version)
        try? FileManager.default.removeItem(at: zip)
        return app
    }

    private func readyToInstall(_ app: URL) {
        AppLog.write("Update geprüft, wird installiert: \(app.path)")
        progressPanel?.setStatus(tr("Ægis wird neu gestartet …", "Restarting Ægis …"))
        progressPanel?.setIndeterminate()
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) {
            // Ein offenes Sheet hält AppKit vom Beenden ab – also erst schließen
            self.progressPanel?.close()
            self.progressPanel = nil
            self.installHandler?(app)
        }
    }

    private func finishWithError(_ error: Error) {
        AppLog.write("Update fehlgeschlagen: \(error.localizedDescription)")
        progressPanel?.close()
        progressPanel = nil
        downloadSession?.invalidateAndCancel()
        downloadSession = nil
        if let workDir { try? FileManager.default.removeItem(at: workDir) }
        info(tr("Update fehlgeschlagen", "Update failed"), error.localizedDescription + tr("\n\nDeine installierte Version bleibt unverändert.", "\n\nYour installed version stays unchanged."))
    }

    /// Baut das Austausch- und Neustart-Skript und startet es losgelöst von der App.
    func launchSwap(replacement: URL) -> Bool {
        guard let workDir else { return false }
        let target = Bundle.main.bundleURL
        let parent = target.deletingLastPathComponent()
        let fm = FileManager.default
        let needsAdmin = !fm.isWritableFile(atPath: parent.path) || !fm.isWritableFile(atPath: target.path)
        let swap = workDir.appendingPathComponent("tauschen.sh")
        let relaunch = workDir.appendingPathComponent("neustart.sh")
        do {
            try UpdateCore.swapScript(target: target, replacement: replacement).write(to: swap, atomically: true, encoding: .utf8)
            try UpdateCore.relaunchScript(pid: getpid(), swapScript: swap, needsAdmin: needsAdmin, target: target,
                                          arguments: options.passthrough, workDir: workDir)
                .write(to: relaunch, atomically: true, encoding: .utf8)
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/sh")
            process.arguments = [relaunch.path]
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = (try? FileHandle(forWritingTo: paths.appLog)) ?? FileHandle.nullDevice
            try process.run()
            AppLog.write("Austausch gestartet (Administrator nötig: \(needsAdmin))")
            return true
        } catch {
            AppLog.write("Austausch nicht möglich: \(error.localizedDescription)")
            return false
        }
    }

    // MARK: - URLSessionDownloadDelegate

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        // Der signierte Download-Link darf den GitHub-Token nicht sehen
        var next = request
        if request.url?.host != task.originalRequest?.url?.host {
            next.setValue(nil, forHTTPHeaderField: "Authorization")
        }
        completionHandler(next)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        progressPanel?.update(done: totalBytesWritten, total: totalBytesExpectedToWrite)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        let status = (downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0
        let completion = downloadCompletion
        downloadCompletion = nil
        guard status == 200, let workDir else {
            completion?(.failure(UpdateCore.classify(status: status, hasToken: token != nil, rateLimitRemaining: nil) ?? UpdateError.server(status)))
            return
        }
        let target = workDir.appendingPathComponent(UpdateCore.assetName())
        do {
            try? FileManager.default.removeItem(at: target)
            try FileManager.default.moveItem(at: location, to: target)
            completion?(.success(target))
        } catch {
            completion?(.failure(error))
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error, let completion = downloadCompletion else { return }
        downloadCompletion = nil
        completion(.failure(UpdateError.network(error.localizedDescription)))
    }
}

/// Kleines Fenster mit Fortschrittsbalken während des Downloads.
final class ProgressPanel {
    let window: NSPanel
    private let label = NSTextField(labelWithString: "")
    private let detail = NSTextField(labelWithString: "")
    private let bar = NSProgressIndicator()
    private let onCancel: () -> Void
    private let formatter: ByteCountFormatter = {
        let formatter = ByteCountFormatter()
        formatter.countStyle = .file
        return formatter
    }()

    init(title: String, total: Int, onCancel: @escaping () -> Void) {
        self.onCancel = onCancel
        window = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 420, height: 150), styleMask: [.titled], backing: .buffered, defer: false)
        window.title = tr("Ægis-Update", "Ægis update")
        window.isReleasedWhenClosed = false
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.translatesAutoresizingMaskIntoConstraints = false
        label.stringValue = title
        label.font = .boldSystemFont(ofSize: 13)
        detail.stringValue = total > 0 ? tr("0 von \(formatter.string(fromByteCount: Int64(total)))", "0 of \(formatter.string(fromByteCount: Int64(total)))") : tr("Verbinde mit GitHub …", "Connecting to GitHub …")
        detail.textColor = .secondaryLabelColor
        detail.font = .monospacedDigitSystemFont(ofSize: 11, weight: .regular)
        bar.isIndeterminate = false
        bar.minValue = 0
        bar.maxValue = 1
        bar.style = .bar
        let cancel = NSButton(title: tr("Abbrechen", "Cancel"), target: nil, action: nil)
        cancel.bezelStyle = .rounded
        let text = NSStackView(views: [label, bar, detail])
        text.orientation = .vertical
        text.alignment = .leading
        text.spacing = 8
        let row = NSStackView(views: [icon, text])
        row.alignment = .top
        row.spacing = 14
        let content = NSStackView(views: [row, cancel])
        content.orientation = .vertical
        content.alignment = .trailing
        content.spacing = 12
        content.edgeInsets = NSEdgeInsets(top: 18, left: 20, bottom: 16, right: 20)
        content.translatesAutoresizingMaskIntoConstraints = false
        window.contentView = content
        NSLayoutConstraint.activate([
            icon.widthAnchor.constraint(equalToConstant: 56), icon.heightAnchor.constraint(equalToConstant: 56),
            bar.widthAnchor.constraint(equalToConstant: 300),
        ])
        cancel.target = self
        cancel.action = #selector(cancelPressed)
    }

    func show(over parent: NSWindow?) {
        if let parent, parent.isVisible {
            parent.beginSheet(window)
        } else {
            window.center()
            window.makeKeyAndOrderFront(nil)
        }
    }

    func update(done: Int64, total: Int64) {
        guard total > 0 else { return }
        bar.doubleValue = Double(done) / Double(total)
        detail.stringValue = tr("\(formatter.string(fromByteCount: done)) von \(formatter.string(fromByteCount: total))", "\(formatter.string(fromByteCount: done)) of \(formatter.string(fromByteCount: total))")
    }

    func setStatus(_ text: String) {
        label.stringValue = text
    }

    func setIndeterminate() {
        bar.isIndeterminate = true
        bar.startAnimation(nil)
        detail.stringValue = ""
    }

    func close() {
        if let parent = window.sheetParent { parent.endSheet(window) } else { window.orderOut(nil) }
    }

    @objc private func cancelPressed() {
        onCancel()
    }
}
