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
    /// Focuses and measures the light at a point of the sensor. Nil goes back to automatic.
    func focus(on point: CGPoint?)
    func start()
    func stop()
}

enum VideoFormat {
    static let fps = 60

    static func bitrate(width: Int32, height: Int32) -> Int {
        switch Int(width) * Int(height) {
        case ..<(1920 * 1080): 12_000_000
        case 1920 * 1080: 20_000_000
        default: 40_000_000
        }
    }

    /// Apple records 4K at 60 fps only as HEVC. Up to 1080p, H.264 is easier on every PC.
    static func usesHEVC(width: Int32, height: Int32) -> Bool {
        Int(width) * Int(height) > 1920 * 1080
    }
}
