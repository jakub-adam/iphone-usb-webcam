import CoreMedia
import Foundation

/// The messages between the iPhone app and the PC app.
///
/// Every message starts with an 8-byte header: payload length (UInt32), type (UInt8) and
/// three unused bytes. All numbers are little-endian. Times are microseconds.
/// The PC side is in pc/protocol.py. Keep both in step.
enum StreamProtocol {
    static let port: UInt16 = 5960
    static let version = 2
    static let headerSize = 8
    /// The PC only sends tiny messages, so anything longer is a mistake.
    static let maxIncomingPayload = 1024

    enum Kind: UInt8 {
        case hello = 1, video = 2, pong = 3, status = 4, settings = 5, audio = 6
        case ping = 16, ack = 17, change = 18, focus = 19
    }

    static func message(_ kind: Kind, _ payload: Data) -> Data {
        var data = Data(capacity: headerSize + payload.count)
        data.append(littleEndian: UInt32(payload.count))
        data.append(contentsOf: [kind.rawValue, 0, 0, 0])
        data.append(payload)
        return data
    }

    static func video(number: UInt32, frame: EncodedFrame, sentAt: Int64) -> Data {
        let videoHeaderSize = 24
        var data = Data(capacity: headerSize + videoHeaderSize + frame.data.count)
        data.append(littleEndian: UInt32(videoHeaderSize + frame.data.count))
        data.append(contentsOf: [Kind.video.rawValue, 0, 0, 0])
        data.append(littleEndian: number)
        data.append(contentsOf: [frame.isKeyframe ? 1 : 0, frame.isHEVC ? 1 : 0, 0, 0])
        data.append(littleEndian: frame.capturedAt)
        data.append(littleEndian: sentAt)
        data.append(frame.data)
        return data
    }

    static func audio(_ sound: Data, rate: Double, heardAt: Int64) -> Data {
        var payload = Data(capacity: 12 + sound.count)
        payload.append(littleEndian: UInt32(rate))
        payload.append(littleEndian: heardAt)
        payload.append(sound)
        return message(.audio, payload)
    }

    static func pong(pcTime: Data) -> Data {
        var payload = pcTime
        payload.append(littleEndian: PhoneClock.now)
        return message(.pong, payload)
    }
}

/// The phone's own clock, which camera timestamps are converted to.
enum PhoneClock {
    static var now: Int64 { microseconds(CMClockGetTime(CMClockGetHostTimeClock())) }

    static func microseconds(_ time: CMTime) -> Int64 {
        CMTimeConvertScale(time, timescale: 1_000_000, method: .default).value
    }
}

extension Data {
    mutating func append<T: FixedWidthInteger>(littleEndian value: T) {
        Swift.withUnsafeBytes(of: value.littleEndian) { append(contentsOf: $0) }
    }

    /// Reads a number that may sit at any address.
    func littleEndianInteger<T: FixedWidthInteger>(at offset: Int, as type: T.Type = T.self) -> T {
        withUnsafeBytes { T(littleEndian: $0.loadUnaligned(fromByteOffset: offset, as: T.self)) }
    }
}
