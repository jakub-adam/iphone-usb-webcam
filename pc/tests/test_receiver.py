import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import protocol
import receiver
from fake_phone import FakePhone, make_video
from fake_usbmux import FakeUsbmux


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

    def setUp(self):
        fake = FakeUsbmux().start()
        self.addCleanup(fake.close)
        patch = mock.patch.dict(os.environ, {"USBMUXD_SOCKET_ADDRESS": fake.address})
        patch.start()
        self.addCleanup(patch.stop)

    def connect(self, phone):
        self.addCleanup(phone.close)
        patch = mock.patch.object(protocol, "APP_PORT", phone.port)
        patch.start()
        self.addCleanup(patch.stop)
        pc = receiver.Receiver(use_gpu=False)
        self.addCleanup(pc.stop)
        pc.start()
        return pc

    def test_receives_every_frame(self):
        pc = self.connect(FakePhone(self.frames).start())
        time.sleep(3)
        stats = pc.stats
        self.assertTrue(pc.is_connected)
        self.assertGreater(stats.received, 120)
        self.assertEqual(stats.lost, 0)
        self.assertAlmostEqual(stats.fps, 60, delta=6)
        # The clocks are two minutes apart, so this only works if that is corrected.
        self.assertGreater(stats.delay_ms, 0)
        self.assertLess(stats.delay_ms, 60)
        picture = pc.take_picture()
        self.assertEqual((picture.frame.width, picture.frame.height), (640, 360))
        self.assertEqual(picture.frame.format.name, "nv12")

    def test_counts_lost_frames_and_recovers(self):
        pc = self.connect(FakePhone(self.frames, drop={70, 71}).start())
        time.sleep(3)
        self.assertEqual(pc.stats.lost, 2)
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
        self.assertEqual(pc.stats.lost, 0)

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
