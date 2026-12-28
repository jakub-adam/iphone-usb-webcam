import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

from microphone import RATE, Microphone, SoundBuffer


def tone(start: int, count: int, rate: float = RATE) -> np.ndarray:
    return (0.5 * np.sin(2 * np.pi * 440 / rate * np.arange(start, start + count))).astype(np.float32)


def play(seconds: float, phone_speed=1.0, rate=RATE, lateness=lambda number: 0.0, stall=(0, 0)):
    """Plays a tone through the buffer in pretend time. Gives the buffer, the sound and its delays."""
    arrived = 0.0
    buffer = SoundBuffer(lambda: arrived)
    size = rate // 100
    arrivals = []
    ready = 0.0
    for number in range(int(seconds * 101)):
        # Messages can be late, but never overtake each other.
        ready = max(ready, (number + 1) * 0.01 / phone_speed + lateness(number))
        arrivals.append((ready, number))
    arrivals.reverse()
    sound, delays = [], []
    for turn in range(int(seconds * 100)):
        now = turn * 0.01
        while arrivals and arrivals[-1][0] <= now:
            arrived, number = arrivals.pop()
            ended_at = int((number + 1) * 0.01 / phone_speed * 1_000_000)
            buffer.write(tone(number * size, size, rate), rate, ended_at)
        arrived = now
        if stall[0] <= now < stall[1]:
            continue  # Windows asks for nothing
        heard_at = buffer.heard_at()
        delays.append(None if heard_at is None else now * 1000 - heard_at / 1000)
        sound.append(buffer.read(RATE // 100))
    return buffer, np.concatenate(sound), delays


def noise_share(sound: np.ndarray) -> float:
    """How much of the sound is not the 440 Hz tone, allowing for slow changes of its speed."""
    windowed = sound * np.hanning(len(sound))
    power = np.abs(np.fft.rfft(windowed)) ** 2
    places = np.fft.rfftfreq(len(sound), 1 / RATE)
    return power[(places < 420) | (places > 460)].sum() / power.sum()


class SoundBufferTest(unittest.TestCase):
    def test_plays_the_same_sound_with_little_delay(self):
        buffer, sound, delays = play(10)
        self.assertEqual(buffer.gaps, 0)
        self.assertLess(noise_share(sound[RATE:]), 1e-6)
        self.assertLess(max(delays[300:]), 35)

    def test_clocks_that_disagree_never_add_up(self):
        for speed in (0.999, 1.001):  # far worse than real clocks
            with self.subTest(speed):
                buffer, sound, delays = play(120, phone_speed=speed)
                self.assertEqual(buffer.gaps, 0)
                self.assertLess(max(delays[300:]), 40)
                self.assertLess(noise_share(sound[RATE * 5 :]), 1e-5)

    def test_uneven_arrival_leaves_no_gaps_once_it_knows(self):
        random = np.random.default_rng(3)
        late = random.uniform(0, 0.015, 6100)
        buffer, _, delays = play(60, lateness=lambda number: late[number])
        self.assertLessEqual(buffer.gaps, 1)
        self.assertLess(max(delays[300:]), 50)

    def test_learns_from_rare_hiccups(self):
        random = np.random.default_rng(4)
        late = np.where(random.random(6100) < 0.005, 0.03, 0)
        buffer, _, delays = play(60, lateness=lambda number: late[number])
        self.assertLess(buffer.gaps, 6)
        self.assertLess(max(delays[-300:]), 70)

    def test_a_busy_pc_doesnt_leave_a_lasting_delay(self):
        _, _, delays = play(12, stall=(3, 3.3))
        self.assertLess(max(delays[-300:]), 40)
        _, _, delays = play(12, lateness=lambda number: 0.3 if 300 <= number < 310 else 0)
        self.assertLess(max(delays[-300:]), 40)

    def test_other_speeds_keep_their_pitch(self):
        for rate in (16_000, 24_000, 44_100):
            with self.subTest(rate):
                buffer, sound, _ = play(5, rate=rate)
                self.assertEqual(buffer.gaps, 0)
                self.assertLess(noise_share(sound[RATE:]), 1e-3)

    def test_silence_before_and_after(self):
        buffer = SoundBuffer()
        self.assertFalse(buffer.read(480).any())
        buffer.write(tone(0, 4800), RATE, None)
        for _ in range(12):
            last = buffer.read(480)
        self.assertFalse(last.any())
        self.assertEqual(buffer.gaps, 1)

    def test_nobody_playing_keeps_only_the_newest(self):
        buffer = SoundBuffer()
        for number in range(500):
            buffer.write(tone(number * 480, 480), RATE, number * 10_000)
        buffer.read(480)
        self.assertGreater(buffer.heard_at(), 499 * 10_000 - 40_000)


class FakeOutput:
    latency = 0.01

    def __init__(self, callback):
        self.active = True
        self.closed = False
        self.sound = []
        self.callback = callback
        threading.Thread(target=self._play, daemon=True).start()

    def _play(self):
        start = time.perf_counter()
        while self.active:
            self.sound.append(self.callback(480))
            time.sleep(max(0, start + len(self.sound) * 0.01 - time.perf_counter()))

    def close(self):
        self.active = False
        self.closed = True


class MicrophoneTest(unittest.TestCase):
    def talk(self, microphone, seconds):
        start = time.perf_counter()
        for number in range(int(seconds * 100)):
            time.sleep(max(0, start + number * 0.01 - time.perf_counter()))
            sound = (tone(number * 480, 480) * 32767).astype("<i2").tobytes()
            microphone.hear(sound, RATE, time.perf_counter_ns() // 1000 - 10_000)

    def test_opens_the_cable_only_while_there_is_sound(self):
        outputs = []

        def open_output(callback):
            outputs.append(FakeOutput(callback))
            return outputs[-1]

        microphone = Microphone(lambda: time.perf_counter_ns() // 1000, open_output, lambda: True)
        self.addCleanup(microphone.stop)
        with mock.patch.object(Microphone, "QUIET_TIME", 0.5):
            time.sleep(0.1)
            self.assertEqual(outputs, [])
            self.talk(microphone, 1.2)
            self.assertEqual(len(outputs), 1)
            self.assertTrue(microphone.is_live)
            self.assertIsNone(microphone.problem)
            self.assertLess(microphone.delay_ms, 80)
            self.assertGreater(np.abs(np.concatenate(outputs[0].sound)).max(), 0.4)
            time.sleep(1.3)
            self.assertTrue(outputs[0].closed)
            self.assertFalse(microphone.is_live)

    def test_says_when_the_cable_is_missing(self):
        opened = mock.Mock()
        microphone = Microphone(lambda: 0, opened, lambda: False)
        self.addCleanup(microphone.stop)
        self.talk(microphone, 0.1)
        time.sleep(0.1)
        self.assertIn("VB-CABLE", microphone.problem)
        self.assertFalse(microphone.is_installed)
        opened.assert_not_called()  # never anywhere else, such as the speakers

    def test_a_broken_cable_doesnt_stop_anything(self):
        microphone = Microphone(lambda: 0, mock.Mock(side_effect=OSError("busy")), lambda: True)
        self.talk(microphone, 0.1)
        time.sleep(0.1)
        self.assertIn("busy", microphone.problem)
        microphone.stop()


if __name__ == "__main__":
    unittest.main()
