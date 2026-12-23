import CoreMedia
import Foundation
import VideoToolbox

struct EncodedFrame {
    /// H.264 or HEVC in Annex B form. Keyframes carry the parameter sets that a decoder needs to start.
    let data: Data
    let isHEVC: Bool
    let isKeyframe: Bool
    let capturedAt: Int64
}

/// Compresses pictures to H.264, or to HEVC for 4K, on the phone's video chip.
final class VideoEncoder {
    struct Failure: LocalizedError {
        let step: String
        let code: OSStatus
        var errorDescription: String? { "Video encoder: \(step) failed (\(code))" }
    }

    let width: Int32
    let height: Int32
    private let isHEVC: Bool
    private let session: VTCompressionSession

    init(width: Int32, height: Int32, fps: Int, bitrate: Int) throws {
        let isHEVC = VideoFormat.usesHEVC(width: width, height: height)
        var created: VTCompressionSession?
        let status = VTCompressionSessionCreate(
            allocator: nil, width: width, height: height,
            codecType: isHEVC ? kCMVideoCodecType_HEVC : kCMVideoCodecType_H264,
            encoderSpecification: nil, imageBufferAttributes: nil, compressedDataAllocator: nil,
            outputCallback: nil, refcon: nil, compressionSessionOut: &created
        )
        guard status == noErr, let created else { throw Failure(step: "start", code: status) }
        session = created
        self.width = width
        self.height = height
        self.isHEVC = isHEVC

        // Without these there would be extra delay or no way to start decoding.
        try set(kVTCompressionPropertyKey_RealTime, kCFBooleanTrue)
        try set(kVTCompressionPropertyKey_AllowFrameReordering, kCFBooleanFalse)
        try set(
            kVTCompressionPropertyKey_ProfileLevel,
            isHEVC ? kVTProfileLevel_HEVC_Main_AutoLevel : kVTProfileLevel_H264_High_AutoLevel
        )
        try set(kVTCompressionPropertyKey_AverageBitRate, bitrate as CFNumber)
        try set(kVTCompressionPropertyKey_MaxKeyFrameInterval, fps as CFNumber)
        try set(kVTCompressionPropertyKey_MaxKeyFrameIntervalDuration, 1 as CFNumber)

        // These help, but not every encoder has them.
        // The encoder may hold on to one picture at most before it gives out the result.
        try? set(kVTCompressionPropertyKey_MaxFrameDelayCount, 1 as CFNumber)
        try? set(kVTCompressionPropertyKey_ExpectedFrameRate, fps as CFNumber)
        try? set(kVTCompressionPropertyKey_PrioritizeEncodingSpeedOverQuality, kCFBooleanTrue)
        // At most 1.5 times the bitrate in any one second.
        try? set(kVTCompressionPropertyKey_DataRateLimits, [bitrate * 3 / 16, 1] as CFArray)
        try? set(kVTCompressionPropertyKey_ColorPrimaries, kCMFormatDescriptionColorPrimaries_ITU_R_709_2)
        try? set(kVTCompressionPropertyKey_TransferFunction, kCMFormatDescriptionTransferFunction_ITU_R_709_2)
        try? set(kVTCompressionPropertyKey_YCbCrMatrix, kCMFormatDescriptionYCbCrMatrix_ITU_R_709_2)

        VTCompressionSessionPrepareToEncodeFrames(session)
    }

    deinit {
        VTCompressionSessionInvalidate(session)
    }

    /// Calls `completion` on one of the encoder's own threads.
    func encode(
        _ picture: CVPixelBuffer, at time: CMTime, capturedAt: Int64,
        completion: @escaping (Result<EncodedFrame, Failure>) -> Void
    ) {
        let status = VTCompressionSessionEncodeFrame(
            session, imageBuffer: picture, presentationTimeStamp: time, duration: .invalid,
            frameProperties: nil, infoFlagsOut: nil
        ) { [isHEVC] status, _, sample in
            guard status == noErr, let sample else {
                return completion(.failure(Failure(step: "compress", code: status)))
            }
            guard let frame = Self.annexB(sample, isHEVC: isHEVC, capturedAt: capturedAt) else {
                return completion(.failure(Failure(step: "read result", code: 0)))
            }
            completion(.success(frame))
        }
        if status != noErr { completion(.failure(Failure(step: "take picture", code: status))) }
    }

    private func set(_ key: CFString, _ value: CFTypeRef?) throws {
        let status = VTSessionSetProperty(session, key: key, value: value)
        guard status == noErr else { throw Failure(step: key as String, code: status) }
    }

    /// The encoder puts a 4-byte length before each part. Decoders on the PC want a start
    /// code there instead, and the parameter sets in the stream.
    private static func annexB(_ sample: CMSampleBuffer, isHEVC: Bool, capturedAt: Int64) -> EncodedFrame? {
        guard let block = CMSampleBufferGetDataBuffer(sample) else { return nil }
        let startCode: [UInt8] = [0, 0, 0, 1]
        let length = CMBlockBufferGetDataLength(block)

        let attachments = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false) as? [[CFString: Any]]
        let isKeyframe = !(attachments?.first?[kCMSampleAttachmentKey_NotSync] as? Bool ?? false)

        var data = Data(capacity: length + 256)
        if isKeyframe, let format = CMSampleBufferGetFormatDescription(sample) {
            let parameterSet = isHEVC
                ? CMVideoFormatDescriptionGetHEVCParameterSetAtIndex : CMVideoFormatDescriptionGetH264ParameterSetAtIndex
            var count = 0
            _ = parameterSet(format, 0, nil, nil, &count, nil)
            for index in 0..<count {
                var pointer: UnsafePointer<UInt8>?
                var size = 0
                let status = parameterSet(format, index, &pointer, &size, nil, nil)
                guard status == noErr, let pointer else { return nil }
                data.append(contentsOf: startCode)
                data.append(pointer, count: size)
            }
        }

        let start = data.count
        data.count += length
        let isValid = data.withUnsafeMutableBytes { buffer -> Bool in
            guard let base = buffer.baseAddress,
                  CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: length, destination: base + start) == noErr
            else { return false }
            var offset = start
            while offset + 4 <= buffer.count {
                let size = Int(UInt32(bigEndian: buffer.loadUnaligned(fromByteOffset: offset, as: UInt32.self)))
                guard size > 0, offset + 4 + size <= buffer.count else { return false }
                for index in 0..<4 { buffer[offset + index] = startCode[index] }
                offset += 4 + size
            }
            return offset == buffer.count
        }
        return isValid ? EncodedFrame(data: data, isHEVC: isHEVC, isKeyframe: isKeyframe, capturedAt: capturedAt) : nil
    }
}
