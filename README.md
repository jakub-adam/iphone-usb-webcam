# iPhone USB Webcam

Turns an iPhone 14 into a 1080p 60 fps webcam for OBS on Windows, over the Lightning cable. It needs no Mac, no Wi-Fi and no paid Apple Developer account.

**Status:** step 1 of 5, the cable test. The iPhone app sends numbers through USB and a PC script prints them. There is no video yet. See [PLAN.md](PLAN.md) for the steps and the targets.

## How it works

The iPhone app opens a TCP port that only the phone itself can reach. Apple's USB service, which comes with iTunes, lets the PC connect to that port through the cable.

| Folder | What's inside |
|---|---|
| `ios/` | The iPhone app (Swift, SwiftUI) |
| `pc/` | The Windows side (Python for now) |
| `.github/workflows/` | Builds the app on a GitHub Mac and tests both sides together |

## Setup

You need Windows 11, an iPhone with iOS 17 or newer, a free Apple ID and Python 3.10 or newer.

1. Install [iTunes from the Microsoft Store](https://apps.microsoft.com/detail/9pb2mz1zmb1s) and [AltServer](https://faq.altstore.io/altstore-classic/how-to-install-altstore-windows). Follow the AltServer guide until AltStore is on the phone and Developer Mode is on.
2. Open the newest green run under **Actions**, download `UsbWebcam-ipa` and unzip it.
3. Copy `UsbWebcam.ipa` to iCloud Drive.
4. On the iPhone, open AltStore, go to **My Apps**, tap **+** and pick `UsbWebcam.ipa`.

A free Apple ID signs apps for 7 days. AltStore renews them while AltServer is running on the PC, or when you tap **Refresh All**.

## Cable test

1. Open iTunes on the PC and leave it open.
2. Plug in the iPhone, unlock it and open **USB Webcam**.
3. Run this in the project folder:

   ```powershell
   py pc\cable_test.py
   ```

The numbers should count up on both screens. Press Ctrl+C to stop and see how many were missing.

## Tests

```powershell
py -m unittest discover -s pc/tests -v
```

These use a stand-in for Apple's USB service, so they run without an iPhone.
