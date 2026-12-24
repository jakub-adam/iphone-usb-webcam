import SwiftUI
import UIKit.UIGestureRecognizerSubclass

/// Turns the screen black while the phone works as a webcam, to save heat and battery.
/// It only decides about the screen. The camera and the video to the PC never notice.
final class BlackScreen: ObservableObject {
    enum Phase {
        case off, fadingIn, black, fadingOut
    }

    static let delay: TimeInterval = 10
    static let fadeInTime: TimeInterval = 1
    static let fadeOutTime: TimeInterval = 0.3
    private static let storageKey = "automaticBlackScreen"

    @Published private(set) var phase = Phase.off

    /// Goes black by itself. Only the phone knows this setting, the PC has no use for it.
    @Published var isAutomatic = UserDefaults.standard.object(forKey: BlackScreen.storageKey) == nil
        || UserDefaults.standard.bool(forKey: BlackScreen.storageKey) {
        didSet {
            UserDefaults.standard.set(isAutomatic, forKey: Self.storageKey)
            restartCountdown()
        }
    }

    /// Video is on its way to the PC.
    var isStreaming = false {
        didSet { if isStreaming != oldValue { restartCountdown() } }
    }

    /// A finger is on the screen.
    var isTouched = false {
        didSet { if isTouched != oldValue { restartCountdown() } }
    }

    /// The countdown, or the end of a fade. There is never more than one of them.
    private var timer: Timer?
    /// In front, with nothing of iOS on top.
    private var isActive = false
    /// What to go back to. Nil while the brightness is the user's own.
    private var savedBrightness: CGFloat?

    var coversScreen: Bool { phase == .fadingIn || phase == .black }

    func turnOn() {
        guard phase == .off else { return }
        phase = .fadingIn
        wait(Self.fadeInTime) { [weak self] in
            self?.phase = .black
            self?.dim()
        }
    }

    func wake() {
        guard coversScreen else { return }
        restoreBrightness()
        phase = .fadingOut
        wait(Self.fadeOutTime) { [weak self] in
            self?.phase = .off
            self?.restartCountdown()
        }
    }

    func appChanged(to scenePhase: ScenePhase) {
        isActive = scenePhase == .active
        switch scenePhase {
        case .active:
            if phase == .black { dim() }
            restartCountdown()
        case .background:
            restoreBrightness()
            timer?.invalidate()
            phase = .off
        default:
            // Later, in the background, iOS doesn't let the app change the brightness any more.
            restoreBrightness()
        }
    }

    private func restartCountdown() {
        guard phase == .off else { return } // The timer is busy with a fade.
        timer?.invalidate()
        guard isAutomatic, isStreaming, !isTouched else { return }
        wait(Self.delay) { [weak self] in self?.turnOn() }
    }

    private func wait(_ time: TimeInterval, then action: @escaping () -> Void) {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: time, repeats: false) { _ in action() }
    }

    private var screen: UIScreen? {
        UIApplication.shared.connectedScenes.lazy.compactMap { $0 as? UIWindowScene }.first?.screen
    }

    private func dim() {
        guard isActive, savedBrightness == nil, let screen else { return }
        savedBrightness = screen.brightness
        screen.brightness = 0
    }

    private func restoreBrightness() {
        guard let savedBrightness, let screen else { return }
        screen.brightness = savedBrightness
        self.savedBrightness = nil
    }
}

/// Tells when a finger is on the screen, wherever it is. The touch itself goes on as usual.
struct TouchWatcher: UIViewRepresentable {
    let onChange: (Bool) -> Void

    final class Recognizer: UIGestureRecognizer {
        var onChange: ((Bool) -> Void)?

        override func touchesBegan(_ touches: Set<UITouch>, with event: UIEvent) {
            onChange?(true)
        }

        override func touchesEnded(_ touches: Set<UITouch>, with event: UIEvent) {
            finish(event)
        }

        override func touchesCancelled(_ touches: Set<UITouch>, with event: UIEvent) {
            finish(event)
        }

        /// It never recognises anything, so it can't take a touch away from a button.
        private func finish(_ event: UIEvent) {
            let isOver = (event.touches(for: self) ?? []).allSatisfy { $0.phase == .ended || $0.phase == .cancelled }
            if isOver { state = .failed }
        }

        override func reset() {
            super.reset()
            onChange?(false)
        }

        override func canBePrevented(by other: UIGestureRecognizer) -> Bool { false }
        override func canPrevent(_ other: UIGestureRecognizer) -> Bool { false }
    }

    final class WatcherView: UIView {
        let recognizer = Recognizer()

        override func didMoveToWindow() {
            super.didMoveToWindow()
            recognizer.view?.removeGestureRecognizer(recognizer)
            window?.addGestureRecognizer(recognizer)
        }
    }

    func makeUIView(context: Context) -> WatcherView {
        let view = WatcherView()
        view.isUserInteractionEnabled = false
        view.recognizer.cancelsTouchesInView = false
        view.recognizer.delaysTouchesEnded = false
        return view
    }

    func updateUIView(_ view: WatcherView, context: Context) {
        view.recognizer.onChange = onChange
    }
}
