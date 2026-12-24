import SwiftUI

/// The same controls as in the PC app, next to the picture so every change can be seen.
struct SettingsPanel: View {
    @ObservedObject var webcam: Webcam
    @ObservedObject var blackScreen: BlackScreen

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Picker("Camera", selection: setting(\.lens)) {
                    Text("Main").tag(CameraSettings.Lens.wide)
                    Text("Ultra wide").tag(CameraSettings.Lens.ultrawide)
                }
                Picker("Resolution", selection: setting(\.resolution)) {
                    Text("720p").tag(CameraSettings.Resolution.p720)
                    Text("1080p").tag(CameraSettings.Resolution.p1080)
                    Text("4K").tag(CameraSettings.Resolution.p2160)
                }
                Toggle("Stabilise", isOn: setting(\.stabilise))
                Toggle("Portrait", isOn: setting(\.portrait))
                Toggle("Flip", isOn: setting(\.flip))
                Toggle("Mirror", isOn: setting(\.mirror))

                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text("Brightness \(webcam.settings.brightness, format: .number.precision(.fractionLength(1)).sign(strategy: .always(includingZero: false)))")
                            .monospacedDigit()
                        Spacer()
                        Button("Reset") { webcam.change { $0.brightness = 0 } }
                            .foregroundStyle(Color.cobaltLight)
                            .disabled(webcam.settings.brightness == 0)
                    }
                    Slider(value: setting(\.brightness), in: CameraSettings.brightnessRange, step: 0.1) { Text("Brightness") }
                }

                Button("Auto focus") { webcam.source.focus(on: nil) }
                    .buttonStyle(.bordered)
                    .tint(.cobaltLight)
                Text("Tap the picture to focus on something.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)

                Toggle("Automatic black screen", isOn: $blackScreen.isAutomatic)
                Text("Goes black after 10 seconds of video without a touch. The moon button does it right away. Double tap to wake the screen.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .pickerStyle(.segmented)
            .tint(.cobalt)
            .padding(14)
        }
        .background(Color(white: 0.09), in: RoundedRectangle(cornerRadius: 12))
    }

    private func setting<Value>(_ path: WritableKeyPath<CameraSettings, Value>) -> Binding<Value> {
        Binding(
            get: { webcam.settings[keyPath: path] },
            set: { value in webcam.change { $0[keyPath: path] = value } }
        )
    }
}
