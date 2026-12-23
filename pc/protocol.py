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
SETTINGS = 5  # what the camera is set to, sent on connect and after every change
# PC -> iPhone
PING = 16
ACK = 17
CHANGE = 18  # the settings to change, with the same names as in SETTINGS

HEADER = struct.Struct("<IB3x")
VIDEO_HEADER = struct.Struct("<IB3xqq")  # number, keyframe, capture time, send time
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
    data: bytes  # H.264, Annex B


def pack(kind: int, payload: bytes) -> bytes:
    return HEADER.pack(len(payload), kind) + payload


def pack_ping(pc_time: int) -> bytes:
    return pack(PING, PING_BODY.pack(pc_time))


def pack_ack(number: int) -> bytes:
    return pack(ACK, ACK_BODY.pack(number))


def pack_video(frame: VideoFrame) -> bytes:
    head = VIDEO_HEADER.pack(frame.number, frame.is_keyframe, frame.captured_at, frame.sent_at)
    return pack(VIDEO, head + frame.data)


def pack_json(kind: int, message: dict) -> bytes:
    return pack(kind, json.dumps(message).encode())


def unpack_video(payload: bytes) -> VideoFrame:
    number, is_keyframe, captured_at, sent_at = VIDEO_HEADER.unpack_from(payload)
    return VideoFrame(number, bool(is_keyframe), captured_at, sent_at, payload[VIDEO_HEADER.size :])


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
