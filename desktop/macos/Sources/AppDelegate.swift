import AppKit
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuItemValidation {
    private let options: Options
    private let paths: Paths
    private var backend: Backend!
    private var mainWindow: MainWindowController!
    private var updater: Updater!
    private var pendingReplacement: URL?
    private var terminating = false
    private var signalSources: [DispatchSourceSignal] = []

    init(options: Options) {
        self.options = options
        paths = Paths(options: options)
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        do { try paths.prepare() } catch { AppLog.write("Ordner nicht anlegbar: \(error.localizedDescription)") }
        AppLog.configure(paths.appLog)
        AppLog.write("Ægis \(AppInfo.version) startet (\(Bundle.main.bundlePath))")
        installSignalHandlers()
        NSApp.mainMenu = buildMenu()

        mainWindow = MainWindowController()
        mainWindow.dropOverride = options.dropDir
        mainWindow.dropConfigFile = paths.dropConfig
        mainWindow.currentDropFolder.writeConfig(to: paths.dropConfig)
        mainWindow.onRetry = { [weak self] in self?.start() }
        mainWindow.onSetServer = { [weak self] raw in self?.offerServer(raw) }
        Notifier.shared.onOpen = { [weak self] path in self?.mainWindow.open(path: path) }
        Notifier.shared.activate()
        // Updates kommen über den Pi oder direkt von GitHub (der Mac baut sich selbst): Einstellungen → Updates zeigen den Stand
        mainWindow.onCheckForUpdates = { [weak self] in self?.mainWindow.open(path: AppDelegate.updatesPath) }
        mainWindow.openLog = { [weak self] in self?.openLog(nil) }
        mainWindow.onFirstLoad = { [weak self] in self?.firstLoad() }
        mainWindow.showWindow(nil)
        NSApp.activate(ignoringOtherApps: true)

        updater = Updater(options: options, paths: paths)
        updater.hostWindow = { [weak self] in self?.mainWindow.window }
        updater.installHandler = { [weak self] app in self?.install(app) }
        updater.onPresentWindow = { [weak self] window, name in self?.snapshotDialog(window, name: name) }

        backend = Backend(paths: paths)
        backend.onUnexpectedExit = { [weak self] error in
            guard let self, !self.terminating else { return }
            self.mainWindow.showError(error.localizedDescription)
        }
        start()
        // Ægis builds its updates itself (backend, aegis/geraete_update.py). This updater needs a published release, and
        // without one it would ask every new user for a GitHub token – so it only runs against a test server.
        if options.updateAPI != nil { updater.scheduleAutomaticChecks() }
    }

    /// Mit gespeicherter Server-Adresse (z. B. der Raspberry Pi) wird kein eigenes Backend gestartet.
    private func start() {
        if let server = ServerAddress.load(from: paths.serverFile) {
            AppLog.write("Verbinde mit Ægis-Server \(server.absoluteString)")
            mainWindow.showRemote(server)
        } else {
            startBackend()
        }
    }

    private func startBackend() {
        mainWindow.showStarting()
        backend.start { [weak self] result in
            guard let self else { return }
            switch result {
            case .success:
                self.mainWindow.showApp(backend: self.backend)
            case .failure(let error):
                AppLog.write("Start fehlgeschlagen: \(error.localizedDescription)")
                self.mainWindow.showError(error.localizedDescription)
            }
        }
    }

    private func firstLoad() {
        guard let dir = options.snapshotDir, let window = mainWindow.window else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) { [weak self] in
            guard let self else { return }
            Snapshot.capture(window: window, webView: self.mainWindow.webView, to: dir.appendingPathComponent("fenster-\(AppInfo.version).png")) {
                Snapshot.writeReady(to: dir, info: [
                    "version": AppInfo.version, "port": self.backend.port, "backendPid": Int(self.backend.pid),
                    "appPid": Int(getpid()), "bundle": Bundle.main.bundlePath, "token": self.backend.token,
                ])
            }
        }
    }

    private func snapshotDialog(_ dialog: NSWindow, name: String) {
        guard let dir = options.snapshotDir, let window = mainWindow.window else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.9) { [weak self] in
            let url = dir.appendingPathComponent("\(name)-\(AppInfo.version).png")
            if dialog.sheetParent === window {
                Snapshot.capture(window: window, webView: self?.mainWindow.webView, sheet: dialog, to: url)
            } else {
                Snapshot.capture(panel: dialog, to: url)
            }
        }
    }

    // MARK: - Beenden: Backend immer mitnehmen

    /// Fenster zu heißt nicht Ægis beenden: Laufende Antworten, Recherchen, Trainings und Aufträge der KI-Mitarbeiter
    /// laufen weiter, und die Seite bleibt, wie sie war. Ein Klick aufs Dock-Symbol holt das Fenster zurück,
    /// beendet wird mit ⌘Q.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if terminating { return .terminateLater }
        terminating = true
        AppLog.write("Ægis wird beendet")
        backend.stop { [weak self] in
            guard let self else { return }
            if let replacement = self.pendingReplacement, !self.updater.launchSwap(replacement: replacement) {
                AppLog.write("Update konnte nicht installiert werden")
            }
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { mainWindow.showWindow(nil) }
        return true
    }

    /// SIGTERM/SIGINT (z. B. beim Abmelden oder aus dem Terminal) beendet die App sauber – mit Backend.
    private func installSignalHandlers() {
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler { AppDelegate.requestTermination() }
            source.resume()
            signalSources.append(source)
        }
    }

    private func install(_ app: URL) {
        pendingReplacement = app
        AppDelegate.requestTermination()
    }

    /// Beenden über die Run Loop anstoßen – nie direkt aus einem Block der Hauptwarteschlange, sonst
    /// blockiert `.terminateLater` die Rückmeldung des Backends.
    static func requestTermination() {
        NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0, inModes: [.common])
    }

    // MARK: - Menü

    private func buildMenu() -> NSMenu {
        let main = NSMenu()

        let appMenu = NSMenu(title: "Ægis")
        appMenu.addItem(withTitle: tr("Über Ægis", "About Ægis"), action: #selector(about(_:)), keyEquivalent: "").target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: tr("Nach Updates suchen …", "Check for updates …"), action: #selector(checkForUpdates(_:)), keyEquivalent: "").target = self
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: tr("Mit Ægis-Server verbinden …", "Connect to an Ægis server …"), action: #selector(connectServer(_:)), keyEquivalent: "").target = self
        appMenu.addItem(withTitle: tr("Ægis auf diesem Mac verwenden", "Use Ægis on this Mac"), action: #selector(useLocal(_:)), keyEquivalent: "").target = self
        appMenu.addItem(.separator())
        let services = NSMenuItem(title: tr("Dienste", "Services"), action: nil, keyEquivalent: "")
        services.submenu = NSMenu(title: tr("Dienste", "Services"))
        NSApp.servicesMenu = services.submenu
        appMenu.addItem(services)
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: tr("Ægis ausblenden", "Hide Ægis"), action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let others = appMenu.addItem(withTitle: tr("Andere ausblenden", "Hide Others"), action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        others.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: tr("Alle einblenden", "Show All"), action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: tr("Ægis beenden", "Quit Ægis"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        main.addItem(submenu: appMenu)

        let file = NSMenu(title: tr("Ablage", "File"))
        file.addItem(withTitle: tr("Ægis-Ordner öffnen", "Open Ægis folder"), action: #selector(openDropFolder(_:)), keyEquivalent: "o").keyEquivalentModifierMask = [.command, .shift]
        file.addItem(withTitle: tr("Ægis-Ordner wählen …", "Choose Ægis folder …"), action: #selector(chooseDropFolder(_:)), keyEquivalent: "")
        for item in file.items { item.target = self }
        main.addItem(submenu: file)

        let edit = NSMenu(title: tr("Bearbeiten", "Edit"))
        edit.addItem(withTitle: tr("Widerrufen", "Undo"), action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: tr("Wiederholen", "Redo"), action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: tr("Ausschneiden", "Cut"), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: tr("Kopieren", "Copy"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: tr("Einsetzen", "Paste"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: tr("Alles auswählen", "Select All"), action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        main.addItem(submenu: edit)

        let view = NSMenu(title: tr("Darstellung", "View"))
        view.addItem(withTitle: tr("Neu laden", "Reload"), action: #selector(reload(_:)), keyEquivalent: "r").target = self
        view.addItem(.separator())
        view.addItem(withTitle: tr("Originalgröße", "Actual Size"), action: #selector(zoomReset(_:)), keyEquivalent: "0").target = self
        view.addItem(withTitle: tr("Vergrößern", "Zoom In"), action: #selector(zoomIn(_:)), keyEquivalent: "+").target = self
        view.addItem(withTitle: tr("Verkleinern", "Zoom Out"), action: #selector(zoomOut(_:)), keyEquivalent: "-").target = self
        view.addItem(.separator())
        let fullscreen = view.addItem(withTitle: tr("Vollbild", "Full Screen"), action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fullscreen.keyEquivalentModifierMask = [.command, .control]
        main.addItem(submenu: view)

        let window = NSMenu(title: tr("Fenster", "Window"))
        window.addItem(withTitle: tr("Im Dock ablegen", "Minimize"), action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        window.addItem(withTitle: tr("Zoomen", "Zoom"), action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        window.addItem(.separator())
        window.addItem(withTitle: tr("Fenster schließen", "Close window"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.windowsMenu = window
        main.addItem(submenu: window)

        let help = NSMenu(title: tr("Hilfe", "Help"))
        help.addItem(withTitle: tr("Ægis auf GitHub", "Ægis on GitHub"), action: #selector(openProject(_:)), keyEquivalent: "").target = self
        help.addItem(withTitle: tr("Versionshinweise", "Release notes"), action: #selector(openReleases(_:)), keyEquivalent: "").target = self
        help.addItem(.separator())
        help.addItem(withTitle: tr("Datenordner im Finder zeigen", "Show data folder in Finder"), action: #selector(showDataFolder(_:)), keyEquivalent: "").target = self
        help.addItem(withTitle: tr("Protokoll öffnen", "Open log"), action: #selector(openLog(_:)), keyEquivalent: "").target = self
        NSApp.helpMenu = help
        main.addItem(submenu: help)
        return main
    }

    @objc private func about(_ sender: Any?) {
        let credits = NSAttributedString(
            string: tr("Der KI-Agent für dein Unternehmen.\nDaten AES-256-verschlüsselt in\n\(paths.home.path)", "Your own AI agent.\nData encrypted with AES-256 in\n\(paths.home.path)"),
            attributes: [.font: NSFont.systemFont(ofSize: 11), .foregroundColor: NSColor.secondaryLabelColor])
        NSApp.orderFrontStandardAboutPanel(options: [
            .applicationName: "Ægis", .applicationVersion: AppInfo.version, .version: "", .credits: credits,
        ])
    }

    @objc private func openDropFolder(_ sender: Any?) { mainWindow.openDropFolder() }
    @objc private func chooseDropFolder(_ sender: Any?) { mainWindow.chooseDropFolder() }

    // MARK: - Server (z. B. Raspberry Pi über Tailscale)

    func validateMenuItem(_ menuItem: NSMenuItem) -> Bool {
        if menuItem.action == #selector(useLocal(_:)) { return mainWindow?.server != nil }
        return true
    }

    @objc private func connectServer(_ sender: Any?) {
        askForServer(prefill: mainWindow.server?.absoluteString ?? "", message: nil)
    }

    private func askForServer(prefill: String, message: String?) {
        let alert = NSAlert()
        alert.messageText = tr("Mit Ægis-Server verbinden", "Connect to an Ægis server")
        alert.informativeText = (message.map { "\($0)\n\n" } ?? "")
            + tr("Adresse des Servers, z. B. des Raspberry Pi im Tailscale-Netz (raspberrypi.tail1234.ts.net). ",
                 "Address of the server, e.g. of the Raspberry Pi in the Tailscale network (raspberrypi.tail1234.ts.net). ")
            + tr("Die App merkt sich die Adresse und zeigt ab jetzt Ægis von dort; die Daten liegen dann auf dem Server. ",
                 "The app remembers the address and from now on shows Ægis from there; the data then lives on the server. ")
            + tr("Die Daten auf diesem Mac bleiben unverändert.", "The data on this Mac stays unchanged.")
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 360, height: 24))
        field.stringValue = prefill
        field.placeholderString = "https://raspberrypi.tail1234.ts.net"
        alert.accessoryView = field
        alert.addButton(withTitle: tr("Verbinden", "Connect"))
        alert.addButton(withTitle: tr("Abbrechen", "Cancel"))
        alert.window.initialFirstResponder = field
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        switch ServerAddress.normalize(field.stringValue) {
        case .failure(let problem):
            askForServer(prefill: field.stringValue, message: ServerAddress.message(for: problem))
        case .success(let url):
            verify(url) { [weak self] problem in
                guard let self else { return }
                if let problem {
                    self.askForServer(prefill: field.stringValue, message: problem)
                } else {
                    self.switchToServer(url)
                }
            }
        }
    }

    /// Die Oberfläche schlägt eine Adresse vor (z. B. nach dem Umzug auf den Pi): nachfragen, prüfen, umschalten.
    private func offerServer(_ raw: String) {
        guard case .success(let url) = ServerAddress.normalize(raw), url != mainWindow.server else { return }
        let alert = NSAlert()
        alert.messageText = tr("Ab jetzt den Ægis-Server verwenden?", "Use the Ægis server from now on?")
        alert.informativeText = tr("Die App zeigt dann Ægis von \(url.host ?? url.absoluteString). Zurück geht es jederzeit über das Menü Ægis → Ægis auf diesem Mac verwenden.", "The app then shows Ægis from \(url.host ?? url.absoluteString). You can go back at any time with the menu Ægis → Use Ægis on this Mac.")
        alert.addButton(withTitle: tr("Umschalten", "Switch"))
        alert.addButton(withTitle: tr("Abbrechen", "Cancel"))
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        verify(url) { [weak self] problem in
            if let problem { self?.askForServer(prefill: url.absoluteString, message: problem) } else { self?.switchToServer(url) }
        }
    }

    /// Läuft unter der Adresse wirklich Ægis? `completion(nil)` = ja, sonst eine Fehlermeldung.
    private func verify(_ url: URL, completion: @escaping (String?) -> Void) {
        mainWindow.showStarting(tr("Prüfe \(url.host ?? url.absoluteString) …", "Checking \(url.host ?? url.absoluteString) …"))
        let restore: () -> Void = { [weak self] in
            guard let self else { return }
            if let server = self.mainWindow.server { self.mainWindow.showRemote(server) } else if self.backend.isRunning { self.mainWindow.showApp(backend: self.backend) } else { self.start() }
        }
        var request = URLRequest(url: url.appendingPathComponent("api/server-info"), timeoutInterval: 8)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        URLSession.shared.dataTask(with: request) { data, response, error in
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            let finish: (String?) -> Void = { problem in
                DispatchQueue.main.async {
                    if problem != nil { restore() }
                    completion(problem)
                }
            }
            if let error {
                let hint = ServerAddress.isTailscale(url) ? tr(" Ist Tailscale auf diesem Mac verbunden?", " Is Tailscale connected on this Mac?") : ""
                finish(tr("Keine Verbindung zu \(url.host ?? ""): \(error.localizedDescription).\(hint)", "No connection to \(url.host ?? ""): \(error.localizedDescription).\(hint)"))
                return
            }
            if status == 200, let data, ServerAddress.looksLikeAegis(data) { finish(nil); return }
            // Ältere Ægis-Server kennen /api/server-info noch nicht
            var health = URLRequest(url: url.appendingPathComponent("api/health"), timeoutInterval: 8)
            health.setValue("application/json", forHTTPHeaderField: "Accept")
            URLSession.shared.dataTask(with: health) { data, response, _ in
                let ok = (response as? HTTPURLResponse)?.statusCode == 200 && data.map(ServerAddress.looksLikeAegis) == true
                finish(ok ? nil : tr("Unter \(url.absoluteString) antwortet kein Ægis.", "No Ægis answers at \(url.absoluteString)."))
            }.resume()
        }.resume()
    }

    private func switchToServer(_ url: URL) {
        do {
            try ServerAddress.save(url, to: paths.serverFile)
        } catch {
            AppLog.write("Server-Adresse nicht gespeichert: \(error.localizedDescription)")
        }
        AppLog.write("Ægis-Server: \(url.absoluteString)")
        // Das eigene Backend wird nicht mehr gebraucht
        backend.stop { [weak self] in self?.mainWindow.showRemote(url) }
    }

    @objc private func useLocal(_ sender: Any?) {
        guard mainWindow.server != nil else { return }
        ServerAddress.clear(at: paths.serverFile)
        AppLog.write("Zurück zum Ægis auf diesem Mac")
        startBackend()
    }

    static let updatesPath = "/#/einstellungen?tab=updates"
    @objc private func checkForUpdates(_ sender: Any?) { mainWindow.open(path: AppDelegate.updatesPath) }
    @objc private func reload(_ sender: Any?) { mainWindow.reload() }
    @objc private func zoomReset(_ sender: Any?) { mainWindow.zoom(nil) }
    @objc private func zoomIn(_ sender: Any?) { mainWindow.zoom(0.1) }
    @objc private func zoomOut(_ sender: Any?) { mainWindow.zoom(-0.1) }
    @objc private func showDataFolder(_ sender: Any?) { NSWorkspace.shared.activateFileViewerSelecting([paths.home]) }
    @objc private func openLog(_ sender: Any?) {
        let log = FileManager.default.fileExists(atPath: paths.backendLog.path) ? paths.backendLog : paths.appLog
        NSWorkspace.shared.open(log)
    }
    @objc private func openProject(_ sender: Any?) {
        NSWorkspace.shared.open(URL(string: "https://github.com/\(AppInfo.updateRepository)")!)
    }
    @objc private func openReleases(_ sender: Any?) {
        NSWorkspace.shared.open(URL(string: "https://github.com/\(AppInfo.updateRepository)/blob/main/CHANGELOG.md")!)
    }
}

private extension NSMenu {
    func addItem(submenu: NSMenu) {
        let item = NSMenuItem(title: submenu.title, action: nil, keyEquivalent: "")
        item.submenu = submenu
        addItem(item)
    }
}
