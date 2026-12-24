"""A small client for Apple's USB service (usbmux), using only the standard library.

On Windows the service comes with iTunes and listens on 127.0.0.1:27015. iTunes itself doesn't have to be open. It can list
the iPhones on the cable and open a connection to a TCP port on one of them.
"""

import os
import plistlib
import socket
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ADDRESS = "127.0.0.1:27015"
PLIST_VERSION = 1
PLIST_MESSAGE = 8
HEADER = struct.Struct("<IIII")  # length, version, message type, tag
MAX_PACKET = 16 * 1024 * 1024

RESULT_BAD_DEVICE = 2
RESULT_REFUSED = 3


class UsbError(Exception):
    """Something between the PC and the iPhone app isn't ready."""


class ServiceNotRunning(UsbError):
    pass


class NoPhone(UsbError):
    pass


class AppNotOpen(UsbError):
    pass


@dataclass(frozen=True)
class Device:
    id: int
    serial: str


def find_service() -> Path | None:
    """Apple's USB program inside iTunes from the Microsoft Store, if that is installed."""
    if sys.platform != "win32":
        return None
    import winreg

    packages = (
        r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion"
        r"\AppModel\Repository\Packages"
    )
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, packages) as key:
            names = [winreg.EnumKey(key, index) for index in range(winreg.QueryInfoKey(key)[0])]
            for name in names:
                if not name.startswith("AppleInc.iTunes_"):
                    continue
                with winreg.OpenKey(key, name) as package:
                    folder = Path(winreg.QueryValueEx(package, "PackageRootFolder")[0])
                program = folder / "AMDS64" / "AppleMobileDeviceProcess.exe"
                if program.exists():
                    return program
    except OSError:
        pass
    return None


def start_service() -> bool:
    """Starts Apple's USB program without the iTunes window. It keeps running, like a Windows service.

    It needs up to half a minute before it answers.
    """
    # Another address means another service, for example the one in the tests.
    program = None if "USBMUXD_SOCKET_ADDRESS" in os.environ else find_service()
    if program is None:
        return False
    # Programs inside a Store app are only allowed to run as a part of it. This command does that.
    name, *_, publisher = program.parents[1].name.split("_")
    command = (
        f"Invoke-CommandInDesktopPackage -PackageFamilyName '{name}_{publisher}' -AppId iTunes "
        f"-Command '{program}' -PreventBreakaway -ErrorAction Stop"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _open_service() -> socket.socket:
    host, port = os.environ.get("USBMUXD_SOCKET_ADDRESS", DEFAULT_ADDRESS).rsplit(":", 1)
    try:
        return socket.create_connection((host, int(port)), timeout=5)
    except OSError as error:
        raise ServiceNotRunning("Apple's USB service isn't running.") from error


def _read_exactly(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise UsbError("Apple's USB service closed the connection.")
        data += chunk
    return bytes(data)


def _request(sock: socket.socket, message: dict) -> dict:
    payload = plistlib.dumps(
        {"ClientVersionString": "usb-webcam", "ProgName": "usb-webcam", "kLibUSBMuxVersion": 3, **message}
    )
    try:
        sock.sendall(HEADER.pack(HEADER.size + len(payload), PLIST_VERSION, PLIST_MESSAGE, 1) + payload)
        length = HEADER.unpack(_read_exactly(sock, HEADER.size))[0]
        if not HEADER.size <= length <= MAX_PACKET:
            raise UsbError(f"Apple's USB service sent a packet with a wrong size ({length}).")
        return plistlib.loads(_read_exactly(sock, length - HEADER.size))
    except OSError as error:
        raise UsbError(f"Apple's USB service stopped answering ({error}).") from error


def list_devices() -> list[Device]:
    """The iPhones on the cable. Ones that are only reachable over Wi-Fi are left out."""
    with _open_service() as sock:
        reply = _request(sock, {"MessageType": "ListDevices"})
    return [
        Device(item["DeviceID"], item["Properties"]["SerialNumber"])
        for item in reply.get("DeviceList", [])
        if item["Properties"].get("ConnectionType") == "USB"
    ]


def connect(port: int) -> socket.socket:
    """Opens a connection to a TCP port on the first iPhone found on the cable."""
    devices = list_devices()
    if not devices:
        raise NoPhone("No iPhone found on the cable.")

    sock = _open_service()
    try:
        reply = _request(
            sock,
            # The service wants the port in network byte order.
            {"MessageType": "Connect", "DeviceID": devices[0].id, "PortNumber": socket.htons(port)},
        )
        result = reply.get("Number")
        if result == RESULT_REFUSED:
            raise AppNotOpen("The iPhone is there, but the app isn't answering.")
        if result == RESULT_BAD_DEVICE:
            raise NoPhone("The iPhone was unplugged.")
        if result != 0:
            raise UsbError(f"Apple's USB service refused the connection (code {result}).")
    except BaseException:
        sock.close()
        raise
    return sock
