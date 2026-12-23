import contextlib
import io
import os
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import cable_test
import usbmux
from fake_usbmux import USB_PHONE, WIFI_PHONE, FakeUsbmux


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        return sock.getsockname()[1]


def phone_app(*sessions):
    """A pretend iPhone app. Each connection gets the next list of byte chunks, then a hang-up."""
    server = socket.create_server(("127.0.0.1", 0))

    def run():
        for chunks in sessions:
            client, _ = server.accept()
            with client:
                for chunk in chunks:
                    client.sendall(chunk)
        server.close()

    threading.Thread(target=run, daemon=True).start()
    return server.getsockname()[1]


class CableTest(unittest.TestCase):
    def use(self, *devices):
        fake = FakeUsbmux(devices).start()
        self.addCleanup(fake.close)
        self.use_address(fake.address)

    def use_address(self, address):
        patch = mock.patch.dict(os.environ, {"USBMUXD_SOCKET_ADDRESS": address})
        patch.start()
        self.addCleanup(patch.stop)

    def run_script(self, port, *args):
        output = io.StringIO()
        with (
            mock.patch.object(cable_test, "APP_PORT", port),
            mock.patch.object(sys, "argv", ["cable_test.py", *args]),
            contextlib.redirect_stdout(output),
        ):
            code = cable_test.main()
        return code, output.getvalue()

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

    def test_numbers_arrive_even_when_split(self):
        self.use(WIFI_PHONE, USB_PHONE)
        code, output = self.run_script(phone_app([b"1\n2", b"\n", b"3\n1", b"0\n"]), "--count", "4")
        self.assertIn("\n1\n2\n3\n10\n", output)
        self.assertIn("Received 4 numbers, 6 missing.", output)
        self.assertEqual(code, 1)

    def test_reconnects_after_the_cable_is_pulled(self):
        self.use(USB_PHONE)
        code, output = self.run_script(phone_app([b"1\n2\n"], [b"1\n2\n3\n"]), "--count", "5")
        self.assertIn("The connection ended. Trying again.", output)
        self.assertIn("Received 5 numbers, 0 missing.", output)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
