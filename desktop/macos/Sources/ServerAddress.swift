import Foundation

/// Adresse eines Ægis-Servers (z. B. der Raspberry Pi im Tailscale-Netz), mit dem sich die Mac-App verbindet.
///
/// Ist eine Adresse gespeichert, startet die App kein eigenes Backend, sondern zeigt Ægis von diesem Server –
/// die Daten liegen dann dort. Gespeichert wird nur die Adresse in `server.json` (Rechte 600); die Anmeldung
/// läuft wie im Browser über das Ægis-Konto.
enum ServerAddress {
    enum Problem: Error, Equatable {
        case empty
        case invalid
        case unsupportedScheme
        case credentials
    }

    /// Macht aus einer Eingabe wie `pi.tailnet.ts.net`, `https://raspberrypi.local/#/chat` oder
    /// `100.101.102.103:8443` die Basisadresse `https://host[:port]/`. Ohne Schema gilt https.
    static func normalize(_ input: String) -> Result<URL, Problem> {
        var text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return .failure(.empty) }
        if !text.contains("://") { text = "https://" + text }
        guard var components = URLComponents(string: text), let scheme = components.scheme?.lowercased() else {
            return .failure(.invalid)
        }
        guard scheme == "https" || scheme == "http" else { return .failure(.unsupportedScheme) }
        guard components.user == nil, components.password == nil else { return .failure(.credentials) }
        guard let host = components.host, !host.isEmpty, !host.contains(" ") else { return .failure(.invalid) }
        if let port = components.port, !(1...65535).contains(port) { return .failure(.invalid) }
        components.scheme = scheme
        if !host.contains(":") { components.host = host.lowercased() } // IPv6 unverändert lassen
        components.path = "/"
        components.query = nil
        components.fragment = nil
        guard let url = components.url else { return .failure(.invalid) }
        return .success(url)
    }

    static func message(for problem: Problem) -> String {
        switch problem {
        case .empty: return tr("Bitte die Adresse des Ægis-Servers eingeben.", "Please enter the address of the Ægis server.")
        case .invalid: return tr("Das ist keine gültige Adresse. Beispiel: raspberrypi.tail1234.ts.net", "This is not a valid address. Example: raspberrypi.tail1234.ts.net")
        case .unsupportedScheme: return tr("Die Adresse muss mit https:// (oder http://) beginnen.", "The address must start with https:// (or http://).")
        case .credentials: return tr("Bitte die Adresse ohne Benutzername und Passwort eingeben.", "Please enter the address without a user name and password.")
        }
    }

    /// Tailscale-Adressen (100.64.0.0/10) laufen durch den verschlüsselten Tailscale-Tunnel.
    static func isTailscale(_ url: URL) -> Bool {
        guard let host = url.host else { return false }
        if host.hasSuffix(".ts.net") { return true }
        let parts = host.split(separator: ".").compactMap { Int($0) }
        return parts.count == 4 && parts[0] == 100 && (64...127).contains(parts[1])
    }

    /// Gleicher Ursprung (Schema, Host, Port) wie die Server-Adresse?
    static func sameOrigin(_ url: URL?, as base: URL) -> Bool {
        guard let url, let scheme = url.scheme?.lowercased(), let host = url.host?.lowercased() else { return false }
        return scheme == base.scheme && host == base.host && effectivePort(url) == effectivePort(base)
    }

    static func effectivePort(_ url: URL) -> Int {
        url.port ?? (url.scheme?.lowercased() == "http" ? 80 : 443)
    }

    /// Antwort von `GET /api/server-info` (bzw. älter `/api/health`): Läuft dort wirklich Ægis?
    static func looksLikeAegis(_ data: Data) -> Bool {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return false }
        if let app = object["app"] as? String { return app.lowercased() == "aegis" }
        return object["status"] as? String == "ok" && object["version"] is String
    }

    // MARK: - Speichern

    static func load(from file: URL) -> URL? {
        guard let data = try? Data(contentsOf: file),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let raw = object["url"] as? String, case .success(let url) = normalize(raw) else { return nil }
        return url
    }

    static func save(_ url: URL, to file: URL) throws {
        let data = try JSONSerialization.data(withJSONObject: ["url": url.absoluteString], options: [.prettyPrinted])
        try data.write(to: file, options: [.atomic])
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }

    static func clear(at file: URL) {
        try? FileManager.default.removeItem(at: file)
    }
}
