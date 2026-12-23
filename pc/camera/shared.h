// The memory that the PC app and the Windows camera share.
//
// The camera creates it, because it runs as a Windows service and only services may create
// memory that every session can see. The PC app opens it and writes pictures into it.
// The Python side is in pc/virtual_camera.py. Keep both in step.
#pragma once
#include <windows.h>

constexpr UINT32 kSharedVersion = 1;
constexpr UINT32 kSlots = 3;
constexpr UINT32 kMaxPictureSize = 3840 * 2160 * 3 / 2;  // 4K NV12
constexpr UINT32 kPicturesStart = 4096;
constexpr SIZE_T kSharedSize = kPicturesStart + SIZE_T(kSlots) * kMaxPictureSize;
constexpr int kCameras = 2;

#define SHARED_NAME L"iPhoneWebcam.Pictures"
#define EVENT_NAME L"iPhoneWebcam.NewPicture"  // plus the number of the camera

struct Slot {
    volatile LONG64 number;  // of the picture inside, 0 while it is being written
    UINT32 width;
    UINT32 height;
};

struct Shared {
    UINT32 version;
    volatile LONG wantedCamera;         // the camera that was opened last
    volatile LONG64 openedCount;        // goes up whenever a program opens a camera
    volatile LONG64 watchedAt[kCameras];  // GetTickCount64 when a program last asked for a picture
    volatile LONG64 newest;             // number of the newest picture, which is in slot newest % 3
    Slot slots[kSlots];
};
static_assert(sizeof(Slot) == 16 && offsetof(Shared, watchedAt) == 16 && offsetof(Shared, newest) == 32 && offsetof(Shared, slots) == 40);
