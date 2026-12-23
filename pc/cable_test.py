"""Step 1: prints the numbers that the iPhone app sends through the USB cable.

Run it with:  py pc\\cable_test.py
Stop it with: Ctrl+C
"""

import argparse
import sys
import time

import usbmux

APP_PORT = 5960

HELP = {
    usbmux.ServiceNotRunning: "Open iTunes and leave it open.",
    usbmux.NoPhone: "Plug the iPhone in, unlock it and tap Trust.",
    usbmux.AppNotOpen: "Open the USB Webcam app on the iPhone.",
}


def read_numbers(sock):
    """Yields each number as it arrives. Ends when the phone hangs up or goes silent."""
    sock.settimeout(3)
    waiting = b""
    while True:
        try:
            chunk = sock.recv(4096)
        except OSError:
            return
        if not chunk:
            return
        *lines, waiting = (waiting + chunk).split(b"\n")
        for line in lines:
            yield int(line)


def main() -> int:
    parser = argparse.ArgumentParser(description="Print the numbers sent by the iPhone app over USB.")
    parser.add_argument("--count", type=int, help="stop after this many numbers")
    parser.add_argument("--give-up", type=float, metavar="SECONDS", help="stop if nothing arrives for this long")
    args = parser.parse_args()

    received = missing = 0
    last_message = None
    last_arrival = time.monotonic()
    print("Looking for the iPhone. Press Ctrl+C to stop.", flush=True)

    try:
        while True:
            try:
                sock = usbmux.connect(APP_PORT)
            except usbmux.UsbError as error:
                message = f"{error} {HELP.get(type(error), 'Trying again.')}"
                if message != last_message:
                    print(message, flush=True)
                    last_message = message
            else:
                last_message = None
                print("Connected through the cable.", flush=True)
                expected = 1
                with sock:
                    for number in read_numbers(sock):
                        missing += max(0, number - expected)
                        expected = number + 1
                        received += 1
                        last_arrival = time.monotonic()
                        print(number, flush=True)
                        if args.count and received >= args.count:
                            return finish(received, missing)
                print("The connection ended. Trying again.", flush=True)

            if args.give_up and time.monotonic() - last_arrival > args.give_up:
                print("Gave up waiting.", flush=True)
                finish(received, missing)
                return 1
            time.sleep(1)
    except KeyboardInterrupt:
        return finish(received, missing)


def finish(received: int, missing: int) -> int:
    print(f"\nReceived {received} numbers, {missing} missing.", flush=True)
    return 0 if received and not missing else 1


if __name__ == "__main__":
    sys.exit(main())
