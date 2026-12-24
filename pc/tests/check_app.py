"""Checks the real iPhone app, running in the simulator, against this PC code.

It has to connect, obey settings and still know them after a reconnect. Video is only
reported: the simulator has no video chip, and on GitHub's Macs its encoder gives nothing.
Real phones do that part.

Needs fake_usbmux.py running and USBMUXD_SOCKET_ADDRESS set to it.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from receiver import Receiver

WANTED = {"resolution": "720p", "portrait": True, "mirror": True, "brightness": -1.5}


def wait_for(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


def has_wanted(pc: Receiver) -> bool:
    return bool(pc.settings) and WANTED.items() <= pc.settings.items()


def main() -> bool:
    pc = Receiver(use_gpu=False)
    pc.start()
    connected = wait_for(lambda: pc.settings, 90)
    print(f"Connected: {connected}. {pc.message}. Settings: {pc.settings}")
    if not connected:
        pc.stop()
        return False
    pc.focus(0.5, 0.5)
    pc.change(**WANTED)
    obeyed = wait_for(lambda: has_wanted(pc), 20)
    print(f"Obeyed the new settings: {obeyed}. Settings: {pc.settings}")

    picture = None
    if wait_for(lambda: pc.stats.received > 30, 40):
        picture = pc.take_picture()
    if picture:
        picture.frame.save("video.png")
        print(f"Video: {picture.frame.width}x{picture.frame.height}, {pc.stats}")
    else:
        print(f"No video from the simulator. {pc.stats}")
    pc.stop()

    pc = Receiver(use_gpu=False)
    pc.start()
    remembered = wait_for(lambda: has_wanted(pc), 90)  # GitHub's Macs can be very slow
    print(f"Connected again and remembered them: {remembered}. {pc.message}. Settings: {pc.settings}")
    pc.stop()
    return obeyed and remembered


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
