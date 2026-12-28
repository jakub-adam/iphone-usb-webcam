"""Pretends to be the iPhone app: sends a test video at 60 fps, with the same messages.

Run directly, it also starts the fake USB service, so the PC app can be tried without
an iPhone.
"""

import argparse
import json
import socket
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))

import protocol
from fake_usbmux import FakeUsbmux

CLOCK_AHEAD = 123_456_789  # The phone's clock is never the same as the PC's.
MAX_WAITING = 6


def phone_time() -> int:
    return time.perf_counter_ns() // 1000 + CLOCK_AHEAD


def make_video(seconds=2, width=1920, height=1080, megabits=20, encoder="libx264") -> list[tuple[bytes, bool, str]]:
    """Moving colours with some noise. Gives each frame's data, whether it's a keyframe, and the codec."""
    codec = av.CodecContext.create(encoder, "w")
    codec.width, codec.height, codec.pix_fmt = width, height, "yuv420p"
    codec.time_base, codec.framerate = Fraction(1, 60), Fraction(60)
    codec.bit_rate = megabits * 1_000_000
    codec.gop_size, codec.max_b_frames = 60, 0
    if encoder == "hevc_nvenc":
        codec.options = {"preset": "p1", "tune": "ull", "zerolatency": "1"}
    else:
        codec.options = {"preset": "ultrafast", "tune": "zerolatency"}
    if encoder == "libx265":
        codec.options |= {"x265-params": "log-level=none:repeat-headers=1"}
    noise = np.random.default_rng(1).integers(0, 24, (height, width), np.uint8)
    video = []
    for index in range(seconds * 60):
        picture = np.empty((height * 3 // 2, width), np.uint8)
        picture[:height] = 60 + np.roll(noise, index * 37, axis=1)
        top = index * 8 % (height - 40)
        picture[top : top + 40] = 220
        picture[height : height * 5 // 4] = 90 + index % 60
        picture[height * 5 // 4 :] = 150 - index % 60
        frame = av.VideoFrame.from_ndarray(picture, format="yuv420p")
        frame.pts = index
        video += codec.encode(frame)
    video += codec.encode(None)
    return [(bytes(packet), packet.is_keyframe, "h264" if encoder == "libx264" else "hevc") for packet in video]


class FakePhone:
    def __init__(self, frames, port=0, fps=60, drop=(), frames_720p=None, frames_4k=None):
        self.videos = {"1080p": frames, "720p": frames_720p or frames, "4k": frames_4k or frames}
        self.focus: list[dict] = []
        self.settings = {
            "lens": "wide", "resolution": "1080p", "stabilise": False, "portrait": False,
            "flip": False, "mirror": False, "brightness": 0, "microphone": False, "clearVoice": True,
        }  # fmt: skip
        self.fps = fps
        self.drop = set(drop)
        self.skipped = 0
        self.most_waiting = 0
        self.server = socket.create_server(("127.0.0.1", port))
        self.port = self.server.getsockname()[1]

    def start(self):
        threading.Thread(target=self.serve, daemon=True).start()
        return self

    def serve(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            self.client = client
            with client:
                try:
                    self._stream(client)
                except OSError:
                    pass

    def close(self):
        self.server.close()

    def hang_up(self):
        self.client.shutdown(socket.SHUT_RDWR)

    def _stream(self, client):
        client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        lock = threading.Lock()
        waiting = set()
        gone = threading.Event()

        def listen():
            stream = client.makefile("rb")
            try:
                while message := protocol.read_message(stream):
                    kind, payload = message
                    if kind == protocol.PING:
                        pong = protocol.PONG_BODY.pack(*protocol.PING_BODY.unpack(payload), phone_time())
                        with lock:
                            client.sendall(protocol.pack(protocol.PONG, pong))
                    elif kind == protocol.ACK:
                        waiting.discard(protocol.ACK_BODY.unpack(payload)[0])
                    elif kind == protocol.FOCUS:
                        self.focus.append(json.loads(payload))
                    elif kind == protocol.CHANGE:
                        self.settings |= json.loads(payload)
                        with lock:
                            client.sendall(protocol.pack_json(protocol.SETTINGS, self.settings))
            except OSError:
                pass
            gone.set()

        with lock:
            client.sendall(protocol.pack_json(protocol.HELLO, {"version": protocol.VERSION}))
            client.sendall(protocol.pack_json(protocol.SETTINGS, self.settings))
        threading.Thread(target=listen, daemon=True).start()

        number = source = position = 0
        frames = None
        start = time.perf_counter()
        next_status = 0.0
        while not gone.is_set():
            wait = start + source / self.fps - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            if time.monotonic() >= next_status:
                next_status = time.monotonic() + 1
                status = {"heat": "nominal", "battery": 84, "skipped": self.skipped}
                with lock:
                    client.sendall(protocol.pack_json(protocol.STATUS, status))

            if self.settings["microphone"]:
                # A tone, in pieces as long as a frame.
                count = 48_000 // self.fps
                places = np.arange(source * count, (source + 1) * count)
                tone = (8000 * np.sin(2 * np.pi * 440 / 48_000 * places)).astype("<i2").tobytes()
                with lock:
                    client.sendall(protocol.pack_audio(48_000, phone_time() - 1_000_000 // self.fps, tone))

            source += 1
            if frames is not self.videos[self.settings["resolution"]]:
                # Like a new encoder on the phone: another size, starting with a keyframe.
                frames = self.videos[self.settings["resolution"]]
                position = 0
            data, is_keyframe, codec = frames[position % len(frames)]
            position += 1
            self.most_waiting = max(self.most_waiting, len(waiting))
            if len(waiting) >= MAX_WAITING:
                self.skipped += 1
                continue
            captured = phone_time()
            if number not in self.drop:
                waiting.add(number)
                frame = protocol.VideoFrame(number, is_keyframe, captured, phone_time(), data, codec)
                with lock:
                    client.sendall(protocol.pack_video(frame))
            number += 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--usb-port", type=int, default=27099)
    parser.add_argument("--4k", dest="big", action="store_true", help="also offer 4K (needs an NVIDIA card)")
    args = parser.parse_args()
    small = make_video(width=1280, height=720, megabits=12)
    big = make_video(width=3840, height=2160, megabits=40, encoder="hevc_nvenc") if args.big else None
    phone = FakePhone(make_video(), protocol.APP_PORT, frames_720p=small, frames_4k=big)
    fake = FakeUsbmux(port=args.usb_port).start()
    print(f"Fake phone ready. Set USBMUXD_SOCKET_ADDRESS={fake.address}", flush=True)
    phone.serve()
