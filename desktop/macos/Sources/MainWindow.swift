import AppKit
import WebKit

/// Das Hauptfenster: zuerst ein Startbildschirm, dann die Ægis-Oberfläche in einer WebKit-Ansicht.
final class MainWindowController: NSWindowController, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate,
    WKDownloadDelegate, WKScriptMessageHandler {
    static let background = NSColor(srgbRed: 6 / 255, green: 9 / 255, blue: 20 / 255, alpha: 1)

    private let loading = LoadingView()
    private(set) var webView: WKWebView?
    private var backend: Backend?
    /// Adresse des Ægis-Servers, wenn die App nicht ihr eigenes Backend nutzt (z. B. der Raspberry Pi).
    private(set) var server: URL?
    private var themeObservation: NSKeyValueObservation?
    private var downloads: [ObjectIdentifier: URL] = [:]
    /// Stille Downloads in den Ægis-Ordner (Ægis läuft auf einem Server und legt Dateien auf diesem Mac ab)
    private var drops: [ObjectIdentifier: PendingDrop] = [:]
    var dropOverride: URL?
    var dropConfigFile: URL?
    private var firstLoadDone = false

    var onRetry: (() -> Void)?
    var onCheckForUpdates: (() -> Void)?
    var onFirstLoad: (() -> Void)?
    var openLog: (() -> Void)?
    /// Die Oberfläche bittet, künftig diesen Server zu verwenden (z. B. nach dem Umzug auf den Pi).
    var onSetServer: ((String) -> Void)?

    init() {
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 860),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "Ægis"
        window.minSize = NSSize(width: 520, height: 560)
        window.titlebarAppearsTransparent = true
        window.titlebarSeparatorStyle = .none
        window.backgroundColor = MainWindowController.background
        window.appearance = NSAppearance(named: .darkAqua)
        window.isReleasedWhenClosed = false
        window.tabbingMode = .disallowed
        window.collectionBehavior.insert(.fullScreenPrimary)
        super.init(window: window)
        window.delegate = self
        window.contentView = loading
        loading.onRetry = { [weak self] in self?.onRetry?() }
        loading.onOpenLog = { [weak self] in self?.openLog?() }
        window.center()
        window.setFrameAutosaveName("AegisHauptfenster")
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    // MARK: - Zustände

    func showStarting(_ text: String = tr("Wird gestartet …", "Starting …")) {
        loading.showProgress(text)
        if window?.contentView !== loading { window?.contentView = loading }
        webView = nil
    }

    func showError(_ message: String) {
        loading.showError(message)
        if window?.contentView !== loading { window?.contentView = loading }
        webView?.removeFromSuperview()
        webView = nil
    }

    /// Lädt die Oberfläche, sobald das Backend bereit ist. Der Zugangsschlüssel kommt als Cookie ins Fenster.
    func showApp(backend: Backend) {
        self.backend = backend
        server = nil
        firstLoadDone = false
        let store = WKWebsiteDataStore.default()
        let cookie = HTTPCookie(properties: [
            .domain: "127.0.0.1", .path: "/", .name: "aegis_desktop", .value: backend.token,
            HTTPCookiePropertyKey("HttpOnly"): "TRUE", .sameSitePolicy: HTTPCookieStringPolicy.sameSiteStrict,
        ])!
        store.httpCookieStore.setCookie(cookie) { [weak self] in
            guard let self else { return }
            let webView = self.makeWebView(store: store)
            self.webView = webView
            // Lädt verdeckt hinter dem Startbildschirm und übernimmt das Fenster, sobald die Seite steht
            webView.frame = self.loading.bounds
            webView.autoresizingMask = [.width, .height]
            webView.isHidden = true
            self.loading.addSubview(webView)
            webView.load(URLRequest(url: backend.baseURL))
        }
    }

    /// Lädt Ægis von einem Server statt vom eigenen Backend. Angemeldet wird wie im Browser mit dem Ægis-Konto.
    func showRemote(_ url: URL) {
        backend = nil
        server = url
        firstLoadDone = false
        loading.showProgress(tr("Verbinde mit \(url.host ?? url.absoluteString) …", "Connecting to \(url.host ?? url.absoluteString) …"))
        if window?.contentView !== loading { window?.contentView = loading }
        let webView = makeWebView(store: WKWebsiteDataStore.default())
        self.webView = webView
        webView.frame = loading.bounds
        webView.autoresizingMask = [.width, .height]
        webView.isHidden = true
        loading.addSubview(webView)
        webView.load(URLRequest(url: url))
    }

    /// Öffnet eine Seite von Ægis (z. B. nach dem Klick auf eine Mitteilung). Nur Pfade, nie fremde Adressen.
    func open(path: String) {
        window?.makeKeyAndOrderFront(nil)
        guard let webView, path.hasPrefix("/"), !path.hasPrefix("//") else { return }
        if let hashIndex = path.firstIndex(of: "#") {
            let hash = String(path[hashIndex...])
            guard let data = try? JSONSerialization.data(withJSONObject: [hash]),
                  let json = String(data: data, encoding: .utf8) else { return }
            webView.evaluateJavaScript("window.location.hash = \(json)[0]")
            return
        }
        guard let base = server ?? backend?.baseURL, let url = URL(string: path, relativeTo: base) else { return }
        webView.load(URLRequest(url: url))
    }

    private func makeWebView(store: WKWebsiteDataStore) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = store
        config.applicationNameForUserAgent = "AegisDesktop/\(AppInfo.version) Version/18.0 Safari/605.1.15"
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        if #available(macOS 12.3, *) { config.preferences.isElementFullscreenEnabled = true }
        config.mediaTypesRequiringUserActionForPlayback = []  // Ægis liest Antworten im Gesprächsmodus vor
        let controller = WKUserContentController()
        let script = MainWindowController.bridgeScript(server: server?.absoluteString ?? "")
        controller.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        controller.add(WeakScriptHandler(self), name: "aegis")
        config.userContentController = controller

        let webView = WKWebView(frame: window?.contentView?.bounds ?? .zero, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsMagnification = true
        webView.allowsBackForwardNavigationGestures = false
        webView.setValue(false, forKey: "drawsBackground")
        webView.underPageBackgroundColor = MainWindowController.background
        if #available(macOS 13.3, *) { webView.isInspectable = UserDefaults.standard.bool(forKey: "WebInspector") }
        themeObservation = webView.observe(\.themeColor, options: [.new]) { [weak self] view, _ in
            self?.applyTheme(view.themeColor)
        }
        return webView
    }

    private func applyTheme(_ color: NSColor?) {
        guard let window, let color = color?.usingColorSpace(.sRGB) else { return }
        window.backgroundColor = color
        let light = color.brightnessComponent > 0.6
        window.appearance = NSAppearance(named: light ? .aqua : .darkAqua)
        webView?.underPageBackgroundColor = color
    }

    /// Wird vor jeder Seite eingespielt: macht Ægis bekannt, dass es als Mac-App läuft.
    static func bridgeScript(server: String) -> String {
        let version = AppInfo.version.replacingOccurrences(of: "'", with: "")
        let serverJSON = (try? JSONSerialization.data(withJSONObject: [server])).flatMap { String(data: $0, encoding: .utf8) } ?? "[\"\"]"
        return """
        (() => {
          const post = (message) => { try { window.webkit.messageHandlers.aegis.postMessage(message); } catch (e) { /* egal */ } };
          Object.defineProperty(window, 'aegisDesktop', {
            value: Object.freeze({
              version: '\(version)',
              platform: 'macOS',
              checkForUpdates: () => post({ type: 'checkForUpdates' }),
              setBadge: (count) => post({ type: 'badge', count: Math.max(0, Number(count) || 0) }),
              openDataFolder: () => post({ type: 'openDataFolder' }),
              saveFile: (drop) => post({ type: 'saveFile', id: String(drop?.id || ''), url: String(drop?.url || ''),
                                         name: String(drop?.name || ''), subfolder: String(drop?.subfolder || '') }),
              revealFile: (path) => post({ type: 'revealFile', path: String(path || '') }),
              openDropFolder: () => post({ type: 'openDropFolder' }),
              chooseDropFolder: () => post({ type: 'chooseDropFolder' }),
              server: \(serverJSON)[0],
              setServer: (url) => post({ type: 'setServer', url: String(url || '') }),
              notify: (n) => post({ type: 'notify', title: String((n && n.title) || 'Ægis'), body: String((n && n.body) || ''), url: String((n && n.url) || '/#/chat') }),
              requestNotifications: () => post({ type: 'requestNotifications' }),
            }),
            configurable: false, enumerable: false, writable: false,
          });
          document.documentElement.classList.add('desktop-app');
        })();
        """
    }

    func reload() { webView?.reload() }

    func zoom(_ delta: CGFloat?) {
        guard let webView else { return }
        if let delta { webView.pageZoom = min(2.0, max(0.6, webView.pageZoom + delta)) } else { webView.pageZoom = 1 }
    }

    func toast(_ message: String) {
        sendEvent(["message": message])
    }

    private func sendEvent(_ detail: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: detail),
              let json = String(data: data, encoding: .utf8) else { return }
        webView?.evaluateJavaScript("window.dispatchEvent(new CustomEvent('aegis:desktop', { detail: \(json) }))")
    }

    // MARK: - Nachrichten aus der Oberfläche

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, isOwnOrigin(message.frameInfo.request.url),
              let body = message.body as? [String: Any], let type = body["type"] as? String else { return }
        switch type {
        case "checkForUpdates":
            onCheckForUpdates?()
        case "badge":
            let count = (body["count"] as? NSNumber)?.intValue ?? 0
            NSApp.dockTile.badgeLabel = count > 0 ? (count > 99 ? "99+" : String(count)) : nil
        case "openDataFolder":
            if let home = backend?.paths.home { NSWorkspace.shared.activateFileViewerSelecting([home]) }
        case "saveFile":
            saveDrop(body)
        case "revealFile":
            revealDrop(body["path"] as? String ?? "")
        case "openDropFolder":
            openDropFolder()
        case "chooseDropFolder":
            chooseDropFolder()
        case "notify":
            let title = body["title"] as? String ?? "Ægis"
            let text = body["body"] as? String ?? ""
            let path = body["url"] as? String ?? "/#/chat"
            Notifier.shared.post(title: title, body: text, path: path.hasPrefix("/") ? path : "/#/chat")
        case "requestNotifications":
            Notifier.shared.requestAuthorization(prompt: true)
        case "setServer":
            if let url = body["url"] as? String { onSetServer?(url) }
        default:
            break
        }
    }

    private func isOwnOrigin(_ url: URL?) -> Bool {
        if let server { return ServerAddress.sameOrigin(url, as: server) }
        guard let url, let backend, backend.port > 0 else { return false }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == backend.port
    }

    // MARK: - Navigation

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if isOwnOrigin(url) || ["about", "blob", "data"].contains(url.scheme ?? "") {
            decisionHandler(.allow)
            return
        }
        // Alles andere (Quellen im Netz, E-Mail-Links …) öffnet der Standardbrowser bzw. die passende App
        if ["http", "https", "mailto", "tel"].contains(url.scheme ?? ""), navigationAction.targetFrame?.isMainFrame ?? true {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let disposition = (navigationResponse.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        if !navigationResponse.canShowMIMEType || disposition.lowercased().hasPrefix("attachment") {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !firstLoadDone else { return }
        firstLoadDone = true
        webView.removeFromSuperview()
        webView.isHidden = false
        window?.contentView = webView
        window?.makeFirstResponder(webView)
        onFirstLoad?()
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard !firstLoadDone else { return }
        if let server {
            let hint = ServerAddress.isTailscale(server) ? tr(" Ist Tailscale auf diesem Mac verbunden?", " Is Tailscale connected on this Mac?") : ""
            showError(tr("Der Ægis-Server \(server.host ?? "") ist nicht erreichbar: \(error.localizedDescription).\(hint)\n\n",
                         "The Ægis server \(server.host ?? "") cannot be reached: \(error.localizedDescription).\(hint)\n\n")
                + tr("Andere Adresse: Menü Ægis → Mit Ægis-Server verbinden … – zurück zum Ægis auf diesem Mac: ",
                     "Another address: menu Ægis → Connect to an Ægis server … – back to the Ægis on this Mac: ")
                + tr("Menü Ægis → Ægis auf diesem Mac verwenden.", "menu Ægis → Use Ægis on this Mac."))
            return
        }
        showError(tr("Die Oberfläche ließ sich nicht laden: \(error.localizedDescription)", "The interface could not be loaded: \(error.localizedDescription)"))
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webView.reload()
    }

    // MARK: - Fenster, Dialoge, Dateiauswahl

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if isOwnOrigin(url) { webView.load(navigationAction.request) } else if ["http", "https", "mailto"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
        }
        return nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        sheet(alert) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: tr("Abbrechen", "Cancel"))
        sheet(alert) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: tr("Abbrechen", "Cancel"))
        sheet(alert) { completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    // Mikrofon für das Gespräch mit Ægis – nur für die eigene Oberfläche, nie für fremde Seiten
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        let own = backend.map { origin.protocol == "http" && origin.host == "127.0.0.1" && origin.port == $0.port } ?? false
        decisionHandler(own && type == .microphone ? .grant : .deny)
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        panel.prompt = tr("Auswählen", "Choose")
        guard let window else { completionHandler(nil); return }
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .OK ? panel.urls : nil)
        }
    }

    private func sheet(_ alert: NSAlert, completion: @escaping (NSApplication.ModalResponse) -> Void) {
        if let window, window.attachedSheet == nil {
            alert.beginSheetModal(for: window, completionHandler: completion)
        } else {
            completion(alert.runModal())
        }
    }

    // MARK: - Downloads (Berichte, Diagramme, Termine …)

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        if let drop = drops[ObjectIdentifier(download)] {
            // Ablage in den Ægis-Ordner: ohne Dialog, freier Name erst jetzt (nie überschreiben)
            let target = currentDropFolder.freeURL(in: drop.directory, name: drop.name)
            drops[ObjectIdentifier(download)]?.target = target
            completionHandler(target)
            return
        }
        // „Sichern unter“ statt stillem Ablegen: der Nutzer wählt den Ort, die App braucht keinen Ordnerzugriff
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.canCreateDirectories = true
        let finish: (NSApplication.ModalResponse) -> Void = { [weak self] result in
            guard result == .OK, let url = panel.url else { completionHandler(nil); return }
            try? FileManager.default.removeItem(at: url)
            self?.downloads[ObjectIdentifier(download)] = url
            completionHandler(url)
        }
        if let window, window.attachedSheet == nil { panel.beginSheetModal(for: window, completionHandler: finish) } else { finish(panel.runModal()) }
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let drop = drops.removeValue(forKey: ObjectIdentifier(download)) {
            finishDrop(drop, error: nil)
            return
        }
        guard let url = downloads.removeValue(forKey: ObjectIdentifier(download)) else { return }
        DistributedNotificationCenter.default().post(name: Notification.Name("com.apple.DownloadFileFinished"), object: url.path)
        toast(tr("Gespeichert: \(url.lastPathComponent)", "Saved: \(url.lastPathComponent)"))
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if let drop = drops.removeValue(forKey: ObjectIdentifier(download)) {
            if let target = drop.target { try? FileManager.default.removeItem(at: target) }
            finishDrop(drop, error: error.localizedDescription)
            return
        }
        downloads.removeValue(forKey: ObjectIdentifier(download))
        toast(tr("Download fehlgeschlagen: \(error.localizedDescription)", "Download failed: \(error.localizedDescription)"))
    }
}

