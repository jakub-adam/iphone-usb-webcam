import AVFoundation
import CoreMedia

/// Something that delivers pictures: the camera, or a test pattern in the simulator.
protocol PictureSource: AnyObject {
    /// Called on the queue the source was made with: the picture, its time, and the same
    /// time on the phone's clock in microseconds.
    var onPicture: ((CVPixelBuffer, CMTime, Int64) -> Void)? { get set }
    /// Called with a message when there is no picture, and with nil once it's fine again.
    var onProblem: ((String?) -> Void)? { get set }
    /// Pictures that were thrown away because the app was still busy.
    var droppedPictures: Int { get }
    var previewSession: AVCaptureSession? { get }
    /// Called after the camera switched over to new settings.
    var onApplied: (() -> Void)? { get set }
    /// Can be called at any time, also before `start`.
    func apply(_ settings: CameraSettings)
    func start()
    func stop()
}

enum VideoFormat {
    static let fps = 60

    static func bitrate(height: Int32) -> Int { height >= 1080 ? 20_000_000 : 12_000_000 }
}
