import AVFoundation
import SwiftUI

struct WebcamView: View {
    @StateObject private var webcam = Webcam()
    @StateObject private var blackScreen = BlackScreen()
    @Environment(\.scenePhase) private var scenePhase
    @State private var showsSettings = false

    var body: some View {
        ZStack {
            // Off while black, so the touches that wake the screen can't press anything.
            controls.allowsHitTesting(blackScreen.phase == .off)
            Color.black
                .ignoresSafeArea()
                .opacity(blackScreen.coversScreen ? 1 : 0)
                .animation(
                    .linear(duration: blackScreen.coversScreen ? BlackScreen.fadeInTime : BlackScreen.fadeOutTime),
                    value: blackScreen.coversScreen
                )
                .onTapGesture(count: 2) { blackScreen.wake() }
        }
        .background(TouchWatcher { blackScreen.isTouched = $0 })
        .statusBarHidden(blackScreen.coversScreen)
        .persistentSystemOverlays(blackScreen.coversScreen ? .hidden : .automatic)
        .onChange(of: webcam.isStreaming) { _, isStreaming in blackScreen.isStreaming = isStreaming }
        .onChange(of: scenePhase, initial: true) { _, phase in
            blackScreen.appChanged(to: phase)
            switch phase {
            case .active: webcam.start()
            case .background: webcam.stop()
            default: break
            }
        }
    }

    private var controls: some View {
        GeometryReader { space in
            let isTall = space.size.height > space.size.width
            let layout = isTall ? AnyLayout(VStackLayout(spacing: 10)) : AnyLayout(HStackLayout(spacing: 10))
            VStack(spacing: 10) {
                StatusBar(webcam: webcam, blackScreen: blackScreen, showsSettings: $showsSettings)
                layout {
                    picture
                    if showsSettings {
                        SettingsPanel(webcam: webcam, blackScreen: blackScreen)
                            .frame(width: isTall ? nil : 270, height: isTall ? space.size.height * 0.4 : nil)
                    }
                }
            }
            .padding(.vertical, 8)
            .padding(.horizontal, isTall ? 12 : 0)
        }
        .background(Color.black.ignoresSafeArea())
    }

    private var picture: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 12).fill(Color(white: 0.09))
            if let session = webcam.source.previewSession {
                CameraPreview(
                    session: session, settings: webcam.settings, cameraChanges: webcam.cameraChanges,
                    isPaused: blackScreen.phase == .black
                ) {
                    webcam.source.focus(on: $0)
                }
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
    let blackScreen: BlackScreen
    @Binding var showsSettings: Bool

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 20) {
                connection
                rates
                Spacer(minLength: 0)
                phone
                buttons
            }
            // Not enough room when the phone is upright.
            VStack(spacing: 6) {
                HStack {
                    connection
                    Spacer(minLength: 0)
                    buttons
                }
                HStack(spacing: 16) {
                    rates
                    Spacer(minLength: 0)
                    phone
                }
            }
        }
        .font(.subheadline)
        .monospacedDigit()
        .lineLimit(1)
        .foregroundStyle(.white)
    }

    private var connection: some View {
        Label(
            webcam.status.isConnected ? "Connected to PC" : "Waiting for PC",
            systemImage: webcam.status.isConnected ? "cable.connector" : "cable.connector.slash"
        )
        .fontWeight(.semibold)
        .foregroundStyle(webcam.status.isConnected ? .white : .cobaltLight)
        .padding(.horizontal, 14)
        .padding(.vertical, 7)
        .background(webcam.status.isConnected ? Color.cobalt : Color.cobalt.opacity(0.3), in: Capsule())
    }

    @ViewBuilder private var rates: some View {
        if webcam.status.isConnected {
            Text("\(webcam.status.fps) fps")
            Text("\(webcam.status.megabits, specifier: "%.0f") Mbps")
        }
    }

    @ViewBuilder private var phone: some View {
        Label(webcam.heat.title, systemImage: "thermometer.medium")
        if let battery = webcam.battery {
            Label("\(battery)%", systemImage: webcam.isCharging ? "battery.100percent.bolt" : "battery.75percent")
        }
    }

    private var buttons: some View {
        HStack(spacing: 10) {
            Button { blackScreen.turnOn() } label: { symbol("moon.fill", isOn: false) }
                .accessibilityLabel("Black screen")
            Button { showsSettings.toggle() } label: { symbol("slider.horizontal.3", isOn: showsSettings) }
                .accessibilityLabel(showsSettings ? "Hide settings" : "Show settings")
        }
    }

    private func symbol(_ name: String, isOn: Bool) -> some View {
        Image(systemName: name)
            .font(.title3)
            .frame(width: 44, height: 44)
            .background(isOn ? Color.cobalt : Color(white: 0.16), in: Circle())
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
    /// Stops only this preview. The camera goes on filming for the PC.
    let isPaused: Bool
    /// Gets the tapped point on the camera's sensor.
    let onTap: (CGPoint) -> Void

    final class PreviewView: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
        var onTap: ((CGPoint) -> Void)?
        private let ring = UIView(frame: CGRect(x: 0, y: 0, width: 72, height: 72))

        override init(frame: CGRect) {
            super.init(frame: frame)
            ring.layer.borderColor = UIColor(Color.cobaltLight).cgColor
            ring.layer.borderWidth = 2
            ring.layer.cornerRadius = 36
            ring.alpha = 0
            addSubview(ring)
            addGestureRecognizer(UITapGestureRecognizer(target: self, action: #selector(tapped)))
        }

        required init?(coder: NSCoder) { fatalError("not used") }

        @objc private func tapped(_ tap: UITapGestureRecognizer) {
            let place = tap.location(in: self)
            let point = previewLayer.captureDevicePointConverted(fromLayerPoint: place)
            guard (0...1).contains(point.x), (0...1).contains(point.y) else { return }
            onTap?(point)
            ring.layer.removeAllAnimations()
            ring.center = place
            ring.alpha = 1
            UIView.animate(withDuration: 0.4, delay: 0.7) { self.ring.alpha = 0 }
        }
    }

    func makeUIView(context: Context) -> PreviewView {
        let view = PreviewView()
        view.previewLayer.session = session
        view.previewLayer.videoGravity = .resizeAspect
        return view
    }

    /// Shows what the PC gets, so it's upside down here if it is upside down there.
    func updateUIView(_ view: PreviewView, context: Context) {
        view.onTap = onTap
        guard let connection = view.previewLayer.connection else { return }
        connection.show(settings)
        // Switching the camera makes a new connection, which starts out enabled.
        if connection.isEnabled == isPaused { connection.isEnabled = !isPaused }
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