// MARK: - Ægis-Ordner (Dateien auf dem Mac ablegen)

struct PendingDrop {
    let id: String
    let name: String
    let directory: URL
    var target: URL?
}

extension MainWindowController {
    var currentDropFolder: DropFolder { DropFolder.current(override: dropOverride) }

    /// Holt eine Datei, die Ægis (auf einem Server) für diesen Mac bereitgestellt hat, still in den Ægis-Ordner.
    fileprivate func saveDrop(_ body: [String: Any]) {
        let id = body["id"] as? String ?? ""
        let rawName = body["name"] as? String ?? ""
        let path = body["url"] as? String ?? ""
        let reply: (String) -> Void = { [weak self] message in
            self?.sendEvent(["type": "drop", "id": id, "ok": false, "name": rawName, "error": message])
        }
        guard !id.isEmpty, id.count <= 64, DropFolder.isFileEndpoint(path), let webView,
              let url = URL(string: path, relativeTo: webView.url)?.absoluteURL, isOwnOrigin(url) else {
            reply(tr("Ungültige Anfrage.", "Invalid request.")); return
        }
        guard let name = DropFolder.sanitizedName(rawName) else { reply(tr("Dieser Dateityp wird nicht abgelegt.", "Files of this type are not saved.")); return }
        guard let subfolder = DropFolder.sanitizedSubfolder(body["subfolder"] as? String) else { reply(tr("Zu viele Unterordner.", "Too many subfolders.")); return }
        let folder = currentDropFolder
        let directory: URL
        do {
            guard let dir = try folder.directory(subfolder: subfolder) else { reply(tr("Der Zielordner liegt außerhalb des Ægis-Ordners.", "The target folder is outside the Ægis folder.")); return }
            directory = dir
        } catch {
            reply(error.localizedDescription); return
        }
        webView.startDownload(using: URLRequest(url: url)) { [weak self] download in
            guard let self else { return }
            download.delegate = self
            self.drops[ObjectIdentifier(download)] = PendingDrop(id: id, name: name, directory: directory)
        }
    }

