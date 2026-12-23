import SwiftUI

@main
struct UsbWebcamApp: App {
    var body: some Scene {
        WindowGroup {
            CableTestView()
                .preferredColorScheme(.dark)
        }
    }
}

extension Color {
    /// Cobalt for filled shapes.
    static let cobalt = Color(red: 0.0, green: 0.28, blue: 0.67)
    /// A lighter cobalt that stays readable as text on black.
    static let cobaltLight = Color(red: 0.55, green: 0.71, blue: 1.0)
}
