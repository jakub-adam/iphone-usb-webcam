import AVFoundation
import UIKit

/// Joins the parts together: camera -> encoder -> USB, and tells the screen how it goes.
final class Webcam: ObservableObject {
    struct Status: Equatable {
        var isConnected = false
        var fps = 0
        var megabits = 0.0
        var problem: String?
    }

    @Published private(set) var status = Status()
    @Published private(set) var heat = ProcessInfo.processInfo.thermalState
    @Published private(set) var battery: Int?
    @Published private(set) var isCharging = false

    let source: PictureSource

    /// So few frames may be on their way that delay can't build up: a tenth of a second.
    private static let maxWaitingFrames = 6

    /// An encoder that gives nothing back for this many microseconds is replaced.
    private static let encoderPatience: Int64 = 2_000_000

    /// Camera, encoder results and USB all meet on this queue.
    private let queue = DispatchQueue(label: "video", qos: .userInteractive)
    private let server: StreamServer
    private var encoder: VideoEncoder?
    private var framesInEncoder = 0
    private var lastEncoderResult: Int64 = 0
    private var skippedFrames = 0
    private var framesThisSecond = 0
    private var bytesThisSecond = 0
    private var cameraProblem: String?
    private var usbProblem: String?
    private var encoderProblem: String?
    private var timer: Timer?

    init() {
        #if targetEnvironment(simulator)
        source = TestPatternSource(queue: queue)
        #else
        source = CameraSource(queue: queue)
        #endif
        server = StreamServer(queue: queue)

        source.onPicture = { [weak self] in self?.handle($0, at: $1, capturedAt: $2) }
        source.onProblem = { [weak self] in self?.cameraProblem = $0 }
        server.onProblem = { [weak self] in self?.usbProblem = $0 }
        server.onConnect = { [weak self] in self?.pcConnected() }
        server.onDisconnect = { [weak self] in self?.encoder = nil }
    }

    func start() {
        UIApplication.shared.isIdleTimerDisabled = true
        UIDevice.current.isBatteryMonitoringEnabled = true
        source.start()
        queue.async { self.server.start() }
        guard timer == nil else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.everySecond() }
        everySecond()
    }

    func stop() {
        UIApplication.shared.isIdleTimerDisabled = false
        timer?.invalidate()
        timer = nil
        source.stop()
        queue.async { self.server.stop() }
    }

    // MARK: - On the video queue

    private func pcConnected() {
        encoderProblem = nil
        startEncoder()
        sendJSON(.hello, ["version": StreamProtocol.version])
    }

    /// A new encoder always starts with a keyframe, so the PC can show it at once.
    private func startEncoder() {
        framesInEncoder = 0
        lastEncoderResult = PhoneClock.now
        do {
            encoder = try VideoEncoder(
                width: VideoFormat.width, height: VideoFormat.height, fps: VideoFormat.fps, bitrate: VideoFormat.bitrate
            )
        } catch {
            encoder = nil
            encoderProblem = error.localizedDescription
        }
    }

    private func handle(_ picture: CVPixelBuffer, at time: CMTime, capturedAt: Int64) {
        guard server.isConnected, encoder != nil else { return }
        if framesInEncoder > 0, PhoneClock.now - lastEncoderResult > Self.encoderPatience {
            encoderProblem = "The video encoder got stuck. Starting it again."
            startEncoder()
        }
        guard let encoder else { return }
        // Skipped before encoding, so the PC never misses a frame that others build on.
        guard server.waitingFrames + framesInEncoder < Self.maxWaitingFrames else {
            skippedFrames += 1
            return
        }
        framesInEncoder += 1
        encoder.encode(picture, at: time, capturedAt: capturedAt) { [weak self, weak encoder] result in
            guard let self else { return }
            self.queue.async {
                // Leftovers from an earlier connection are of no use to this one.
                guard let encoder, encoder === self.encoder else { return }
                self.framesInEncoder -= 1
                self.lastEncoderResult = PhoneClock.now
                switch result {
                case .success(let frame):
                    self.encoderProblem = nil
                    self.server.send(frame)
                    self.framesThisSecond += 1
                    self.bytesThisSecond += frame.data.count
                case .failure(let error):
                    self.encoderProblem = error.localizedDescription
                    self.skippedFrames += 1
                }
            }
        }
    }

    private func sendJSON(_ kind: StreamProtocol.Kind, _ message: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: message) else { return }
        server.send(StreamProtocol.message(kind, data))
    }

    // MARK: - On the main queue

    private func everySecond() {
        heat = ProcessInfo.processInfo.thermalState
        let device = UIDevice.current
        battery = device.batteryLevel < 0 ? nil : Int((device.batteryLevel * 100).rounded())
        isCharging = device.batteryState == .charging || device.batteryState == .full

        var phoneState: [String: Any] = ["heat": heat.name, "charging": isCharging]
        phoneState["battery"] = battery

        queue.async { [phoneState] in
            let status = Status(
                isConnected: self.server.isConnected,
                fps: self.framesThisSecond,
                megabits: Double(self.bytesThisSecond) * 8 / 1_000_000,
                problem: self.cameraProblem ?? self.encoderProblem ?? self.usbProblem
            )
            self.framesThisSecond = 0
            self.bytesThisSecond = 0
            var message = phoneState
            message["skipped"] = self.skippedFrames + self.source.droppedPictures
            message["problem"] = status.problem
            self.sendJSON(.status, message)
            DispatchQueue.main.async {
                if self.status != status { self.status = status }
            }
        }
    }
}

extension ProcessInfo.ThermalState {
    /// The word that is sent to the PC.
    var name: String {
        switch self {
        case .nominal: "nominal"
        case .fair: "fair"
        case .serious: "serious"
        case .critical: "critical"
        @unknown default: "critical"
        }
    }
}
