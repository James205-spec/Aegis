import Foundation

// Tests für die Update-Logik der Mac-App. Ohne Xcode lauffähig:
//   desktop/macos/scripts/test-swift.sh

var failures = 0
var passed = 0

func check(_ condition: @autoclosure () throws -> Bool, _ message: String, line: Int = #line) {
    do {
        if try condition() { passed += 1 } else { failures += 1; print("✗ Zeile \(line): \(message)") }
    } catch {
        failures += 1
        print("✗ Zeile \(line): \(message) – Fehler: \(error)")
    }
}

func expectError(_ expected: UpdateError, _ message: String, line: Int = #line, _ body: () throws -> Void) {
    do {
        try body()
        failures += 1
        print("✗ Zeile \(line): \(message) – kein Fehler")
    } catch let error as UpdateError {
        if case .checksumMismatch = expected, case .checksumMismatch = error { passed += 1; return }
        if case .wrongBundle = expected, case .wrongBundle = error { passed += 1; return }
        if case .badArchive = expected, case .badArchive = error { passed += 1; return }
        if error == expected { passed += 1 } else { failures += 1; print("✗ Zeile \(line): \(message) – \(error)") }
    } catch {
        failures += 1
        print("✗ Zeile \(line): \(message) – falscher Fehler \(error)")
    }
}

func v(_ s: String) -> SemanticVersion { SemanticVersion(s)! }

// --- Versionen ---------------------------------------------------------------------------------
check(v("v0.2.0") == v("0.2.0"), "führendes v wird ignoriert")
check(v("0.2") == v("0.2.0"), "fehlende Stellen sind 0")
check(v("0.2.0") < v("0.2.1"), "Patch zählt")
check(v("0.2.9") < v("0.10.0"), "numerisch, nicht alphabetisch")
check(v("1.0.0-beta.2") < v("1.0.0"), "Vorabversion ist älter als die fertige")
check(v("1.0.0-beta.2") < v("1.0.0-beta.10"), "Vorabversionen numerisch")
check(v("1.0.0-alpha") < v("1.0.0-beta"), "Vorabversionen alphabetisch")
check(v("1.0.0-alpha") < v("1.0.0-alpha.1"), "längere Vorabversion ist neuer")
check(v("1.0.0+build.7") == v("1.0.0"), "Build-Metadaten zählen nicht")
check(SemanticVersion("") == nil, "leer ist keine Version")
check(SemanticVersion("v1.x") == nil, "Buchstaben sind keine Version")
check(SemanticVersion("1.2.3.4") == nil, "vier Stellen sind keine Version")
check(SemanticVersion("1..2") == nil, "leere Stelle")
check(SemanticVersion("1.0.0-") == nil, "leere Vorabversion")
check(v("v0.3.0-rc.1").description == "0.3.0-rc.1", "Anzeige")

// --- GitHub-Antwort ---------------------------------------------------------------------------
let releaseJSON = """
{
  "tag_name": "v0.3.0",
  "name": "Ægis 0.3.0",
  "body": "## Neu\\n- **Schneller** Start\\n- Fehler behoben",
  "html_url": "https://github.com/jamiefrenzel05-spec/Aegis/releases/tag/v0.3.0",
  "published_at": "2026-11-11T12:00:00Z",
  "assets": [
    {"name": "Aegis-macOS-x86_64.zip", "url": "https://api.github.com/repos/o/r/releases/assets/1",
     "browser_download_url": "https://github.com/o/r/releases/download/v0.3.0/Aegis-macOS-x86_64.zip", "size": 10,
     "digest": "sha256:1111111111111111111111111111111111111111111111111111111111111111"},
    {"name": "Aegis-macOS-arm64.zip", "url": "https://api.github.com/repos/o/r/releases/assets/2",
     "browser_download_url": "https://github.com/o/r/releases/download/v0.3.0/Aegis-macOS-arm64.zip", "size": 73400320,
     "digest": "sha256:ABCDEFabcdef0000000000000000000000000000000000000000000000000000"},
    {"name": "Aegis-macOS-arm64.zip.sha256", "url": "https://api.github.com/repos/o/r/releases/assets/3",
     "browser_download_url": "https://github.com/o/r/releases/download/v0.3.0/Aegis-macOS-arm64.zip.sha256", "size": 90}
  ]
}
""".data(using: .utf8)!

