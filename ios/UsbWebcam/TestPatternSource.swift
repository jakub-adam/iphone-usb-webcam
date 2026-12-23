#if targetEnvironment(simulator)
import AVFoundation

/// The simulator has no camera, so it sends a moving bar. Used by the automatic test.
final class TestPatternSource: PictureSource {
    var onPicture: ((CVPixelBuffer, CMTime, Int64) -> Void)?
    var onProblem: ((String?) -> Void)?
    var onApplied: (() -> Void)?
    let droppedPictures = 0
    let previewSession: AVCaptureSession? = nil

    private let queue: DispatchQueue
    private var timer: DispatchSourceTimer?
    private var pool: CVPixelBufferPool?
    private var count = 0

    init(queue: DispatchQueue) {
        self.queue = queue
    }

    /// Only the resolution matters here.
    func apply(_ settings: CameraSettings) {
        queue.async { self.makePool(settings.resolution) }
    }

    private func makePool(_ resolution: CameraSettings.Resolution) {
        let attributes: [CFString: Any] = [
            kCVPixelBufferWidthKey: Int(resolution.width),
            kCVPixelBufferHeightKey: Int(resolution.height),
            kCVPixelBufferPixelFormatTypeKey: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
            kCVPixelBufferIOSurfacePropertiesKey: [:] as [String: Any],
        ]
        pool = nil
        CVPixelBufferPoolCreate(nil, nil, attributes as CFDictionary, &pool)
    }

    func start() {
        queue.async {
            guard self.timer == nil else { return }
            let timer = DispatchSource.makeTimerSource(flags: .strict, queue: self.queue)
            timer.schedule(deadline: .now(), repeating: 1.0 / Double(VideoFormat.fps), leeway: .nanoseconds(0))
            timer.setEventHandler { [weak self] in self?.sendPicture() }
            self.timer = timer
            timer.resume()
        }
    }

    func stop() {
        queue.async {
            self.timer?.cancel()
            self.timer = nil
        }
    }

    private func sendPicture() {
        var created: CVPixelBuffer?
        guard let pool, CVPixelBufferPoolCreatePixelBuffer(nil, pool, &created) == kCVReturnSuccess, let picture = created else { return }
        CVPixelBufferLockBaseAddress(picture, [])
        for plane in 0..<2 {
            guard let base = CVPixelBufferGetBaseAddressOfPlane(picture, plane) else { continue }
            let stride = CVPixelBufferGetBytesPerRowOfPlane(picture, plane)
            let rows = CVPixelBufferGetHeightOfPlane(picture, plane)
            memset(base, plane == 0 ? 60 : 128, stride * rows)
            if plane == 0 {
                let top = (count * 8) % (rows - 80)
                memset(base + top * stride, 200, stride * 80)
            }
        }
        CVPixelBufferUnlockBaseAddress(picture, [])
        count += 1
        let time = CMClockGetTime(CMClockGetHostTimeClock())
        onPicture?(picture, time, PhoneClock.microseconds(time))
    }
}
#endif
