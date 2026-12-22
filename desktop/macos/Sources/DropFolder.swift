import Foundation

/// Der Ægis-Ordner: Hier legt Ægis Dateien ab, die es für den Nutzer erstellt hat („Lege das auf meinem Mac ab“).
///
/// Standard ist `~/Documents/Ægis`. Der Nutzer kann im Menü *Ablage* einen anderen Ordner wählen. Läuft das Backend
/// auf diesem Mac, schreibt es selbst hinein; den Ordner erfährt es aus `ablage.json` im App-Ordner (wirkt ohne
/// Neustart). Läuft Ægis auf einem Server, holt die App die Dateien und legt sie hier ab.
///
/// Sicher begrenzt – dieselben Regeln wie im Backend (`aegis/drops.py`): nur in diesen Ordner, keine Pfadangaben,
/// keine versteckten Dateien, nur Dokumente, Tabellen und Bilder, höchstens drei Unterordner, nie überschreiben.
struct DropFolder {
    static let defaultsKey = "AegisDropFolder"
    static let folderName = "Ægis"
    static let maxDepth = 3
    static let allowedExtensions: Set<String> = [
        "pdf", "docx", "xlsx", "pptx", "odt", "ods", "odp", "csv", "tsv", "md", "txt", "json", "xml", "html",
        "ics", "vcf", "png", "jpg", "jpeg", "gif", "webp", "svg", "zip",
    ]
    private static let reserved: Set<String> = ["con", "prn", "aux", "nul"]

    let root: URL

    static var defaultRoot: URL {
        let documents = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Documents", isDirectory: true)
        return documents.appendingPathComponent(folderName, isDirectory: true)
    }

    /// Ordner aus Startoption (Tests), sonst aus den Einstellungen, sonst `~/Documents/Ægis`.
    static func current(override: URL?, defaults: UserDefaults = .standard) -> DropFolder {
        if let override { return DropFolder(root: override) }
        if let saved = defaults.string(forKey: defaultsKey), !saved.isEmpty {
            return DropFolder(root: URL(fileURLWithPath: saved, isDirectory: true))
        }
        return DropFolder(root: defaultRoot)
    }

    // MARK: - Namen

    /// Ein Datei- oder Ordnername ohne Pfadtrenner, Steuerzeichen und führende Punkte.
    static func cleanPart(_ raw: String) -> String {
        var scalars = String.UnicodeScalarView()
        for scalar in raw.precomposedStringWithCanonicalMapping.unicodeScalars {
            switch scalar.properties.generalCategory {
            case .control, .format, .surrogate, .privateUse, .unassigned: continue
            default: scalars.append(scalar)
            }
        }
        var value = String(scalars)
        for bad in ["/", "\\", ":", "*", "?", "\"", "<", ">", "|"] { value = value.replacingOccurrences(of: bad, with: "-") }
        while value.contains("--") { value = value.replacingOccurrences(of: "--", with: "-") }
        value = value.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        value = value.trimmingCharacters(in: CharacterSet(charactersIn: " ."))
        while let first = value.first, "-~ ".contains(first) { value.removeFirst() }
        value = value.trimmingCharacters(in: .whitespaces)
        if let base = value.lowercased().split(separator: ".").first, reserved.contains(String(base)) { value = "_" + value }
        return value
    }

    /// Prüft und bereinigt einen Dateinamen. Programme, Skripte und Pakete werden abgelehnt.
    static func sanitizedName(_ raw: String) -> String? {
        let last = raw.replacingOccurrences(of: "\\", with: "/").split(separator: "/").last.map(String.init) ?? ""
        let cleaned = cleanPart(last)
        guard let dot = cleaned.lastIndex(of: "."), dot != cleaned.startIndex else { return nil }
        let ext = cleaned[cleaned.index(after: dot)...].lowercased()
        guard allowedExtensions.contains(ext) else { return nil }
        var stem = String(cleaned[..<dot]).trimmingCharacters(in: CharacterSet(charactersIn: " .-"))
        if stem.isEmpty { stem = tr("Datei", "File") }
        return "\(stem.prefix(120)).\(ext)"
    }

    /// Unterordner wie „Berichte/2026“. Absolute Pfade und „..“ fallen weg; nil bei mehr als drei Ebenen.
    static func sanitizedSubfolder(_ raw: String?) -> [String]? {
        guard let raw, !raw.isEmpty else { return [] }
        let parts = raw.replacingOccurrences(of: "\\", with: "/").split(separator: "/")
            .map { cleanPart(String($0)) }
            .filter { !$0.isEmpty && $0 != "." && $0 != ".." }
            .map { String($0.prefix(60)) }
        return parts.count <= maxDepth ? parts : nil
    }

    /// Nur Dateien, die Ægis selbst erzeugt hat, werden abgeholt – kein beliebiger Pfad.
    static func isFileEndpoint(_ path: String) -> Bool {
        let prefix = "/api/files/"
        guard path.hasPrefix(prefix) else { return false }
        let id = path.dropFirst(prefix.count)
        return (8...64).contains(id.count) && id.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-" || $0 == "_") }
    }

    // MARK: - Ablegen

    /// Zielordner (wird angelegt) – nil, wenn er über einen Link aus dem Ægis-Ordner hinausführt.
    func directory(subfolder: [String]) throws -> URL? {
        var dir = root
        for part in subfolder { dir.appendPathComponent(part, isDirectory: true) }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return contains(dir) ? dir : nil
    }

    /// Freier Name: „Bericht.pdf“, sonst „Bericht 2.pdf“, „Bericht 3.pdf“ …
    func freeURL(in dir: URL, name: String) -> URL {
        let fm = FileManager.default
        var candidate = dir.appendingPathComponent(name)
        guard fm.fileExists(atPath: candidate.path) else { return candidate }
        let ext = (name as NSString).pathExtension
        let stem = (name as NSString).deletingPathExtension
        for number in 2..<1000 {
            candidate = dir.appendingPathComponent("\(stem) \(number).\(ext)")
            if !fm.fileExists(atPath: candidate.path) { return candidate }
        }
        return dir.appendingPathComponent("\(stem) \(UUID().uuidString.prefix(6)).\(ext)")
    }

    /// Liegt die Datei (nach Auflösen aller Links) im Ægis-Ordner?
    func contains(_ url: URL) -> Bool {
        let base = root.resolvingSymlinksInPath().standardizedFileURL.path
        let target = url.resolvingSymlinksInPath().standardizedFileURL.path
        return target == base || target.hasPrefix(base.hasSuffix("/") ? base : base + "/")
    }

    /// Pfad mit ~ statt Benutzerordner – für Anzeigen.
    static func displayPath(_ url: URL) -> String {
        let home = NSHomeDirectory()
        let path = url.path
        return path == home || path.hasPrefix(home + "/") ? "~" + path.dropFirst(home.count) : path
    }

    /// Teilt dem Backend den Ordner mit (`AEGIS_DROP_CONFIG`).
    func writeConfig(to file: URL) {
        guard let data = try? JSONSerialization.data(withJSONObject: ["folder": root.path], options: [.sortedKeys]) else { return }
        try? data.write(to: file, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }
}
