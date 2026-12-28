import CoreGraphics
import Foundation

/// Everything the user can change. The phone keeps it, so it survives a restart of either app.
/// The PC sends and receives the same names as JSON.
struct CameraSettings: Codable, Equatable {
    enum Lens: String, Codable {
        case wide, ultrawide
    }

    enum Resolution: String, Codable {
        case p720 = "720p"
        case p1080 = "1080p"
        case p2160 = "4k"

        var width: Int32 {
            switch self {
            case .p720: 1280
            case .p1080: 1920
            case .p2160: 3840
            }
        }

        var height: Int32 { width * 9 / 16 }
    }

    static let brightnessRange = -3.0...3.0

    var lens = Lens.wide
    var resolution = Resolution.p1080
    var stabilise = false
    /// Upright video, for a phone that stands on its short side.
    var portrait = false
    /// Turned by 180 degrees, for a phone that hangs the other way round.
    var flip = false
    var mirror = false
    /// Added to the automatic exposure. Each 1.0 doubles the light.
    var brightness = 0.0
    /// Off until somebody asks for it.
    var microphone = false
    /// Takes noise and echo out of the voice.
    var clearVoice = true

    /// Without what the camera doesn't care about, so the microphone never makes it start over.
    var forCamera: CameraSettings {
        var settings = self
        settings.microphone = false
        settings.clearVoice = true
        return settings
    }

    /// How far the camera's picture is turned clockwise.
    var angle: CGFloat { (portrait ? 90 : 0) + (flip ? 180 : 0) }

    /// Where a point of the finished picture is on the camera's sensor. Both count from the
    /// top left corner (0, 0) to the bottom right corner (1, 1).
    func sensorPoint(for point: CGPoint) -> CGPoint {
        let x = mirror ? 1 - point.x : point.x
        let y = point.y
        switch angle {
        case 90: return CGPoint(x: y, y: 1 - x)
        case 180: return CGPoint(x: 1 - x, y: 1 - y)
        case 270: return CGPoint(x: 1 - y, y: x)
        default: return CGPoint(x: x, y: y)
        }
    }

    /// These settings with some of them replaced. Nil if a value makes no sense.
    func merged(with changes: Data) -> CameraSettings? {
        guard let current = try? JSONEncoder().encode(self),
              var values = try? JSONSerialization.jsonObject(with: current) as? [String: Any],
              let newValues = try? JSONSerialization.jsonObject(with: changes) as? [String: Any]
        else { return nil }
        values.merge(newValues) { $1 }
        guard let data = try? JSONSerialization.data(withJSONObject: values),
              var result = try? JSONDecoder().decode(CameraSettings.self, from: data)
        else { return nil }
        result.brightness = min(max(result.brightness, Self.brightnessRange.lowerBound), Self.brightnessRange.upperBound)
        return result
    }

    private static let storageKey = "cameraSettings"

    static func load() -> CameraSettings {
        guard let data = UserDefaults.standard.data(forKey: storageKey) else { return CameraSettings() }
        return CameraSettings().merged(with: data) ?? CameraSettings()
    }

    func save() {
        UserDefaults.standard.set(try? JSONEncoder().encode(self), forKey: Self.storageKey)
    }
}
