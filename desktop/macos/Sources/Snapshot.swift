import AppKit
import WebKit

/// Bildschirmfotos der eigenen Fenster für Tests und Doku (`--snapshot-dir`).
///
/// Fotografiert nur Ægis selbst – ohne Freigabe für Bildschirmaufnahmen und ohne den Rest des Bildschirms.
enum Snapshot {
    static func capture(window: NSWindow, webView: WKWebView?, sheet: NSWindow? = nil, to url: URL, completion: @escaping () -> Void = {}) {
        guard let frameView = window.contentView?.superview else { completion(); return }
        let bounds = frameView.bounds
        guard let rep = frameView.bitmapImageRepForCachingDisplay(in: bounds) else { completion(); return }
        frameView.cacheDisplay(in: bounds, to: rep)

        let finish: (NSImage?) -> Void = { webImage in
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
            if let webImage, let webView {
                let rect = webView.convert(webView.bounds, to: frameView)
                webImage.draw(in: rect)
            }
            if let sheet, let sheetView = sheet.contentView?.superview,
               let sheetRep = sheetView.bitmapImageRepForCachingDisplay(in: sheetView.bounds) {
                // Glas-Ebenen zeichnen sich beim Abfotografieren weiß – kurz ausblenden, Hintergrund malen wir selbst
                let glass = effectViews(in: sheetView).filter { !$0.isHidden }
                glass.forEach { $0.isHidden = true }
                sheetView.cacheDisplay(in: sheetView.bounds, to: sheetRep)
                glass.forEach { $0.isHidden = false }
                let origin = NSPoint(x: sheet.frame.minX - window.frame.minX, y: sheet.frame.minY - window.frame.minY)
                let rect = NSRect(origin: origin, size: sheetView.bounds.size)
                // Hintergrund in der Darstellung des Dialogs (hell/dunkel) – die Glas-Ebene selbst lässt sich
                // ohne Bildschirmaufnahme nicht abfotografieren
                sheet.effectiveAppearance.performAsCurrentDrawingAppearance {
                    NSColor(name: nil) { appearance in
                        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
                            ? NSColor(srgbRed: 0.16, green: 0.16, blue: 0.18, alpha: 1) : NSColor(white: 0.96, alpha: 1)
                    }.setFill()
                    NSBezierPath(roundedRect: rect, xRadius: 14, yRadius: 14).fill()
                    NSColor(white: 1, alpha: 0.12).setStroke()
                    NSBezierPath(roundedRect: rect.insetBy(dx: 0.5, dy: 0.5), xRadius: 14, yRadius: 14).stroke()
                }
                NSBezierPath(roundedRect: rect, xRadius: 14, yRadius: 14).addClip()
                sheetRep.draw(in: rect)
            }
            NSGraphicsContext.restoreGraphicsState()
            write(rep, to: url)
            completion()
        }
        if let webView, !webView.isHidden, webView.window === window {
            webView.takeSnapshot(with: nil) { image, _ in finish(image) }
        } else {
            finish(nil)
        }
    }

    private static func effectViews(in view: NSView) -> [NSView] {
        (view is NSVisualEffectView ? [view] : []) + view.subviews.flatMap(effectViews)
    }

    static func capture(panel: NSWindow, to url: URL) {
        guard let view = panel.contentView?.superview, let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
        view.cacheDisplay(in: view.bounds, to: rep)
        write(rep, to: url)
    }

    private static func write(_ rep: NSBitmapImageRep, to url: URL) {
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let data = rep.representation(using: .png, properties: [:]) {
            try? data.write(to: url)
            AppLog.write("Bildschirmfoto: \(url.path)")
        }
    }

    static func writeReady(to dir: URL, info: [String: Any]) {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        if let data = try? JSONSerialization.data(withJSONObject: info, options: [.sortedKeys]) {
            try? data.write(to: dir.appendingPathComponent("ready-\(AppInfo.version).json"))
        }
    }
}
