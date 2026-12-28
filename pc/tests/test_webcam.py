import os
import sys
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # no windows on the screen

from PySide6.QtCore import QPointF, QSize
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).parent.parent))

import virtual_camera
from receiver import Receiver
from webcam import Window, listen_for_second_start, open_running_app, point_in_picture

# Keeps the tests away from the real cameras, which another program may be using.
virtual_camera.NAME = f"iPhoneWebcam.Test{os.getpid()}"

LANDSCAPE = QSize(1920, 1080)
PORTRAIT = QSize(1080, 1920)


class PointInPictureTest(unittest.TestCase):
    def test_landscape_with_bars_above_and_below(self):
        view = QSize(960, 740)  # The picture is 960x540 with 100 above and below it.
        self.assertEqual(point_in_picture(QPointF(480, 370), view, LANDSCAPE), (0.5, 0.5))
        self.assertEqual(point_in_picture(QPointF(240, 100), view, LANDSCAPE), (0.25, 0))
        self.assertIsNone(point_in_picture(QPointF(480, 99), view, LANDSCAPE))

    def test_portrait_with_bars_left_and_right(self):
        view = QSize(960, 480)  # The picture is 270x480 with 345 on both sides.
        self.assertEqual(point_in_picture(QPointF(345, 480), view, PORTRAIT), (0, 1))
        self.assertIsNone(point_in_picture(QPointF(344, 240), view, PORTRAIT))

    def test_no_picture_yet(self):
        self.assertIsNone(point_in_picture(QPointF(5, 5), QSize(100, 100), QSize()))


class HiddenWindowTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.window = Window(Receiver(use_gpu=False))  # never started, so it looks for no phone
        self.addCleanup(self.window.close)
        self.window.hide_when_minimised = True
        self.window.show()

    def wait_until(self, condition):
        end = time.monotonic() + 3
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_gallery_chooses_a_filter_and_the_button_names_it(self):
        self.window.filter_button.click()
        gallery = self.window.gallery
        self.assertTrue(gallery.isVisible())
        gallery.buttons["Clown"].click()
        self.assertEqual(self.window.receiver.filters.chosen, "Clown")
        self.window.filter_button.click()
        self.assertFalse(gallery.isVisible())
        self.assertEqual(self.window.filter_button.text(), "Filter: Clown")
        gallery.none.click()
        self.assertIsNone(self.window.receiver.filters.chosen)
        self.assertEqual(self.window.filter_button.text(), "Filters")

    def test_microphone_row_says_what_to_do(self):
        row, receiver = self.window.microphone, self.window.receiver
        self.assertFalse(row.switch.isEnabled())
        receiver.settings = {"lens": "wide"}  # an iPhone app from before the microphone
        row.refresh()
        self.assertFalse(row.switch.isEnabled())
        self.assertIn("newer", row.text.text())
        receiver.settings = {"microphone": False, "clearVoice": True}
        row.refresh()
        self.assertTrue(row.switch.isEnabled())
        self.assertFalse(row.clear.isEnabled())
        receiver.settings = {"microphone": True, "clearVoice": True}
        receiver.microphone.is_installed = False
        receiver.microphone.problem = "Windows needs VB-CABLE."
        receiver.microphone._last_sound = time.monotonic()
        row.refresh()
        self.assertTrue(row.switch.isChecked() and row.clear.isChecked())
        self.assertIn("vb-audio.com", row.text.text())
        receiver.microphone.problem = None
        row.refresh()
        self.assertIn("CABLE Output", row.text.text())

    def test_minimising_hides_and_opening_brings_it_back(self):
        self.window.showMinimized()
        self.wait_until(lambda: not self.window.isVisible())
        self.window.open()
        self.wait_until(lambda: self.window.isVisible() and not self.window.isMinimized())

    def test_second_start_opens_the_hidden_window(self):
        name = f"iphone-webcam-test-{os.getpid()}"
        self.assertFalse(open_running_app(name))
        listen_for_second_start(self.window, name)
        self.window.showMinimized()
        self.wait_until(lambda: not self.window.isVisible())
        self.assertTrue(open_running_app(name))
        self.wait_until(self.window.isVisible)


if __name__ == "__main__":
    unittest.main()
