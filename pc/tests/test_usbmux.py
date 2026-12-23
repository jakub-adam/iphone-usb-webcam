import os
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import usbmux
from fake_usbmux import USB_PHONE, WIFI_PHONE, FakeUsbmux


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        return sock.getsockname()[1]


class UsbmuxTest(unittest.TestCase):
    def use(self, *devices):
        fake = FakeUsbmux(devices).start()
        self.addCleanup(fake.close)
        self.use_address(fake.address)

    def use_address(self, address):
        patch = mock.patch.dict(os.environ, {"USBMUXD_SOCKET_ADDRESS": address})
        patch.start()
        self.addCleanup(patch.stop)

    def test_service_not_running(self):
        self.use_address(f"127.0.0.1:{free_port()}")
        with self.assertRaises(usbmux.ServiceNotRunning):
            usbmux.connect(5960)

    def test_no_phone(self):
        self.use()
        with self.assertRaises(usbmux.NoPhone):
            usbmux.connect(5960)

    def test_phone_on_wifi_only_is_ignored(self):
        self.use(WIFI_PHONE)
        with self.assertRaises(usbmux.NoPhone):
            usbmux.connect(5960)

    def test_app_not_open(self):
        self.use(USB_PHONE)
        with self.assertRaises(usbmux.AppNotOpen):
            usbmux.connect(free_port())

    def test_connects_both_ways(self):
        self.use(WIFI_PHONE, USB_PHONE)
        with socket.create_server(("127.0.0.1", 0)) as phone:
            with usbmux.connect(phone.getsockname()[1]) as pc:
                app, _ = phone.accept()
                with app:
                    pc.sendall(b"ping")
                    self.assertEqual(app.recv(4), b"ping")
                    app.sendall(b"pong")
                    self.assertEqual(pc.recv(4), b"pong")


if __name__ == "__main__":
    unittest.main()
