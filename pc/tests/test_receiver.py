import os
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import filters
import microphone
import protocol
import receiver
import usbmux
import virtual_camera
from fake_phone import FakePhone, make_video
from fake_usbmux import FakeUsbmux
from test_microphone import FakeOutput

# Keeps the test pictures out of the real cameras, which another program may be showing.
virtual_camera.NAME = f"iPhoneWebcam.Test{os.getpid()}"


class PhoneClockTest(unittest.TestCase):
    def test_uses_the_fastest_round_trip(self):
        clock = receiver.PhoneClock()
        clock.add(sent=0, phone_time=1_000_900, received=2_000)  # slow and lopsided
        clock.add(sent=10_000, phone_time=1_010_100, received=10_200)
        self.assertEqual(clock.to_pc(1_050_000), 50_000)


class ReceiverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frames = make_video(width=640, height=360, megabits=2)
        cls.small_frames = make_video(width=320, height=180, megabits=1)
        cls.hevc_frames = make_video(width=480, height=270, megabits=1, encoder="libx265")

    def setUp(self):
        fake = FakeUsbmux().start()
        self.addCleanup(fake.close)
        patch = mock.patch.dict(os.environ, {"USBMUXD_SOCKET_ADDRESS": fake.address})
        patch.start()
        self.addCleanup(patch.stop)

    def test_starts_the_usb_service_when_it_is_missing(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            address = f"127.0.0.1:{free.getsockname()[1]}"
        pc = receiver.Receiver(use_gpu=False)
        with (
            mock.patch.dict(os.environ, {"USBMUXD_SOCKET_ADDRESS": address}),
            mock.patch.object(usbmux, "start_service", return_value=True) as start,
        ):
            pc.start()
            time.sleep(2.5)
            message = pc.message
            pc.stop()
        start.assert_called_once()  # and not again every second
        self.assertIn("Starting Apple's USB service", message)

    def test_leaves_the_real_usb_service_alone_in_tests(self):
        self.assertFalse(usbmux.start_service())

    def connect(self, phone, use_gpu=False):
        self.addCleanup(phone.close)
        patch = mock.patch.object(protocol, "APP_PORT", phone.port)
        patch.start()
        self.addCleanup(patch.stop)
        pc = receiver.Receiver(use_gpu=use_gpu)
        self.addCleanup(pc.stop)
        pc.start()
        return pc

    def test_microphone_sound_reaches_windows(self):
        outputs = []

        def open_output(callback):
            outputs.append(FakeOutput(callback))
            return outputs[-1]

        with (
            mock.patch.object(microphone.Microphone.__init__, "__defaults__", (open_output, lambda: True)),
        ):
            phone = FakePhone(self.frames).start()
            pc = self.connect(phone)
        time.sleep(1.5)
        self.assertFalse(pc.microphone.is_live)  # off until somebody asks for it
        self.assertEqual(outputs, [])
        pc.change(microphone=True)
        time.sleep(2.5)
        self.assertTrue(pc.settings["microphone"])
        self.assertTrue(pc.microphone.is_live)
        self.assertAlmostEqual(np.abs(np.concatenate(outputs[0].sound)).max(), 8000 / 32768, places=2)
        self.assertGreater(pc.microphone.delay_ms, 10)
        self.assertLess(pc.microphone.delay_ms, 150)
        self.assertGreater(pc.stats.fps, 50)  # the video goes on
        pc.change(microphone=False)
        time.sleep(1)
        self.assertFalse(pc.microphone.is_live)

    def assert_lost(self, pc, phone, missing=0):
        """A busy test computer may make the phone skip frames. Those count as lost too, but no others."""
        self.assertGreaterEqual(pc.stats.lost, missing)
        self.assertLessEqual(pc.stats.lost, missing + phone.skipped)

    def test_receives_every_frame(self):
        phone = FakePhone(self.frames).start()
        pc = self.connect(phone)
        time.sleep(3)
        stats = pc.stats
        self.assertTrue(pc.is_connected)
        self.assertGreater(stats.received, 120)
        self.assert_lost(pc, phone)
        self.assertAlmostEqual(stats.fps, 60, delta=6)
        # The clocks are two minutes apart, so this only works if that is corrected.
        self.assertGreater(stats.delay_ms, 0)
        self.assertLess(stats.delay_ms, 60)
        picture = pc.take_picture()
        self.assertEqual((picture.frame.width, picture.frame.height), (640, 360))
        self.assertEqual(picture.frame.format.name, "nv12")

    def test_counts_lost_frames_and_recovers(self):
        phone = FakePhone(self.frames, drop={70, 71}).start()
        pc = self.connect(phone)
        time.sleep(3)
        self.assert_lost(pc, phone, missing=2)
        self.assertIsNotNone(pc.take_picture())

    def test_a_slow_pc_loses_frames_instead_of_time(self):
        decode = receiver.Decoder.decode

        def slow_decode(decoder, data):
            time.sleep(0.04)  # 25 fps at best
            return decode(decoder, data)

        phone = FakePhone(self.frames).start()
        with mock.patch.object(receiver.Decoder, "decode", slow_decode):
            pc = self.connect(phone)
            time.sleep(4)
            stats = pc.stats
            pc.stop()
        self.assertGreater(stats.lost, 20)
        self.assertLessEqual(phone.most_waiting, 6)
        self.assertLess(stats.delay_ms, 400)

    def test_a_slow_filter_loses_pictures_instead_of_time(self):
        class Slow(filters.Filter):
            needs_face = False

            def draw(self, luma, chroma, face):
                time.sleep(0.022)  # longer than the 16.7 ms between two pictures

        phone = FakePhone(self.frames).start()
        with mock.patch.dict(filters.FILTERS, Slow=Slow()):
            pc = self.connect(phone)
            time.sleep(1.5)
            self.assert_lost(pc, phone)  # only a filter may leave pictures out
            pc.filters.choose("Slow")
            time.sleep(3)
            stats = pc.stats
            pc.stop()
        self.assertGreater(stats.lost, 20)
        self.assertLess(stats.lost, 130)  # at most every second one
        self.assertLess(stats.delay_ms, 70)

    def test_reconnects_after_the_cable_is_pulled(self):
        phone = FakePhone(self.frames).start()
        pc = self.connect(phone)
        time.sleep(1)
        self.assertTrue(pc.is_connected)
        phone.hang_up()
        time.sleep(0.2)
        self.assertFalse(pc.is_connected)
        time.sleep(1.5)
        self.assertTrue(pc.is_connected)
        self.assertGreater(pc.stats.received, 20)
        self.assert_lost(pc, phone)

    def test_settings_go_to_the_phone_and_come_back(self):
        phone = FakePhone(self.frames).start()
        pc = self.connect(phone)
        pc.change(mirror=True)  # Not connected yet, so nothing should happen.
        time.sleep(1)
        self.assertEqual(pc.settings["mirror"], False)
        pc.change(mirror=True, brightness=-1.5)
        time.sleep(0.3)
        self.assertEqual(phone.settings["mirror"], True)
        self.assertEqual((pc.settings["mirror"], pc.settings["brightness"]), (True, -1.5))
        self.assertEqual(pc.settings["lens"], "wide")
        phone.close()
        phone.hang_up()
        time.sleep(0.3)
        self.assertIsNone(pc.settings)

    def test_focus_goes_to_the_phone(self):
        phone = FakePhone(self.frames).start()
        pc = self.connect(phone)
        time.sleep(1)
        pc.focus(0.25, 0.75)
        pc.focus()
        time.sleep(0.3)
        self.assertEqual(phone.focus, [{"x": 0.25, "y": 0.75}, {}])

    def test_resolution_can_change_while_streaming(self):
        for use_gpu in (False, True):
            with self.subTest(use_gpu=use_gpu):
                phone = FakePhone(self.frames, frames_720p=self.small_frames, frames_4k=self.hevc_frames)
                pc = self.connect(phone.start(), use_gpu)
                time.sleep(1.5)
                for resolution, width in (("720p", 320), ("4k", 480), ("1080p", 640), ("4k", 480)):
                    pc.change(resolution=resolution)
                    time.sleep(0.5)
                    self.assertEqual(pc.take_picture().frame.width, width)
                self.assert_lost(pc, phone)
                self.assertTrue(pc.is_connected)

    def test_another_version_is_refused(self):
        with mock.patch.object(protocol, "VERSION", 99):
            hello = protocol.pack_json(protocol.HELLO, {"version": 99})
        phone = FakePhone(self.frames)
        with mock.patch("fake_phone.protocol.pack_json", return_value=hello):
            phone.start()
            pc = self.connect(phone)
            time.sleep(1)
        self.assertFalse(pc.is_connected)
        self.assertIn("different versions", pc.message)


if __name__ == "__main__":
    unittest.main()
