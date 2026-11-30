import AppKit

/// mlem's own app on this Mac: the list in a window of its own, in the Dock, with mlem:// links (and links to the list
/// itself) opening in it. The voice helper in the menu bar makes it, from the files beside it in the mlem folder.
@main
final class MlemApp: NSObject, NSApplicationDelegate {
    private var windowController: ListWindowController?
    private var api: ListAPI?
    private var proxy: LocalProxy?
    /// A page a link asked for before the window could show the list (still starting, or not connected yet).
    private var pendingPage: String?
    private var isConnected = false
    private var heartbeatTimer: Timer?
    private var updateTimer: Timer?
    private let launchedSourceHash = AppInfo.sourceHash
    /// Started again into a newer copy of itself: it comes back the way it was, without taking the front.
    private let isRelaunch = CommandLine.arguments.contains("--relaunched")

    static func main() {
        let app = NSApplication.shared
        let delegate = MlemApp()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) {
            app.run()
        }
    }

    /// The list's address (https://todo-....), once this Mac's connection to it is read.
    var listAddress: String? {
        api?.connection.origin
    }

    // MARK: the app

    func applicationWillFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = makeMainMenu()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        Log.say("mlem's Mac app started (made from \(launchedSourceHash.isEmpty ? "unknown source" : launchedSourceHash))")
        let controller = ListWindowController(app: self)
        windowController = controller
        let wasOpen = UserDefaults.standard.object(forKey: ListWindowController.windowOpenKey) as? Bool ?? true
        if !isRelaunch {
            controller.showWindow(nil)
            NSApp.activate()
        } else if wasOpen {
            controller.window?.orderFront(nil)
        }
        start()
        updateTimer = Timer.scheduledTimer(
            timeInterval: 120, target: self, selector: #selector(checkForUpdate), userInfo: nil, repeats: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            windowController?.showWindow(nil)
        }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        windowController?.rememberPage()
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls {
            open(url)
        }
    }

    // MARK: reaching the list

    /// Read how this Mac reaches the list, start the window's server, and show the list (or the step that connects).
    func start() {
        let connection: Connection
        do {
            connection = try Connection.load()
        } catch {
            Log.say("Not set up: \(error)")
            windowController?.showSetupNeeded("\(error)")
            return
        }
        let api = ListAPI(connection: connection)
        self.api = api
        proxy?.stop()
        let proxy = LocalProxy(api: api)
        self.proxy = proxy
        proxy.start { [weak self] isReady in
            guard let self else { return }
            if isReady {
                self.checkConnected()
            } else {
                self.windowController?.showProblem(
                    title: "mlem's window could not start",
                    detail: "It could not find a free port on this Mac. Quit mlem and open it again.")
            }
        }
    }

    private func checkConnected() {
        guard let api else { return }
        windowController?.showWaiting("Reaching your list...")
        Task { @MainActor in
            do {
                let status: MacStatus = try await api.send("GET", "/api/mac/status")
                if status.is_connected {
                    self.showList()
                } else {
                    self.isConnected = false
                    self.windowController?.showConnect(problem: nil)
                }
            } catch {
                Log.say("Could not reach your list: \(error)")
                self.windowController?.showProblem(title: "mlem can't reach your list", detail: "\(error)")
            }
        }
    }

    func connect(code: String) {
        guard let api else { return }
        Task { @MainActor in
            do {
                let status: MacStatus = try await api.send(
                    "POST", "/api/mac/connect", body: ["code": code, "device": AppInfo.deviceName])
                Log.say("Connected to your list as \(status.device): this app now acts as you there")
                self.showList()
            } catch {
                self.windowController?.showConnect(problem: "\(error)")
            }
        }
    }

    private func showList() {
        guard let proxy else { return }
        isConnected = true
        let page = pendingPage ?? UserDefaults.standard.string(forKey: ListWindowController.lastPageKey) ?? "/"
        pendingPage = nil
        windowController?.showList(origin: proxy.origin, path: page)
        if heartbeatTimer == nil {
            heartbeatTimer = Timer.scheduledTimer(
                timeInterval: 60, target: self, selector: #selector(heartbeat), userInfo: nil, repeats: true)
        }
    }

    /// Every minute, window or not: the list then knows this app is open (a link opened in a browser comes here), and
    /// the app knows when the owner disconnected it.
    @objc private func heartbeat() {
        guard let api, isConnected else { return }
        Task { @MainActor in
            guard let status: MacStatus = try? await api.send("GET", "/api/mac/status") else { return }
            if !status.is_connected && self.isConnected {
                Log.say("Your list no longer lets this Mac act as you: asking for a code again")
                self.isConnected = false
                self.windowController?.showConnect(
                    problem: "This Mac was disconnected from your list. Get a new code to connect it again.")
            }
        }
    }

    // MARK: links

    func open(_ url: URL) {
        guard let page = Links.page(for: url, listOrigin: listAddress) else {
            Log.say("Not a link mlem opens: \(url.absoluteString)")
            return
        }
        Log.say("Opening \(url.absoluteString)")
        windowController?.showWindow(nil)
        NSApp.activate()
        if isConnected, let proxy, let windowController {
            windowController.showList(origin: proxy.origin, path: page)
        } else {
            pendingPage = page
        }
    }

    @objc private func openLinkAsked() {
        let alert = NSAlert()
        alert.messageText = "Open a mlem link"
        alert.informativeText = "Paste the link to a task, list, sticky note or project."
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 380, height: 24))
        if let copied = NSPasteboard.general.string(forType: .string), copied.contains("/open/") {
            field.stringValue = copied.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        alert.accessoryView = field
        alert.addButton(withTitle: "Open")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = field
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        guard let url = URL(string: field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)),
            Links.page(for: url, listOrigin: listAddress) != nil
        else {
            let refusal = NSAlert()
            refusal.messageText = "That is not a mlem link"
            refusal.informativeText = "A mlem link starts with mlem:// or with your list's address."
            refusal.runModal()
            return
        }
        open(url)
    }

    // MARK: updating itself

    /// The helper made the app again from newer source: while the app is in the background, it restarts into it.
    @objc private func checkForUpdate() {
        guard let onDisk = AppInfo.sourceHashOnDisk(), !onDisk.isEmpty, onDisk != launchedSourceHash,
            !NSApp.isActive
        else { return }
        Log.say("A newer mlem app is in place: restarting into it")
        windowController?.rememberPage()
        let relaunch = Process()
        relaunch.executableURL = URL(fileURLWithPath: "/bin/sh")
        relaunch.arguments = [
            "-c", "sleep 1; /usr/bin/open -g \"$0\" --args --relaunched", Bundle.main.bundlePath,
        ]
        do {
            try relaunch.run()
        } catch {
            Log.say("Could not restart into the newer app: \(error)")
            return
        }
        NSApp.terminate(nil)
    }

    // MARK: the menus

    @objc private func reloadPage() {
        windowController?.reload()
    }

    @objc private func goBack() {
        windowController?.goBack()
    }

    @objc private func goForward() {
        windowController?.goForward()
    }

    @objc private func zoomIn() {
        windowController?.zoom(by: 0.1)
    }

    @objc private func zoomOut() {
        windowController?.zoom(by: -0.1)
    }

    @objc private func zoomReset() {
        windowController?.zoom(by: nil)
    }

    @objc private func openSettings() {
        windowController?.showWindow(nil)
        windowController?.openVoiceSettings()
    }

    @objc private func showListWindow() {
        windowController?.showWindow(nil)
        NSApp.activate()
    }

    @objc private func connectAgain() {
        isConnected = false
        windowController?.showWindow(nil)
        windowController?.showConnect(problem: nil)
    }

    private func makeMainMenu() -> NSMenu {
        let main = NSMenu()
        main.addItem(
            submenu(
                "mlem",
                [
                    item("About mlem", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), ""),
                    .separator(),
                    item("Settings…", #selector(openSettings), ",", target: self),
                    item("Connect This Mac Again…", #selector(connectAgain), "", target: self),
                    .separator(),
                    item("Hide mlem", #selector(NSApplication.hide(_:)), "h"),
                    item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option]),
                    item("Show All", #selector(NSApplication.unhideAllApplications(_:)), ""),
                    .separator(),
                    item("Quit mlem", #selector(NSApplication.terminate(_:)), "q"),
                ]))
        main.addItem(
            submenu(
                "Edit",
                [
                    item("Undo", Selector(("undo:")), "z"),
                    item("Redo", Selector(("redo:")), "z", [.command, .shift]),
                    .separator(),
                    item("Cut", #selector(NSText.cut(_:)), "x"),
                    item("Copy", #selector(NSText.copy(_:)), "c"),
                    item("Paste", #selector(NSText.paste(_:)), "v"),
                    item("Paste and Match Style", #selector(NSTextView.pasteAsPlainText(_:)), "v", [.command, .option, .shift]),
                    item("Delete", #selector(NSText.delete(_:)), ""),
                    item("Select All", #selector(NSText.selectAll(_:)), "a"),
                ]))
        main.addItem(
            submenu(
                "View",
                [
                    item("Reload", #selector(reloadPage), "r", target: self),
                    .separator(),
                    item("Actual Size", #selector(zoomReset), "0", target: self),
                    item("Zoom In", #selector(zoomIn), "=", target: self),
                    item("Zoom Out", #selector(zoomOut), "-", target: self),
                    .separator(),
                    item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control]),
                ]))
        main.addItem(
            submenu(
                "Go",
                [
                    item("Back", #selector(goBack), "[", target: self),
                    item("Forward", #selector(goForward), "]", target: self),
                    .separator(),
                    item("Open Link…", #selector(openLinkAsked), "l", target: self),
                ]))
        let windowMenu = submenu(
            "Window",
            [
                item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
                item("Zoom", #selector(NSWindow.performZoom(_:)), ""),
                .separator(),
                item("mlem", #selector(showListWindow), "1", target: self),
                .separator(),
                item("Bring All to Front", #selector(NSApplication.arrangeInFront(_:)), ""),
            ])
        main.addItem(windowMenu)
        NSApp.windowsMenu = windowMenu.submenu
        return main
    }

    private func item(
        _ title: String, _ action: Selector?, _ key: String, _ modifiers: NSEvent.ModifierFlags = .command,
        target: AnyObject? = nil
    ) -> NSMenuItem {
        let menuItem = NSMenuItem(title: title, action: action, keyEquivalent: key)
        menuItem.keyEquivalentModifierMask = modifiers
        menuItem.target = target
        return menuItem
    }

    private func submenu(_ title: String, _ items: [NSMenuItem]) -> NSMenuItem {
        let menuItem = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        let menu = NSMenu(title: title)
        for entry in items {
            menu.addItem(entry)
        }
        menuItem.submenu = menu
        return menuItem
    }
}
