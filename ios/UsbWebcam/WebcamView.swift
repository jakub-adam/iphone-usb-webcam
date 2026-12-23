import AVFoundation
import SwiftUI

struct WebcamView: View {
    @StateObject private var webcam = Webcam()
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        VStack(spacing: 10) {
            StatusBar(webcam: webcam)
            ZStack {
                RoundedRectangle(cornerRadius: 12).fill(Color(white: 0.09))
                if let session = webcam.source.previewSession {
                    CameraPreview(session: session)
                }
                if let problem = webcam.status.problem {
                    Notice(text: problem, symbol: "exclamationmark.triangle.fill")
                } else if webcam.heat == .serious || webcam.heat == .critical {
                    Notice(text: "The phone is getting hot. Give it some air.", symbol: "thermometer.high")
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 12))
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
}

private struct StatusBar: View {
    @ObservedObject var webcam: Webcam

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

    final class PreviewView: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }

        override init(frame: CGRect) {
            super.init(frame: frame)
            // Turning the phone from one landscape side to the other doesn't change the size,
            // so nothing else would ask for a new layout.
            NotificationCenter.default.addObserver(
                self, selector: #selector(turned), name: UIDevice.orientationDidChangeNotification, object: nil
            )
        }

        required init?(coder: NSCoder) { fatalError("not used") }

        @objc private func turned() {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { [weak self] in self?.setNeedsLayout() }
        }

        /// The app is landscape only, so the picture is either straight or upside down.
        override func layoutSubviews() {
            super.layoutSubviews()
            let angle: CGFloat = window?.windowScene?.interfaceOrientation == .landscapeLeft ? 180 : 0
            if let connection = previewLayer.connection, connection.isVideoRotationAngleSupported(angle) {
                connection.videoRotationAngle = angle
            }
        }
    }

    func makeUIView(context: Context) -> PreviewView {
        let view = PreviewView()
        view.previewLayer.session = session
        view.previewLayer.videoGravity = .resizeAspect
        return view
    }

    func updateUIView(_ view: PreviewView, context: Context) {
        view.setNeedsLayout()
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
