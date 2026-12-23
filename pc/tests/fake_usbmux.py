"""Stands in for Apple's USB service, so the PC side can be tested without an iPhone.

A "Connect" request is passed on to the same port on this computer. Run directly, it
lets the PC app talk to the app in the iPhone simulator.
"""

import plistlib
import socket
import struct
import sys
import threading

HEADER = struct.Struct("<IIII")
USB_PHONE = {"DeviceID": 7, "Properties": {"SerialNumber": "FAKE-USB", "ConnectionType": "USB"}}
WIFI_PHONE = {"DeviceID": 3, "Properties": {"SerialNumber": "FAKE-WIFI", "ConnectionType": "Network"}}


class FakeUsbmux:
    def __init__(self, devices=(USB_PHONE,), port=0):
        self.devices = list(devices)
        self.server = socket.create_server(("127.0.0.1", port))
        self.address = "127.0.0.1:%d" % self.server.getsockname()[1]

    def start(self):
        threading.Thread(target=self.serve, daemon=True).start()
        return self

    def serve(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def close(self):
        self.server.close()

    def _handle(self, client):
        with client:
            stream = client.makefile("rb")
            header = stream.read(HEADER.size)
            if len(header) < HEADER.size:
                return
            length, _, _, tag = HEADER.unpack(header)
            request = plistlib.loads(stream.read(length - HEADER.size))

            if request["MessageType"] == "ListDevices":
                self._reply(client, tag, {"DeviceList": self.devices})
                return

            if request["DeviceID"] not in [device["DeviceID"] for device in self.devices]:
                self._reply(client, tag, {"MessageType": "Result", "Number": 2})
                return
            try:
                phone = socket.create_connection(("127.0.0.1", socket.ntohs(request["PortNumber"])), timeout=5)
            except OSError:
                self._reply(client, tag, {"MessageType": "Result", "Number": 3})
                return
            with phone:
                phone.settimeout(None)
                self._reply(client, tag, {"MessageType": "Result", "Number": 0})
                threading.Thread(target=self._pass_on, args=(client, phone), daemon=True).start()
                self._pass_on(phone, client)

    @staticmethod
    def _pass_on(source, target):
        """Copies bytes one way until either side hangs up, then ends the other side too."""
        try:
            while data := source.recv(65536):
                target.sendall(data)
        except OSError:
            pass
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    @staticmethod
    def _reply(client, tag, message):
        payload = plistlib.dumps(message)
        packet = HEADER.pack(HEADER.size + len(payload), 1, 8, tag) + payload
        # Two pieces, because real replies can arrive split up too.
        client.sendall(packet[:10])
        client.sendall(packet[10:])


if __name__ == "__main__":
    fake = FakeUsbmux(port=int(sys.argv[1]))
    print("Fake USB service on", fake.address, flush=True)
    fake.serve()
