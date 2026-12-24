import sys
import unittest
from pathlib import Path

import av
import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))

import filters
from filters import FILTERS, PICTURES, Face, FaceFinder, FilterStage, _planes


def picture_with(faces, width=1280, height=720, size=400) -> av.VideoFrame:
    """A grey picture with the emoji person at these places (their middle)."""
    person = cv2.imdecode(np.fromfile(PICTURES / "person.png", np.uint8), cv2.IMREAD_UNCHANGED)
    person = cv2.resize(person, (size, size))
    alpha = person[..., 3:] / 255
    picture = np.full((height, width, 3), 150, np.uint8)
    for x, y in faces:
        part = picture[y - size // 2 : y + size // 2, x - size // 2 : x + size // 2]
        part[:] = part * (1 - alpha) + person[..., :3] * alpha
    return av.VideoFrame.from_ndarray(picture, format="bgr24").reformat(format="nv12")


def face_at(x, y, size, angle=0.0) -> Face:
    turn = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    points = np.array([(-0.5, 0), (0.5, 0), (0, 0.6), (-0.4, 1.1), (0.4, 1.1)]) * size
    return Face(points @ turn.T + (x, y))


class FaceFinderTest(unittest.TestCase):
    def find(self, finder, frame, times=1):
        for _ in range(times):
            faces = finder.find(*_planes(frame))
        return faces

    def test_finds_the_eyes_and_follows_the_face(self):
        finder = FaceFinder()
        for x in (400, 440, 700):  # rests, moves a little, jumps
            faces = self.find(finder, picture_with([(x, 360)]), times=12)
            self.assertEqual(len(faces), 1)
            np.testing.assert_allclose(faces[0].eyes, (x, 360), atol=20)

    def test_stays_on_a_moving_face(self):
        finder = FaceFinder()
        for step in range(30):
            x = 400 + 8 * step
            faces = finder.find(*_planes(picture_with([(x, 360)], size=520)))
            if step > 12:
                self.assertLess(abs(faces[0].eyes[0] - x), faces[0].size / 7)

    def test_a_resting_face_doesnt_tremble(self):
        finder = FaceFinder()
        frame = picture_with([(600, 360)])
        self.find(finder, frame, times=40)
        places = [self.find(finder, frame)[0].eyes for _ in range(FaceFinder.FULL_SEARCH_EVERY + 5)]
        self.assertLess(np.ptp(places, axis=0).max(), 1.5)

    def test_finds_two(self):
        faces = self.find(FaceFinder(), picture_with([(300, 360), (950, 360)]), times=4)
        self.assertEqual(sorted(round(face.eyes[0] / 50) * 50 for face in faces), [300, 950])

    def test_forgets_a_face_that_left(self):
        finder = FaceFinder()
        self.assertTrue(self.find(finder, picture_with([(640, 360)]), times=4))
        empty = picture_with([])
        self.assertTrue(self.find(finder, empty))  # not at once, it may only have been missed
        self.assertFalse(self.find(finder, empty, times=2 * FaceFinder.KEEP + 5))


class FilterTest(unittest.TestCase):
    def test_every_filter_works_everywhere(self):
        """Also half outside, very small, very big, upside down and in every size of video."""
        faces = [
            face_at(640, 360, 80),
            face_at(5, 5, 60),
            face_at(1275, 715, 90, 0.6),
            face_at(-400, 300, 50),
            face_at(640, 360, 3),
            face_at(640, 360, 500),
            face_at(500, 300, 70, np.pi),
        ]
        for width, height in ((1280, 720), (720, 1280)):
            frame = picture_with([], width, height)
            for name, item in FILTERS.items():
                with self.subTest(name, width=width):
                    before = [plane.copy() for plane in _planes(frame)]
                    for face in faces if item.needs_face else [None]:
                        item.draw(*_planes(frame), face)
                    changed = any((old != new).any() for old, new in zip(before, _planes(frame)))
                    self.assertTrue(changed or isinstance(item, filters.Bend))  # plain grey stays grey

    def test_sticker_has_its_own_colours_and_leaves_the_rest_alone(self):
        frame = picture_with([])
        before = [plane.copy() for plane in _planes(frame)]
        FILTERS["Alien"].draw(*_planes(frame), face_at(640, 360, 80))
        shown = frame.to_ndarray(format="rgb24")
        red, green, blue = shown[330, 640].astype(int)  # the green forehead
        self.assertGreater(green, red + 40)
        self.assertGreater(green, blue + 40)
        luma, chroma = _planes(frame)
        self.assertTrue((luma[:, :400] == before[0][:, :400]).all())
        self.assertTrue((chroma[:, 500:] == before[1][:, 500:]).all())

    def test_bending_keeps_the_middle_and_the_rim_in_place(self):
        y, x = np.mgrid[0:720, 0:1280]
        frame = picture_with([])
        luma, chroma = _planes(frame)
        luma[:] = 20 + x * 200 // 1280
        before = luma.copy()
        FILTERS["Balloon"].draw(luma, chroma, face_at(640, 360, 60))
        change = np.abs(luma.astype(int) - before)
        self.assertLess(change[384, 640], 3)
        self.assertGreater(change.max(), 2)  # the brightness only rises by one every 6 pixels
        self.assertEqual(change[:, :440].max(), 0)


class FilterStageTest(unittest.TestCase):
    def test_does_nothing_without_a_filter_or_with_an_unknown_one(self):
        frame = picture_with([(640, 360)])
        before = frame.to_ndarray()
        stage = FilterStage()
        for name in (None, "Nothing like this"):
            stage.choose(name)
            stage.apply(frame)
            self.assertTrue((frame.to_ndarray() == before).all())

    def test_puts_the_filter_on_a_found_face(self):
        frame = picture_with([(640, 360)])
        before = frame.to_ndarray()
        stage = FilterStage()
        stage.choose("Clown")
        for _ in range(4):
            stage.apply(frame)
        self.assertGreater((frame.to_ndarray() != before).mean(), 0.05)

    def test_a_broken_filter_doesnt_stop_the_video(self):
        class Broken(filters.Filter):
            needs_face = False

            def draw(self, luma, chroma, face):
                cv2.resize(luma, (0, 0))

        FILTERS["Broken"] = Broken()
        self.addCleanup(FILTERS.pop, "Broken")
        stage = FilterStage()
        stage.choose("Broken")
        stage.apply(picture_with([]))
        self.assertIsNone(stage.chosen)


if __name__ == "__main__":
    unittest.main()
