"""Checks the PC app's end of the memory that it shares with the Windows cameras."""

import ctypes
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1]))
import virtual_camera
from virtual_camera import VirtualCamera


class PretendCamera:
    """Does what the camera DLL does when a program opens a camera."""

    def __init__(self, index: int):
        self.api = virtual_camera._kernel32()
        self.api.CreateFileMappingW.restype = ctypes.c_void_p
        self.api.CreateFileMappingW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, *[ctypes.c_uint32] * 3, ctypes.c_wchar_p]
        self.api.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        self.mapping = self.api.CreateFileMappingW(
            ctypes.c_void_p(-1), None, 4, 0, virtual_camera.SIZE, "Local\\" + virtual_camera.NAME
        )
        self.address = self.api.MapViewOfFile(self.mapping, 6, 0, 0, virtual_camera.SIZE)
        self.value(0, ctypes.c_uint32).value = virtual_camera.VERSION
        self.value(virtual_camera.WATCHED_AT + 8 * index).value = self.api.GetTickCount64()
        self.value(virtual_camera.WANTED_CAMERA, ctypes.c_int32).value = index
        self.value(virtual_camera.OPENED_COUNT).value += 1

    def value(self, offset, kind=ctypes.c_int64):
        return kind.from_address(self.address + offset)

    def picture(self):
        number = self.value(virtual_camera.NEWEST).value
        slot = number % virtual_camera.SLOTS
        width, height = (self.value(virtual_camera.SLOT_TABLE + 16 * slot + 8 + 4 * i, ctypes.c_uint32).value for i in (0, 1))
        start = self.address + virtual_camera.PICTURES_START + slot * virtual_camera.MAX_PICTURE
        data = np.ctypeslib.as_array((ctypes.c_uint8 * (width * height * 3 // 2)).from_address(start))
        return data.reshape(height * 3 // 2, width).copy()

    def close(self):
        self.api.UnmapViewOfFile(self.address)
        self.api.CloseHandle(self.mapping)


@unittest.skipUnless(sys.platform == "win32", "needs Windows")
class VirtualCameraTest(unittest.TestCase):
    def setUp(self):
        # Another name, so that it doesn't meet the real cameras.
        patch = mock.patch.object(virtual_camera, "NAME", f"iPhoneWebcam.Test{os.getpid()}.{self._testMethodName}")
        patch.start()
        self.addCleanup(patch.stop)
        self.app = VirtualCamera()

    def test_nothing_happens_without_a_camera(self):
        self.app.show(av.VideoFrame(1920, 1080, "nv12"))
        self.assertFalse(self.app.is_watched)
        self.assertIsNone(self.app.requested_lens())

    def test_hands_over_the_picture(self):
        camera = PretendCamera(0)
        self.addCleanup(camera.close)
        # 1080 wide has padding at the end of every line inside the video libraries.
        for width, height in ((1920, 1080), (1080, 1920)):
            data = np.random.default_rng(1).integers(0, 255, (height * 3 // 2, width), np.uint8)
            self.app.show(av.VideoFrame.from_ndarray(data, format="nv12"))
            np.testing.assert_array_equal(camera.picture(), data)

    def test_each_camera_asks_for_its_lens_once(self):
        camera = PretendCamera(0)
        self.assertEqual(self.app.requested_lens(), "wide")
        self.assertIsNone(self.app.requested_lens())
        camera.close()

        other = PretendCamera(1)  # after the first one is closed
        self.addCleanup(other.close)
        self.assertEqual(self.app.requested_lens(), "ultrawide")


if __name__ == "__main__":
    unittest.main()
