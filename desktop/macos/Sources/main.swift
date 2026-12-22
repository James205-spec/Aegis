import AppKit

// Ægis für macOS: eine native App, die das Ægis-Backend nur startet, solange sie offen ist.
let options = Options.parse(CommandLine.arguments)
let app = NSApplication.shared
let delegate = AppDelegate(options: options)
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
