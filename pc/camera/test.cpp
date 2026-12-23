// Runs the camera DLL without installing it: opens a camera the way Windows does, sends
// pictures through the shared memory and checks what comes out.

#include <windows.h>
#include <mfapi.h>
#include <mferror.h>
#include <mfidl.h>
#include <wrl.h>

#include <atomic>
#include <cstdio>
#include <string>
#include <thread>
#include <vector>

#include "shared.h"

using Microsoft::WRL::ComPtr;

int failures = 0;

void check(bool ok, const char* what) {
    printf("%s  %s\n", ok ? "ok  " : "FAIL", what);
    fflush(stdout);
    if (!ok) failures++;
}

void need(HRESULT result, const char* what) {
    if (SUCCEEDED(result)) return;
    printf("FAIL  %s (0x%08lX)\n", what, static_cast<unsigned long>(result));
    exit(1);
}

struct Writer {
    HANDLE mapping = nullptr;
    HANDLE events[kCameras] = {};
    Shared* shared = nullptr;

    bool open() {
        for (const std::wstring prefix : {L"Global\\", L"Local\\"}) {
            mapping = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, (prefix + SHARED_NAME).c_str());
            if (!mapping) continue;
            for (int i = 0; i < kCameras; i++) events[i] = OpenEventW(EVENT_MODIFY_STATE, FALSE, (prefix + EVENT_NAME + std::to_wstring(i)).c_str());
            shared = static_cast<Shared*>(MapViewOfFile(mapping, FILE_MAP_ALL_ACCESS, 0, 0, kSharedSize));
            return shared != nullptr;
        }
        return false;
    }
    // Left half dark, right half bright. The colour differs between the top and the bottom half.
    void write(UINT32 width, UINT32 height) {
        const LONG64 number = shared->newest + 1;
        Slot& slot = shared->slots[number % kSlots];
        BYTE* data = reinterpret_cast<BYTE*>(shared) + kPicturesStart + SIZE_T(number % kSlots) * kMaxPictureSize;
        InterlockedExchange64(&slot.number, 0);
        for (UINT32 y = 0; y < height; y++) {
            memset(data + SIZE_T(y) * width, 50, width / 2);
            memset(data + SIZE_T(y) * width + width / 2, 200, width / 2);
        }
        memset(data + SIZE_T(width) * height, 90, SIZE_T(width) * height / 4);
        memset(data + SIZE_T(width) * height * 5 / 4, 160, SIZE_T(width) * height / 4);
        slot.width = width;
        slot.height = height;
        InterlockedExchange64(&slot.number, number);
        InterlockedExchange64(&shared->newest, number);
        for (HANDLE event : events) if (event) SetEvent(event);
    }
};

struct Picture {
    std::vector<BYTE> data;
    UINT32 width = 0, height = 0;
    int bright(UINT32 x, UINT32 y) const { return data[SIZE_T(y) * width + x]; }
    int colour(UINT32 x, UINT32 y) const { return data[SIZE_T(width) * height + SIZE_T(y / 2) * width + (x & ~1u)]; }
};

struct Reader {
    ComPtr<IMFMediaSource> source;
    ComPtr<IMFMediaStream> stream;
    UINT32 width = 0, height = 0;

