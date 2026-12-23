// Two Windows 11 virtual cameras that show the iPhone's picture: "iPhone Main" and
// "iPhone Ultra Wide". Opening one of them asks the PC app for that lens.
//
// Windows loads this DLL into its camera service. Pictures arrive through shared memory
// (shared.h). Without new ones, the cameras show the "not connected" picture.

#include <windows.h>
#include <initguid.h>
#include <ks.h>
#include <ksproxy.h>
#include <ksmedia.h>
#include <mfapi.h>
#include <mferror.h>
#include <mfidl.h>
#include <mfvirtualcamera.h>
#include <sddl.h>
#include <wrl.h>

#include <algorithm>
#include <cstring>
#include <deque>
#include <fstream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "shared.h"

using namespace Microsoft::WRL;

#define CHECK(expression)                       \
    do {                                        \
        const HRESULT result_ = (expression);   \
        if (FAILED(result_)) return result_;    \
    } while (false)

namespace {

struct Camera {
    CLSID id;
    const wchar_t* name;
};
const Camera kCameraList[kCameras] = {
    {{0x7d6f7f0e, 0x3f0b, 0x4d0e, {0x9b, 0x5a, 0x51, 0x2e, 0x0c, 0x6a, 0x40, 0x01}}, L"iPhone Main"},
    {{0x7d6f7f0e, 0x3f0b, 0x4d0e, {0x9b, 0x5a, 0x51, 0x2e, 0x0c, 0x6a, 0x40, 0x02}}, L"iPhone Ultra Wide"},
};

struct Format {
    UINT32 width, height, fps;
};
// The first one is what programs get if they don't choose.
const Format kFormats[] = {
    {1920, 1080, 60}, {1280, 720, 60}, {3840, 2160, 60}, {1080, 1920, 60}, {1920, 1080, 30}, {1280, 720, 30},
};

constexpr ULONGLONG kPictureTimeout = 1000;  // ms without a new picture until "not connected"
constexpr DWORD kIdleInterval = 33;          // ms between "not connected" pictures

HMODULE g_module;

// MARK: Shared memory

class SharedMemory {
public:
    explicit SharedMemory(int camera) : camera_(camera) {
        // The camera service and the person at the PC may use it, nobody else.
        PSECURITY_DESCRIPTOR descriptor = nullptr;
        ConvertStringSecurityDescriptorToSecurityDescriptorW(
            L"D:(A;;GA;;;SY)(A;;GA;;;LS)(A;;GA;;;IU)S:(ML;;NW;;;ME)", SDDL_REVISION_1, &descriptor, nullptr);
        SECURITY_ATTRIBUTES access{sizeof(access), descriptor, FALSE};
        // Only services may create global names. The other one is for the test program.
        for (const std::wstring prefix : {L"Global\\", L"Local\\"}) {
            mapping_ = CreateFileMappingW(INVALID_HANDLE_VALUE, &access, PAGE_READWRITE, 0, DWORD(kSharedSize),
                                          (prefix + SHARED_NAME).c_str());
            if (!mapping_) continue;
            // Both, because the PC app looks for them only once.
            for (int i = 0; i < kCameras; i++)
                events_[i] = CreateEventW(&access, FALSE, FALSE, (prefix + EVENT_NAME + std::to_wstring(i)).c_str());
            shared_ = static_cast<Shared*>(MapViewOfFile(mapping_, FILE_MAP_ALL_ACCESS, 0, 0, kSharedSize));
            break;
        }
        LocalFree(descriptor);
        if (shared_) shared_->version = kSharedVersion;
    }
    ~SharedMemory() {
        if (shared_) UnmapViewOfFile(shared_);
        for (HANDLE event : events_)
            if (event) CloseHandle(event);
        if (mapping_) CloseHandle(mapping_);
    }
    SharedMemory(const SharedMemory&) = delete;
    SharedMemory& operator=(const SharedMemory&) = delete;

