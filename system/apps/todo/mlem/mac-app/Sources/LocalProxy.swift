import Foundation
import Network

/// The list's pages, served to the app's window from this Mac (http://127.0.0.1:<port>): each request goes on to the
/// list with the key and the Mac app's header, so the window needs no sign-in. Only the window's own requests are
/// served: the address asked for must be this one, and a request another site's page makes is refused.
final class LocalProxy: @unchecked Sendable {
    /// The same port each time, so what the page keeps on this Mac (the width of the list, the project last shown) is
    /// still there next time; another one when it is taken.
    static let preferredPort: UInt16 = 58086
    static let largestRequest = 64 << 20
    /// What the window's requests carry on to the list; everything else (its cookies, where it came from) stays here.
    static let passedOn: Set<String> = ["accept", "accept-language", "content-type", "user-agent", "range"]
    /// What the list's answers lose on the way to the window: what only made sense between the list and this app.
    static let dropped: Set<String> = [
        "content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive",
        "strict-transport-security", "set-cookie", "alt-svc", "server",
    ]

    let api: ListAPI
    private let queue = DispatchQueue(label: "mlem.window-server")
    private var listener: NWListener?
    private(set) var port: UInt16 = 0

    init(api: ListAPI) {
        self.api = api
    }

    var origin: String { "http://127.0.0.1:\(port)" }

    func start(ready: @escaping @MainActor @Sendable (Bool) -> Void) {
        listen(on: [LocalProxy.preferredPort, 0], ready: ready)
    }

    func stop() {
        listener?.cancel()
        listener = nil
    }

    private func listen(on ports: [UInt16], ready: @escaping @MainActor @Sendable (Bool) -> Void) {
        guard let wanted = ports.first else {
            DispatchQueue.main.async { MainActor.assumeIsolated { ready(false) } }
            return
        }
        let parameters = NWParameters.tcp
        parameters.requiredLocalEndpoint = .hostPort(
            host: .ipv4(.loopback), port: NWEndpoint.Port(rawValue: wanted) ?? .any)
        parameters.allowLocalEndpointReuse = true
        let candidate: NWListener
        do {
            candidate = try NWListener(using: parameters)
        } catch {
            Log.say("The window's server could not use port \(wanted): \(error)")
            listen(on: Array(ports.dropFirst()), ready: ready)
            return
        }
        candidate.newConnectionHandler = { [weak self] connection in
            self?.serve(connection)
        }
        candidate.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
            switch state {
            case .ready:
                guard self.listener !== candidate else { return }
                self.listener = candidate
                self.port = candidate.port?.rawValue ?? wanted
                Log.say("The window's server listens on 127.0.0.1:\(self.port)")
                DispatchQueue.main.async { MainActor.assumeIsolated { ready(true) } }
            case .failed(let error):
                candidate.cancel()
                if self.listener === candidate {
                    Log.say("The window's server stopped: \(error)")
                } else {
                    Log.say("The window's server could not use port \(wanted): \(error)")
                    self.listen(on: Array(ports.dropFirst()), ready: ready)
                }
            default:
                break
            }
        }
        candidate.start(queue: queue)
    }

    private func serve(_ connection: NWConnection) {
        connection.start(queue: queue)
        read(connection, received: Data())
    }

    private func read(_ connection: NWConnection, received: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 1 << 20) {
            [weak self] data, _, isComplete, error in
            guard let self else {
                connection.cancel()
                return
            }
            var received = received
            if let data { received.append(data) }
            switch ProxyRequest.parse(received) {
            case .complete(let request):
                self.forward(request, on: connection)
            case .refused(let status, let reason):
                self.refuse(connection, status, reason)
            case .needMore:
                if isComplete || error != nil || received.count > LocalProxy.largestRequest {
                    connection.cancel()
                } else {
                    self.read(connection, received: received)
                }
            }
        }
    }

    private func forward(_ request: ProxyRequest, on connection: NWConnection) {
        guard request.header("host") == "127.0.0.1:\(port)" else {
            return refuse(connection, 403, "This is mlem's window's own address.")
        }
        if let site = request.header("sec-fetch-site"), site != "same-origin", site != "none" {
            return refuse(connection, 403, "Only mlem's window reaches your list through here.")
        }
        if request.method != "GET", request.method != "HEAD", let from = request.header("origin"), from != origin {
            return refuse(connection, 403, "Only mlem's window reaches your list through here.")
        }
        guard var upstream = api.request(request.method, request.target) else {
            return refuse(connection, 400, "Not a page of your list.")
        }
        for (name, value) in request.headers where LocalProxy.passedOn.contains(name.lowercased()) {
            upstream.setValue(value, forHTTPHeaderField: name)
        }
        if !request.body.isEmpty {
            upstream.httpBody = request.body
        }
        let task = api.session.dataTask(with: upstream) { [weak self] data, response, error in
            guard let self else {
                connection.cancel()
                return
            }
            guard let answer = response as? HTTPURLResponse else {
                let reason = error?.localizedDescription ?? "no answer"
                Log.say("Could not reach your list for \(request.method) \(request.target): \(reason)")
                return self.respond(
                    on: connection, status: 502, headers: [("Content-Type", "text/html; charset=utf-8")],
                    body: Data(LocalProxy.unreachablePage(reason).utf8))
            }
            var headers: [(String, String)] = []
            for (key, value) in answer.allHeaderFields {
                guard let name = key as? String, let value = value as? String else { continue }
                let lower = name.lowercased()
                if LocalProxy.dropped.contains(lower) { continue }
                headers.append((name, lower == "location" ? self.local(value) : value))
            }
            self.respond(
                on: connection, status: answer.statusCode, headers: headers,
                body: request.method == "HEAD" ? Data() : (data ?? Data()))
        }
        task.resume()
    }

    /// An address on the list, made this window's: the window then stays with this app.
    private func local(_ address: String) -> String {
        let listOrigin = api.connection.origin
        return address.hasPrefix(listOrigin) ? origin + String(address.dropFirst(listOrigin.count)) : address
    }

    private func refuse(_ connection: NWConnection, _ status: Int, _ reason: String) {
        respond(
            on: connection, status: status, headers: [("Content-Type", "text/plain; charset=utf-8")],
            body: Data(reason.utf8))
    }

    private func respond(on connection: NWConnection, status: Int, headers: [(String, String)], body: Data) {
        var head = "HTTP/1.1 \(status) \(status == 200 ? "OK" : HTTPURLResponse.localizedString(forStatusCode: status))\r\n"
        for (name, value) in headers {
            head += "\(name): \(value)\r\n"
        }
        head += "Content-Length: \(body.count)\r\nConnection: close\r\n\r\n"
        var message = Data(head.utf8)
        message.append(body)
        connection.send(
            content: message, contentContext: .finalMessage, isComplete: true,
            completion: .contentProcessed { _ in connection.cancel() })
    }

    private static func unreachablePage(_ reason: String) -> String {
        let shown = reason.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;")
        return """
            <!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
            <title>mlem</title><style>body{font:15px -apple-system,sans-serif;margin:18vh auto;max-width:420px;
            text-align:center;color:#555}h1{font-size:20px;color:#222}</style></head><body>
            <h1>mlem can't reach your list right now</h1><p>\(shown)</p><p>Trying again in a moment.</p></body></html>
            """
    }
}

