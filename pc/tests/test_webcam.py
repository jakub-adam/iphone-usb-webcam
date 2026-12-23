import sys
import unittest
from pathlib import Path

from PySide6.QtCore import QPointF, QSize

sys.path.insert(0, str(Path(__file__).parent.parent))

from webcam import point_in_picture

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


if __name__ == "__main__":
    unittest.main()
