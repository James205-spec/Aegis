import AppKit
import UserNotifications

/// Mitteilungen im Mitteilungszentrum von macOS.
///
/// WebKit-Fenster in Apps bekommen keinen Web-Push. Deshalb meldet die Oberfläche neue Benachrichtigungen über
/// die Brücke (`window.aegisDesktop.notify`), und die App zeigt sie als echte Mac-Mitteilung – solange Ægis
/// läuft. Ein Klick darauf holt das Fenster nach vorn und öffnet die passende Seite.
final class Notifier: NSObject, UNUserNotificationCenterDelegate {
    static let shared = Notifier()

    /// Wird mit dem Pfad (z. B. `/#/aufgaben`) aufgerufen, wenn eine Mitteilung angeklickt wurde.
    var onOpen: ((String) -> Void)?
    private var authorized: Bool?

    /// Nur in einem echten App-Paket gibt es das Mitteilungszentrum (nicht in den Kommandozeilen-Tests).
    private var available: Bool { Bundle.main.bundleIdentifier != nil && Bundle.main.bundleURL.pathExtension == "app" }

    func activate() {
        guard available else { return }
        UNUserNotificationCenter.current().delegate = self
    }

    /// Fragt einmal nach der Erlaubnis. `prompt == true`: auch erneut erklären, falls sie abgelehnt wurde.
    func requestAuthorization(prompt: Bool = false, completion: ((Bool) -> Void)? = nil) {
        guard available else { completion?(false); return }
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { settings in
            DispatchQueue.main.async {
                switch settings.authorizationStatus {
                case .authorized, .provisional:
                    self.authorized = true
                    completion?(true)
                case .denied:
                    self.authorized = false
                    if prompt { self.explainDenied() }
                    completion?(false)
                default:
                    center.requestAuthorization(options: [.alert, .sound, .badge]) { granted, _ in
                        DispatchQueue.main.async {
                            self.authorized = granted
                            completion?(granted)
                        }
                    }
                }
            }
        }
    }

    func post(title: String, body: String, path: String) {
        guard available else { return }
        let send = {
            let content = UNMutableNotificationContent()
            content.title = String(title.prefix(120))
            content.body = String(body.prefix(600))
            content.sound = .default
            content.userInfo = ["path": path]
            let request = UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)
            UNUserNotificationCenter.current().add(request) { error in
                if let error { AppLog.write("Mitteilung nicht gezeigt: \(error.localizedDescription)") }
            }
        }
        if authorized == true {
            send()
        } else {
            requestAuthorization { granted in if granted { send() } }
        }
    }

    private func explainDenied() {
        let alert = NSAlert()
        alert.messageText = tr("Mitteilungen sind für Ægis ausgeschaltet", "Notifications are turned off for Ægis")
        alert.informativeText = tr("Einschalten unter Systemeinstellungen → Mitteilungen → Ægis.", "Turn them on under System Settings → Notifications → Ægis.")
        alert.addButton(withTitle: tr("Systemeinstellungen öffnen", "Open System Settings"))
        alert.addButton(withTitle: tr("Später", "Later"))
        if alert.runModal() == .alertFirstButtonReturn,
           let url = URL(string: "x-apple.systempreferences:com.apple.Notifications-Settings.extension") {
            NSWorkspace.shared.open(url)
        }
    }

    // MARK: - UNUserNotificationCenterDelegate

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        // Auch zeigen, während Ægis vorn ist – die Glocke allein übersieht man leicht
        completionHandler([.banner, .sound, .list])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let path = response.notification.request.content.userInfo["path"] as? String ?? "/#/chat"
        DispatchQueue.main.async {
            NSApp.activate(ignoringOtherApps: true)
            self.onOpen?(path)
        }
        completionHandler()
    }
}
