import Foundation

/// What the app does goes into mlem's log, beside the voice helper's lines, each marked [app].
enum Log {
    static let file = FileManager.default.homeDirectoryForCurrentUser
        .appendingPathComponent("Library/Application Support/mlem/mlem.log")
    private static let queue = DispatchQueue(label: "mlem.log")

    static func say(_ message: String) {
        let now = Date()
        queue.async {
            let clock = DateFormatter()
            clock.dateFormat = "HH:mm:ss"
            let line = "[\(clock.string(from: now))] [app] \(message)\n"
            try? FileManager.default.createDirectory(
                at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            if let handle = try? FileHandle(forWritingTo: file) {
                _ = try? handle.seekToEnd()
                try? handle.write(contentsOf: Data(line.utf8))
                try? handle.close()
            } else {
                try? Data(line.utf8).write(to: file)
            }
        }
    }
}

/// What the app knows about itself: its version, and which copy of its source it was made from (the voice helper makes
/// it again when that changes, and the app restarts into the new one while it is in the background).
enum AppInfo {
    static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1"
    }

    static var sourceHash: String {
        Bundle.main.object(forInfoDictionaryKey: "MlemSourceHash") as? String ?? ""
    }

    /// The source the app in place on disk was made from: a newer one once the helper has made it again.
    static func sourceHashOnDisk() -> String? {
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Info.plist")
        guard let data = try? Data(contentsOf: url),
            let info = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any]
        else { return nil }
        return info["MlemSourceHash"] as? String
    }

    static var deviceName: String {
        Host.current().localizedName ?? "this Mac"
    }
}
