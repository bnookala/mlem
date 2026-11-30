import Foundation

/// Where mlem's list is and the key that reaches it: what mlem's voice helper on this Mac keeps (settings.json in the
/// mlem folder, and connection.json in mlem's Application Support folder). The app has no key of its own.
struct Connection: Sendable {
    /// The list's address, without a trailing slash (https://todo-....personal-imbue.com).
    let origin: String
    let token: String

    static var helperFolder: URL {
        if let path = Bundle.main.object(forInfoDictionaryKey: "MlemHelperFolder") as? String, !path.isEmpty,
            !path.hasPrefix("@")
        {
            return URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
        }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("mlem")
    }

    static var stateFolder: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/mlem")
    }

    static func load() throws -> Connection {
        let settingsFile = helperFolder.appendingPathComponent("settings.json")
        let connectionFile = stateFolder.appendingPathComponent("connection.json")
        guard let settingsData = try? Data(contentsOf: settingsFile),
            let settings = try? JSONSerialization.jsonObject(with: settingsData) as? [String: Any],
            var origin = settings["todo_origin"] as? String, origin.hasPrefix("https://")
        else {
            throw ListError(description: "mlem's settings are not in \(settingsFile.path), so this app does not know where your list is.")
        }
        while origin.hasSuffix("/") { origin.removeLast() }
        guard let connectionData = try? Data(contentsOf: connectionFile),
            let connection = try? JSONSerialization.jsonObject(with: connectionData) as? [String: Any],
            let token = connection["token"] as? String, !token.isEmpty
        else {
            throw ListError(description: "mlem's voice helper has not joined your list on this Mac yet.")
        }
        return Connection(origin: origin, token: token)
    }
}

struct ListError: Error, CustomStringConvertible {
    let description: String
}

/// What the list answers to whether this app is connected to act as the owner.
struct MacStatus: Decodable {
    let is_connected: Bool
    let device: String
}

private struct ErrorAnswer: Decodable {
    let detail: String
}

/// Talks to the list as mlem's Mac app: the voice helper's key, and the header that makes it act as the owner once the
/// owner connected this Mac with a code.
final class ListAPI: Sendable {
    static let macAppHeader = "X-Mlem-Mac-App"
    let connection: Connection
    let session: URLSession

    init(connection: Connection) {
        self.connection = connection
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 90
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        session = URLSession(configuration: configuration, delegate: KeepRedirects(), delegateQueue: nil)
    }

    /// A request for one of the list's pages (a path, with its query), carrying the key.
    func request(_ method: String, _ path: String) -> URLRequest? {
        guard path.hasPrefix("/"), let url = URL(string: connection.origin + path) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.setValue("Bearer \(connection.token)", forHTTPHeaderField: "Authorization")
        request.setValue("1", forHTTPHeaderField: ListAPI.macAppHeader)
        request.setValue("mlem-mac/\(AppInfo.version)", forHTTPHeaderField: "User-Agent")
        return request
    }

    func send<Answer: Decodable & Sendable>(_ method: String, _ path: String, body: [String: String]? = nil) async throws -> Answer {
        guard var request = request(method, path) else {
            throw ListError(description: "Not a page of your list: \(path)")
        }
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let answered: (Data, URLResponse)
        do {
            answered = try await session.data(for: request)
        } catch {
            throw ListError(description: "Could not reach your list: \(error.localizedDescription)")
        }
        let (data, response) = answered
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let detail = (try? JSONDecoder().decode(ErrorAnswer.self, from: data))?.detail
            throw ListError(description: detail ?? "Your list answered \(status).")
        }
        do {
            return try JSONDecoder().decode(Answer.self, from: data)
        } catch {
            throw ListError(description: "Your list answered in a way this app does not understand: \(error)")
        }
    }
}

/// A redirect from the list goes to the window as it is (its address made this app's), rather than being followed here.
final class KeepRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

/// The page of the list a link names: mlem://open/<kind>/<id> (a task, list, sticky note, project, or a project's
/// dependency graph), or a link to the list itself (its /open/<kind>/<id>, or any of its pages).
enum Links {
    static let kinds: Set<String> = ["task", "list", "note", "project", "graph"]

    static func page(for url: URL, listOrigin: String?) -> String? {
        if url.scheme == "mlem" {
            let parts = url.path.split(separator: "/").map(String.init)
            guard url.host == "open", parts.count == 2, kinds.contains(parts[0]), Int(parts[1]) != nil else {
                return nil
            }
            return "/open/\(parts[0])/\(parts[1])"
        }
        guard url.scheme == "https", let host = url.host else { return nil }
        if let listOrigin {
            guard URL(string: listOrigin)?.host == host else { return nil }
        } else if !url.path.hasPrefix("/open/") {
            return nil
        }
        var page = url.path.isEmpty ? "/" : url.path
        if let query = url.query { page += "?" + query }
        return page
    }
}
