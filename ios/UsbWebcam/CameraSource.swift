import AVFoundation

/// A back camera at a steady 60 fps, with nothing that adds delay.
final class CameraSource: NSObject, PictureSource, AVCaptureVideoDataOutputSampleBufferDelegate {
    struct Failure: LocalizedError {
        let errorDescription: String?
    }

    var onPicture: ((CVPixelBuffer, CMTime, Int64) -> Void)?
    var onProblem: ((String?) -> Void)?
    var onApplied: (() -> Void)?
    private(set) var droppedPictures = 0
    var previewSession: AVCaptureSession? { session }

    private let session = AVCaptureSession()
    private let output = AVCaptureVideoDataOutput()
    private let queue: DispatchQueue
    /// Starting the camera blocks for a while, so it gets a queue of its own.
    private let sessionQueue = DispatchQueue(label: "camera session")
    // These belong to the session queue.
    private var input: AVCaptureDeviceInput?
    private var settings = CameraSettings()
    /// On the sensor. Nil means automatic.
    private var focusPoint: CGPoint?
    /// What the camera is set to right now. Nil until it has been set up.
    private var applied: CameraSettings?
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

    func apply(_ settings: CameraSettings) {
        sessionQueue.async {
            self.settings = settings
            // Before the first start there is nothing to change yet.
            guard self.applied != nil else { return }
            do {
                try self.configure()
                if self.session.isRunning { self.report(nil) }
            } catch {
                self.report(error.localizedDescription)
            }
        }
    }

    func focus(on point: CGPoint?) {
        sessionQueue.async {
            self.focusPoint = point
            guard let device = self.input?.device, (try? device.lockForConfiguration()) != nil else { return }
            self.setFocus(of: device)
            device.unlockForConfiguration()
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
            try configure()
            if !session.isRunning { session.startRunning() }
            report(session.isRunning ? nil : "The camera didn't start.")
        } catch {
            report(error.localizedDescription)
        }
    }

    /// Brings the camera in line with `settings`, touching no more than needed.
    private func configure() throws {
        guard applied != settings else { return }
        var onlyBrightnessDiffers = applied
        onlyBrightnessDiffers?.brightness = settings.brightness
        if onlyBrightnessDiffers != settings { try configureSession() }
        try setBrightness()
        applied = settings
        onApplied?()
    }

    private func configureSession() throws {
        let type: AVCaptureDevice.DeviceType = settings.lens == .wide ? .builtInWideAngleCamera : .builtInUltraWideCamera
        guard let device = AVCaptureDevice.default(type, for: .video, position: .back) else {
            throw Failure(errorDescription: "This iPhone doesn't have that camera.")
        }
        guard let format = Self.bestFormat(of: device, for: settings.resolution) else {
            throw Failure(errorDescription: "This camera can't do \(settings.resolution.rawValue) at 60 fps. Pick another resolution.")
        }

        session.beginConfiguration()
        defer { session.commitConfiguration() }
        session.automaticallyConfiguresCaptureDeviceForWideColor = false

        if input?.device != device {
            let newInput = try AVCaptureDeviceInput(device: device)
            let oldInput = input
            if let oldInput { session.removeInput(oldInput) }
            guard session.canAddInput(newInput) else {
                if let oldInput { session.addInput(oldInput) }
                throw Failure(errorDescription: "The camera is busy.")
            }
            session.addInput(newInput)
            input = newInput
            focusPoint = nil // It belonged to the other camera.
        }
        if session.outputs.isEmpty {
            guard session.canAddOutput(output) else { throw Failure(errorDescription: "The camera is busy.") }
            session.addOutput(output)
            output.videoSettings = [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
            ]
            output.alwaysDiscardsLateVideoFrames = true
            output.setSampleBufferDelegate(self, queue: queue)
        }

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

        setFocus(of: device)

        // A new camera means a new connection, so these are always set again.
        guard let connection = output.connection(with: .video) else { return }
        connection.show(settings)
        if connection.isVideoStabilizationSupported {
            connection.preferredVideoStabilizationMode = settings.stabilise ? Self.stabilisation(for: format) : .off
        }
    }

    /// Keeps focusing and measuring the light at the chosen point. The device has to be locked.
    private func setFocus(of device: AVCaptureDevice) {
        let point = focusPoint ?? CGPoint(x: 0.5, y: 0.5)
        let isAutomatic = focusPoint == nil
        // The ultra wide camera of some iPhones has a fixed focus and only gets the light part.
        if device.isFocusPointOfInterestSupported {
            // Otherwise a face elsewhere in the picture would win over the chosen point.
            device.automaticallyAdjustsFaceDrivenAutoFocusEnabled = isAutomatic
            if !isAutomatic { device.isFaceDrivenAutoFocusEnabled = false }
            device.focusPointOfInterest = point
        }
        if device.isFocusModeSupported(.continuousAutoFocus) { device.focusMode = .continuousAutoFocus }
        if device.isExposurePointOfInterestSupported {
            device.automaticallyAdjustsFaceDrivenAutoExposureEnabled = isAutomatic
            if !isAutomatic { device.isFaceDrivenAutoExposureEnabled = false }
            device.exposurePointOfInterest = point
        }
        if device.isExposureModeSupported(.continuousAutoExposure) { device.exposureMode = .continuousAutoExposure }
    }

    private func setBrightness() throws {
        guard let device = input?.device else { return }
        try device.lockForConfiguration()
        defer { device.unlockForConfiguration() }
        let bias = min(max(Float(settings.brightness), device.minExposureTargetBias), device.maxExposureTargetBias)
        device.setExposureTargetBias(bias, completionHandler: nil)
    }

    /// iOS 26 can stabilise without holding frames back. The older kind adds some delay.
    private static func stabilisation(for format: AVCaptureDevice.Format) -> AVCaptureVideoStabilizationMode {
        if #available(iOS 26.0, *), format.isVideoStabilizationModeSupported(.lowLatency) { return .lowLatency }
        return .standard
    }

    /// The right size with 60 fps. Prefers full sensor detail, then the format closest to 60 fps.
    private static func bestFormat(
        of device: AVCaptureDevice, for resolution: CameraSettings.Resolution
    ) -> AVCaptureDevice.Format? {
        func topRate(_ format: AVCaptureDevice.Format) -> Double {
            format.videoSupportedFrameRateRanges.map(\.maxFrameRate).max() ?? 0
        }
        return device.formats.filter { format in
            let size = CMVideoFormatDescriptionGetDimensions(format.formatDescription)
            return size.width == resolution.width && size.height == resolution.height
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

extension AVCaptureConnection {
    /// Turns and mirrors the picture. Used for the video and for the preview, so both look the same.
    func show(_ settings: CameraSettings) {
        if isVideoRotationAngleSupported(settings.angle) { videoRotationAngle = settings.angle }
        if isVideoMirroringSupported {
            automaticallyAdjustsVideoMirroring = false
            isVideoMirrored = settings.mirror
        }
    }
}
