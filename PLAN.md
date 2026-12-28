# Plan

An iPhone 14 becomes a 1080p 60 fps webcam for OBS on Windows, over the Lightning cable.

Each step has to work on the real phone before the next one starts.

| Step | What gets built | It works when | Status |
|---|---|---|---|
| 1. Cable test | A tiny iPhone app sends numbers over USB, a PC script prints them | The numbers count up on the PC with none missing | Done on 2026-12-23: 600 numbers over the cable, 0 missing (iPhone 14, iOS 26.6.1) |
| 2. First picture | 1080p60 H.264 video in a window on the PC | The picture is live and stays at 60 fps | Done on 2026-12-23: steady 60 fps on the real iPhone 14 (short test, numbers below) |
| 3. OBS | The picture gets into OBS, in the normal and the vertical scene | Both scenes show it at once | Built and installed: Windows has the cameras "iPhone Main" and "iPhone Ultra Wide". The Windows Camera app shows the real iPhone. Waiting for the test in OBS |
| 4. Settings | Locks, sliders, rotation, mirror, control from the PC | Every setting can be changed from the PC | Started before step 3. Built, waiting for the test on the phone: camera (main or ultra wide), 720p, 1080p or 4K, stabilise, portrait, flip, mirror, brightness, tap or click to focus. Still to do: the front camera, 30 fps, locks, manual shutter, ISO, white balance and a focus slider |
| 5. Polish | Auto reconnect, tray, black screen mode, NOT CONNECTED picture | Pulling the cable and plugging it back in needs no clicks | Auto reconnect works on the real phone. The NOT CONNECTED picture is shown by the Windows cameras. Built, waiting for the test: the icon next to the clock, running without the iTunes window and the black screen mode. Still to do: starting with Windows |

## How the video travels

```
iPhone camera -> hardware H.264 encoder -> TCP port on the phone
    -> USB cable (Apple's usbmux service) -> PC app -> graphics card decoder
    -> shared memory -> Windows virtual camera -> OBS, Camera app, Discord
```

- The phone only listens on its own loopback address, so nothing on the Wi-Fi can reach it.
- 1920x1080, 60 fps, 20 Mbps by default and up to 40, no B-frames, a keyframe every second.
- Every frame carries a timestamp. If the PC falls behind, old frames are dropped so the delay never builds up.

## Decisions

- **Look:** dark screens with cobalt blue as the accent colour.
- **Build:** GitHub Actions makes an unsigned IPA, because there is no Mac. iloader signs and installs it with a free Apple ID. AltServer 1.8.7 failed with "Invalid anisette data".
- **PC app:** Python with Qt for the window and FFmpeg for decoding on the graphics card.
- **USB:** a small client written for this project (`pc/usbmux.py`).
- **Decoding:** NVIDIA's decoder first, then Direct3D, then the processor. With a pretend phone at 1080p60 and the preview on, a GTX 1650 PC used 1.3 % of its processor this way and 4.2 % with Direct3D. 4K60 used 3.1 %.
- **4K:** sent as HEVC at 40 Mbps, because Apple records 4K at 60 fps only that way.
- **Settings:** the phone keeps them and both apps can change them. Stabilising uses the low latency kind from iOS 26, which adds no delay according to Apple. On the real phone the delay still rose from about 50 to 76 ms, so it is best left off.
- **Getting into OBS:** a Windows 11 virtual camera (`pc/camera`), because every program can use it. With test pictures at 1080p60 it added 2.9 ms (6.0 ms at worst) and lost none of 531, read through DirectShow. An OBS plugin would only save a part of that.
- **Two cameras, one lens at a time:** opening "iPhone Main" or "iPhone Ultra Wide" switches the phone to that lens. The camera opened last wins.

- **Filters:** drawn on the processor, straight into the decoded picture and only where needed. Real Snapchat filters aren't possible: Snap closed its desktop app in 2023, and its kit for developers needs an account and approval. With a pretend phone at 1080p60 and a big face in the picture, a filter took 2 to 7 ms per picture and 1 to 3 % of the processor. It searches for the face in every second picture and follows it in between. If a filter is too slow, pictures are left out instead of letting the delay grow.
- **Microphone:** first left out on purpose, added on 2026-12-28 because it was asked for. It is off until switched on. Sound goes over the same connection as plain 48 kHz samples, so nothing is lost and packing costs no time. Windows only accepts a microphone from a signed driver, so the PC app plays into VB-CABLE. The PC app keeps as little sound waiting as the cable allows and plays a tiny bit faster or slower when the two clocks drift apart. With a pretend phone, that took about 44 ms up to VB-CABLE and less than 0.1 % of the processor. Still to measure: the real iPhone and VB-CABLE itself.
- **Clear voice:** done on the iPhone with Apple's own voice processing, because it knows its microphones. More filters can be added in OBS.
- **Black screen mode:** only the preview's own connection to the camera is paused, so the video for the PC isn't touched. Losing the PC counts as a pause, not as the end: the screen stays black and the phone stays unlocked, because a locked phone can't reconnect. Streaming ends when the app leaves the screen.

## Final targets

None of these has been fully tested yet. The step 2 numbers come from about a minute with the real phone, with the preview on and osu! closed. They show the direction, not the final result.

| Target | Step 2, about a minute | Final result |
|---|---|---|
| 60 minutes at a steady 60 fps, under 0.5 % dropped frames | 60 fps, 0.05 % dropped | - |
| Under 100 ms from real life to OBS, the same for the whole hour | 49 to 59 ms from the camera timestamp to the PC window. OBS and the screen are not included | - |
| Under 5 % CPU on the PC while osu! runs | 4.9 %, without osu! | - |
| Reconnects by itself after the cable is pulled | Works on the real phone | - |
| The phone doesn't overheat or lose battery while plugged in | Heat normal, battery 100 % | - |