    void open(IMFActivate* activate) {
        need(activate->ActivateObject(IID_PPV_ARGS(&source)), "ActivateObject");
        ComPtr<IMFSampleAllocatorControl> control;
        ComPtr<IMFVideoSampleAllocatorEx> allocator;
        need(source.As(&control), "IMFSampleAllocatorControl");
        need(MFCreateVideoSampleAllocatorEx(IID_PPV_ARGS(&allocator)), "MFCreateVideoSampleAllocatorEx");
        need(control->SetDefaultAllocator(0, allocator.Get()), "SetDefaultAllocator");
    }
    void start(UINT32 wantedWidth, UINT32 wantedHeight, UINT32 wantedFps) {
        ComPtr<IMFPresentationDescriptor> presentation;
        ComPtr<IMFStreamDescriptor> descriptor;
        ComPtr<IMFMediaTypeHandler> handler;
        BOOL selected = FALSE;
        need(source->CreatePresentationDescriptor(&presentation), "CreatePresentationDescriptor");
        need(presentation->GetStreamDescriptorByIndex(0, &selected, &descriptor), "GetStreamDescriptorByIndex");
        need(descriptor->GetMediaTypeHandler(&handler), "GetMediaTypeHandler");
        DWORD count = 0;
        handler->GetMediaTypeCount(&count);
        bool found = false;
        for (DWORD i = 0; i < count && !found; i++) {
            ComPtr<IMFMediaType> type;
            UINT32 fps = 0, per = 0;
            handler->GetMediaTypeByIndex(i, &type);
            MFGetAttributeSize(type.Get(), MF_MT_FRAME_SIZE, &width, &height);
            MFGetAttributeRatio(type.Get(), MF_MT_FRAME_RATE, &fps, &per);
            found = width == wantedWidth && height == wantedHeight && fps == wantedFps;
            if (found) need(handler->SetCurrentMediaType(type.Get()), "SetCurrentMediaType");
        }
        check(found, "the format is offered");
        PROPVARIANT position{};
        need(source->Start(presentation.Get(), nullptr, &position), "Start");
        ComPtr<IMFMediaEvent> event;
        MediaEventType type = MEUnknown;
        need(source->GetEvent(0, &event), "GetEvent");
        event->GetType(&type);
        check(type == MENewStream || type == MEUpdatedStream, "the source announces its stream");
        PROPVARIANT value{};
        event->GetValue(&value);
        need(value.punkVal->QueryInterface(IID_PPV_ARGS(&stream)), "IMFMediaStream");
        PropVariantClear(&value);
        need(source->GetEvent(0, &event), "GetEvent");
        event->GetType(&type);
        check(type == MESourceStarted, "the source starts");
        need(stream->GetEvent(0, &event), "GetEvent");
        event->GetType(&type);
        check(type == MEStreamStarted, "the stream starts");
    }
    Picture next() {
        need(stream->RequestSample(nullptr), "RequestSample");
        ComPtr<IMFMediaEvent> event;
        MediaEventType type = MEUnknown;
        do {
            need(stream->GetEvent(0, &event), "GetEvent");
            event->GetType(&type);
        } while (type != MEMediaSample);
        PROPVARIANT value{};
        event->GetValue(&value);
        ComPtr<IMFSample> sample;
        ComPtr<IMFMediaBuffer> buffer;
        ComPtr<IMF2DBuffer> surface;
        need(value.punkVal->QueryInterface(IID_PPV_ARGS(&sample)), "IMFSample");
        PropVariantClear(&value);
        need(sample->GetBufferByIndex(0, &buffer), "GetBufferByIndex");
        need(buffer.As(&surface), "IMF2DBuffer");
        Picture picture;
        picture.width = width;
        picture.height = height;
        picture.data.resize(SIZE_T(width) * height * 3 / 2);
        need(surface->ContiguousCopyTo(picture.data.data(), DWORD(picture.data.size())), "ContiguousCopyTo");
        return picture;
    }
    void stop() {
        need(source->Stop(), "Stop");
        ComPtr<IMFMediaEvent> event;
        need(source->GetEvent(0, &event), "GetEvent");
        MediaEventType type = MEUnknown;
        while (type != MEStreamStopped) {
            need(stream->GetEvent(0, &event), "GetEvent");
            event->GetType(&type);
        }
    }
};

double now() {
    LARGE_INTEGER count, rate;
    QueryPerformanceCounter(&count);
    QueryPerformanceFrequency(&rate);
    return 1000.0 * double(count.QuadPart) / double(rate.QuadPart);
}

