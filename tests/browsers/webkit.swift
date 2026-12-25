// Runs the walk in WebKit, the engine Safari uses on this Mac, in a window nobody can see.
//     webkit URL WIDTH HEIGHT light|dark PARTS.json FOLDER
// PARTS.json is [[name, script], ...]. For each part one line of JSON is printed, and a picture is put
// in FOLDER. Uses only what macOS and its command line tools have; nothing is installed.
import Cocoa
import WebKit

let args = CommandLine.arguments
let base = URL(string: args[1])!, W = Double(args[2])!, H = Double(args[3])!, folder = args[6]
let parts = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[5]))) as! [[String]]

final class Runner: NSObject, WKNavigationDelegate {
  var window: NSWindow!, web: WKWebView!, loaded: CheckedContinuation<Void, Never>?
  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { loaded?.resume(); loaded = nil }

  @MainActor func run() async {
    await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in loaded = c; web.load(URLRequest(url: base)) }
    for part in parts {
      var said: Any
      do { said = try await web.callAsyncJavaScript(part[1], arguments: [:], in: nil, contentWorld: .page) ?? "nothing" }
      catch { said = "the script failed: \((error as NSError).userInfo["WKJavaScriptExceptionMessage"] ?? error)" }
      if let image = try? await web.takeSnapshot(configuration: nil), let tiff = image.tiffRepresentation,
         let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
        try? png.write(to: URL(fileURLWithPath: "\(folder)/\(part[0]).png"))
      }
      let line = try! JSONSerialization.data(withJSONObject: [part[0], "\(said)"])
      print(String(data: line, encoding: .utf8)!); fflush(stdout)
    }
    exit(0)
  }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let runner = Runner(), rect = NSRect(x: 0, y: 0, width: W, height: H)
runner.window = NSWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
runner.window.isReleasedWhenClosed = false
runner.window.alphaValue = 0                       // on the screen, so the page counts as visible, but not seen
runner.window.ignoresMouseEvents = true
runner.window.appearance = NSAppearance(named: args[4] == "dark" ? .darkAqua : .aqua)
let config = WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
runner.web = WKWebView(frame: rect, configuration: config)
if W < 500 { runner.web.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1" }
runner.web.navigationDelegate = runner
runner.window.contentView = runner.web
runner.window.orderFrontRegardless()
Task { @MainActor in await runner.run() }
DispatchQueue.main.asyncAfter(deadline: .now() + 240) { print("[\"the end\", \"it took more than 240 seconds\"]"); exit(2) }
app.run()
