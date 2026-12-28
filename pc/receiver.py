"""Connects to the iPhone, decodes its video and measures how well it runs.

One background thread does all of it: read a frame, decode it, hand over the newest
picture, tell the phone it's done. The phone pauses when too many frames are waiting for
that answer, so a slow PC loses frames instead of building up delay.
"""

import collections
import json
import socket
import threading
import time
from dataclasses import dataclass, field

import av
from av.codec.hwaccel import HWAccel

import protocol
import usbmux
from filters import FilterStage
from microphone import Microphone
from virtual_camera import VirtualCamera

HELP = {
    usbmux.ServiceNotRunning: "Install iTunes from the Microsoft Store. If you have it already, open it.",
    usbmux.NoPhone: "Plug the iPhone in, unlock it and tap Trust.",
    usbmux.AppNotOpen: "Open USB Webcam on the iPhone.",
}
SILENCE_LIMIT = 4  # seconds without any message before reconnecting
PING_EVERY = 0.5
SERVICE_START_TIME = 40  # seconds that Apple's USB program may need until it answers
SERVICE_RETRY = 60  # seconds until the next try to start it
LATE = 15_000  # microseconds behind the usual that a slow filter may cause before a picture is left out
WINDOW = 1.0  # seconds that fps, bitrate and delay are averaged over


def now_us() -> int:
    return time.perf_counter_ns() // 1000