int wmain(int argc, wchar_t** argv) {
    need(CoInitializeEx(nullptr, COINIT_MULTITHREADED), "CoInitializeEx");
    need(MFStartup(MF_VERSION), "MFStartup");
    const HMODULE module = LoadLibraryW(argc > 1 ? argv[1] : L"iphone_webcam.dll");
    if (!module) need(HRESULT_FROM_WIN32(GetLastError()), "LoadLibrary");
    const auto getClass = reinterpret_cast<HRESULT(STDAPICALLTYPE*)(REFCLSID, REFIID, LPVOID*)>(GetProcAddress(module, "DllGetClassObject"));

    CLSID ids[kCameras];
    CLSIDFromString(L"{7D6F7F0E-3F0B-4D0E-9B5A-512E0C6A4001}", &ids[0]);
    CLSIDFromString(L"{7D6F7F0E-3F0B-4D0E-9B5A-512E0C6A4002}", &ids[1]);
    ComPtr<IMFActivate> activates[kCameras];
    for (int i = 0; i < kCameras; i++) {
        ComPtr<IClassFactory> factory;
        need(getClass(ids[i], IID_PPV_ARGS(&factory)), "DllGetClassObject");
        need(factory->CreateInstance(nullptr, IID_PPV_ARGS(&activates[i])), "CreateInstance");
    }

    Reader reader;
    reader.open(activates[1].Get());
    reader.start(1920, 1080, 60);
    Picture picture = reader.next();
    check(picture.bright(5, 5) != 50 && picture.bright(1900, 5) != 200, "without the PC app it shows the idle picture");

    Writer writer;
    check(writer.open(), "the PC app can open the shared memory");
    if (failures) return 1;
    check(writer.shared->wantedCamera == 1 && writer.shared->openedCount >= 1, "it says which camera was opened");
    check(GetTickCount64() - ULONGLONG(writer.shared->watchedAt[1]) < 500, "it says that someone is watching");

    // 60 pictures per second for two seconds.
    std::atomic<bool> running = true;
    std::atomic<double> writtenAt = 0;
    std::atomic<int> written = 0;
    UINT32 size[2] = {1920, 1080};
    std::thread phone([&] {
        double due = now();
        while (running) {
            due += 1000.0 / 60;
            while (now() < due) Sleep(1);
            writer.write(size[0], size[1]);
            writtenAt = now();
            written++;
        }
    });
    Sleep(100);
    reader.next();
    const int writtenBefore = written;
    double worst = 0, sum = 0;
    int count = 0;
    for (const double end = now() + 2000; now() < end; count++) {
        picture = reader.next();
        const double delay = now() - writtenAt;
        sum += delay;
        worst = delay > worst ? delay : worst;
    }
    const int sentMeanwhile = written - writtenBefore;
    printf("      %d of %d pictures, delay %.1f ms on average, %.1f ms at worst\n", count, sentMeanwhile, sum / count, worst);
    check(count >= sentMeanwhile * 95 / 100, "nearly every picture arrives");
    check(sum / count < 10, "without delay");
    check(picture.bright(100, 500) == 50 && picture.bright(1800, 500) == 200 && picture.colour(900, 500) == 90 && picture.colour(900, 1000) == 160, "and is unchanged");
    running = false;
    phone.join();

    // Other shapes and sizes.
    writer.write(3840, 2160);
    picture = reader.next();
    check(picture.bright(100, 500) == 50 && picture.bright(1800, 500) == 200, "4K is scaled down");
    bool isRight = true;
    for (UINT32 y = 0; y < 1080; y += 2) {
        if (y >= 536 && y < 544) continue;  // where the two halves meet
        for (UINT32 x = 0; x < 1920; x += 2) isRight = isRight && picture.colour(x, y) == (y < 540 ? 90 : 160);
    }
    check(isRight, "with the right colour everywhere");
    writer.write(1080, 1920);
    picture = reader.next();
    check(picture.bright(300, 500) == 16 && picture.bright(700, 500) == 50 && picture.bright(1200, 500) == 200 && picture.bright(1600, 500) == 16,
          "portrait gets black bars");
    Sleep(1200);
    picture = reader.next();
    check(picture.bright(5, 5) != 50, "without new pictures it goes back to the idle picture");
    reader.stop();

    reader.start(1080, 1920, 60);
    writer.write(1080, 1920);
    Sleep(20);
    writer.write(1080, 1920);
    picture = reader.next();
    check(picture.bright(100, 1000) == 50 && picture.bright(1000, 1000) == 200, "portrait fills the portrait format");
    reader.stop();

    Reader other;
    other.open(activates[0].Get());
    other.start(1280, 720, 30);
    other.next();
    check(writer.shared->wantedCamera == 0, "opening the other camera switches");
    need(other.source->Shutdown(), "Shutdown");
    check(other.source->Stop() == MF_E_SHUTDOWN, "it is off after the shutdown");
    need(activates[1]->ShutdownObject(), "ShutdownObject");

    printf(failures ? "%d checks FAILED\n" : "All checks passed\n", failures);
    return failures ? 1 : 0;
}
