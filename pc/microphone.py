"""Turns the iPhone's sound into a microphone for Windows.

Windows has no way to add a microphone without a driver, so this plays into VB-CABLE: what
goes into "CABLE Input" comes out of the microphone "CABLE Output" in OBS, Discord and so on.
It never plays anywhere else, because on speakers you would hear yourself.
"""

import collections
import ctypes
import sys
import threading
import time

import numpy as np

CABLE = "CABLE Input (VB-Audio"
CABLE_PAGE = "https://vb-audio.com/Cable/"
RATE = 48_000  # of what goes to Windows


class SoundBuffer:
    """Evens out sound that arrives unevenly, with as little delay as that allows.

    The phone and the PC never agree on how long a second is, so this plays a tiny bit faster
    or slower. It aims to have just MARGIN left at the worst moment of the last seconds.
    After every gap it waits a little longer, until that has proven to be more than needed.
    """

    SIZE = RATE * 2
    START = 0.025  # seconds to collect before playing
    LONGEST_START = 0.065
    LONGER = 0.010  # seconds more after a gap
    MARGIN = 0.005  # seconds that should be left at the worst moment
    TOO_MUCH = 0.040  # seconds above that, at which old sound is thrown away
    MOST_CHANGE = 0.005  # of the speed, which nobody can hear
    LOOK_EVERY = 1.0  # seconds
    LOOK_BACK = 10  # times that
    FADE = 96  # samples, so that a gap doesn't click

    def __init__(self, clock=time.perf_counter):
        self._clock = clock  # in seconds
        self._lock = threading.Lock()
        self._ring = np.zeros(self.SIZE, np.float32)
        self._rate = float(RATE)
        self.clear()

    def clear(self):
        with self._lock:
            self._written = 0
            self._position = 0.0  # what is played next, counted like _written
            self._playing = False
            self._fade_in = False
            self._piece = 0.0  # seconds that the newest piece of sound lasts
            self._arrived = 0.0
            self._ends = (0, None)  # samples written, and when the last of them was heard
            self._lowest = float("inf")
            self._looked = 0.0
            self._speed = 1.0
            self._lows = collections.deque(maxlen=self.LOOK_BACK)
            self._start = self.START
            self.gaps = 0
            self.level = 0.0

    def write(self, sound: np.ndarray, rate: float, ended_at: int | None):
        """Adds samples from -1 to 1. `ended_at` is when the last one was heard."""
        with self._lock:
            if rate != self._rate:
                self._rate = float(rate)
                self._playing = False
                self._position = float(self._written)
            sound = sound[-self.SIZE // 2 :]
            start = self._written % self.SIZE
            first = min(len(sound), self.SIZE - start)
            self._ring[start : start + first] = sound[:first]
            self._ring[: len(sound) - first] = sound[first:]
            self._written += len(sound)
            self._ends = (self._written, ended_at)
            self._piece = len(sound) / rate
            self._arrived = self._clock()
            self.level = max(self.level * 0.9, float(np.abs(sound).max(initial=0)))
            if self._written - self._position > self.SIZE // 2:
                # Nobody is playing. Keep only what would be played next.
                self._position = self._written - self._start * self._rate
                self._playing = False

    def heard_at(self) -> int | None:
        """When the sound that is played next was heard. None if unknown."""
        written, ended_at = self._ends
        if ended_at is None or not self._playing:
            return None
        return int(ended_at - (written - self._position) / self._rate * 1_000_000)

    def read(self, count: int) -> np.ndarray:
        with self._lock:
            output = np.zeros(count, np.float32)
            waiting = (self._written - self._position) / self._rate
            if not self._playing:
                if waiting < self._start:
                    return output
                self._position = max(self._position, self._written - (self._start + count / RATE) * self._rate)
                self._playing = self._fade_in = True
                self._lowest, self._looked, self._speed = float("inf"), 0.0, 1.0
                self._lows.clear()

            step = self._rate / RATE * self._speed
            places = self._position + step * np.arange(count)
            # Each new sample lies between four old ones, and the last of them must be there.
            ready = int(np.searchsorted(places, self._written - 2, side="left"))
            if ready:
                whole = np.floor(places[:ready]).astype(np.int64)
                output[:ready] = self._between(whole, (places[:ready] - whole).astype(np.float32))
            if self._fade_in:
                self._fade_in = False
                fade = min(self.FADE, ready)
                output[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
            if ready < count:
                fade = min(self.FADE, ready)
                output[ready - fade : ready] *= np.linspace(1, 0, fade, dtype=np.float32)
                self._position = max(self._position, float(self._written))
                self._playing = False
                self.gaps += 1
                self._start = min(self._start + self.LONGER, self.LONGEST_START)
                return output

            self._position += step * count
            self._steer(count)
            return output

    def _between(self, whole: np.ndarray, part: np.ndarray) -> np.ndarray:
        """A smooth curve through the samples around each place (Catmull-Rom)."""
        before, here, after, later = (self._ring[(whole + offset) % self.SIZE] for offset in (-1, 0, 1, 2))
        return here + 0.5 * part * (
            after - before
            + part * (2 * before - 5 * here + 4 * after - later + part * (3 * (here - after) + later - before))
        )

    def _steer(self, count: int):
        # The next piece may come right after it was needed, so what is left has to last until then.
        next_piece_in = max(0.0, self._arrived + self._piece - self._clock())
        left = (self._written - self._position) / self._rate - next_piece_in
        self._lowest = min(self._lowest, left)
        self._looked += count / RATE
        if self._looked >= self.LOOK_EVERY:
            extra = self._start - self.START  # Kept after a gap, until it has proven to be too much.
            self._lows.append(self._lowest)
            surplus = min(self._lows) - self.MARGIN
            if surplus > 0 and extra > 0:
                if len(self._lows) < self.LOOK_BACK:
                    surplus = 0.0
                else:
                    self._start = max(self.START, self._start - 0.001)
            if self._lowest - self.MARGIN - extra > self.TOO_MUCH:
                # For example after the PC was busy. Skip it instead of staying late.
                self._position += (self._lowest - self.MARGIN - extra) * self._rate
                self._lows.clear()
                self._fade_in = True
                surplus = 0.0
            wanted = surplus / (self.LOOK_EVERY * 2)
            self._speed = 1 + max(-self.MOST_CHANGE, min(self.MOST_CHANGE, wanted))
            self._lowest, self._looked = float("inf"), 0.0


def is_cable_there() -> bool:
    """Whether VB-CABLE is installed. Asks Windows directly, because PortAudio only looks once."""
    if sys.platform != "win32":
        return False

    class Caps(ctypes.Structure):
        _fields_ = [
            ("ids", ctypes.c_ushort * 2), ("version", ctypes.c_uint), ("name", ctypes.c_wchar * 32),
            ("formats", ctypes.c_uint), ("channels", ctypes.c_ushort), ("reserved", ctypes.c_ushort),
            ("support", ctypes.c_uint),
        ]  # fmt: skip

    winmm = ctypes.windll.winmm
    caps = Caps()
    return any(
        winmm.waveOutGetDevCapsW(ctypes.c_size_t(index), ctypes.byref(caps), ctypes.sizeof(caps)) == 0
        and caps.name.startswith(CABLE)
        for index in range(winmm.waveOutGetNumDevs())
    )


def open_cable(callback):
    """Starts playing into VB-CABLE. `callback(count)` gives the next samples."""
    import sounddevice  # looks for sound devices right here, so not before they are needed

    sounddevice._terminate()  # the only way to make it look again
    sounddevice._initialize()
    wasapi = next(api for api in sounddevice.query_hostapis() if api["name"] == "Windows WASAPI")
    names = {index: sounddevice.query_devices(index)["name"] for index in wasapi["devices"]}
    device = next(index for index, name in names.items() if name.startswith(CABLE))

    def fill(output, count, _time, _status):
        output[:] = callback(count)[:, None]

    stream = sounddevice.OutputStream(
        device=device, samplerate=RATE, channels=2, dtype="float32", latency="low", callback=fill,
        extra_settings=sounddevice.WasapiSettings(auto_convert=True),
    )  # fmt: skip
    stream.start()
    return stream


class Microphone:
    """Plays what the phone hears into VB-CABLE while there is something to play."""

    QUIET_TIME = 3  # seconds without sound before it lets go of the cable
    RETRY = 5  # seconds

    def __init__(self, now, open_output=open_cable, is_there=is_cable_there):
        self.buffer = SoundBuffer()
        self.problem: str | None = None
        self.is_installed = True
        self.delay_ms: float | None = None  # from the voice to the cable
        self._now = now
        self._open_output = open_output
        self._is_there = is_there
        self._last_sound = float("-inf")
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._latency = 0.0

    @property
    def is_live(self) -> bool:
        return time.monotonic() - self._last_sound < 0.5

    def hear(self, sound: bytes, rate: float, heard_at: int | None):
        """Takes 16-bit samples from the phone. `heard_at` is when the first was heard, on the PC's clock."""
        samples = np.frombuffer(sound, "<i2").astype(np.float32) / 32768
        ended_at = None if heard_at is None else heard_at + int(len(samples) / rate * 1_000_000)
        self.buffer.write(samples, rate, ended_at)
        self._last_sound = time.monotonic()
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="microphone", daemon=True)
            self._thread.start()
        self._wake.set()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _next(self, count: int) -> np.ndarray:
        heard_at = self.buffer.heard_at()
        if heard_at is not None:
            delay = (self._now() - heard_at) / 1000 + self._latency * 1000
            self.delay_ms = delay if self.delay_ms is None else self.delay_ms * 0.98 + delay * 0.02
        return self.buffer.read(count)

    def _run(self):
        output = None
        next_try = 0.0
        while not self._stop.is_set():
            wanted = time.monotonic() - self._last_sound < self.QUIET_TIME
            if output is not None and not (wanted and output.active):
                self._close(output)
                output = None
            if wanted and output is None and time.monotonic() >= next_try:
                next_try = time.monotonic() + self.RETRY
                output = self._try_to_open()
            if wanted:
                self._stop.wait(0.5)
            else:
                self._wake.clear()
                if not self._stop.is_set():
                    self._wake.wait()
        if output is not None:
            self._close(output)

    def _try_to_open(self):
        self.is_installed = self._is_there()
        if not self.is_installed:
            self.problem = "Windows needs the free VB-CABLE to have a microphone from the iPhone."
            return None
        try:
            output = self._open_output(self._next)
        except Exception as error:  # noqa: BLE001 - whatever is wrong with sound, the video must go on
            self.problem = f"Windows didn't open the VB-CABLE ({error}). Trying again."
            return None
        self._latency = float(output.latency)
        self.problem = None
        return output

    def _close(self, output):
        try:
            output.close()
        except Exception:  # noqa: BLE001 - it's gone either way
            pass
        self.buffer.clear()
        self.delay_ms = None