    Shared* get() const { return shared_; }
    HANDLE newPicture() const { return events_[camera_]; }
    const BYTE* picture(UINT32 slot) const {
        return reinterpret_cast<const BYTE*>(shared_) + kPicturesStart + SIZE_T(slot) * kMaxPictureSize;
    }

private:
    HANDLE mapping_ = nullptr;
    HANDLE events_[kCameras] = {};
    int camera_;
    Shared* shared_ = nullptr;
};

// MARK: Drawing

// Scales one plane. `step` is 1 for brightness and 2 for the paired colour values of NV12.
void scalePlane(const BYTE* from, UINT32 fromWidth, UINT32 fromHeight, BYTE* to, LONG pitch, UINT32 width,
                UINT32 height, UINT32 step) {
    struct Column {
        UINT32 left, right;
        int weight;
    };
    const auto place = [](UINT32 index, UINT32 size, UINT32 fromSize) {
        const INT64 position = (INT64(2 * index + 1) * fromSize * 128) / size - 128;  // in 1/256 of a pixel
        return std::clamp<INT64>(position, 0, INT64(fromSize - 1) * 256);
    };
    std::vector<Column> columns(width);
    for (UINT32 x = 0; x < width; x++) {
        const INT64 position = place(x, width, fromWidth);
        const auto left = UINT32(position >> 8);
        columns[x] = {left * step, std::min(left + 1, fromWidth - 1) * step, int(position & 255)};
    }
    for (UINT32 y = 0; y < height; y++) {
        const INT64 position = place(y, height, fromHeight);
        const auto top = UINT32(position >> 8);
        const int weight = int(position & 255);
        const BYTE* first = from + SIZE_T(top) * fromWidth * step;
        const BYTE* second = from + SIZE_T(std::min(top + 1, fromHeight - 1)) * fromWidth * step;
        BYTE* row = to + INT64(y) * pitch;
        for (UINT32 x = 0; x < width; x++) {
            const Column& c = columns[x];
            for (UINT32 part = 0; part < step; part++) {
                const int above = first[c.left + part] * (256 - c.weight) + first[c.right + part] * c.weight;
                const int below = second[c.left + part] * (256 - c.weight) + second[c.right + part] * c.weight;
                row[x * step + part] = BYTE((above * (256 - weight) + below * weight + 32768) >> 16);
            }
        }
    }
}

// Draws an NV12 picture as large as it fits, with black bars around it if the shape differs.
void draw(const BYTE* picture, UINT32 fromWidth, UINT32 fromHeight, BYTE* to, LONG pitch, UINT32 width, UINT32 height) {
    const BYTE* colour = picture + SIZE_T(fromWidth) * fromHeight;
    BYTE* toColour = to + INT64(pitch) * height;
    if (fromWidth == width && fromHeight == height) {
        for (UINT32 y = 0; y < height; y++) memcpy(to + INT64(y) * pitch, picture + SIZE_T(y) * width, width);
        for (UINT32 y = 0; y < height / 2; y++) memcpy(toColour + INT64(y) * pitch, colour + SIZE_T(y) * width, width);
        return;
    }
    const bool fitsWidth = UINT64(fromWidth) * height >= UINT64(fromHeight) * width;
    const UINT32 shownWidth = (fitsWidth ? width : UINT32(UINT64(fromWidth) * height / fromHeight)) & ~1u;
    const UINT32 shownHeight = (fitsWidth ? UINT32(UINT64(fromHeight) * width / fromWidth) : height) & ~1u;
    const UINT32 left = ((width - shownWidth) / 2) & ~1u;
    const UINT32 top = ((height - shownHeight) / 2) & ~1u;
    if (shownWidth != width || shownHeight != height) {
        for (UINT32 y = 0; y < height; y++) memset(to + INT64(y) * pitch, 16, width);
        for (UINT32 y = 0; y < height / 2; y++) memset(toColour + INT64(y) * pitch, 128, width);
    }
    scalePlane(picture, fromWidth, fromHeight, to + INT64(top) * pitch + left, pitch, shownWidth, shownHeight, 1);
    scalePlane(colour, fromWidth / 2, fromHeight / 2, toColour + INT64(top / 2) * pitch + left, pitch, shownWidth / 2,
               shownHeight / 2, 2);
}

// The "not connected" picture lies next to this DLL as 1080p NV12. Without it: plain dark grey.
std::vector<BYTE> loadIdlePicture(UINT32 width, UINT32 height) {
    constexpr UINT32 fileWidth = 1920, fileHeight = 1080;
    std::vector<BYTE> file(fileWidth * fileHeight * 3 / 2);
    std::fill(file.begin(), file.begin() + fileWidth * fileHeight, BYTE(28));
    std::fill(file.begin() + fileWidth * fileHeight, file.end(), BYTE(128));
    std::wstring path(MAX_PATH, L'\0');
    path.resize(GetModuleFileNameW(g_module, path.data(), MAX_PATH));
    path.resize(path.find_last_of(L'\\') + 1);
    std::ifstream stream(path + L"not-connected.nv12", std::ios::binary);
    std::vector<BYTE> loaded(file.size());
    if (stream.read(reinterpret_cast<char*>(loaded.data()), std::streamsize(loaded.size()))) file.swap(loaded);

    std::vector<BYTE> picture(SIZE_T(width) * height * 3 / 2);
    draw(file.data(), fileWidth, fileHeight, picture.data(), LONG(width), width, height);
    return picture;
}

// MARK: Stream

class Stream : public RuntimeClass<RuntimeClassFlags<ClassicCom>,
                                   ChainInterfaces<IMFMediaStream2, IMFMediaStream, IMFMediaEventGenerator>, IKsControl> {
public:
    HRESULT RuntimeClassInitialize(IMFMediaSource* source, int camera) {
        source_ = source;
        camera_ = camera;
        CHECK(MFCreateAttributes(&attributes_, 4));
        CHECK(attributes_->SetGUID(MF_DEVICESTREAM_STREAM_CATEGORY, PINNAME_VIDEO_CAPTURE));
        CHECK(attributes_->SetUINT32(MF_DEVICESTREAM_STREAM_ID, 0));
        CHECK(attributes_->SetUINT32(MF_DEVICESTREAM_FRAMESERVER_SHARED, 1));
        CHECK(attributes_->SetUINT32(MF_DEVICESTREAM_ATTRIBUTE_FRAMESOURCE_TYPES, MFFrameSourceTypes_Color));
        CHECK(MFCreateEventQueue(&events_));

        std::vector<ComPtr<IMFMediaType>> types;
        std::vector<IMFMediaType*> pointers;
        for (const Format& format : kFormats) {
            ComPtr<IMFMediaType> type;
            CHECK(MFCreateMediaType(&type));
            CHECK(type->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video));
            CHECK(type->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_NV12));
            CHECK(type->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive));
            CHECK(type->SetUINT32(MF_MT_ALL_SAMPLES_INDEPENDENT, TRUE));
            CHECK(type->SetUINT32(MF_MT_DEFAULT_STRIDE, format.width));
            CHECK(type->SetUINT32(MF_MT_AVG_BITRATE, UINT32(std::min<UINT64>(UINT64(format.width) * format.height * 12 * format.fps, UINT32_MAX))));
            CHECK(type->SetUINT32(MF_MT_VIDEO_PRIMARIES, MFVideoPrimaries_BT709));
            CHECK(type->SetUINT32(MF_MT_TRANSFER_FUNCTION, MFVideoTransFunc_709));
            CHECK(type->SetUINT32(MF_MT_YUV_MATRIX, MFVideoTransferMatrix_BT709));
            CHECK(type->SetUINT32(MF_MT_VIDEO_NOMINAL_RANGE, MFNominalRange_16_235));
            CHECK(MFSetAttributeSize(type.Get(), MF_MT_FRAME_SIZE, format.width, format.height));
            CHECK(MFSetAttributeRatio(type.Get(), MF_MT_FRAME_RATE, format.fps, 1));
            CHECK(MFSetAttributeRatio(type.Get(), MF_MT_PIXEL_ASPECT_RATIO, 1, 1));
            types.push_back(type);
            pointers.push_back(type.Get());
        }
        CHECK(MFCreateStreamDescriptor(0, DWORD(pointers.size()), pointers.data(), &descriptor_));
        ComPtr<IMFMediaTypeHandler> handler;
        CHECK(descriptor_->GetMediaTypeHandler(&handler));
        CHECK(handler->SetCurrentMediaType(pointers[0]));

        stop_ = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        asked_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        return stop_ && asked_ ? S_OK : E_OUTOFMEMORY;
    }

    ~Stream() override {
        stopWorker();
        if (stop_) CloseHandle(stop_);
        if (asked_) CloseHandle(asked_);
    }

    IMFStreamDescriptor* descriptor() const { return descriptor_.Get(); }
    IMFAttributes* attributes() const { return attributes_.Get(); }

    HRESULT setAllocator(IUnknown* allocator) {
        std::lock_guard lock(mutex_);
        return allocator->QueryInterface(IID_PPV_ARGS(&allocator_));
    }

    HRESULT start(IMFMediaType* type) {
        stopWorker();
        std::lock_guard lock(mutex_);
        if (!events_) return MF_E_SHUTDOWN;
        if (type) {
            CHECK(MFGetAttributeSize(type, MF_MT_FRAME_SIZE, &width_, &height_));
            UINT32 rate = 60, per = 1;
            MFGetAttributeRatio(type, MF_MT_FRAME_RATE, &rate, &per);
            // At 30 fps every second picture is left out.
            minimumInterval_ = per && rate / per <= 30 ? 25 : 0;
            type_ = type;
        }
        if (!type_) return MF_E_INVALIDMEDIATYPE;
        if (!allocator_) CHECK(MFCreateVideoSampleAllocatorEx(IID_PPV_ARGS(&allocator_)));
        CHECK(allocator_->InitializeSampleAllocator(10, type_.Get()));
        if (!memory_) memory_ = std::make_unique<SharedMemory>(camera_);
        if (Shared* shared = memory_->get()) {
            InterlockedExchange64(&shared->watchedAt[camera_], LONG64(GetTickCount64()));
            InterlockedExchange(&shared->wantedCamera, camera_);
            InterlockedIncrement64(&shared->openedCount);
        }
        idlePicture_ = loadIdlePicture(width_, height_);
        ResetEvent(stop_);
        state_ = MF_STREAM_STATE_RUNNING;
        worker_ = std::thread([this] { run(); });
        return events_->QueueEventParamVar(MEStreamStarted, GUID_NULL, S_OK, nullptr);
    }

    HRESULT stop() {
        stopWorker();
        std::lock_guard lock(mutex_);
        if (!events_) return MF_E_SHUTDOWN;
        if (state_ == MF_STREAM_STATE_STOPPED) return S_OK;
        state_ = MF_STREAM_STATE_STOPPED;
        if (allocator_) allocator_->UninitializeSampleAllocator();
        return events_->QueueEventParamVar(MEStreamStopped, GUID_NULL, S_OK, nullptr);
    }

    void shutDown() {
        stopWorker();
        std::lock_guard lock(mutex_);
        state_ = MF_STREAM_STATE_STOPPED;
        if (events_) events_->Shutdown();
        events_.Reset();
        source_.Reset();
        allocator_.Reset();
    }

    // IMFMediaEventGenerator
    STDMETHODIMP BeginGetEvent(IMFAsyncCallback* callback, IUnknown* state) override {
        const auto events = queue();
        return events ? events->BeginGetEvent(callback, state) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP EndGetEvent(IMFAsyncResult* result, IMFMediaEvent** event) override {
        const auto events = queue();
        return events ? events->EndGetEvent(result, event) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP GetEvent(DWORD flags, IMFMediaEvent** event) override {
        const auto events = queue();
        return events ? events->GetEvent(flags, event) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP QueueEvent(MediaEventType type, REFGUID extended, HRESULT status, const PROPVARIANT* data) override {
        const auto events = queue();
        return events ? events->QueueEventParamVar(type, extended, status, data) : MF_E_SHUTDOWN;
    }

    // IMFMediaStream
    STDMETHODIMP GetMediaSource(IMFMediaSource** source) override {
        if (!source) return E_POINTER;
        std::lock_guard lock(mutex_);
        return source_ ? source_.CopyTo(source) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP GetStreamDescriptor(IMFStreamDescriptor** descriptor) override {
        if (!descriptor) return E_POINTER;
        return descriptor_.CopyTo(descriptor);
    }
    STDMETHODIMP RequestSample(IUnknown* token) override {
        std::lock_guard lock(mutex_);
        if (!events_) return MF_E_SHUTDOWN;
        if (state_ != MF_STREAM_STATE_RUNNING) return MF_E_INVALIDREQUEST;
        requests_.emplace_back(token);
        SetEvent(asked_);
        return S_OK;
    }

    // IMFMediaStream2
    STDMETHODIMP SetStreamState(MF_STREAM_STATE state) override {
        MF_STREAM_STATE current;
        GetStreamState(&current);
        if (state == current) return S_OK;
        if (state == MF_STREAM_STATE_RUNNING) return start(nullptr);
        if (state == MF_STREAM_STATE_STOPPED) return stop();
        return MF_E_INVALID_STATE_TRANSITION;  // A live camera can't pause.
    }
    STDMETHODIMP GetStreamState(MF_STREAM_STATE* state) override {
        if (!state) return E_POINTER;
        std::lock_guard lock(mutex_);
        *state = state_;
        return S_OK;
    }

    // IKsControl
    STDMETHODIMP KsProperty(PKSPROPERTY, ULONG, LPVOID, ULONG, ULONG*) override { return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND); }
    STDMETHODIMP KsMethod(PKSMETHOD, ULONG, LPVOID, ULONG, ULONG*) override { return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND); }
    STDMETHODIMP KsEvent(PKSEVENT, ULONG, LPVOID, ULONG, ULONG*) override { return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND); }

private:
    ComPtr<IMFMediaEventQueue> queue() {
        std::lock_guard lock(mutex_);
        return events_;
    }

    void stopWorker() {
        if (!worker_.joinable()) return;
        SetEvent(stop_);
        worker_.join();
        std::lock_guard lock(mutex_);
        requests_.clear();
    }

    // Answers each request with the next new picture, as soon as it is there.
    void run() {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
        Shared* shared = memory_->get();
        const HANDLE signals[] = {stop_, asked_, memory_->newPicture()};
        const DWORD signalCount = shared && signals[2] ? 3 : 2;
        LONG64 seen = shared ? shared->newest : 0;
        LONG64 sent = seen;
        ULONGLONG seenAt = 0, sentAt = 0;

        while (WaitForMultipleObjects(signalCount, signals, FALSE, kIdleInterval) != WAIT_OBJECT_0) {
            const ULONGLONG now = GetTickCount64();
            const LONG64 newest = shared ? shared->newest : 0;
            if (newest != seen) {
                seen = newest;
                seenAt = now;
            }
            const bool isLive = seenAt && now - seenAt < kPictureTimeout;
            const bool isDue = isLive ? newest != sent && now - sentAt >= minimumInterval_ : now - sentAt >= kIdleInterval - 3;

            ComPtr<IUnknown> token;
            {
                std::lock_guard lock(mutex_);
                if (requests_.empty()) continue;
                if (shared) InterlockedExchange64(&shared->watchedAt[camera_], LONG64(now));
                if (!isDue) continue;
                token = requests_.front();
            }
            if (!deliver(token.Get(), isLive)) continue;
            sent = newest;
            sentAt = now;
            std::lock_guard lock(mutex_);
            requests_.pop_front();
            if (!requests_.empty()) SetEvent(asked_);
        }
    }

    bool deliver(IUnknown* token, bool isLive) {
        ComPtr<IMFSample> sample;
        ComPtr<IMFMediaBuffer> buffer;
        if (FAILED(allocator_->AllocateSample(&sample)) || FAILED(sample->GetBufferByIndex(0, &buffer))) return false;

        ComPtr<IMF2DBuffer2> surface;
        if (SUCCEEDED(buffer.As(&surface))) {
            BYTE *first, *start;
            LONG pitch;
            DWORD length;
            if (FAILED(surface->Lock2DSize(MF2DBuffer_LockFlags_Write, &first, &pitch, &start, &length))) return false;
            fill(first, pitch, isLive);
            surface->Unlock2D();
        } else {
            BYTE* data;
            DWORD size;
            if (FAILED(buffer->Lock(&data, &size, nullptr))) return false;
            const bool fits = size >= width_ * height_ * 3 / 2;
            if (fits) fill(data, LONG(width_), isLive);
            buffer->Unlock();
            if (!fits) return false;
        }
        buffer->SetCurrentLength(width_ * height_ * 3 / 2);
        sample->SetSampleTime(MFGetSystemTime());
        sample->SetSampleDuration(minimumInterval_ ? 333333 : 166667);
        if (token) sample->SetUnknown(MFSampleExtension_Token, token);
        const auto events = queue();
        return events && SUCCEEDED(events->QueueEventParamUnk(MEMediaSample, GUID_NULL, S_OK, sample.Get()));
    }

    void fill(BYTE* to, LONG pitch, bool isLive) {
        Shared* shared = memory_->get();
        // A second try, in case the PC app overtakes while this one is copied.
        for (int attempt = 0; isLive && attempt < 2; attempt++) {
            const LONG64 number = shared->newest;
            const Slot& slot = shared->slots[number % kSlots];
            const UINT32 width = slot.width, height = slot.height;
            if (!width || !height || (width | height) & 1 || width > 3840 || height > 3840 ||
                UINT64(width) * height * 3 / 2 > kMaxPictureSize)
                break;
            draw(memory_->picture(UINT32(number % kSlots)), width, height, to, pitch, width_, height_);
            if (slot.number == number) return;
        }
        if (!isLive) draw(idlePicture_.data(), width_, height_, to, pitch, width_, height_);
    }

    std::mutex mutex_;
    ComPtr<IMFMediaSource> source_;
    ComPtr<IMFAttributes> attributes_;
    ComPtr<IMFMediaEventQueue> events_;
    ComPtr<IMFStreamDescriptor> descriptor_;
    ComPtr<IMFVideoSampleAllocatorEx> allocator_;
    ComPtr<IMFMediaType> type_;
    std::deque<ComPtr<IUnknown>> requests_;
    std::unique_ptr<SharedMemory> memory_;
    std::vector<BYTE> idlePicture_;
    std::thread worker_;
    HANDLE stop_ = nullptr;
    HANDLE asked_ = nullptr;
    MF_STREAM_STATE state_ = MF_STREAM_STATE_STOPPED;
    UINT32 width_ = 0, height_ = 0;
    ULONGLONG minimumInterval_ = 0;
    int camera_ = 0;
};