/// One request from the window, read off its connection.
struct ProxyRequest {
    let method: String
    let target: String
    let headers: [(String, String)]
    let body: Data

    enum Parsed {
        case complete(ProxyRequest)
        case needMore
        case refused(Int, String)
    }

    func header(_ name: String) -> String? {
        headers.first { $0.0.caseInsensitiveCompare(name) == .orderedSame }?.1
    }

    static func parse(_ data: Data) -> Parsed {
        let bytes = Data(data)
        guard let end = bytes.range(of: Data("\r\n\r\n".utf8)) else { return .needMore }
        let headBytes = bytes.subdata(in: 0..<end.lowerBound)
        guard let head = String(data: headBytes, encoding: .utf8) ?? String(data: headBytes, encoding: .isoLatin1)
        else {
            return .refused(400, "Unreadable request.")
        }
        var lines = head.components(separatedBy: "\r\n")
        let requestLine = lines.removeFirst().split(separator: " ")
        guard requestLine.count == 3 else { return .refused(400, "Unreadable request.") }
        var headers: [(String, String)] = []
        for line in lines {
            guard let colon = line.firstIndex(of: ":") else { continue }
            let name = line[..<colon].trimmingCharacters(in: .whitespaces)
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            headers.append((name, value))
        }
        let method = String(requestLine[0])
        let target = String(requestLine[1])
        let noBody = ProxyRequest(method: method, target: target, headers: headers, body: Data())
        if noBody.header("transfer-encoding") != nil {
            return .refused(411, "Send the request's length.")
        }
        let length = Int(noBody.header("content-length") ?? "0") ?? 0
        let bodyStart = end.upperBound
        guard length >= 0, bytes.count - bodyStart >= length else { return .needMore }
        let body = bytes.subdata(in: bodyStart..<(bodyStart + length))
        return .complete(ProxyRequest(method: method, target: target, headers: headers, body: body))
    }
}
