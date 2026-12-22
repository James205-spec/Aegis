// Erzeugt das App-Symbol der Mac-App (1024 × 1024 PNG) aus der Ægis-Kugel: Glas-Kugel auf dem
// dunklen Polarlicht-Hintergrund der App, im abgerundeten Quadrat nach dem macOS-Raster.
//   swiftc -o /tmp/make_icon desktop/macos/scripts/make_icon.swift && /tmp/make_icon aegis/web/img/aegis-orb.svg ausgabe.png
import AppKit
import WebKit

let arguments = CommandLine.arguments
guard arguments.count == 3, let svg = try? String(contentsOfFile: arguments[1], encoding: .utf8) else {
    FileHandle.standardError.write("Aufruf: make_icon <aegis-orb.svg> <ausgabe.png>\n".data(using: .utf8)!)
    exit(2)
}
let output = URL(fileURLWithPath: arguments[2])
let orb = "data:image/svg+xml;base64," + Data(svg.utf8).base64EncodedString()

// macOS-Raster: 1024er Fläche, Kachel 824 × 824 mit 100 px Rand, darunter ein weicher Schatten
let html = """
<!doctype html><html><head><style>
  html, body { margin: 0; width: 1024px; height: 1024px; background: transparent; overflow: hidden; }
  .tile {
    position: absolute; left: 100px; top: 92px; width: 824px; height: 824px; border-radius: 186px; overflow: hidden;
    background:
      radial-gradient(60% 55% at 18% 12%, rgba(43, 99, 255, .62), transparent 70%),
      radial-gradient(55% 50% at 88% 72%, rgba(123, 63, 242, .58), transparent 70%),
      radial-gradient(52% 46% at 45% 108%, rgba(18, 184, 201, .5), transparent 70%),
      linear-gradient(180deg, #0b1230 0%, #060914 100%);
    box-shadow: 0 18px 28px rgba(0, 0, 0, .34), 0 4px 8px rgba(0, 0, 0, .22);
  }
  .tile::after {
    content: ""; position: absolute; inset: 0; border-radius: 186px;
    box-shadow: inset 0 0 0 2px rgba(255, 255, 255, .13), inset 0 2px 0 rgba(255, 255, 255, .18);
  }
  .glow { position: absolute; left: 50%; top: 52%; width: 640px; height: 640px; transform: translate(-50%, -50%);
          background: radial-gradient(circle, rgba(92, 192, 255, .35), transparent 62%); }
  .orb { position: absolute; left: 50%; top: 50%; width: 600px; height: 600px; transform: translate(-50%, -48%); }
</style></head><body>
  <div class="tile"><div class="glow"></div><img class="orb" src="\(orb)"></div>
</body></html>
"""

final class Renderer: NSObject, WKNavigationDelegate {
    let window = NSWindow(contentRect: NSRect(x: -4000, y: -4000, width: 1024, height: 1024), styleMask: [.borderless], backing: .buffered, defer: false)
    let webView = WKWebView(frame: NSRect(x: 0, y: 0, width: 1024, height: 1024))

    func start() {
        webView.setValue(false, forKey: "drawsBackground")
        webView.navigationDelegate = self
        window.contentView = webView
        window.orderBack(nil)
        webView.loadHTMLString(html, baseURL: nil)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {
            let config = WKSnapshotConfiguration()
            config.rect = NSRect(x: 0, y: 0, width: 1024, height: 1024)
            webView.takeSnapshot(with: config) { image, error in
                guard let image else {
                    FileHandle.standardError.write("Kein Bild: \(String(describing: error))\n".data(using: .utf8)!)
                    exit(1)
                }
                let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024, bitsPerSample: 8,
                                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                           bytesPerRow: 0, bitsPerPixel: 0)!
                rep.size = NSSize(width: 1024, height: 1024)
                NSGraphicsContext.saveGraphicsState()
                NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
                NSGraphicsContext.current?.imageInterpolation = .high
                image.draw(in: NSRect(x: 0, y: 0, width: 1024, height: 1024))
                NSGraphicsContext.restoreGraphicsState()
                try! rep.representation(using: .png, properties: [:])!.write(to: output)
                print("✓ \(output.path)")
                exit(0)
            }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let renderer = Renderer()
renderer.start()
app.run()