do {
    let release = try UpdateCore.parseRelease(releaseJSON, arch: "arm64")
    check(release.version == v("0.3.0"), "Version aus dem Tag")
    check(release.title == "Ægis 0.3.0", "Titel")
    check(release.asset?.name == "Aegis-macOS-arm64.zip", "Paket passend zum Prozessor")
    check(release.asset?.size == 73400320, "Größe")
    check(release.asset?.sha256 == "abcdefabcdef0000000000000000000000000000000000000000000000000000", "Prüfsumme von GitHub, kleingeschrieben")
    check(release.asset?.apiURL.absoluteString.hasSuffix("/assets/2") == true, "API-Adresse für private Repositories")
    check(release.checksumAsset?.name == "Aegis-macOS-arm64.zip.sha256", "Prüfsummendatei gefunden")
    check(release.publishedAt != nil, "Datum gelesen")
    check(release.notes.contains("Schneller"), "Versionshinweise")
    let intel = try UpdateCore.parseRelease(releaseJSON, arch: "x86_64")
    check(intel.asset?.name == "Aegis-macOS-x86_64.zip", "Intel-Paket")
    let none = try UpdateCore.parseRelease(#"{"tag_name":"v9.0.0","assets":[]}"#.data(using: .utf8)!)
    check(none.asset == nil, "ohne Paket kein Asset")
    check(none.title == "Ægis 9.0.0", "Titel ersatzweise aus der Version")
} catch {
    failures += 1
    print("✗ Release nicht lesbar: \(error)")
}
expectError(.malformedRelease, "kaputte Antwort") { _ = try UpdateCore.parseRelease(Data("{}".utf8)) }
expectError(.malformedRelease, "Tag ohne Version") { _ = try UpdateCore.parseRelease(Data(#"{"tag_name":"nightly"}"#.utf8)) }

// --- Entscheidung -------------------------------------------------------------------------------
let release = try! UpdateCore.parseRelease(releaseJSON, arch: "arm64")
check(UpdateCore.decision(current: v("0.2.0"), release: release, skipped: nil, userInitiated: false) == .available, "neuer → anbieten")
check(UpdateCore.decision(current: v("0.3.0"), release: release, skipped: nil, userInitiated: true) == .upToDate, "gleich → aktuell")
check(UpdateCore.decision(current: v("0.4.0"), release: release, skipped: nil, userInitiated: true) == .upToDate, "älteres Release nie installieren")
check(UpdateCore.decision(current: v("0.2.0"), release: release, skipped: "0.3.0", userInitiated: false) == .skipped, "übersprungene Version still")
check(UpdateCore.decision(current: v("0.2.0"), release: release, skipped: "0.3.0", userInitiated: true) == .available, "von Hand trotzdem anbieten")
check(UpdateCore.decision(current: v("0.2.0"), release: release, skipped: "0.2.5", userInitiated: false) == .available, "andere übersprungene Version zählt nicht")

// --- Antworten von GitHub -----------------------------------------------------------------------
check(UpdateCore.classify(status: 200, hasToken: false, rateLimitRemaining: nil) == nil, "200 ok")
check(UpdateCore.classify(status: 404, hasToken: false, rateLimitRemaining: "59") == .needsAccess, "privat ohne Token → Zugang einrichten")
check(UpdateCore.classify(status: 404, hasToken: true, rateLimitRemaining: "4999") == .noAccessWithToken, "Token ohne Rechte")
check(UpdateCore.classify(status: 401, hasToken: true, rateLimitRemaining: nil) == .invalidToken, "Token ungültig")
check(UpdateCore.classify(status: 403, hasToken: false, rateLimitRemaining: "0") == .rateLimited, "Limit erreicht")
check(UpdateCore.classify(status: 429, hasToken: true, rateLimitRemaining: nil) == .rateLimited, "429")
check(UpdateCore.classify(status: 502, hasToken: true, rateLimitRemaining: nil) == .server(502), "Serverfehler")

// --- Prüfsummen ---------------------------------------------------------------------------------
let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("aegis-update-tests-\(UUID().uuidString)")
try! FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
let file = tmp.appendingPathComponent("paket.zip")
try! Data("Ægis".utf8).write(to: file)
let actual = try! UpdateCore.sha256Hex(of: file)
check(actual.count == 64 && actual == actual.lowercased(), "SHA-256 als Hex")
check((try? UpdateCore.verify(file: file, expectedSHA256: actual.uppercased())) != nil, "Prüfsumme passt (Groß-/Kleinschreibung egal)")
expectError(.checksumMismatch(expected: "", actual: ""), "falsche Prüfsumme wird abgelehnt") {
    try UpdateCore.verify(file: file, expectedSHA256: String(repeating: "0", count: 64))
}
let sumFile = "\(actual)  paket.zip\nffff  kaputt\n\(String(repeating: "a", count: 64)) *anderes.zip\n"
check(UpdateCore.parseChecksumFile(sumFile, fileName: "paket.zip") == actual, "shasum-Format")
check(UpdateCore.parseChecksumFile(sumFile, fileName: "anderes.zip") == String(repeating: "a", count: 64), "Binärmodus-Stern")
check(UpdateCore.parseChecksumFile("\(actual)\n", fileName: "paket.zip") == actual, "nur Hex")
check(UpdateCore.parseChecksumFile("nichts", fileName: "paket.zip") == nil, "unlesbar")

// --- App im Archiv -----------------------------------------------------------------------------
let archive = tmp.appendingPathComponent("archiv")
try! FileManager.default.createDirectory(at: archive, withIntermediateDirectories: true)
expectError(.badArchive(""), "leeres Archiv") { _ = try UpdateCore.findApp(in: archive) }
try! FileManager.default.createDirectory(at: archive.appendingPathComponent("Ægis.app/Contents"), withIntermediateDirectories: true)
check((try? UpdateCore.findApp(in: archive))?.lastPathComponent == "Ægis.app", "App gefunden")
expectError(.wrongBundle(""), "App ohne Info.plist") {
    try UpdateCore.validateBundle(at: archive.appendingPathComponent("Ægis.app"), bundleIdentifier: "de.aegis.desktop", version: v("0.3.0"))
}
let plist: [String: Any] = ["CFBundleIdentifier": "com.fremd.app", "CFBundleShortVersionString": "0.3.0", "CFBundleExecutable": "Aegis"]
try! PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
    .write(to: archive.appendingPathComponent("Ægis.app/Contents/Info.plist"))
expectError(.wrongBundle(""), "fremde App wird abgelehnt") {
    try UpdateCore.validateBundle(at: archive.appendingPathComponent("Ægis.app"), bundleIdentifier: "de.aegis.desktop", version: v("0.3.0"))
}
try! FileManager.default.createDirectory(at: archive.appendingPathComponent("Zweite.app"), withIntermediateDirectories: true)
expectError(.badArchive(""), "zwei Apps") { _ = try UpdateCore.findApp(in: archive) }

// --- Austausch-Skripte --------------------------------------------------------------------------
check(UpdateCore.shellQuote("/Applications/Ægis.app") == "'/Applications/Ægis.app'", "Pfad in Anführungszeichen")
check(UpdateCore.shellQuote("a'b") == "'a'\\''b'", "Hochkomma maskiert")
let swap = UpdateCore.swapScript(target: URL(fileURLWithPath: "/Applications/Ægis.app"), replacement: URL(fileURLWithPath: "/tmp/x/Ægis.app"))
check(swap.contains("mv '/Applications/Ægis.app' '/Applications/Ægis.app.alt' || exit 1"), "alte App wird erst beiseitegelegt")
check(swap.contains("mv '/Applications/Ægis.app.alt' '/Applications/Ægis.app'"), "bei Fehler zurück")
let relaunch = UpdateCore.relaunchScript(pid: 4242, swapScript: URL(fileURLWithPath: "/tmp/x/tauschen.sh"), needsAdmin: true,
                                         target: URL(fileURLWithPath: "/Applications/Ægis.app"), arguments: ["--home", "/tmp/h o"],
                                         workDir: URL(fileURLWithPath: "/tmp/x"))
check(relaunch.contains("kill -0 4242"), "wartet auf die alte App")
check(relaunch.contains("with administrator privileges"), "Administratorrechte nur zum Tauschen")
check(relaunch.contains("/usr/bin/open -n '/Applications/Ægis.app' --args '--home' '/tmp/h o'"), "Neustart als Benutzer mit gleichen Argumenten")
check(!relaunch.contains("sudo"), "kein sudo")

// Skript tatsächlich ausführen: Austausch gelingt, alte App ist weg
let apps = tmp.appendingPathComponent("Programme")
try! FileManager.default.createDirectory(at: apps.appendingPathComponent("Ægis.app"), withIntermediateDirectories: true)
try! Data("alt".utf8).write(to: apps.appendingPathComponent("Ægis.app/version"))
let staged = tmp.appendingPathComponent("neu/Ægis.app")
try! FileManager.default.createDirectory(at: staged, withIntermediateDirectories: true)
try! Data("neu".utf8).write(to: staged.appendingPathComponent("version"))
let script = tmp.appendingPathComponent("tauschen.sh")
try! UpdateCore.swapScript(target: apps.appendingPathComponent("Ægis.app"), replacement: staged).write(to: script, atomically: true, encoding: .utf8)
check(UpdateCore.run("/bin/sh", [script.path]).status == 0, "Austausch-Skript läuft")
check((try? String(contentsOf: apps.appendingPathComponent("Ægis.app/version"), encoding: .utf8)) == "neu", "neue App an alter Stelle")
check(!FileManager.default.fileExists(atPath: apps.appendingPathComponent("Ægis.app.alt").path), "keine Reste")
// Fehlt die neue App, bleibt die alte erhalten
check(UpdateCore.run("/bin/sh", [script.path]).status != 0, "Austausch ohne neue App schlägt fehl")
check((try? String(contentsOf: apps.appendingPathComponent("Ægis.app/version"), encoding: .utf8)) == "neu", "installierte App bleibt erhalten")

try? FileManager.default.removeItem(at: tmp)

// --- Ægis-Ordner (Dateien auf dem Mac ablegen) ------------------------------------------------
check(DropFolder.sanitizedName("Bericht.pdf") == "Bericht.pdf", "normaler Name bleibt")
check(DropFolder.sanitizedName("../../etc/passwd.txt") == "passwd.txt", "keine Pfadangaben")
check(DropFolder.sanitizedName(".versteckt.txt") == "versteckt.txt", "keine versteckten Dateien")
check(DropFolder.sanitizedName("Präsentation.PPTX") == "Präsentation.pptx", "Endung klein")
check(DropFolder.sanitizedName("CON.txt") == "_CON.txt", "reservierte Namen")
check(DropFolder.sanitizedName("Quartal\u{202E}.csv") == "Quartal.csv", "keine Steuerzeichen")
for bad in ["start.command", "installer.pkg", "Ægis.app", "run.sh", "x.exe", "ohne_endung", "makro.docm"] {
    check(DropFolder.sanitizedName(bad) == nil, "\(bad) wird abgelehnt")
}
check(DropFolder.sanitizedSubfolder("Berichte/2026") == ["Berichte", "2026"], "Unterordner")
check(DropFolder.sanitizedSubfolder("/etc/../../tmp") == ["etc", "tmp"], "kein .. und kein absoluter Pfad")
check(DropFolder.sanitizedSubfolder("a/b/c/d") == nil, "höchstens drei Ebenen")
check(DropFolder.sanitizedSubfolder(nil) == [], "ohne Unterordner")
check(DropFolder.isFileEndpoint("/api/files/AbC_12-xyzQ"), "Datei-Endpunkt")
check(!DropFolder.isFileEndpoint("/api/settings"), "andere Endpunkte nicht")
check(!DropFolder.isFileEndpoint("/api/files/../settings"), "kein Pfadwechsel")
check(!DropFolder.isFileEndpoint("https://evil.example/api/files/AbC_12-xyzQ"), "keine fremde Adresse")

let dropTmp = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("aegis-drop-\(UUID().uuidString)")
let dropFolder = DropFolder(root: dropTmp.appendingPathComponent("Ægis"))
let reports = try! dropFolder.directory(subfolder: ["Berichte"])!
check(reports.path.hasSuffix("Ægis/Berichte"), "Unterordner wird angelegt")
let firstDrop = dropFolder.freeURL(in: reports, name: "Bericht.pdf")
try! Data("eins".utf8).write(to: firstDrop)
check(dropFolder.freeURL(in: reports, name: "Bericht.pdf").lastPathComponent == "Bericht 2.pdf", "nie überschreiben")
check(dropFolder.contains(firstDrop), "Datei liegt im Ægis-Ordner")
check(!dropFolder.contains(URL(fileURLWithPath: "/etc/passwd")), "fremde Datei liegt nicht im Ægis-Ordner")
check(!dropFolder.contains(dropTmp.appendingPathComponent("Ægis-falsch/x.txt")), "Namensvetter zählt nicht")
let outside = dropTmp.appendingPathComponent("anderswo")
try! FileManager.default.createDirectory(at: outside, withIntermediateDirectories: true)
try! FileManager.default.createSymbolicLink(at: dropFolder.root.appendingPathComponent("Link"), withDestinationURL: outside)
check(try dropFolder.directory(subfolder: ["Link"]) == nil, "Link aus dem Ordner heraus wird abgelehnt")
let configFile = dropTmp.appendingPathComponent("ablage.json")
dropFolder.writeConfig(to: configFile)
let configJSON = (try? JSONSerialization.jsonObject(with: Data(contentsOf: configFile))) as? [String: String]
check(configJSON?["folder"] == dropFolder.root.path, "Backend erfährt den Ordner")
let dropDefaults = UserDefaults(suiteName: "aegis-test-\(UUID().uuidString)")!
check(DropFolder.current(override: nil, defaults: dropDefaults).root.path.hasSuffix("Documents/Ægis"), "Standard: Dokumente/Ægis")
dropDefaults.set("/tmp/Eigener", forKey: DropFolder.defaultsKey)
check(DropFolder.current(override: nil, defaults: dropDefaults).root.path == "/tmp/Eigener", "gewählter Ordner")
check(DropFolder.current(override: outside, defaults: dropDefaults).root == outside, "Startoption geht vor")
try? FileManager.default.removeItem(at: dropTmp)

// --- Server-Adresse (Raspberry Pi über Tailscale) ------------------------------------------------
func addr(_ s: String) -> String? { if case .success(let url) = ServerAddress.normalize(s) { return url.absoluteString } else { return nil } }
check(addr("raspberrypi.tail1234.ts.net") == "https://raspberrypi.tail1234.ts.net/", "ohne Schema gilt https")
check(addr("  https://Pi.Tail1234.TS.net/#/chat?x=1 ") == "https://pi.tail1234.ts.net/", "Pfad, Anker und Großschreibung fallen weg")
check(addr("100.101.102.103:8443") == "https://100.101.102.103:8443/", "IP mit Port")
check(addr("http://raspberrypi.local") == "http://raspberrypi.local/", "http bleibt erlaubt")
check(addr("") == nil, "leer")
check(addr("ftp://pi") == nil, "nur http/https")
check(addr("https://nutzer:pw@pi.local") == nil, "keine Zugangsdaten in der Adresse")
check(ServerAddress.normalize("") == .failure(.empty), "leere Eingabe meldet .empty")
let piBase = URL(string: "https://pi.tail1234.ts.net/")!
check(ServerAddress.sameOrigin(URL(string: "https://pi.tail1234.ts.net/api/me"), as: piBase), "gleicher Ursprung")
check(ServerAddress.sameOrigin(URL(string: "https://pi.tail1234.ts.net:443/"), as: piBase), "Standardport zählt gleich")
check(!ServerAddress.sameOrigin(URL(string: "http://pi.tail1234.ts.net/"), as: piBase), "anderes Schema")
check(!ServerAddress.sameOrigin(URL(string: "https://pi.tail1234.ts.net.evil.example/"), as: piBase), "ähnlicher Host")
check(ServerAddress.isTailscale(piBase) && ServerAddress.isTailscale(URL(string: "https://100.64.1.2/")!), "Tailscale erkannt")
check(!ServerAddress.isTailscale(URL(string: "https://100.200.1.2/")!), "100.200.x ist kein Tailscale")
check(ServerAddress.looksLikeAegis(Data(#"{"app":"aegis","version":"0.4.0"}"#.utf8)), "server-info erkannt")
check(ServerAddress.looksLikeAegis(Data(#"{"status":"ok","version":"0.3.1"}"#.utf8)), "ältere Server über /api/health")
check(!ServerAddress.looksLikeAegis(Data(#"{"status":"ok"}"#.utf8)) && !ServerAddress.looksLikeAegis(Data("<html>".utf8)), "fremder Dienst")
let serverFile = FileManager.default.temporaryDirectory.appendingPathComponent("aegis-server-\(getpid()).json")
try? ServerAddress.save(piBase, to: serverFile)
check(ServerAddress.load(from: serverFile) == piBase, "Adresse bleibt gespeichert")
check(((try? FileManager.default.attributesOfItem(atPath: serverFile.path)[.posixPermissions]) as? NSNumber)?.intValue == 0o600, "Datei nur für den Nutzer lesbar")
ServerAddress.clear(at: serverFile)
check(ServerAddress.load(from: serverFile) == nil, "Adresse gelöscht")

// --- Language of the app ----------------------------------------------------------------------
check(AppLanguage.prefersGerman(["de-DE", "en-DE"]), "German Mac")
check(!AppLanguage.prefersGerman(["en-GB", "de-DE"]), "English first")
check(AppLanguage.prefersGerman(["fr-FR", "de-AT"]), "French Mac with German second")
check(!AppLanguage.prefersGerman(["fr-FR"]), "neither: English")
AppLanguage.isGerman = false
check(ServerAddress.message(for: .empty) == "Please enter the address of the Ægis server.", "English message")
AppLanguage.isGerman = true
check(UpdateError.server(500).errorDescription == "GitHub antwortet mit Fehler 500.", "German message")

print(failures == 0 ? "✓ \(passed) Prüfungen bestanden" : "✗ \(failures) von \(passed + failures) Prüfungen fehlgeschlagen")
exit(failures == 0 ? 0 : 1)
