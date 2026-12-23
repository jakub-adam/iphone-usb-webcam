import Foundation

/// Everything the user can change. The phone keeps it, so it survives a restart of either app.
/// The PC sends and receives the same names as JSON.
struct CameraSettings: Codable, Equatable {
    enum Lens: String, Codable {
        case wide, ultrawide
    }

    enum Resolution: String, Codable {
        case p1080 = "1080p"
        case p720 = "720p"

        var width: Int32 { self == .p1080 ? 1920 : 1280 }
        var height: Int32 { self == .p1080 ? 1080 : 720 }
    }

    static let brightnessRange = -3.0...3.0

    var lens = Lens.wide
    var resolution = Resolution.p1080
    var stabilise = false
    /// Turned by 180 degrees, for a phone that hangs the other way round.
    var flip = false
    var mirror = false
    /// Added to the automatic exposure. Each 1.0 doubles the light.
    var brightness = 0.0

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
