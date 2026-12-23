import Foundation
import Network

/// Listens on a TCP port and sends 1, 2, 3, ... (one number per line, 10 per second)
/// to whoever connects. The PC reaches the port through the USB cable.
///
/// Everything here runs on the main queue.
final class NumberServer: ObservableObject {
    static let port: NWEndpoint.Port = 5960

    @Published private(set) var status = "Starting"
    @Published private(set) var isConnected = false
    @Published private(set) var lastNumber = 0

    private var listener: NWListener?
    private var connection: NWConnection?
    private var timer: Timer?

    func start() {
        guard listener == nil else { return }

        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let parameters = NWParameters(tls: nil, tcp: tcp)
        parameters.allowLocalEndpointReuse = true
        // Loopback only: USB traffic arrives here, Wi-Fi traffic can't.
        parameters.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: Self.port)

        do {
            let listener = try NWListener(using: parameters)
            listener.stateUpdateHandler = { [weak self, weak listener] state in
                guard let self, let listener, listener === self.listener else { return }
                switch state {
                case .ready:
                    if !self.isConnected { self.status = "Waiting for the PC" }
                case .failed(let error):
                    self.restart(after: error)
                default:
                    break
                }
            }
            listener.newConnectionHandler = { [weak self] connection in
                self?.accept(connection)
            }
            self.listener = listener
            listener.start(queue: .main)
        } catch {
            restart(after: error)
        }
    }

    func stop() {
        dropConnection()
        listener?.cancel()
        listener = nil
    }

    private func restart(after error: Error) {
        stop()
        status = "Port problem, trying again: \(error.localizedDescription)"
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
            self?.start()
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
                self.status = "Connected to the PC"
                self.watchForClose(newConnection)
                self.startCounting(on: newConnection)
            case .failed, .cancelled:
                self.dropConnection()
            default:
                break
            }
        }
        newConnection.start(queue: .main)
    }

    private func startCounting(on connection: NWConnection) {
        lastNumber = 0
        timer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            guard let self else { return }
            self.lastNumber += 1
            connection.send(content: Data("\(self.lastNumber)\n".utf8), completion: .contentProcessed { [weak self] error in
                guard let self, error != nil, connection === self.connection else { return }
                self.dropConnection()
            })
        }
    }

    /// The PC never sends anything in this step, so a finished read means it hung up.
    private func watchForClose(_ connection: NWConnection) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 1024) { [weak self] _, _, isComplete, error in
            guard let self, connection === self.connection else { return }
            if isComplete || error != nil {
                self.dropConnection()
            } else {
                self.watchForClose(connection)
            }
        }
    }

    private func dropConnection() {
        timer?.invalidate()
        timer = nil
        let old = connection
        connection = nil
        old?.cancel()
        isConnected = false
        status = "Waiting for the PC"
    }
}
