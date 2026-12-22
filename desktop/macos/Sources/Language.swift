import Foundation

/// Language of the app itself: menus, dialogs and messages. It follows macOS – the system language, or the one chosen for
/// Ægis under System Settings → General → Language & Region → Applications. English unless German comes first. What the
/// window shows follows the language of the Ægis account instead.
enum AppLanguage {
    static var isGerman = prefersGerman(Locale.preferredLanguages)

    static func prefersGerman(_ languages: [String]) -> Bool {
        languages.map { $0.lowercased().prefix(2) }.first { $0 == "de" || $0 == "en" } == "de"
    }
}

/// Both versions of a text side by side, so none can be forgotten.
func tr(_ german: String, _ english: String) -> String { AppLanguage.isGerman ? german : english }
