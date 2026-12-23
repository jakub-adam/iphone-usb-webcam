"""Gives the iPhone's picture to the Windows cameras "iPhone Main" and "iPhone Ultra Wide".

The cameras themselves are in pc/camera and run inside Windows' camera service. They share
memory with this app. Its layout is in pc/camera/shared.h. Keep both in step.

Run directly to add the cameras to Windows or to remove them:
    py virtual_camera.py add | remove
"""

import argparse
import ctypes
import os
import struct
import sys
import time
from ctypes import wintypes
from pathlib import Path

import numpy as np

VERSION = 1
SLOTS = 3
CAMERAS = ("wide", "ultrawide")  # the lens that each camera asks for
MAX_PICTURE = 3840 * 2160 * 3 // 2
PICTURES_START = 4096
SIZE = PICTURES_START + SLOTS * MAX_PICTURE
NAME = "iPhoneWebcam.Pictures"
EVENT = "iPhoneWebcam.NewPicture"

# Where the values are in the shared memory.
WANTED_CAMERA = 4
OPENED_COUNT = 8
WATCHED_AT = 16
NEWEST = 32
SLOT_TABLE = 40
SLOT = struct.Struct("<qII")  # number, width, height

WATCH_TIMEOUT = 2000  # ms after the last request until nobody is watching
DLL = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "iPhone Webcam" / "iphone_webcam.dll"

FILE_MAP_WRITE_READ = 0x0002 | 0x0004
EVENT_MODIFY_STATE = 0x0002


def _kernel32():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenFileMappingW.restype = wintypes.HANDLE
    api.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    api.OpenEventW.restype = wintypes.HANDLE
    api.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    api.MapViewOfFile.restype = ctypes.c_void_p
    api.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
    api.SetEvent.argtypes = [wintypes.HANDLE]
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.GetTickCount64.restype = ctypes.c_uint64
    return api


class VirtualCamera:
    """The PC app's end of the shared memory. All of it runs on the receiver's thread."""

    def __init__(self):
        self._api = _kernel32() if sys.platform == "win32" else None
        self._memory: np.ndarray | None = None
        self._mapping = None
        self._events: list[int] = []
        self._opened_count = 0
        self._next_try = 0.0

    @property
    def is_watched(self) -> bool:
        """Whether a program is using one of the cameras right now."""
        if self._memory is None:
            return False
        now = self._api.GetTickCount64()
        return any(now - self._read(WATCHED_AT + 8 * index) < WATCH_TIMEOUT for index in range(len(CAMERAS)))

    def requested_lens(self) -> str | None:
        """The lens of the camera that a program just opened, once."""
        if not self._open() or not self.is_watched:
            return None
        count = self._read(OPENED_COUNT)
        if count == self._opened_count:
            return None
        self._opened_count = count
        wanted = self._read(WANTED_CAMERA, ctypes.c_int32)
        return CAMERAS[wanted] if 0 <= wanted < len(CAMERAS) else None

    def show(self, frame):
        """Hands over an NV12 picture. Does nothing while nobody is watching."""
        if not self._open() or not self.is_watched:
            return
        width, height = frame.width, frame.height
        if width * height * 3 // 2 > MAX_PICTURE:
            return
        number = self._read(NEWEST) + 1
        slot = number % SLOTS
        slot_at = SLOT_TABLE + slot * SLOT.size
        self._write(slot_at, 0)  # Tells a reader that this one is about to change.
        start = PICTURES_START + slot * MAX_PICTURE
        for plane, rows in zip(frame.planes, (height, height // 2)):
            source = np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)
            self._memory[start : start + rows * width].reshape(rows, width)[:] = source[:rows, :width]
            start += rows * width
        self._write(slot_at + 8, width, ctypes.c_uint32)
        self._write(slot_at + 12, height, ctypes.c_uint32)
        self._write(slot_at, number)
        self._write(NEWEST, number)
        for event in self._events:
            self._api.SetEvent(event)

    def _open(self) -> bool:
        """The memory only exists once a program has opened a camera, so this keeps trying."""
        if self._memory is not None:
            return True
        if self._api is None or time.monotonic() < self._next_try:
            return False
        self._next_try = time.monotonic() + 0.3
        for prefix in ("Global\\", "Local\\"):
            mapping = self._api.OpenFileMappingW(FILE_MAP_WRITE_READ, False, prefix + NAME)
            if not mapping:
                continue
            address = self._api.MapViewOfFile(mapping, FILE_MAP_WRITE_READ, 0, 0, SIZE)
            if not address:
                self._api.CloseHandle(mapping)
                continue
            # Stays open: without it the name disappears together with the last camera, and the
            # next camera would get new memory that this app doesn't know about.
            self._mapping = mapping
            self._memory = np.ctypeslib.as_array((ctypes.c_uint8 * SIZE).from_address(address))
            if self._read(0, ctypes.c_uint32) != VERSION:
                self._memory = None
                continue
            events = [self._api.OpenEventW(EVENT_MODIFY_STATE, False, f"{prefix}{EVENT}{i}") for i in range(len(CAMERAS))]
            self._events = [event for event in events if event]
            return True
        return False

    def _read(self, offset: int, kind=ctypes.c_int64) -> int:
        return kind.from_address(self._memory.ctypes.data + offset).value

    def _write(self, offset: int, value: int, kind=ctypes.c_int64):
        kind.from_address(self._memory.ctypes.data + offset).value = value


def main() -> int:
    parser = argparse.ArgumentParser(description="Add the iPhone cameras to Windows or remove them.")
    parser.add_argument("action", choices=("add", "remove"))
    args = parser.parse_args()
    library = ctypes.WinDLL(str(DLL))
    result = getattr(library, "AddCameras" if args.action == "add" else "RemoveCameras")()
    if result < 0:
        print(f"Windows refused: {ctypes.FormatError(result).strip()} (0x{result & 0xFFFFFFFF:08X})")
        if result & 0xFFFFFFFF == 0x80070005:
            print("Check Settings > Privacy & security > Camera: camera access has to be on, also for desktop apps.")
        return 1
    print("The cameras are ready." if args.action == "add" else "The cameras are gone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
