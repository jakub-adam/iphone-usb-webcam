import AVFoundation

/// Listens with the iPhone's microphone, only while it is switched on and the PC is connected.
///
/// Sound goes out as it is, in pieces of about 10 milliseconds. Packing it smaller would cost
/// time, and next to the video it is tiny.
final class Microphone {
    /// Called on the queue the microphone was made with: 16-bit mono sound, samples per second,
    /// and when the first sample was heard, on the phone's clock.
    var onSound: ((Data, Double, Int64) -> Void)?
    /// Called on the same queue with a message when it can't listen, and with nil once it can.
    var onProblem: ((String?) -> Void)?

    private struct Wish: Equatable {
        var isOn = false
        var clearVoice = false
    }

    private let queue: DispatchQueue
    /// Starting sound can take a moment, which must not hold up the video.
    private let audioQueue = DispatchQueue(label: "microphone", qos: .userInitiated)

    // These belong to the audio queue.
    private var wish = Wish()
    private var engine: AVAudioEngine?
    private var observers: [NSObjectProtocol] = []
    #if targetEnvironment(simulator)
    private var tone: DispatchSourceTimer?
    #endif

    init(queue: DispatchQueue) {
        self.queue = queue
        let center = NotificationCenter.default
        observers = [
            // A call or an alarm took the microphone away and has given it back.
            center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: nil) { [weak self] note in
                let type = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
                if type == AVAudioSession.InterruptionType.ended.rawValue { self?.restart() }
            },
            // Headphones came or went, for example. The engine has stopped itself by now.
            center.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: nil) { [weak self] _ in
                self?.restart(onlyIfStopped: true)
            },
            center.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil, queue: nil) { [weak self] _ in
                self?.restart()
            },
        ]
    }

    deinit {
        observers.forEach(NotificationCenter.default.removeObserver)
    }

    /// Asks for permission the first time. Does nothing if it was asked before.
    static func askForPermission() {
        AVAudioApplication.requestRecordPermission { _ in }
    }

    func update(isOn: Bool, clearVoice: Bool) {
        audioQueue.async {
            let wish = Wish(isOn: isOn, clearVoice: clearVoice)
            guard wish != self.wish else { return }
            self.wish = wish
            self.stop()
            if isOn { self.start() } else { self.report(nil) }
        }
    }

    private func restart(onlyIfStopped: Bool = false) {
        audioQueue.asyncAfter(deadline: .now() + 0.3) {
            guard self.wish.isOn, !(onlyIfStopped && self.engine?.isRunning == true) else { return }
            self.stop()
            self.start()
        }
    }

    private func start() {
        AVAudioApplication.requestRecordPermission { [weak self] allowed in
            self?.audioQueue.async {
                guard let self, self.wish.isOn, self.engine == nil else { return }
                guard allowed else {
                    return self.report("Microphone access is off. Turn it on in Settings > Apps > USB Webcam.")
                }
                do {
                    try self.startEngine()
                    self.report(nil)
                } catch {
                    self.engine = nil
                    #if targetEnvironment(simulator)
                    print("No microphone here, sending a tone: \(error)")
                    self.startTone()
                    #else
                    self.report("The microphone didn't start: \(error.localizedDescription)")
                    #endif
                }
            }
        }
    }

    private func stop() {
        #if targetEnvironment(simulator)
        tone?.cancel()
        tone = nil
        #endif
        guard let engine else { return }
        engine.stop()
        self.engine = nil
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func startEngine() throws {
        try prepareSession()

        let engine = AVAudioEngine()
        let input = engine.inputNode
        if wish.clearVoice {
            // Apple's own processing for calls: takes out noise and echo, and evens out the volume.
            try input.setVoiceProcessingEnabled(true)
            _ = engine.mainMixerNode // It works on both directions, so it also wants (silent) output.
        }
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0, format.commonFormat == .pcmFormatFloat32 else {
            throw Failure(errorDescription: "no microphone was found.")
        }
        let rate = format.sampleRate
        let sink = AVAudioSinkNode { [weak self] time, count, buffers in
            self?.hear(buffers, count: Int(count), hostTime: time.pointee.mHostTime, rate: rate)
            return noErr
        }
        engine.attach(sink)
        engine.connect(input, to: sink, format: format)
        engine.prepare()
        try engine.start()
        self.engine = engine
    }

    private func prepareSession() throws {
        let session = AVAudioSession.sharedInstance()
        // "Speaker" makes iOS listen for a voice in the room instead of one right at the phone.
        try session.setCategory(
            .playAndRecord, mode: wish.clearVoice ? .default : .videoRecording, options: [.mixWithOthers, .defaultToSpeaker]
        )
        try? session.setPreferredSampleRate(48_000)
        try? session.setPreferredIOBufferDuration(0.01)
        try session.setActive(true)
        // The camera on the back looks at you, so the microphone next to it hears you best.
        if let phone = session.availableInputs?.first(where: { $0.portType == .builtInMic }) {
            try? session.setPreferredInput(phone)
            if let back = phone.dataSources?.first(where: { $0.orientation == .back }) {
                try? phone.setPreferredDataSource(back)
            }
        }
    }

    /// Runs on the audio thread. The first channel is the finished voice, others are extras.
    private func hear(_ buffers: UnsafePointer<AudioBufferList>, count: Int, hostTime: UInt64, rate: Double) {
        let first = buffers.pointee.mBuffers
        guard let raw = first.mData, count > 0 else { return }
        let step = max(Int(first.mNumberChannels), 1)
        let samples = raw.assumingMemoryBound(to: Float.self)
        var sound = Data(count: count * 2)
        sound.withUnsafeMutableBytes { bytes in
            let output = bytes.bindMemory(to: Int16.self)
            for index in 0..<count {
                output[index] = Int16(max(-1, min(1, samples[index * step])) * 32767).littleEndian
            }
        }
        let heardAt = PhoneClock.microseconds(CMClockMakeHostTimeFromSystemUnits(hostTime))
        queue.async { self.onSound?(sound, rate, heardAt) }
    }

    private func report(_ problem: String?) {
        queue.async { self.onProblem?(problem) }
    }

    private struct Failure: LocalizedError {
        let errorDescription: String?
    }

    #if targetEnvironment(simulator)
    /// For the automatic test on Macs without a microphone.
    private func startTone() {
        let timer = DispatchSource.makeTimerSource(flags: .strict, queue: audioQueue)
        var position = 0
        timer.schedule(deadline: .now(), repeating: 0.01, leeway: .nanoseconds(0))
        timer.setEventHandler { [weak self] in
            var sound = Data(capacity: 960)
            for index in position..<position + 480 {
                sound.append(littleEndian: Int16(8000 * sin(2 * .pi * 440 * Double(index) / 48_000)))
            }
            position += 480
            let heardAt = PhoneClock.now
            self?.queue.async { self?.onSound?(sound, 48_000, heardAt) }
        }
        tone = timer
        timer.resume()
    }
    #endif
}
