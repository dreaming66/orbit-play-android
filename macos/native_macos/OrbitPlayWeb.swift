import AppKit
import Foundation
import WebKit

struct LaunchConfig {
    let url: URL
    let origin: String
    let title: String
    let iconPath: String?
}

private func parseArgs() -> LaunchConfig? {
    var urlStr: String?
    var title = "Orbit Play"
    var iconPath: String?
    let args = CommandLine.arguments
    var i = 1
    while i < args.count {
        switch args[i] {
        case "--url":
            if i + 1 < args.count { urlStr = args[i + 1]; i += 1 }
        case "--title":
            if i + 1 < args.count { title = args[i + 1]; i += 1 }
        case "--icon":
            if i + 1 < args.count { iconPath = args[i + 1]; i += 1 }
        default:
            break
        }
        i += 1
    }
    guard let raw = urlStr, let url = URL(string: raw),
          let scheme = url.scheme, scheme == "http",
          let host = url.host, host == "127.0.0.1",
          let port = url.port else {
        return nil
    }
    return LaunchConfig(
        url: url,
        origin: "\(scheme)://\(host):\(port)",
        title: title,
        iconPath: iconPath
    )
}

final class NoContextMenuWebView: WKWebView {
    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
        menu.removeAllItems()
    }
}

final class OrbitWebAppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKDownloadDelegate {
    let config: LaunchConfig
    var window: NSWindow!
    var webView: NoContextMenuWebView!
    var parentMonitor: DispatchSourceProcess?
    private var downloadResponses: [ObjectIdentifier: String] = [:]

    init(config: LaunchConfig) {
        self.config = config
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let iconPath = config.iconPath, let image = NSImage(contentsOfFile: iconPath) {
            NSApp.applicationIconImage = image
        }
        setupMenuBar()

        let webConfig = WKWebViewConfiguration()
        webConfig.websiteDataStore = .nonPersistent()
        let contentController = webConfig.userContentController
        let disableContextMenu = WKUserScript(
            source: "document.addEventListener('contextmenu', e => e.preventDefault());",
            injectionTime: .atDocumentStart,
            forMainFrameOnly: false
        )
        contentController.addUserScript(disableContextMenu)

        let rect = NSRect(x: 0, y: 0, width: 1080, height: 780)
        window = NSWindow(
            contentRect: rect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = config.title
        window.minSize = NSSize(width: 440, height: 600)
        window.isMovableByWindowBackground = true
        window.center()
        window.delegate = self

        webView = NoContextMenuWebView(frame: rect, configuration: webConfig)
        webView.navigationDelegate = self
        webView.autoresizingMask = [.width, .height]
        webView.setValue(false, forKey: "drawsBackground")
        window.contentView = webView
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        webView.load(URLRequest(url: config.url))

        // Exit immediately if the parent Python process shuts down or terminates.
        let ppid = getppid()
        if ppid > 1 {
            let source = DispatchSource.makeProcessSource(identifier: ppid, eventMask: .exit, queue: .main)
            source.setEventHandler {
                NSApp.terminate(nil)
            }
            source.resume()
            parentMonitor = source
        }
        DispatchQueue.global(qos: .utility).async {
            while let line = readLine() {
                if line.trimmingCharacters(in: .whitespacesAndNewlines) == "QUIT" {
                    DispatchQueue.main.async { NSApp.terminate(nil) }
                    break
                }
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    private func setupMenuBar() {
        let mainMenu = NSMenu()
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(NSMenuItem(title: "Quit Orbit Play", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
        appItem.submenu = appMenu

        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
        editMenu.addItem(NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
        editMenu.addItem(NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
        editMenu.addItem(NSMenuItem(title: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
        editItem.submenu = editMenu
        NSApp.mainMenu = mainMenu
    }

    private func isAllowedLocal(_ url: URL?) -> Bool {
        guard let url = url else { return false }
        let raw = url.absoluteString
        if raw == "about:blank" || raw.hasPrefix("blob:" + config.origin + "/") {
            return true
        }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == config.url.port
    }

    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard isAllowedLocal(navigationAction.request.url) else {
            decisionHandler(.cancel)
            return
        }
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if !navigationResponse.canShowMIMEType || navigationResponse.response.suggestedFilename?.hasSuffix(".elf") == true {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func download(_ download: WKDownload,
                  decideDestinationUsing response: URLResponse,
                  suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let name = suggestedFilename.isEmpty ? (response.suggestedFilename ?? "") : suggestedFilename
        let title: String
        let allowedExt: String
        if name == "orbit-play-diagnostics.json" {
            title = "Save Orbit Play diagnostics"
            allowedExt = "json"
        } else if name == "orbit-play.elf" {
            title = "Save PS5 helper"
            allowedExt = "elf"
        } else {
            completionHandler(nil)
            return
        }
        DispatchQueue.main.async {
            let panel = NSSavePanel()
            panel.title = title
            panel.nameFieldStringValue = name
            panel.canCreateDirectories = true
            let result = panel.runModal()
            if result == .OK, let dest = panel.url {
                if !allowedExt.isEmpty && dest.pathExtension.isEmpty {
                    completionHandler(dest.appendingPathExtension(allowedExt))
                } else {
                    completionHandler(dest)
                }
            } else {
                completionHandler(nil)
            }
        }
    }
}

guard let cfg = parseArgs() else {
    fputs("Usage: OrbitPlayWeb --url http://127.0.0.1:PORT/...\n", stderr)
    exit(2)
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = OrbitWebAppDelegate(config: cfg)
app.delegate = delegate
app.run()
