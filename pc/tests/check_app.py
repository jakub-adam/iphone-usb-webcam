"""Checks that the real iPhone app (in the simulator) sends video this PC code can decode.

Needs fake_usbmux.py running and USBMUXD_SOCKET_ADDRESS set to it.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from receiver import Receiver


def check(pictures_wanted: int, seconds: float, save_to: str, resolution="1080p") -> bool:
    size = {"1080p": (1920, 1080), "720p": (1280, 720)}[resolution]
    pc = Receiver(use_gpu=False)
    pc.start()
    end = time.monotonic() + seconds
    pictures = 0
    last = stats = None
    while time.monotonic() < end and pictures < pictures_wanted:
        if pc.settings and pc.settings["resolution"] != resolution:
            pc.change(resolution=resolution)
            time.sleep(1)
        if picture := pc.take_picture():
            last, stats = picture, pc.stats
            pictures += (picture.frame.width, picture.frame.height) == size
        time.sleep(0.002)
    print(f"settings {pc.settings}")
    message = f"{pc.message}. Stats: {pc.stats}"
    pc.stop()
    if not last:
        print(f"No picture. {message}")
        return False
    last.frame.save(save_to)
    print(f"{pictures} pictures, {last.frame.width}x{last.frame.height}, {last.frame.format.name}")
    print(f"{stats.fps:.0f} fps, {stats.megabits:.1f} Mbps, {stats.lost} lost, phone says {stats.phone}")
    print(f"delay {stats.delay_ms and round(stats.delay_ms, 1)} ms, of which the encoder {stats.encode_ms:.1f} ms")
    return pictures == pictures_wanted


if __name__ == "__main__":
    first = check(120, 60, "video.png")
    print("Second connection, switched to 720p:")
    second = check(60, 30, "video-720p.png", "720p")
    sys.exit(0 if first and second else 1)