class PhoneClock:
    """Works out how far the phone's clock is from the PC's, from ping round trips."""

    def __init__(self):
        self._samples = collections.deque(maxlen=20)

    def add(self, sent: int, phone_time: int, received: int):
        round_trip = received - sent
        self._samples.append((round_trip, phone_time - (sent + received) // 2))

    @property
    def is_ready(self) -> bool:
        return bool(self._samples)

    def to_pc(self, phone_time: int) -> int:
        # The fastest round trip has the least room for error.
        return phone_time - min(self._samples)[1]


@dataclass
class Picture:
    """One decoded frame, in the PC's memory as NV12."""

    frame: av.VideoFrame
    number: int
    captured_at: int | None  # PC clock


@dataclass
class Stats:
    fps: float = 0
    megabits: float = 0
    delay_ms: float | None = None
    encode_ms: float | None = None
    received: int = 0
    lost: int = 0
    decoder: str = ""
    phone: dict = field(default_factory=dict)

    @property
    def lost_percent(self) -> float:
        total = self.received + self.lost
        return 100 * self.lost / total if total else 0


class Decoder:
    """H.264 or HEVC to NV12, on the graphics card if possible."""

    # NVIDIA's own way in needs far less processor time, but Direct3D works on every card.
    GPU_WAYS = ("cuda", "d3d11va")

    def __init__(self, use_gpu: bool = True, codec: str = "h264"):
        self._codec = None
        for way in self.GPU_WAYS if use_gpu else ():
            try:
                accel = HWAccel(device_type=way, allow_software_fallback=True)
                self._codec = av.CodecContext.create(codec, "r", hwaccel=accel)
                break
            except (av.FFmpegError, RuntimeError, ValueError, NotImplementedError):
                continue
        if self._codec is None:
            self._codec = av.CodecContext.create(codec, "r")
            self._codec.thread_type = "SLICE"
        # Give each picture out at once instead of waiting for later frames.
        self._codec.flags |= av.codec.context.Flags.low_delay

    @property
    def name(self) -> str:
        return "graphics card" if self._codec.is_hwaccel else "processor"

    def restart(self):
        """Forgets the last stream, ready for a new one."""
        self._codec.flush_buffers()

    def decode(self, data: bytes) -> list[av.VideoFrame]:
        frames = self._codec.decode(av.Packet(data))
        # The processor gives the same picture in another layout.
        return [frame if frame.format.name == "nv12" else frame.reformat(format="nv12") for frame in frames]


class Receiver:
    def __init__(self, use_gpu: bool = True):
        self.use_gpu = use_gpu
        self.message = "Looking for the iPhone"
        self.is_connected = False
        self._lock = threading.Lock()
        self._picture: Picture | None = None
        self._stats = Stats()
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self.settings: dict | None = None  # what the phone says it is set to
        self.camera = VirtualCamera()
        self.filters = FilterStage()
        self.microphone = Microphone(now_us)
        self._next_service_start = 0.0
        self._service_ready_by = 0.0
        self._thread = threading.Thread(target=self._run, name="receiver", daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        sock = self._sock
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=3)
        self.microphone.stop()

    def take_picture(self) -> Picture | None:
        """The newest picture, once. Older ones that nobody took are gone."""
        with self._lock:
            picture, self._picture = self._picture, None
            return picture

    def change(self, **settings):
        """Asks the phone to change settings. Its answer ends up in `settings`."""
        self._ask(protocol.CHANGE, settings)

    def focus(self, x: float | None = None, y: float | None = None):
        """Focuses on a point of the picture, counted from the top left. Without one: automatic."""
        self._ask(protocol.FOCUS, {} if x is None else {"x": x, "y": y})

    def _ask(self, kind: int, message: dict):
        sock = self._sock
        if sock and self.is_connected:
            try:
                self._send(sock, protocol.pack_json(kind, message))
            except OSError:
                pass  # The receiver thread notices the lost connection by itself.

    def _send(self, sock: socket.socket, message: bytes):
        with self._send_lock:
            sock.sendall(message)

    @property
    def stats(self) -> Stats:
        with self._lock:
            return self._stats

    def _run(self):
        # Made before the phone connects, because the graphics card needs a moment to start.
        self._decoders = {"h264": Decoder(self.use_gpu)}
        while not self._stop.is_set():
            try:
                sock = usbmux.connect(protocol.APP_PORT)
            except usbmux.UsbError as error:
                if self._is_service_starting(error) and not isinstance(error, usbmux.AppNotOpen):
                    self.message = "Starting Apple's USB service. This takes up to half a minute."
                    self._stop.wait(1)
                    continue
                self.message = f"{error} {HELP.get(type(error), 'Trying again.')}"
                self._stop.wait(1)
                continue
            self._sock = sock
            try:
                with sock:
                    self._receive(sock)
                self.message = "The connection ended. Trying again."
            except (OSError, protocol.ProtocolError, ValueError) as error:
                self.message = f"The connection broke ({error}). Trying again."
            finally:
                self._sock = None
                self.is_connected = False
                self.settings = None
                with self._lock:
                    self._picture = None
                    self._stats = Stats()
            self._stop.wait(0.5)

    def _is_service_starting(self, error: usbmux.UsbError) -> bool:
        """Starts Apple's USB program if nothing else did. True while it's worth waiting for it."""
        now = time.monotonic()
        if isinstance(error, usbmux.ServiceNotRunning) and now >= self._next_service_start:
            self._next_service_start = now + SERVICE_RETRY
            if usbmux.start_service():
                self._service_ready_by = time.monotonic() + SERVICE_START_TIME
        return time.monotonic() < self._service_ready_by

    def _receive(self, sock: socket.socket):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(SILENCE_LIMIT)
        stream = sock.makefile("rb", buffering=1 << 18)

        for decoder in self._decoders.values():
            decoder.restart()
        codec = "h264"
        clock = PhoneClock()
        recent = collections.deque()  # (time, bytes, delay, encode time)
        phone: dict = {}
        received = lost = 0
        expected = None
        skipped_at_start = None
        waiting_for_keyframe = True
        ages = collections.deque(maxlen=60)  # of the last pictures when they were decoded
        left_out = False
        next_ping = 0.0

        while not self._stop.is_set():
            if time.monotonic() >= next_ping:
                self._send(sock, protocol.pack_ping(now_us()))
                next_ping = time.monotonic() + PING_EVERY

            if self.settings and (lens := self.camera.requested_lens()) and lens != self.settings.get("lens"):
                self.change(lens=lens)

            message = protocol.read_message(stream)
            if message is None:
                return
            kind, payload = message

            if kind == protocol.HELLO:
                hello = json.loads(payload)
                if hello.get("version") != protocol.VERSION:
                    raise protocol.ProtocolError("the iPhone app and the PC app are different versions")
                self.is_connected = True
                self.message = "Connected"

            elif kind == protocol.PONG:
                sent, phone_time = protocol.PONG_BODY.unpack(payload)
                clock.add(sent, phone_time, now_us())

            elif kind == protocol.AUDIO:
                rate, heard_at, sound = protocol.unpack_audio(payload)
                self.microphone.hear(sound, rate, clock.to_pc(heard_at) if clock.is_ready else None)

            elif kind == protocol.SETTINGS:
                self.settings = json.loads(payload)

            elif kind == protocol.STATUS:
                phone = json.loads(payload)
                if skipped_at_start is None:
                    skipped_at_start = phone.get("skipped", 0)
                if not received:
                    # No video yet, but the window can already show what the phone reports.
                    with self._lock:
                        self._stats = Stats(decoder=self._decoders[codec].name, phone=phone)

            elif kind == protocol.VIDEO:
                frame = protocol.unpack_video(payload)
                if expected is not None and frame.number > expected:
                    lost += frame.number - expected
                    waiting_for_keyframe = True
                expected = frame.number + 1
                if frame.codec != codec:
                    codec = frame.codec
                    waiting_for_keyframe = True
                    if codec in self._decoders:
                        self._decoders[codec].restart()
                    else:
                        self._decoders[codec] = Decoder(self.use_gpu, codec)
                decoder = self._decoders[codec]
                received += 1
                waiting_for_keyframe = waiting_for_keyframe and not frame.is_keyframe

                pictures = []
                if not waiting_for_keyframe:
                    try:
                        pictures = decoder.decode(frame.data)
                    except av.FFmpegError:
                        waiting_for_keyframe = True
                captured_at = clock.to_pc(frame.captured_at) if clock.is_ready else None
                if pictures and captured_at is not None:
                    # Every picture has to be decoded, but not filtered and shown. When a filter is too
                    # slow, this leaves out up to every second one instead of letting the delay grow.
                    ages.append(now_us() - captured_at)
                    left_out = self.filters.chosen is not None and not left_out and ages[-1] > min(ages) + LATE
                    if left_out:
                        lost += 1
                        pictures = []
                if pictures:
                    self.filters.apply(pictures[-1])
                    self.camera.show(pictures[-1])
                self._send(sock, protocol.pack_ack(frame.number))

                done = now_us()
                delay = done - captured_at if captured_at is not None and pictures else None
                recent.append((done, len(frame.data), delay, frame.sent_at - frame.captured_at))
                while recent[0][0] < done - WINDOW * 1_000_000:
                    recent.popleft()

                skipped = phone.get("skipped", 0) - (skipped_at_start or 0)
                stats = self._summarise(recent, received, lost + skipped, decoder.name, phone)
                with self._lock:
                    self._stats = stats
                    if pictures:
                        self._picture = Picture(pictures[-1], frame.number, captured_at)

    @staticmethod
    def _summarise(recent, received, lost, decoder, phone) -> Stats:
        span = (recent[-1][0] - recent[0][0]) / 1_000_000
        delays = [item[2] for item in recent if item[2] is not None]
        return Stats(
            fps=(len(recent) - 1) / span if span > 0 else 0,
            megabits=sum(item[1] for item in recent) * 8 / 1_000_000 / span if span > 0 else 0,
            delay_ms=sum(delays) / len(delays) / 1000 if delays else None,
            encode_ms=sum(item[3] for item in recent) / len(recent) / 1000,
            received=received,
            lost=lost,
            decoder=decoder,
            phone=phone,
        )
