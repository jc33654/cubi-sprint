// A picture of the panel as serve.py serves it, for the README: loaded in a WKWebView in a window
// far off screen (never shown, no Dock icon), optional JS run (an async function body: switch a
// tab, say), then the page saved as PNG. Run by scripts/shots.sh.
//
//   shot <url> <out.png> <light|dark> [js-file]
import AppKit
import WebKit

let args = CommandLine.arguments
guard args.count >= 4 else { FileHandle.standardError.write(Data("shot <url> <out.png> <light|dark> [js-file]\n".utf8)); exit(64) }
let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
app.appearance = NSAppearance(named: args[3] == "dark" ? .darkAqua : .aqua)
let script = args.count > 4 ? try! String(contentsOfFile: args[4]) : ""

final class Shot: NSObject, WKNavigationDelegate {
    let web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1180, height: 780))
    let window = NSWindow(contentRect: NSRect(x: -30000, y: -30000, width: 1180, height: 780), styleMask: [.borderless], backing: .buffered, defer: false)

    init(url: URL) {
        super.init()
        window.contentView = web
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
            self.web.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { result in
                if case .failure(let error) = result { print("script failed: \(error)"); exit(1) }
                DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.save() }
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        print("load failed: \(error.localizedDescription)"); exit(1)
    }

    func save() {
        web.takeSnapshot(with: nil) { image, error in
            guard let image, let tiff = image.tiffRepresentation, let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) else {
                print("snapshot failed: \(error?.localizedDescription ?? "?")"); exit(1)
            }
            try! png.write(to: URL(fileURLWithPath: args[2]))
            exit(0)
        }
    }
}

let shot = Shot(url: URL(string: args[1])!)
app.run()
