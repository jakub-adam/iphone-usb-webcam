import AVFoundation
import SwiftUI

struct WebcamView: View {
    @StateObject private var webcam = Webcam()
    @Environment(\.scenePhase) private var scenePhase
    @State private var showsSettings = false

    var body: some View {
        VStack(spacing: 10) {
            StatusBar(webcam: webcam, showsSettings: $showsSettings)
            HStack(spacing: 10) {
                picture
                if showsSettings {
                    SettingsPanel(webcam: webcam).frame(width: 270)
                }
            }
        }
        .padding(.vertical, 8)
        .background(Color.black.ignoresSafeArea())
        .onChange(of: scenePhase, initial: true) { _, phase in
            switch phase {
            case .active: webcam.start()
            case .background: webcam.stop()
            default: break
            }
        }
    }

    private var picture: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 12).fill(Color(white: 0.09))
            if let session = webcam.source.previewSession {
                CameraPreview(session: session, settings: webcam.settings, cameraChanges: webcam.cameraChanges)
            }
            if let problem = webcam.status.problem {
                Notice(text: problem, symbol: "exclamationmark.triangle.fill")
            } else if webcam.heat == .serious || webcam.heat == .critical {
                Notice(text: "The phone is getting hot. Give it some air.", symbol: "thermometer.high")
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 12))
    }
}

private struct StatusBar: View {
    @ObservedObject var webcam: Webcam
    @Binding var showsSettings: Bool

    var body: some View {
        HStack(spacing: 20) {
            Label(
                webcam.status.isConnected ? "Connected to PC" : "Waiting for PC",
                systemImage: webcam.status.isConnected ? "cable.connector" : "cable.connector.slash"
            )
            .fontWeight(.semibold)
            .foregroundStyle(webcam.status.isConnected ? .white : .cobaltLight)
            .padding(.horizontal, 14)
            .padding(.vertical, 7)
            .background(webcam.status.isConnected ? Color.cobalt : Color.cobalt.opacity(0.3), in: Capsule())

            if webcam.status.isConnected {
                Text("\(webcam.status.fps) fps")
                Text("\(webcam.status.megabits, specifier: "%.0f") Mbps")
            }
            Spacer(minLength: 0)
            Label(webcam.heat.title, systemImage: "thermometer.medium")
            if let battery = webcam.battery {
                Label("\(battery)%", systemImage: webcam.isCharging ? "battery.100percent.bolt" : "battery.75percent")
            }
            Button { showsSettings.toggle() } label: {
                Image(systemName: "slider.horizontal.3")
                    .font(.title3)
                    .frame(width: 44, height: 44)
                    .background(showsSettings ? Color.cobalt : Color(white: 0.16), in: Circle())
            }
            .accessibilityLabel(showsSettings ? "Hide settings" : "Show settings")
        }
        .font(.subheadline)
        .monospacedDigit()
        .lineLimit(1)
        .foregroundStyle(.white)
    }
}

private struct Notice: View {
    let text: String
    let symbol: String

    var body: some View {
        Label(text, systemImage: symbol)
            .font(.headline)
            .foregroundStyle(.white)
            .padding(16)
            .background(Color.cobalt, in: RoundedRectangle(cornerRadius: 12))
            .padding()
    }
}

private struct CameraPreview: UIViewRepresentable {
    let session: AVCaptureSession

    let settings: CameraSettings
    /// Only here so that the view updates once the camera has changed over.
    let cameraChanges: Int

    final class PreviewView: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
    }

    func makeUIView(context: Context) -> PreviewView {
        let view = PreviewView()
        view.previewLayer.session = session
        view.previewLayer.videoGravity = .resizeAspect
        return view
    }

    /// Shows what the PC gets, so it's upside down here if it is upside down there.
    func updateUIView(_ view: PreviewView, context: Context) {
        view.previewLayer.connection?.show(settings)
    }
}

private extension ProcessInfo.ThermalState {
    var title: String {
        switch self {
        case .nominal: "Normal"
        case .fair: "Warm"
        case .serious: "Hot"
        default: "Too hot"
        }
    }
}
