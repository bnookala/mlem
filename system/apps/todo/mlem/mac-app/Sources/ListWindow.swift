import AppKit
import WebKit

/// mlem's window: the list's own page (through the app's server on this Mac), or, until the owner connects this Mac,
/// the step that does.
final class ListWindowController: NSWindowController, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate,
    WKScriptMessageHandler
{
    static let lastPageKey = "lastPage"
    static let windowOpenKey = "windowWasOpen"
    private static let frameName = "mlem list window"
    /// What the app puts on the page before the page's own script runs: the page asks it to copy, so a copied link
    /// lands on the Mac's clipboard, and to have mlem's voice helper listen (the mic in the add row); and knows from it
    /// that it is in this app, not in Imbue Studio. What the helper is doing comes back through window.mlemVoiceState.
    private static let pageScript = """
        window.mlemMac = Object.freeze({
          version: 3,
          copy(text) {
            window.webkit.messageHandlers.mlem.postMessage({ copy: String(text) });
            return true;
          },
          listen(projectId) {
            window.webkit.messageHandlers.mlem.postMessage({ listen: true, project_id: Number(projectId) || 0 });
          },
          askVoiceState() {
            window.webkit.messageHandlers.mlem.postMessage({ voicePing: true });
          },
          setPause(seconds) {
            window.webkit.messageHandlers.mlem.postMessage({ pause: Number(seconds) || 0 });
          },
        });
        """

    private weak var app: MlemApp?
    private var webView: WKWebView?
    /// Where the window's pages come from: the app's own server on this Mac.
    private var pageOrigin: String?
    private var titleObservation: NSKeyValueObservation?
    private var codeField: NSTextField?

    init(app: MlemApp) {
        self.app = app
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1180, height: 800),
            styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "mlem"
        window.minSize = NSSize(width: 520, height: 420)
        window.isReleasedWhenClosed = false
        window.tabbingMode = .disallowed
        super.init(window: window)
        window.delegate = self
        DistributedNotificationCenter.default().addObserver(
            self, selector: #selector(voiceStateHeard(_:)), name: VoiceHelper.stateName, object: nil,
            suspensionBehavior: .deliverImmediately)
        if !window.setFrameUsingName(ListWindowController.frameName) {
            window.center()
        }
        window.setFrameAutosaveName(ListWindowController.frameName)
        showWaiting("Starting...")
    }

    required init?(coder: NSCoder) {
        fatalError("mlem's window is made in code")
    }

    var isShowingList: Bool {
        webView != nil && window?.contentView === webView
    }

    // MARK: what the window shows

    func showWaiting(_ text: String) {
        window?.contentView = MessageView.make(title: text, body: nil, field: nil, problem: nil, buttons: [])
    }

    func showSetupNeeded(_ detail: String) {
        dropWebView()
        let retry = NSButton(title: "Try Again", target: self, action: #selector(retryClicked))
        retry.keyEquivalent = "\r"
        window?.contentView = MessageView.make(
            title: "Set up mlem's voice helper first",
            body: "This app reaches your list with the key of mlem's voice helper on this Mac. Set the helper up from mlem in Imbue Studio: Settings, then Voice from your Mac. \(detail)",
            field: nil, problem: nil, buttons: [retry])
    }

    func showProblem(title: String, detail: String) {
        dropWebView()
        let retry = NSButton(title: "Try Again", target: self, action: #selector(retryClicked))
        retry.keyEquivalent = "\r"
        window?.contentView = MessageView.make(title: title, body: detail, field: nil, problem: nil, buttons: [retry])
    }

    func showConnect(problem: String?) {
        dropWebView()
        let field = NSTextField()
        field.placeholderString = "ABCD-EFGH"
        field.font = .monospacedSystemFont(ofSize: 20, weight: .medium)
        field.alignment = .center
        field.translatesAutoresizingMaskIntoConstraints = false
        field.widthAnchor.constraint(equalToConstant: 240).isActive = true
        codeField = field
        let studio = NSButton(title: "Open Imbue Studio", target: self, action: #selector(openStudioClicked))
        let connect = NSButton(title: "Connect", target: self, action: #selector(connectClicked))
        connect.keyEquivalent = "\r"
        window?.contentView = MessageView.make(
            title: "Connect mlem on this Mac",
            body: "To show your list here, as you, this Mac needs a code from you. In mlem in Imbue Studio, open Settings, then mlem for Mac, and click Get a code. Type the code here.",
            field: field, problem: problem, buttons: [studio, connect])
        window?.makeFirstResponder(field)
    }

    func showList(origin: String, path: String) {
        pageOrigin = origin
        let view = webView ?? makeWebView()
        webView = view
        if window?.contentView !== view {
            window?.contentView = view
        }
        guard let url = URL(string: origin + (path.hasPrefix("/") ? path : "/" + path)) else { return }
        view.load(URLRequest(url: url))
    }

    func reload() {
        webView?.reload()
    }

    /// mlem's Settings, on Voice from your Mac (where the pause that ends what is said is set).
    func openVoiceSettings() {
        webView?.evaluateJavaScript(
            "typeof openSettings === 'function' && openSettings('voice')", completionHandler: nil)
    }

    func goBack() {
        webView?.goBack()
    }

    func goForward() {
        webView?.goForward()
    }

    func zoom(by step: CGFloat?) {
        guard let webView else { return }
        webView.pageZoom = step.map { min(max(webView.pageZoom + $0, 0.5), 3.0) } ?? 1.0
    }

    /// Keep the page the window shows (and whether it was open), to come back to it next time.
    func rememberPage() {
        let defaults = UserDefaults.standard
        defaults.set(window?.isVisible ?? false, forKey: ListWindowController.windowOpenKey)
        guard let url = webView?.url, isLocal(url) else { return }
        var page = url.path.isEmpty ? "/" : url.path
        if let query = url.query { page += "?" + query }
        // A link's own address is the page's way in, not a place to come back to.
        if page.hasPrefix("/open/") { return }
        defaults.set(page, forKey: ListWindowController.lastPageKey)
    }

    private func dropWebView() {
        titleObservation = nil
        webView?.stopLoading()
        webView = nil
        window?.title = "mlem"
    }

    private func makeWebView() -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .default()
        configuration.applicationNameForUserAgent = "Version/17.0 Safari/605.1.15 mlem-mac/\(AppInfo.version)"
        let content = WKUserContentController()
        content.addUserScript(
            WKUserScript(
                source: ListWindowController.pageScript, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        content.add(self, name: "mlem")
        configuration.userContentController = content
        let view = WKWebView(frame: window?.contentView?.bounds ?? .zero, configuration: configuration)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsBackForwardNavigationGestures = true
        view.allowsMagnification = true
        view.isInspectable = true
        titleObservation = view.observe(\.title, options: [.new]) { [weak self] observed, _ in
            MainActor.assumeIsolated {
                let title = observed.title ?? ""
                self?.window?.title = title.isEmpty ? "mlem" : title
            }
        }
        return view
    }

    private func isLocal(_ url: URL) -> Bool {
        guard let pageOrigin else { return false }
        let address = url.absoluteString
        return address == pageOrigin || address.hasPrefix(pageOrigin + "/") || address.hasPrefix(pageOrigin + "?")
    }

    // MARK: buttons

    @objc private func retryClicked() {
        showWaiting("Starting...")
        app?.start()
    }

    @objc private func connectClicked() {
        let code = codeField?.stringValue.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !code.isEmpty else {
            NSSound.beep()
            return
        }
        showWaiting("Connecting...")
        app?.connect(code: code)
    }

    @objc private func openStudioClicked() {
        if let studio = URL(string: "imbue-studio://") {
            NSWorkspace.shared.open(studio)
        }
    }

    // MARK: the window

    func windowWillClose(_ notification: Notification) {
        rememberPage()
    }

    // MARK: the page

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let body = message.body as? [String: Any] else { return }
        if let text = body["copy"] as? String {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
        } else if body["listen"] as? Bool == true {
            VoiceHelper.listen(projectID: body["project_id"] as? Int ?? 0)
        } else if body["voicePing"] as? Bool == true {
            VoiceHelper.askWhatItIsDoing()
        } else if let seconds = body["pause"] as? Double, seconds > 0 {
            VoiceHelper.setPause(seconds: seconds)
        }
    }

    /// The voice helper says what it is doing now: the page's mic shows it.
    @objc private func voiceStateHeard(_ notification: Notification) {
        let state = notification.userInfo?["state"] as? String ?? ""
        let text = notification.userInfo?["text"] as? String ?? ""
        let pause = notification.userInfo?["pause"] as? Double ?? 0
        guard let webView, isShowingList,
            let data = try? JSONSerialization.data(withJSONObject: ["state": state, "text": text, "pause": pause] as [String: Any]),
            let json = String(data: data, encoding: .utf8)
        else { return }
        webView.evaluateJavaScript("window.mlemVoiceState && window.mlemVoiceState(\(json))", completionHandler: nil)
    }

    func webView(
        _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }
        let scheme = url.scheme ?? ""
        if scheme == "mlem" {
            decisionHandler(.cancel)
            app?.open(url)
            return
        }
        if isLocal(url) {
            if navigationAction.targetFrame == nil {
                // A page of the list asked for in a new window: this window shows it.
                decisionHandler(.cancel)
                webView.load(URLRequest(url: url))
                return
            }
            decisionHandler(.allow)
            return
        }
        if let listAddress = app?.listAddress, let page = Links.page(for: url, listOrigin: listAddress),
            navigationAction.targetFrame?.isMainFrame ?? true, let base = pageOrigin
        {
            // A link to the list itself (copied from somewhere): this window opens it.
            decisionHandler(.cancel)
            webView.load(URLRequest(url: URL(string: base + page) ?? url))
            return
        }
        if ["about", "blob", "data"].contains(scheme) {
            decisionHandler(.allow)
            return
        }
        if let frame = navigationAction.targetFrame, !frame.isMainFrame {
            // Something shown inside the page (an embed on a board) stays there.
            decisionHandler(.allow)
            return
        }
        // Anything else opens where it belongs: a web page in the browser, a mail link in Mail, Imbue Studio...
        decisionHandler(.cancel)
        NSWorkspace.shared.open(url)
    }

    func webView(
        _ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        if let url = navigationAction.request.url {
            if isLocal(url) {
                webView.load(URLRequest(url: url))
            } else {
                NSWorkspace.shared.open(url)
            }
        }
        return nil
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        Log.say("The window's page stopped; loading it again")
        webView.reload()
    }

    func webView(
        _ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor @Sendable () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        ask(alert) { _ in completionHandler() }
    }

    func webView(
        _ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor @Sendable (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        ask(alert) { response in completionHandler(response == .alertFirstButtonReturn) }
    }

    func webView(
        _ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
        initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping @MainActor @Sendable (String?) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        alert.accessoryView = field
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = field
        ask(alert) { response in completionHandler(response == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    func webView(
        _ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor @Sendable ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        if let window, window.isVisible {
            panel.beginSheetModal(for: window) { response in completionHandler(response == .OK ? panel.urls : nil) }
        } else {
            completionHandler(panel.runModal() == .OK ? panel.urls : nil)
        }
    }

    /// Ask on the window when it is showing, else on its own.
    private func ask(_ alert: NSAlert, then answer: @escaping (NSApplication.ModalResponse) -> Void) {
        if let window, window.isVisible {
            alert.beginSheetModal(for: window) { response in answer(response) }
        } else {
            answer(alert.runModal())
        }
    }
}

/// A message in the middle of the window: mlem's icon, a title, what to do, and its buttons.
enum MessageView {
    @MainActor
    static func make(title: String, body: String?, field: NSTextField?, problem: String?, buttons: [NSButton])
        -> NSView
    {
        let container = NSView()
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.translatesAutoresizingMaskIntoConstraints = false
        stack.addArrangedSubview(icon)
        let heading = NSTextField(labelWithString: title)
        heading.font = .boldSystemFont(ofSize: 20)
        stack.addArrangedSubview(heading)
        if let body {
            let text = NSTextField(wrappingLabelWithString: body)
            text.alignment = .center
            text.textColor = .secondaryLabelColor
            text.preferredMaxLayoutWidth = 440
            stack.addArrangedSubview(text)
        }
        if let field {
            stack.addArrangedSubview(field)
        }
        if let problem {
            let text = NSTextField(wrappingLabelWithString: problem)
            text.alignment = .center
            text.textColor = .systemRed
            text.preferredMaxLayoutWidth = 440
            stack.addArrangedSubview(text)
        }
        if !buttons.isEmpty {
            let row = NSStackView(views: buttons)
            row.orientation = .horizontal
            row.spacing = 10
            stack.addArrangedSubview(row)
        }
        container.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: container.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: container.centerYAnchor),
            stack.leadingAnchor.constraint(greaterThanOrEqualTo: container.leadingAnchor, constant: 24),
            stack.trailingAnchor.constraint(lessThanOrEqualTo: container.trailingAnchor, constant: -24),
            stack.widthAnchor.constraint(lessThanOrEqualToConstant: 460),
            icon.widthAnchor.constraint(equalToConstant: 96),
            icon.heightAnchor.constraint(equalToConstant: 96),
        ])
        return container
    }
}