// MARK: Source

class Source : public RuntimeClass<RuntimeClassFlags<ClassicCom>,
                                   ChainInterfaces<IMFMediaSourceEx, IMFMediaSource, IMFMediaEventGenerator>,
                                   IMFGetService, IKsControl, IMFSampleAllocatorControl> {
public:
    HRESULT RuntimeClassInitialize(IMFAttributes* activatorAttributes, int camera) {
        CHECK(MFCreateAttributes(&attributes_, 4));
        CHECK(activatorAttributes->CopyAllItems(attributes_.Get()));

        // One profile that offers every format to every program.
        ComPtr<IMFSensorProfileCollection> profiles;
        ComPtr<IMFSensorProfile> profile;
        CHECK(MFCreateSensorProfileCollection(&profiles));
        CHECK(MFCreateSensorProfile(KSCAMERAPROFILE_Legacy, 0, nullptr, &profile));
        CHECK(profile->AddProfileFilter(0, L"((RES==;FRT==;SUT==))"));
        CHECK(profiles->AddProfile(profile.Get()));
        CHECK(attributes_->SetUnknown(MF_DEVICEMFT_SENSORPROFILE_COLLECTION, profiles.Get()));

        CHECK(MFCreateEventQueue(&events_));
        CHECK(MakeAndInitialize<Stream>(&stream_, this, camera));
        IMFStreamDescriptor* descriptors[] = {stream_->descriptor()};
        CHECK(MFCreatePresentationDescriptor(1, descriptors, &presentation_));
        return presentation_->SelectStream(0);
    }

    // IMFMediaEventGenerator
    STDMETHODIMP BeginGetEvent(IMFAsyncCallback* callback, IUnknown* state) override {
        const auto events = queue();
        return events ? events->BeginGetEvent(callback, state) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP EndGetEvent(IMFAsyncResult* result, IMFMediaEvent** event) override {
        const auto events = queue();
        return events ? events->EndGetEvent(result, event) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP GetEvent(DWORD flags, IMFMediaEvent** event) override {
        const auto events = queue();
        return events ? events->GetEvent(flags, event) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP QueueEvent(MediaEventType type, REFGUID extended, HRESULT status, const PROPVARIANT* data) override {
        const auto events = queue();
        return events ? events->QueueEventParamVar(type, extended, status, data) : MF_E_SHUTDOWN;
    }

    // IMFMediaSource
    STDMETHODIMP GetCharacteristics(DWORD* characteristics) override {
        if (!characteristics) return E_POINTER;
        *characteristics = MFMEDIASOURCE_IS_LIVE;
        return queue() ? S_OK : MF_E_SHUTDOWN;
    }
    STDMETHODIMP CreatePresentationDescriptor(IMFPresentationDescriptor** descriptor) override {
        if (!descriptor) return E_POINTER;
        *descriptor = nullptr;
        return queue() ? presentation_->Clone(descriptor) : MF_E_SHUTDOWN;
    }
    STDMETHODIMP Start(IMFPresentationDescriptor* descriptor, const GUID* timeFormat, const PROPVARIANT* position) override {
        if (!descriptor || !position) return E_POINTER;
        if (timeFormat && *timeFormat != GUID_NULL) return MF_E_UNSUPPORTED_TIME_FORMAT;
        std::lock_guard lock(starting_);
        const auto events = queue();
        if (!events) return MF_E_SHUTDOWN;

        BOOL isSelected = FALSE;
        ComPtr<IMFStreamDescriptor> stream;
        CHECK(descriptor->GetStreamDescriptorByIndex(0, &isSelected, &stream));
        MF_STREAM_STATE state;
        CHECK(stream_->GetStreamState(&state));
        if (isSelected) {
            ComPtr<IMFMediaTypeHandler> handler;
            ComPtr<IMFMediaType> type;
            CHECK(stream->GetMediaTypeHandler(&handler));
            CHECK(handler->GetCurrentMediaType(&type));
            ComPtr<IMFMediaStream> itself;
            CHECK(stream_.As(&itself));
            CHECK(events->QueueEventParamUnk(wasStarted_ ? MEUpdatedStream : MENewStream, GUID_NULL, S_OK, itself.Get()));
            wasStarted_ = true;
            CHECK(stream_->start(type.Get()));
        } else if (state != MF_STREAM_STATE_STOPPED) {
            CHECK(stream_->stop());
        }
        return queueTime(events.Get(), MESourceStarted);
    }
    STDMETHODIMP Stop() override {
        std::lock_guard lock(starting_);
        const auto events = queue();
        if (!events) return MF_E_SHUTDOWN;
        CHECK(stream_->stop());
        return queueTime(events.Get(), MESourceStopped);
    }
    STDMETHODIMP Pause() override { return MF_E_INVALID_STATE_TRANSITION; }
    STDMETHODIMP Shutdown() override {
        std::lock_guard lock(starting_);
        ComPtr<IMFMediaEventQueue> events;
        {
            std::lock_guard inner(mutex_);
            events.Swap(events_);
        }
        if (!events) return MF_E_SHUTDOWN;
        stream_->shutDown();
        return events->Shutdown();
    }

    // IMFMediaSourceEx
    STDMETHODIMP GetSourceAttributes(IMFAttributes** attributes) override {
        return attributes ? attributes_.CopyTo(attributes) : E_POINTER;
    }
    STDMETHODIMP GetStreamAttributes(DWORD stream, IMFAttributes** attributes) override {
        if (!attributes) return E_POINTER;
        *attributes = nullptr;
        if (stream != 0) return MF_E_INVALIDSTREAMNUMBER;
        return ComPtr<IMFAttributes>(stream_->attributes()).CopyTo(attributes);
    }
    // Pictures come from normal memory, so there is no need for the graphics card here.
    STDMETHODIMP SetD3DManager(IUnknown*) override { return S_OK; }

    // IMFGetService
    STDMETHODIMP GetService(REFGUID, REFIID, LPVOID* object) override {
        if (object) *object = nullptr;
        return MF_E_UNSUPPORTED_SERVICE;
    }

    // IMFSampleAllocatorControl
    STDMETHODIMP SetDefaultAllocator(DWORD stream, IUnknown* allocator) override {
        if (stream != 0) return MF_E_INVALIDSTREAMNUMBER;
        return allocator ? stream_->setAllocator(allocator) : E_POINTER;
    }
    STDMETHODIMP GetAllocatorUsage(DWORD stream, DWORD* inputStream, MFSampleAllocatorUsage* usage) override {
        if (!inputStream || !usage) return E_POINTER;
        if (stream != 0) return MF_E_INVALIDSTREAMNUMBER;
        *inputStream = 0;
        *usage = MFSampleAllocatorUsage_UsesProvidedAllocator;
        return S_OK;
    }

    // IKsControl
    STDMETHODIMP KsProperty(PKSPROPERTY, ULONG, LPVOID, ULONG, ULONG*) override { return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND); }
    STDMETHODIMP KsMethod(PKSMETHOD, ULONG, LPVOID, ULONG, ULONG*) override { return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND); }
    STDMETHODIMP KsEvent(PKSEVENT, ULONG, LPVOID, ULONG, ULONG*) override { return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND); }

private:
    ComPtr<IMFMediaEventQueue> queue() {
        std::lock_guard lock(mutex_);
        return events_;
    }
    static HRESULT queueTime(IMFMediaEventQueue* events, MediaEventType type) {
        PROPVARIANT time{};
        time.vt = VT_I8;
        time.hVal.QuadPart = MFGetSystemTime();
        return events->QueueEventParamVar(type, GUID_NULL, S_OK, &time);
    }

    std::mutex mutex_;     // guards events_
    std::mutex starting_;  // one start, stop or shutdown at a time
    ComPtr<IMFMediaEventQueue> events_;
    ComPtr<IMFAttributes> attributes_;
    ComPtr<IMFPresentationDescriptor> presentation_;
    ComPtr<Stream> stream_;
    bool wasStarted_ = false;
};

