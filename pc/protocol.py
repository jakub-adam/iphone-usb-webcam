"""The messages that the iPhone app and the PC app send each other.

Every message starts with an 8-byte header: payload length (uint32), type (uint8) and
three unused bytes. All numbers are little-endian. Times are microseconds.
The Swift side is in ios/UsbWebcam/StreamProtocol.swift. Keep both in step.
"""

import json
import struct
from dataclasses import dataclass

APP_PORT = 5960
VERSION = 2

# iPhone -> PC
HELLO = 1
VIDEO = 2
PONG = 3
STATUS = 4
SETTINGS = 5  # what the phone is set to, sent on connect and after every change
AUDIO = 6
# PC -> iPhone
PING = 16
ACK = 17
CHANGE = 18  # the settings to change, with the same names as in SETTINGS
FOCUS = 19  # a point of the picture as x and y from 0 to 1, or nothing for automatic

HEADER = struct.Struct("<IB3x")
VIDEO_HEADER = struct.Struct("<IBB2xqq")  # number, keyframe, codec, capture time, send time
CODECS = ("h264", "hevc")
AUDIO_HEADER = struct.Struct("<Iq")  # samples per second, when the first was heard; then 16-bit mono sound
PONG_BODY = struct.Struct("<qq")  # PC time from the ping, phone time
PING_BODY = struct.Struct("<q")  # PC time
ACK_BODY = struct.Struct("<I")  # frame number

MAX_PAYLOAD = 16 * 1024 * 1024


class ProtocolError(Exception):
    pass


@dataclass(frozen=True)
class VideoFrame:
    number: int
    is_keyframe: bool
    captured_at: int  # phone clock
    sent_at: int  # phone clock
    data: bytes  # Annex B
    codec: str = "h264"


def pack(kind: int, payload: bytes) -> bytes:
    return HEADER.pack(len(payload), kind) + payload


def pack_ping(pc_time: int) -> bytes:
    return pack(PING, PING_BODY.pack(pc_time))


def pack_ack(number: int) -> bytes:
    return pack(ACK, ACK_BODY.pack(number))


def pack_video(frame: VideoFrame) -> bytes:
    codec = CODECS.index(frame.codec)
    head = VIDEO_HEADER.pack(frame.number, frame.is_keyframe, codec, frame.captured_at, frame.sent_at)
    return pack(VIDEO, head + frame.data)


def pack_audio(rate: int, heard_at: int, sound: bytes) -> bytes:
    return pack(AUDIO, AUDIO_HEADER.pack(rate, heard_at) + sound)


def pack_json(kind: int, message: dict) -> bytes:
    return pack(kind, json.dumps(message).encode())


def unpack_video(payload: bytes) -> VideoFrame:
    number, is_keyframe, codec, captured_at, sent_at = VIDEO_HEADER.unpack_from(payload)
    if codec >= len(CODECS):
        raise ProtocolError("The iPhone app sends a kind of video this PC app doesn't know.")
    return VideoFrame(number, bool(is_keyframe), captured_at, sent_at, payload[VIDEO_HEADER.size :], CODECS[codec])


def unpack_audio(payload: bytes) -> tuple[int, int, bytes]:
    rate, heard_at = AUDIO_HEADER.unpack_from(payload)
    if not 8_000 <= rate <= 192_000:
        raise ProtocolError(f"The iPhone's sound has an impossible speed ({rate}).")
    return rate, heard_at, payload[AUDIO_HEADER.size :]


def read_message(stream) -> tuple[int, bytes] | None:
    """Reads one message from a buffered stream. None means the other side hung up."""
    header = stream.read(HEADER.size)
    if len(header) < HEADER.size:
        return None
    length, kind = HEADER.unpack(header)
    if length > MAX_PAYLOAD:
        raise ProtocolError(f"Message is too long ({length} bytes).")
    payload = stream.read(length)
    return (kind, payload) if len(payload) == length else None
