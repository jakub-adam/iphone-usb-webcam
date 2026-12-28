# iPhone USB Webcam

Turns an iPhone 14 into a 1080p 60 fps webcam for OBS on Windows, over the Lightning cable. It needs no Mac, no Wi-Fi and no paid Apple Developer account.

**Status:** the iPhone sends live video through USB, and a window on the PC shows it and controls the camera. Windows sees the iPhone as a webcam. The test in OBS is still to come. See [PLAN.md](PLAN.md) for the steps and the targets.

## How it works

The iPhone app opens a TCP port that only the phone itself can reach. Apple's USB service, which comes with iTunes, lets the PC connect to that port through the cable.

The phone's video chip compresses the picture and the PC's graphics card decodes it. The PC confirms every frame. If it falls behind, the phone skips new frames instead of letting the delay grow. Every frame carries the time it was captured, so the PC app can show the delay. Video is H.264 up to 1080p and HEVC in 4K.

| Folder | What's inside |
|---|---|
| `ios/` | The iPhone app (Swift, SwiftUI) |
| `pc/` | The Windows app (Python, Qt, FFmpeg) |
| `pc/camera/` | The webcam that Windows programs see (C++, Media Foundation) |
| `.github/workflows/` | Builds the app on a GitHub Mac and tests both sides together |

## Setup

You need Windows 11, an iPhone with iOS 17 or newer, a free Apple ID and Python 3.12 or newer.

1. Install iTunes from the [Microsoft Store](https://www.microsoft.com/p/itunes/9pb2mz1zmb1s) and [iloader](https://github.com/nab138/iloader/releases).
2. Open the newest green run under **Actions**, download `UsbWebcam-ipa` and unzip it.
3. Open iTunes, plug in the iPhone, unlock it and tap **Trust**.
4. In iloader, sign in with your Apple ID and import `UsbWebcam.ipa`. If the sign-in fails, click **Reset Anisette State** and try once more.
5. On the iPhone, trust your Apple ID in **Settings > General > VPN & Device Management**, then turn on **Settings > Privacy & Security > Developer Mode**.

A free Apple ID signs apps for 7 days. After that, import the IPA in iloader again. The settings stay.

6. From the same run under **Actions**, download `windows-camera` and put `iphone_webcam.dll` into `pc\camera`. Without it you get the PC app but no webcam.
7. Install the PC app. Windows asks for permission once, because the webcam is installed for all programs. The app goes into `iPhoneWebcam` in your user folder and gets a desktop icon:

   ```powershell
   powershell -ExecutionPolicy Bypass -File pc\setup.ps1
   ```

## Use

1. Plug in the iPhone, unlock it, open **USB Webcam** and allow the camera.
2. Open **iPhone Webcam** from the PC's desktop.

iTunes has to be installed but not open. The PC app starts the small USB program inside it when nothing else has. The first connection then takes up to half a minute. The program has no window and keeps running until you restart Windows. This works with iTunes from the Microsoft Store. The iTunes from Apple's website runs its USB service all the time anyway.

Both apps have the same controls: main or ultra wide camera, 720p, 1080p or 4K at 60 fps, stabilise, portrait, flip, mirror and brightness. Click the picture on the PC or tap it on the iPhone to focus there. The phone remembers everything except the focus point.

The delay in the window runs from the camera's timestamp until the picture is handed to the window. It leaves out the time the monitor needs to show it.

### Filters

**Filters** in the PC app opens a gallery: masks, things to wear, bent faces and other colours. The picture with the filter goes to OBS, Discord and every other program that shows the camera. The button always names the filter that is on, and the app starts without one.

The filters run on the PC only. Clear pictures of a face from the front work best. The pictures are from Microsoft's [Fluent Emoji](https://github.com/microsoft/fluentui-emoji), and the face finder is [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet). Both have the MIT licence.

### Microphone

**Microphone** in either app also sends the iPhone's sound. It starts switched off, and the iPhone only listens while the PC is connected.

Windows can't get a new microphone without a driver, so this needs the free [VB-CABLE](https://vb-audio.com/Cable/):

1. Download and unzip it, right-click `VBCABLE_Setup_x64.exe` and choose **Run as administrator**. Restart Windows afterwards.
2. If Windows now plays all sound into "CABLE Input", pick your headphones again in **Settings > System > Sound**.
3. In OBS or Discord, pick **CABLE Output** as the microphone.

**Clear voice** lets the iPhone take noise and echo out of your voice. For the strongest version, tap **Voice Isolation** in the phone's settings panel and pick it there. iOS doesn't let an app do that by itself.

The sound never plays on your speakers.

### Black screen

Ten seconds after the video starts, the iPhone's screen turns black to save heat and battery. The video goes on. Double tap to get the screen back. A single touch does nothing, although iOS may show its thin line at the bottom edge for a moment.

The moon button turns the screen black right away. **Automatic black screen** in the phone's settings panel turns the ten seconds off.

If the PC disconnects, the screen stays black and the phone waits for it unlocked. To stop, leave the app.

### As a webcam

Windows gets two cameras: **iPhone Main** and **iPhone Ultra Wide**. Opening one switches the phone to that lens. In the Windows Camera app the switch button does it.

In OBS, add a **Video Capture Device** and pick **iPhone Main**. For a second scene, add the same source again with **Add Existing** instead of a new one.

Keep **iPhone Webcam** running. Minimised, it sits in the hidden icons next to the clock. Click it there, or start it again, to bring the window back. Closing the window ends it.

Without it, or without the phone, the cameras show a "not connected" picture. To use your own picture, add `-IdleImage C:\path\picture.png` to the setup command. To take the cameras out of Windows, run it with `-RemoveCamera`.

## Tests

```powershell
py -m unittest discover -s pc/tests -v
```

They need the packages in `pc/requirements.txt`. A pretend iPhone sends the video, so no real one is needed. GitHub also runs the iPhone app in a simulator and checks that it connects to the PC code, obeys its settings, sends sound only when asked and remembers everything. A second check touches the app and looks at the pixels of the black screen.