// MARK: Activator

// Windows creates this first and asks it for the source. It also has to be a set of attributes.
class Activator : public RuntimeClass<RuntimeClassFlags<ClassicCom>, ChainInterfaces<IMFActivate, IMFAttributes>> {
public:
    HRESULT RuntimeClassInitialize(int camera) {
        camera_ = camera;
        CHECK(MFCreateAttributes(&a_, 4));
        return a_->SetGUID(MFT_TRANSFORM_CLSID_Attribute, kCameraList[camera].id);
    }

    STDMETHODIMP ActivateObject(REFIID id, void** object) override {
        if (!object) return E_POINTER;
        *object = nullptr;
        std::lock_guard lock(mutex_);
        if (!source_) CHECK(MakeAndInitialize<Source>(&source_, a_.Get(), camera_));
        return source_.CopyTo(id, object);
    }
    STDMETHODIMP ShutdownObject() override {
        std::lock_guard lock(mutex_);
        if (source_) source_->Shutdown();
        source_.Reset();
        return S_OK;
    }
    STDMETHODIMP DetachObject() override {
        std::lock_guard lock(mutex_);
        source_.Reset();
        return S_OK;
    }

    // IMFAttributes
    STDMETHODIMP GetItem(REFGUID k, PROPVARIANT* v) override { return a_->GetItem(k, v); }
    STDMETHODIMP GetItemType(REFGUID k, MF_ATTRIBUTE_TYPE* t) override { return a_->GetItemType(k, t); }
    STDMETHODIMP CompareItem(REFGUID k, REFPROPVARIANT v, BOOL* r) override { return a_->CompareItem(k, v, r); }
    STDMETHODIMP Compare(IMFAttributes* o, MF_ATTRIBUTES_MATCH_TYPE t, BOOL* r) override { return a_->Compare(o, t, r); }
    STDMETHODIMP GetUINT32(REFGUID k, UINT32* v) override { return a_->GetUINT32(k, v); }
    STDMETHODIMP GetUINT64(REFGUID k, UINT64* v) override { return a_->GetUINT64(k, v); }
    STDMETHODIMP GetDouble(REFGUID k, double* v) override { return a_->GetDouble(k, v); }
    STDMETHODIMP GetGUID(REFGUID k, GUID* v) override { return a_->GetGUID(k, v); }
    STDMETHODIMP GetStringLength(REFGUID k, UINT32* n) override { return a_->GetStringLength(k, n); }
    STDMETHODIMP GetString(REFGUID k, LPWSTR v, UINT32 s, UINT32* n) override { return a_->GetString(k, v, s, n); }
    STDMETHODIMP GetAllocatedString(REFGUID k, LPWSTR* v, UINT32* n) override { return a_->GetAllocatedString(k, v, n); }
    STDMETHODIMP GetBlobSize(REFGUID k, UINT32* n) override { return a_->GetBlobSize(k, n); }
    STDMETHODIMP GetBlob(REFGUID k, UINT8* v, UINT32 s, UINT32* n) override { return a_->GetBlob(k, v, s, n); }
    STDMETHODIMP GetAllocatedBlob(REFGUID k, UINT8** v, UINT32* n) override { return a_->GetAllocatedBlob(k, v, n); }
    STDMETHODIMP GetUnknown(REFGUID k, REFIID i, LPVOID* v) override { return a_->GetUnknown(k, i, v); }
    STDMETHODIMP SetItem(REFGUID k, REFPROPVARIANT v) override { return a_->SetItem(k, v); }
    STDMETHODIMP DeleteItem(REFGUID k) override { return a_->DeleteItem(k); }
    STDMETHODIMP DeleteAllItems() override { return a_->DeleteAllItems(); }
    STDMETHODIMP SetUINT32(REFGUID k, UINT32 v) override { return a_->SetUINT32(k, v); }
    STDMETHODIMP SetUINT64(REFGUID k, UINT64 v) override { return a_->SetUINT64(k, v); }
    STDMETHODIMP SetDouble(REFGUID k, double v) override { return a_->SetDouble(k, v); }
    STDMETHODIMP SetGUID(REFGUID k, REFGUID v) override { return a_->SetGUID(k, v); }
    STDMETHODIMP SetString(REFGUID k, LPCWSTR v) override { return a_->SetString(k, v); }
    STDMETHODIMP SetBlob(REFGUID k, const UINT8* v, UINT32 s) override { return a_->SetBlob(k, v, s); }
    STDMETHODIMP SetUnknown(REFGUID k, IUnknown* v) override { return a_->SetUnknown(k, v); }
    STDMETHODIMP LockStore() override { return a_->LockStore(); }
    STDMETHODIMP UnlockStore() override { return a_->UnlockStore(); }
    STDMETHODIMP GetCount(UINT32* n) override { return a_->GetCount(n); }
    STDMETHODIMP GetItemByIndex(UINT32 i, GUID* k, PROPVARIANT* v) override { return a_->GetItemByIndex(i, k, v); }
    STDMETHODIMP CopyAllItems(IMFAttributes* to) override { return a_->CopyAllItems(to); }

private:
    std::mutex mutex_;
    ComPtr<IMFAttributes> a_;
    ComPtr<Source> source_;
    int camera_ = 0;
};

