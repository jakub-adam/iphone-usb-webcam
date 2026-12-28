import AVFoundation
import UIKit

/// Joins the parts together: camera -> encoder -> USB, and tells the screen how it goes.
final class Webcam: ObservableObject {
    struct Status: Equatable {
        var isConnected = false
        var fps = 0
        var megabits = 0.0
        var problem: String?
        var microphoneProblem: String?
    }

    @Published private(set) var status = Status()
    @Published private(set) var heat = ProcessInfo.processInfo.thermalState
    @Published private(set) var battery: Int?
    @Published private(set) var isCharging = false
    @Published private(set) var settings = CameraSettings.load()
    /// Counts how often the camera changed over, so the preview knows when to follow.
    @Published private(set) var cameraChanges = 0

    let source: PictureSource

    /// Video is on its way to the PC.
    var isStreaming: Bool {
        #if targetEnvironment(simulator)
        return status.isConnected // Its encoder may give no video at all.
        #else
        return status.isConnected && status.fps > 0
        #endif
    }

    /// So few frames may be on their way that delay can't build up: a tenth of a second.
    private static let maxWaitingFrames = 6

    /// An encoder that gives nothing back for this many microseconds is replaced.
    #if targetEnvironment(simulator)
    private static let encoderPatience: Int64 = 30_000_000 // It has no video chip and needs long to start.
    #else
    private static let encoderPatience: Int64 = 2_000_000
    #endif

    /// Camera, encoder results and USB all meet on this queue.
    private let queue = DispatchQueue(label: "video", qos: .userInteractive)
    private let server: StreamServer
    private let microphone: Microphone
    private var encoder: VideoEncoder?
    private var framesInEncoder = 0
    private var lastEncoderResult: Int64 = 0
    private var lastEncoderFailure: Int64 = 0
    private var skippedFrames = 0
    private var framesThisSecond = 0
    private var bytesThisSecond = 0
    private var cameraProblem: String?
    private var usbProblem: String?
    private var encoderProblem: String?
    private var microphoneProblem: String?
    private var microphoneSettings = CameraSettings()
    private var timer: Timer?

    init() {
        #if targetEnvironment(simulator)
        source = TestPatternSource(queue: queue)
        #else
        source = CameraSource(queue: queue)
        #endif
        server = StreamServer(queue: queue)
        microphone = Microphone(queue: queue)

        source.onPicture = { [weak self] in self?.handle($0, at: $1, capturedAt: $2) }
        source.onApplied = { [weak self] in
            DispatchQueue.main.async { self?.cameraChanges += 1 }
        }
        source.onProblem = { [weak self] in self?.cameraProblem = $0 }
        server.onProblem = { [weak self] in self?.usbProblem = $0 }
        server.onConnect = { [weak self] in self?.pcConnected() }
        server.onDisconnect = { [weak self] in
            self?.encoder = nil
            self?.updateMicrophone()
        }
        microphone.onProblem = { [weak self] in self?.microphoneProblem = $0 }
        microphone.onSound = { [weak self] sound, rate, heardAt in
            self?.server.send(StreamProtocol.audio(sound, rate: rate, heardAt: heardAt))
        }
        server.onChange = { [weak self] changes in
            DispatchQueue.main.async {
                guard let self else { return }
                // Also answers a change that made no sense, so the PC shows what is really set.
                self.use(self.settings.merged(with: changes) ?? self.settings)
            }
        }
        server.onFocus = { [weak self] message in
            let place = (try? JSONSerialization.jsonObject(with: message)) as? [String: Double] ?? [:]
            DispatchQueue.main.async {
                guard let self else { return }
                if let x = place["x"], let y = place["y"], (0...1).contains(x), (0...1).contains(y) {
                    self.source.focus(on: self.settings.sensorPoint(for: CGPoint(x: x, y: y)))
                } else {
                    self.source.focus(on: nil)
                }
            }
        }
        source.apply(settings.forCamera)
        microphoneSettings = settings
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

    /// Changes settings from the phone's own screen.
    func change(_ edit: (inout CameraSettings) -> Void) {
        var changed = settings
        edit(&changed)
        use(changed)
    }

    private func use(_ wanted: CameraSettings) {
        var newSettings = wanted
        newSettings.brightness = (wanted.brightness * 10).rounded() / 10
        if newSettings != settings {
            settings = newSettings
            newSettings.save()
            source.apply(newSettings.forCamera)
            if newSettings.microphone { Microphone.askForPermission() }
            queue.async {
                self.microphoneSettings = newSettings
                self.updateMicrophone()
            }
        }
        sendSettings()
    }

    private func sendSettings() {
        guard let data = try? JSONEncoder().encode(settings) else { return }
        queue.async { self.server.send(StreamProtocol.message(.settings, data)) }
    }

    // MARK: - On the video queue

    private func pcConnected() {
        // The next picture starts a new encoder.
        encoder = nil
        encoderProblem = nil
        lastEncoderFailure = 0
        updateMicrophone()
        sendJSON(.hello, ["version": StreamProtocol.version])
        DispatchQueue.main.async { self.sendSettings() }
    }

    /// It only listens while there is a PC to listen for.
    private func updateMicrophone() {
        microphone.update(
            isOn: microphoneSettings.microphone && server.isConnected, clearVoice: microphoneSettings.clearVoice
        )
    }

    /// An encoder that fits the picture. Makes a new one if the size changed or the old one got stuck.
    /// A new encoder always starts with a keyframe, so the PC can show it at once.
    private func currentEncoder(for picture: CVPixelBuffer) -> VideoEncoder? {
        let width = Int32(CVPixelBufferGetWidth(picture))
        let height = Int32(CVPixelBufferGetHeight(picture))
        let now = PhoneClock.now

        if let encoder {
            let isStuck = framesInEncoder > 0 && now - lastEncoderResult > Self.encoderPatience
            if isStuck {
                encoderProblem = "The video encoder got stuck. Starting it again."
            } else if encoder.width == width, encoder.height == height {
                return encoder
            }
        } else if lastEncoderFailure > 0, now - lastEncoderFailure < Self.encoderPatience {
            return nil
        }

        framesInEncoder = 0
        lastEncoderResult = now
        do {
            encoder = try VideoEncoder(
                width: width, height: height, fps: VideoFormat.fps,
                bitrate: VideoFormat.bitrate(width: width, height: height)
            )
        } catch {
            encoder = nil
            lastEncoderFailure = now
            encoderProblem = error.localizedDescription
        }
        return encoder
    }

    private func handle(_ picture: CVPixelBuffer, at time: CMTime, capturedAt: Int64) {
        guard server.isConnected, let encoder = currentEncoder(for: picture) else { return }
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
                problem: self.cameraProblem ?? self.encoderProblem ?? self.usbProblem,
                microphoneProblem: self.microphoneProblem
            )
            self.framesThisSecond = 0
            self.bytesThisSecond = 0
            var message = phoneState
            message["skipped"] = self.skippedFrames + self.source.droppedPictures
            message["problem"] = status.problem
            message["microphoneProblem"] = status.microphoneProblem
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
