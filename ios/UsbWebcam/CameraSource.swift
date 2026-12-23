import AVFoundation

/// The back main camera at 1080p and a steady 60 fps, with nothing that adds delay.
final class CameraSource: NSObject, PictureSource, AVCaptureVideoDataOutputSampleBufferDelegate {
    struct Failure: LocalizedError {
        let errorDescription: String?
    }

    var onPicture: ((CVPixelBuffer, CMTime, Int64) -> Void)?
    var onProblem: ((String?) -> Void)?
    private(set) var droppedPictures = 0
    var previewSession: AVCaptureSession? { session }

    private let session = AVCaptureSession()
    private let output = AVCaptureVideoDataOutput()
    private let queue: DispatchQueue
    /// Starting the camera blocks for a while, so it gets a queue of its own.
    private let sessionQueue = DispatchQueue(label: "camera session")
    private var device: AVCaptureDevice?
    private var isConfigured = false
    private var shouldRun = false
    private var observers: [NSObjectProtocol] = []

    init(queue: DispatchQueue) {
        self.queue = queue
        super.init()
        watchForInterruptions()
    }

    deinit {
        observers.forEach(NotificationCenter.default.removeObserver)
    }

    func start() {
        AVCaptureDevice.requestAccess(for: .video) { [weak self] allowed in
            guard let self else { return }
            guard allowed else {
                return self.report("Camera access is off. Turn it on in Settings > Apps > USB Webcam.")
            }
            self.sessionQueue.async { self.startSession() }
        }
    }

    func stop() {
        sessionQueue.async {
            self.shouldRun = false
            if self.session.isRunning { self.session.stopRunning() }
        }
    }

    private func startSession() {
        shouldRun = true
        do {
            if !isConfigured {
                try configure()
                isConfigured = true
            }
            if !session.isRunning { session.startRunning() }
            report(session.isRunning ? nil : "The camera didn't start.")
        } catch {
            report(error.localizedDescription)
        }
    }

    private func configure() throws {
        guard let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back) else {
            throw Failure(errorDescription: "This device has no back camera.")
        }
        guard let format = Self.bestFormat(of: device) else {
            throw Failure(errorDescription: "The camera can't do 1080p at 60 fps.")
        }

        session.beginConfiguration()
        defer { session.commitConfiguration() }
        session.automaticallyConfiguresCaptureDeviceForWideColor = false

        let input = try AVCaptureDeviceInput(device: device)
        guard session.canAddInput(input), session.canAddOutput(output) else {
            throw Failure(errorDescription: "The camera is busy.")
        }
        session.addInput(input)
        session.addOutput(output)

        output.videoSettings = [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
        ]
        output.alwaysDiscardsLateVideoFrames = true
        output.setSampleBufferDelegate(self, queue: queue)

        try device.lockForConfiguration()
        defer { device.unlockForConfiguration() }
        device.activeFormat = format
        // Same shortest and longest frame time, so low light can't slow the camera down.
        if #available(iOS 18.0, *), format.isAutoVideoFrameRateSupported {
            device.isAutoVideoFrameRateEnabled = false
        }
        let frameTime = CMTime(value: 1, timescale: CMTimeScale(VideoFormat.fps))
        device.activeVideoMinFrameDuration = frameTime
        device.activeVideoMaxFrameDuration = frameTime
        device.automaticallyAdjustsVideoHDREnabled = false
        if format.isVideoHDRSupported { device.isVideoHDREnabled = false }
        if format.supportedColorSpaces.contains(.sRGB) { device.activeColorSpace = .sRGB }

        // Stabilisation holds frames back, and the phone sits on a mount anyway.
        output.connection(with: .video)?.preferredVideoStabilizationMode = .off
        self.device = device
    }

    /// 1080p with 60 fps. Prefers full sensor detail, then the format closest to 60 fps.
    private static func bestFormat(of device: AVCaptureDevice) -> AVCaptureDevice.Format? {
        func topRate(_ format: AVCaptureDevice.Format) -> Double {
            format.videoSupportedFrameRateRanges.map(\.maxFrameRate).max() ?? 0
        }
        return device.formats.filter { format in
            let size = CMVideoFormatDescriptionGetDimensions(format.formatDescription)
            return size.width == VideoFormat.width && size.height == VideoFormat.height
                && format.formatDescription.mediaSubType.rawValue == kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
                && topRate(format) >= Double(VideoFormat.fps)
        }
        .min { (($0.isVideoBinned ? 1 : 0), topRate($0)) < (($1.isVideoBinned ? 1 : 0), topRate($1)) }
    }

    private func report(_ problem: String?) {
        queue.async { self.onProblem?(problem) }
    }

    private func watchForInterruptions() {
        let center = NotificationCenter.default
        observers = [
            center.addObserver(forName: AVCaptureSession.wasInterruptedNotification, object: session, queue: nil) { [weak self] note in
                let value = note.userInfo?[AVCaptureSessionInterruptionReasonKey] as? Int
                switch value.flatMap({ AVCaptureSession.InterruptionReason(rawValue: $0) }) {
                case .videoDeviceNotAvailableDueToSystemPressure:
                    self?.report("iOS stopped the camera because the phone is too hot. Let it cool down.")
                case .videoDeviceInUseByAnotherClient:
                    self?.report("Another app is using the camera.")
                default:
                    self?.report("iOS paused the camera.")
                }
            },
            center.addObserver(forName: AVCaptureSession.interruptionEndedNotification, object: session, queue: nil) { [weak self] _ in
                self?.report(nil)
            },
            center.addObserver(forName: AVCaptureSession.runtimeErrorNotification, object: session, queue: nil) { [weak self] note in
                guard let self else { return }
                let error = note.userInfo?[AVCaptureSessionErrorKey] as? Error
                self.report("Camera problem, trying again: \(error?.localizedDescription ?? "unknown")")
                self.sessionQueue.asyncAfter(deadline: .now() + 1) {
                    if self.shouldRun { self.startSession() }
                }
            },
        ]
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sample: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard let picture = CMSampleBufferGetImageBuffer(sample) else { return }
        let time = CMSampleBufferGetPresentationTimeStamp(sample)
        let hostClock = CMClockGetHostTimeClock()
        let hostTime = CMSyncConvertTime(time, from: session.synchronizationClock ?? hostClock, to: hostClock)
        onPicture?(picture, time, PhoneClock.microseconds(hostTime))
    }

    func captureOutput(_ output: AVCaptureOutput, didDrop sample: CMSampleBuffer, from connection: AVCaptureConnection) {
        droppedPictures += 1
    }
}