    fileprivate func finishDrop(_ drop: PendingDrop, error: String?) {
        if let error {
            AppLog.write("Ablage fehlgeschlagen: \(drop.name) – \(error)")
            sendEvent(["type": "drop", "id": drop.id, "ok": false, "name": drop.name, "error": error])
            return
        }
        guard let target = drop.target else { return }
        AppLog.write("Abgelegt: \(target.path)")
        sendEvent(["type": "drop", "id": drop.id, "ok": true, "name": target.lastPathComponent,
                   "path": DropFolder.displayPath(target)])
    }

    /// Zeigt eine abgelegte Datei im Finder – nur innerhalb des Ægis-Ordners.
    fileprivate func revealDrop(_ raw: String) {
        let url = URL(fileURLWithPath: (raw as NSString).expandingTildeInPath)
        guard !raw.isEmpty, currentDropFolder.contains(url) else { return }
        if FileManager.default.fileExists(atPath: url.path) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else {
            toast(tr("Die Datei liegt nicht mehr im Ægis-Ordner.", "The file is no longer in the Ægis folder."))
        }
    }

    func openDropFolder() {
        let root = currentDropFolder.root
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        NSWorkspace.shared.open(root)
    }

    func chooseDropFolder() {
        guard dropOverride == nil else { toast(tr("Der Ægis-Ordner ist per Startoption festgelegt.", "The Ægis folder is set by a start option.")); return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = tr("Als Ægis-Ordner wählen", "Use as Ægis folder")
        panel.message = tr("Hier legt Ægis Dateien ab, die es für Sie erstellt.", "This is where Ægis puts files it creates for you.")
        panel.directoryURL = currentDropFolder.root.deletingLastPathComponent()
        let finish: (NSApplication.ModalResponse) -> Void = { [weak self] response in
            guard let self, response == .OK, let url = panel.url else { return }
            UserDefaults.standard.set(url.path, forKey: DropFolder.defaultsKey)
            let folder = self.currentDropFolder
            if let file = self.dropConfigFile { folder.writeConfig(to: file) }
            AppLog.write("Ægis-Ordner: \(url.path)")
            self.sendEvent(["type": "dropFolder", "path": DropFolder.displayPath(url)])
            self.toast(tr("Ægis legt Dateien jetzt in \(DropFolder.displayPath(url)) ab.", "Ægis now puts files into \(DropFolder.displayPath(url))."))
        }
        if let window, window.attachedSheet == nil { panel.beginSheetModal(for: window, completionHandler: finish) } else { finish(panel.runModal()) }
    }
}

/// Verhindert einen Kreisbezug zwischen WebKit und dem Fenster.
private final class WeakScriptHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ target: WKScriptMessageHandler) { self.target = target }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(controller, didReceive: message)
    }
}