class Factory : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IClassFactory> {
public:
    explicit Factory(int camera) : camera_(camera) {}
    STDMETHODIMP CreateInstance(IUnknown* outer, REFIID id, void** object) override {
        if (!object) return E_POINTER;
        *object = nullptr;
        if (outer) return CLASS_E_NOAGGREGATION;
        ComPtr<Activator> activator;
        CHECK(MakeAndInitialize<Activator>(&activator, camera_));
        return activator.CopyTo(id, object);
    }
    STDMETHODIMP LockServer(BOOL) override { return S_OK; }

private:
    int camera_;
};

HRESULT openCamera(const Camera& camera, IMFVirtualCamera** opened) {
    wchar_t id[64];
    StringFromGUID2(camera.id, id, ARRAYSIZE(id));
    return MFCreateVirtualCamera(MFVirtualCameraType_SoftwareCameraSource, MFVirtualCameraLifetime_System,
                                 MFVirtualCameraAccess_CurrentUser, camera.name, id, nullptr, 0, opened);
}

template <typename Action>
HRESULT forEachCamera(Action action) {
    const HRESULT com = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    HRESULT result = MFStartup(MF_VERSION);
    if (SUCCEEDED(result)) {
        for (const Camera& camera : kCameraList) {
            ComPtr<IMFVirtualCamera> opened;
            HRESULT each = openCamera(camera, &opened);
            if (SUCCEEDED(each)) {
                each = action(opened.Get());
                opened->Shutdown();
            }
            if (FAILED(each)) result = each;
        }
        MFShutdown();
    }
    if (SUCCEEDED(com)) CoUninitialize();
    return result;
}

}  // namespace

// Adds both cameras to Windows for the current user. They stay until RemoveCameras.
STDAPI AddCameras() {
    return forEachCamera([](IMFVirtualCamera* camera) { return camera->Start(nullptr); });
}

STDAPI RemoveCameras() {
    return forEachCamera([](IMFVirtualCamera* camera) { return camera->Remove(); });
}

STDAPI DllGetClassObject(REFCLSID wanted, REFIID id, LPVOID* object) {
    if (!object) return E_POINTER;
    *object = nullptr;
    for (int index = 0; index < kCameras; index++) {
        if (wanted == kCameraList[index].id) return Make<Factory>(index).CopyTo(id, object);
    }
    return CLASS_E_CLASSNOTAVAILABLE;
}

STDAPI DllCanUnloadNow() {
    return Module<InProc>::GetModule().GetObjectCount() == 0 ? S_OK : S_FALSE;
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_module = module;
        Module<InProc>::Create();
        DisableThreadLibraryCalls(module);
    }
    return TRUE;
}
