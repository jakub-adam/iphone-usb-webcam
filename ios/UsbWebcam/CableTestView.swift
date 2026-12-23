import SwiftUI
import UIKit

/// Step 1: shows whether the PC is connected and which number was sent last.
struct CableTestView: View {
    @StateObject private var server = NumberServer()
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            VStack(spacing: 20) {
                Label(server.status, systemImage: server.isConnected ? "cable.connector" : "cable.connector.slash")
                    .font(.headline)
                    .foregroundStyle(server.isConnected ? .white : .cobaltLight)
                    .padding(.horizontal, 20)
                    .padding(.vertical, 12)
                    .background(server.isConnected ? Color.cobalt : Color.cobalt.opacity(0.25), in: Capsule())

                Text(verbatim: "\(server.lastNumber)")
                    .font(.system(size: 88, weight: .bold, design: .rounded))
                    .monospacedDigit()
                    .minimumScaleFactor(0.5)
                    .lineLimit(1)
                    .foregroundStyle(.white)

                Text("Keep this app open while you test")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            .padding()
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            switch phase {
            case .active:
                UIApplication.shared.isIdleTimerDisabled = true
                server.start()
            case .background:
                UIApplication.shared.isIdleTimerDisabled = false
                server.stop()
            default:
                break
            }
        }
    }
}