/// Startbildschirm mit Kugel, Fortschritt und – falls nötig – Fehlermeldung.
final class LoadingView: NSView {
    private let icon = NSImageView()
    private let title = NSTextField(labelWithString: "Ægis")
    private let status = NSTextField(wrappingLabelWithString: "")
    private let spinner = NSProgressIndicator()
    private let retry = NSButton(title: tr("Erneut versuchen", "Try again"), target: nil, action: nil)
    private let log = NSButton(title: tr("Protokoll öffnen", "Open log"), target: nil, action: nil)
    var onRetry: (() -> Void)?
    var onOpenLog: (() -> Void)?

    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        layer?.backgroundColor = MainWindowController.background.cgColor
        icon.image = NSApp.applicationIconImage
        icon.imageScaling = .scaleProportionallyUpOrDown
        title.font = .systemFont(ofSize: 30, weight: .semibold)
        title.textColor = .white
        status.textColor = NSColor(white: 1, alpha: 0.65)
        status.font = .systemFont(ofSize: 13)
        status.alignment = .center
        status.maximumNumberOfLines = 14
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.appearance = NSAppearance(named: .darkAqua)
        retry.bezelStyle = .rounded
        retry.keyEquivalent = "\r"
        retry.target = self
        retry.action = #selector(retryPressed)
        log.bezelStyle = .rounded
        log.target = self
        log.action = #selector(logPressed)
        let buttons = NSStackView(views: [log, retry])
        buttons.spacing = 10
        buttons.appearance = NSAppearance(named: .darkAqua)
        let stack = NSStackView(views: [icon, title, spinner, status, buttons])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 14
        stack.setCustomSpacing(4, after: title)
        stack.translatesAutoresizingMaskIntoConstraints = false
        addSubview(stack)
        NSLayoutConstraint.activate([
            icon.widthAnchor.constraint(equalToConstant: 112), icon.heightAnchor.constraint(equalToConstant: 112),
            status.widthAnchor.constraint(lessThanOrEqualToConstant: 520),
            stack.centerXAnchor.constraint(equalTo: centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: centerYAnchor, constant: -20),
            stack.leadingAnchor.constraint(greaterThanOrEqualTo: leadingAnchor, constant: 24),
        ])
        self.buttons = buttons
    }

    private var buttons: NSStackView?

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    func showProgress(_ text: String) {
        status.stringValue = text
        status.textColor = NSColor(white: 1, alpha: 0.65)
        spinner.isHidden = false
        spinner.startAnimation(nil)
        buttons?.isHidden = true
    }

    func showError(_ text: String) {
        status.stringValue = text
        status.textColor = NSColor(srgbRed: 1, green: 0.72, blue: 0.72, alpha: 1)
        spinner.stopAnimation(nil)
        spinner.isHidden = true
        buttons?.isHidden = false
    }

    @objc private func retryPressed() { onRetry?() }
    @objc private func logPressed() { onOpenLog?() }
}
