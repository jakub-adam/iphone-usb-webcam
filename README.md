# iPhone USB Webcam

Turns an iPhone 14 into a 1080p 60 fps webcam for OBS on Windows, over the Lightning cable. It needs no Mac, no Wi-Fi and no paid Apple Developer account.

**Status:** step 1 of 5, the cable test, works on a real iPhone 14. The iPhone app sends numbers through USB and a PC script prints them. There is no video yet. See [PLAN.md](PLAN.md) for the steps and the targets.

## How it works

The iPhone app opens a TCP port that only the phone itself can reach. Apple's USB service, which comes with iTunes, lets the PC connect to that port through the cable.

| Folder | What's inside |
|---|---|
| `ios/` | The iPhone app (Swift, SwiftUI) |
| `pc/` | The Windows side (Python for now) |
| `.github/workflows/` | Builds the app on a GitHub Mac and tests both sides together |

## Setup

You need Windows 11, an iPhone with iOS 17 or newer, a free Apple ID and Python 3.10 or newer.

1. Install iTunes from the [Microsoft Store](https://www.microsoft.com/p/itunes/9pb2mz1zmb1s) and [iloader](https://github.com/nab138/iloader/releases).
2. Open the newest green run under **Actions**, download `UsbWebcam-ipa` and unzip it.
3. Open iTunes, plug in the iPhone, unlock it and tap **Trust**.
4. In iloader, sign in with your Apple ID and import `UsbWebcam.ipa`. If the sign-in fails, click **Reset Anisette State** and try once more.
5. On the iPhone, trust your Apple ID in **Settings > General > VPN & Device Management**, then turn on **Settings > Privacy & Security > Developer Mode**.

A free Apple ID signs apps for 7 days. After that, import the IPA in iloader again.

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
