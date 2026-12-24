import Network
import XCTest

/// Plays the PC, touches the screen and looks at its pixels.
/// The simulator has no camera and no real brightness, so those two need a real phone.
final class BlackScreenTests: XCTestCase {
    private let app = XCUIApplication()
    private let pc = PretendPC()

    override func setUp() {
        continueAfterFailure = false
    }

    override func tearDown() {
        pc.disconnect()
        app.terminate()
    }

    func testGoesBlackAndWakesOnlyOnADoubleTap() {
        app.launch()
        let settings = app.buttons["Show settings"]
        XCTAssertTrue(settings.waitForExistence(timeout: 60))
        // Remembered now, because the touches have to land on this button while it is covered.
        let button = settings.frame
        let overButton = app.coordinate(withNormalizedOffset: .zero)
            .withOffset(CGVector(dx: button.midX, dy: button.midY))
        keepScreenshot("1 normal")

        connect()
        expectBlack(after: 10, since: .now, "it's streaming")
        keepScreenshot("2 black")

        overButton.tap()
        pause(2)
        keepScreenshot("3 after a single tap")
        XCTAssertTrue(isDark(), "A single tap woke the screen")

        overButton.doubleTap()
        let woken = Date.now
        XCTAssertTrue(wait(20) { !self.isDark() }, "A double tap didn't wake the screen")
        keepScreenshot("4 woken")
        XCTAssertTrue(settings.exists, "The touch that woke the screen pressed the button under it")
        expectBlack(after: 10, since: woken, "nobody touched it after waking")

        let before = pc.receivedBytes
        XCTAssertTrue(wait(20) { self.pc.receivedBytes > before }, "The app stopped sending while black")

        pc.disconnect()
        pause(5)
        XCTAssertTrue(isBlack(), "Losing the PC lit up the screen")
        connect()
        pause(3)
        XCTAssertTrue(isBlack(), "The PC coming back lit up the screen")

        // The very top belongs to the safe area.
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.3, dy: 0.01)).doubleTap()
        XCTAssertTrue(wait(20) { !self.isDark() }, "A double tap at the edge didn't wake the screen")
    }

    func testStaysOnWhenAutomaticIsOffAndGoesBlackWithTheButton() {
        app.launch()
        let settings = app.buttons["Show settings"]
        XCTAssertTrue(settings.waitForExistence(timeout: 60))
        settings.tap()
        let toggle = app.switches["Automatic black screen"]
        XCTAssertTrue(toggle.waitForExistence(timeout: 20))
        app.scrollViews.firstMatch.swipeUp()
        pause(1)
        keepScreenshot("5 setting")
        XCTAssertEqual(toggle.value as? String, "1", "It has to be on by default")
        flip(toggle)
        XCTAssertTrue(wait(10) { toggle.value as? String == "0" }, "The setting didn't change")
        defer {
            flip(toggle)
            XCTAssertTrue(wait(10) { toggle.value as? String == "1" }, "The setting didn't change back")
        }

        connect()
        pause(16)
        XCTAssertFalse(isDark(), "It went black although the setting is off")

        app.buttons["Black screen"].tap()
        XCTAssertTrue(wait(20) { self.isBlack() }, "The button didn't turn the screen black")
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).doubleTap()
        XCTAssertTrue(wait(20) { !self.isDark() }, "A double tap didn't wake the screen")
        pause(1)
    }

    // MARK: - Helpers

    private func connect() {
        XCTAssertTrue(wait(60) {
            self.pc.connect()
            return self.wait(3) { self.pc.receivedBytes > 0 }
        }, "Couldn't connect to the app")
    }

    private func flip(_ toggle: XCUIElement) {
        toggle.coordinate(withNormalizedOffset: CGVector(dx: 0.93, dy: 0.5)).tap()
    }

    private func expectBlack(after seconds: TimeInterval, since start: Date, _ reason: String) {
        XCTAssertTrue(wait(60) { self.isBlack() }, "The screen didn't go black although \(reason)")
        let time = Date.now.timeIntervalSince(start)
        print("Black after \(time) s, because \(reason)")
        XCTAssertGreaterThan(time, seconds, "The screen went black too early")
    }

    /// Every single pixel is #000000.
    private func isBlack() -> Bool { litPixels() == 0 }

    /// Like `isBlack`, but allows for the home indicator, which iOS shows after a touch.
    private func isDark() -> Bool { litPixels() < 0.01 }

    /// The part of the screen that isn't pure black, from 0 to 1.
    private func litPixels() -> Double {
        guard let image = XCUIScreen.main.screenshot().image.cgImage else { return 1 }
        var pixels = [UInt32](repeating: 0, count: image.width * image.height)
        let isDrawn = pixels.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(
                data: buffer.baseAddress, width: image.width, height: image.height, bitsPerComponent: 8,
                bytesPerRow: image.width * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue
            ) else { return false }
            context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
            return true
        }
        guard isDrawn else { return 1 }
        let colours: UInt32 = 0x00FF_FFFF
        let lit = pixels.lazy.filter { $0 & colours != 0 }.count
        return Double(lit) / Double(pixels.count)
    }

    private func keepScreenshot(_ name: String) {
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        print("\(name): \(litPixels() * 100) % of the pixels are lit")
    }

    private func pause(_ seconds: TimeInterval) {
        RunLoop.main.run(until: .now + seconds)
    }

    private func wait(_ seconds: TimeInterval, until condition: () -> Bool) -> Bool {
        let end = Date.now + seconds
        repeat {
            if condition() { return true }
            pause(0.2)
        } while Date.now < end
        return false
    }
}

/// Just enough of the PC app to be a connection that stays open. The simulator shares the Mac's network.
private final class PretendPC {
    private(set) var receivedBytes = 0
    private var connection: NWConnection?

    func connect() {
        disconnect()
        let connection = NWConnection(host: "127.0.0.1", port: 5960, using: .tcp)
        self.connection = connection
        connection.start(queue: .main)
        read(from: connection)
    }

    func disconnect() {
        connection?.cancel()
        connection = nil
        receivedBytes = 0
    }

    private func read(from connection: NWConnection) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 1 << 20) { [weak self] data, _, isOver, error in
            guard let self, connection === self.connection, !isOver, error == nil else { return }
            self.receivedBytes += data?.count ?? 0
            self.read(from: connection)
        }
    }
}
