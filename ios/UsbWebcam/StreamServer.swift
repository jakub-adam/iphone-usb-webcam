import Foundation
import Network

/// Lets the PC connect through the USB cable and sends it messages.
/// Everything here runs on the queue it is given.
final class StreamServer {
    var onConnect: (() -> Void)?
    var onDisconnect: (() -> Void)?
    var onProblem: ((String?) -> Void)?
    /// The PC wants to change these settings (JSON).
    var onChange: ((Data) -> Void)?
    /// The PC wants to focus on a point of the picture (JSON with x and y), or automatically (empty JSON).
    var onFocus: ((Data) -> Void)?

    private(set) var isConnected = false
    /// Frames that were sent but that the PC hasn't finished with yet.
    var waitingFrames: Int { Int(nextNumber - finishedNumbers) }

    private let queue: DispatchQueue
    private var listener: NWListener?
    private var connection: NWConnection?
    private var isRunning = false
    private var nextNumber: UInt32 = 0
    private var finishedNumbers: UInt32 = 0

    init(queue: DispatchQueue) {
        self.queue = queue
    }

    func start() {
        isRunning = true
        guard listener == nil, let port = NWEndpoint.Port(rawValue: StreamProtocol.port) else { return }

        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let parameters = NWParameters(tls: nil, tcp: tcp)
        parameters.allowLocalEndpointReuse = true
        // Loopback only: USB traffic arrives here, Wi-Fi traffic can't.
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: port)

        do {
            let listener = try NWListener(using: parameters)
            listener.stateUpdateHandler = { [weak self, weak listener] state in
                guard let self, let listener, listener === self.listener else { return }
                switch state {
                case .ready: self.onProblem?(nil)
                case .failed(let error): self.restart(after: error)
                default: break
                }
            }
            listener.newConnectionHandler = { [weak self] in self?.accept($0) }
            self.listener = listener
            listener.start(queue: queue)
        } catch {
            restart(after: error)
        }
    }

    func stop() {
        isRunning = false
        closeListener()
    }

    func send(_ data: Data) {
        guard isConnected, let connection else { return }
        connection.send(content: data, completion: .contentProcessed { [weak self] error in
            guard let self, error != nil, connection === self.connection else { return }
            self.dropConnection()
        })
    }

    func send(_ frame: EncodedFrame) {
        guard isConnected else { return }
        send(StreamProtocol.video(number: nextNumber, frame: frame, sentAt: PhoneClock.now))
        nextNumber += 1
    }

    private func closeListener() {
        dropConnection()
        listener?.cancel()
        listener = nil
    }

    private func restart(after error: Error) {
        closeListener()
        onProblem?("USB port problem, trying again: \(error.localizedDescription)")
        queue.asyncAfter(deadline: .now() + 1) { [weak self] in
            guard let self, self.isRunning else { return }
            self.start()
        }
    }

    /// The newest connection wins, so a stale one can never block the PC.
    private func accept(_ newConnection: NWConnection) {
        dropConnection()
        connection = newConnection
        newConnection.stateUpdateHandler = { [weak self, weak newConnection] state in
            guard let self, let newConnection, newConnection === self.connection else { return }
            switch state {
            case .ready:
                self.isConnected = true
                self.nextNumber = 0
                self.finishedNumbers = 0
                self.readHeader(from: newConnection)
                self.onConnect?()
            case .failed, .cancelled:
                self.dropConnection()
            default:
                break
            }
        }
        newConnection.start(queue: queue)
    }

    private func dropConnection() {
        let old = connection
        let wasConnected = isConnected
        connection = nil
        isConnected = false
        old?.cancel()
        if wasConnected { onDisconnect?() }
    }

    private func readHeader(from connection: NWConnection) {
        read(StreamProtocol.headerSize, from: connection) { [weak self] header in
            let length = Int(header.littleEndianInteger(at: 0, as: UInt32.self))
            guard let self, length > 0, length <= StreamProtocol.maxIncomingPayload else {
                self?.dropConnection()
                return
            }
            let kind = StreamProtocol.Kind(rawValue: header.littleEndianInteger(at: 4, as: UInt8.self))
            self.read(length, from: connection) { [weak self] payload in
                self?.handle(kind, payload)
                self?.readHeader(from: connection)
            }
        }
    }

    private func read(_ length: Int, from connection: NWConnection, then handler: @escaping (Data) -> Void) {
        connection.receive(minimumIncompleteLength: length, maximumLength: length) { [weak self] data, _, _, _ in
            guard let self, connection === self.connection else { return }
            guard let data, data.count == length else { return self.dropConnection() }
            handler(data)
        }
    }

    private func handle(_ kind: StreamProtocol.Kind?, _ payload: Data) {
        switch kind {
        case .ping where payload.count == 8:
            send(StreamProtocol.pong(pcTime: payload))
        case .ack where payload.count == 4:
            let number = payload.littleEndianInteger(at: 0, as: UInt32.self)
            if number < nextNumber { finishedNumbers = max(finishedNumbers, number + 1) }
        case .change:
            onChange?(payload)
        case .focus:
            onFocus?(payload)
        default:
            break // A newer PC app may send messages this version doesn't know.
        }
    }
}
