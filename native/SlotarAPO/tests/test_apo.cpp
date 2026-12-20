#include "SlotarAPOInterfaces.h"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <new>
#include <string>
#include <vector>

namespace {

const IID kIidIClassFactory = {0x00000001, 0x0000, 0x0000,
                               {0xc0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46}};
const PROPERTYKEY kEndpointGuidKey = {
    {0x1da5d803, 0xd492, 0x4edd, {0x8c, 0x23, 0xe0, 0xc0, 0xff, 0xee, 0x7f, 0x0e}}, 4};

class FakeMediaType final : public IAudioMediaType {
public:
    FakeMediaType() : refCount_(1) {
        format_.wFormatTag = WAVE_FORMAT_IEEE_FLOAT;
        format_.nChannels = 2;
        format_.nSamplesPerSec = 48000;
        format_.wBitsPerSample = 32;
        format_.nBlockAlign = static_cast<WORD>(format_.nChannels * sizeof(float));
        format_.nAvgBytesPerSec = format_.nSamplesPerSec * format_.nBlockAlign;
        format_.cbSize = 0;
    }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppv) override {
        if (ppv == nullptr) return E_POINTER;
        *ppv = nullptr;
        if (IsEqualGUID(riid, IID_IUnknown) || IsEqualGUID(riid, slotar_apo::kIidIAudioMediaType)) {
            *ppv = static_cast<IAudioMediaType*>(this);
            AddRef();
            return S_OK;
        }
        return E_NOINTERFACE;
    }
    ULONG STDMETHODCALLTYPE AddRef() override {
        return static_cast<ULONG>(InterlockedIncrement(&refCount_));
    }
    ULONG STDMETHODCALLTYPE Release() override {
        const LONG count = InterlockedDecrement(&refCount_);
        if (count == 0) {
            delete this;
            return 0;
        }
        return static_cast<ULONG>(count);
    }
    HRESULT STDMETHODCALLTYPE IsCompressedFormat(BOOL* compressed) override {
        if (compressed == nullptr) return E_POINTER;
        *compressed = FALSE;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE IsEqual(IAudioMediaType*, DWORD* flags) override {
        if (flags != nullptr) *flags = 0;
        return S_OK;
    }
    const WAVEFORMATEX* STDMETHODCALLTYPE GetAudioFormat() override { return &format_; }
    HRESULT STDMETHODCALLTYPE GetUncompressedAudioFormat(UNCOMPRESSEDAUDIOFORMAT*) override {
        return E_NOTIMPL;
    }

    WAVEFORMATEX format_;

private:
    volatile LONG refCount_;
};

class FakePropertyStore final : public IPropertyStore {
public:
    FakePropertyStore(const wchar_t* guid, volatile LONG* ownerCount)
        : guid_(guid), refCount_(1), ownerCount_(ownerCount) {
        InterlockedIncrement(ownerCount_);
    }
    ~FakePropertyStore() { InterlockedDecrement(ownerCount_); }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppv) override {
        if (ppv == nullptr) return E_POINTER;
        *ppv = nullptr;
        if (IsEqualGUID(riid, IID_IUnknown) || IsEqualGUID(riid, IID_IPropertyStore)) {
            *ppv = static_cast<IPropertyStore*>(this);
            AddRef();
            return S_OK;
        }
        return E_NOINTERFACE;
    }
    ULONG STDMETHODCALLTYPE AddRef() override {
        return static_cast<ULONG>(InterlockedIncrement(&refCount_));
    }
    ULONG STDMETHODCALLTYPE Release() override {
        const LONG count = InterlockedDecrement(&refCount_);
        if (count == 0) {
            delete this;
            return 0;
        }
        return static_cast<ULONG>(count);
    }
    HRESULT STDMETHODCALLTYPE GetCount(DWORD* count) override {
        if (count == nullptr) return E_POINTER;
        *count = 1;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetAt(DWORD, PROPERTYKEY* key) override {
        if (key == nullptr) return E_POINTER;
        *key = kEndpointGuidKey;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetValue(REFPROPERTYKEY key, PROPVARIANT* value) override {
        if (value == nullptr) return E_POINTER;
        PropVariantInit(value);
        if (key.fmtid != kEndpointGuidKey.fmtid || key.pid != kEndpointGuidKey.pid) {
            return S_OK;
        }
        const size_t length = guid_.size() + 1;
        auto* copy = static_cast<wchar_t*>(CoTaskMemAlloc(length * sizeof(wchar_t)));
        if (copy == nullptr) return E_OUTOFMEMORY;
        std::wmemcpy(copy, guid_.c_str(), length);
        value->vt = VT_LPWSTR;
        value->pwszVal = copy;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE SetValue(REFPROPERTYKEY, REFPROPVARIANT) override {
        return E_NOTIMPL;
    }
    HRESULT STDMETHODCALLTYPE Commit() override { return S_OK; }

private:
    std::wstring guid_;
    volatile LONG refCount_;
    volatile LONG* ownerCount_;
};

bool approx(float actual, float expected, float tolerance = 1e-4f) {
    return std::fabs(actual - expected) <= tolerance;
}

int failures = 0;

void check(bool condition, const char* message) {
    if (!condition) {
        std::printf("FAIL: %s\n", message);
        ++failures;
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::printf("usage: test_apo <SlotarAPO.dll>\n");
        return 2;
    }
    HMODULE module = LoadLibraryA(argv[1]);
    if (module == nullptr) {
        std::printf("FAIL: cannot load DLL: %s\n", argv[1]);
        return 2;
    }
    using GetClassObjectFn = HRESULT(STDAPICALLTYPE*)(REFCLSID, REFIID, void**);
    auto getClassObject =
        reinterpret_cast<GetClassObjectFn>(GetProcAddress(module, "DllGetClassObject"));
    check(getClassObject != nullptr, "DllGetClassObject exported");
    if (getClassObject == nullptr) return 2;

    IClassFactory* factory = nullptr;
    HRESULT hr = getClassObject(slotar_apo::kSlotarApoClsid, kIidIClassFactory,
                                reinterpret_cast<void**>(&factory));
    check(SUCCEEDED(hr) && factory != nullptr, "class factory created");
    if (factory == nullptr) return 2;

    IAudioProcessingObject* apo = nullptr;
    hr = factory->CreateInstance(nullptr, slotar_apo::kIidIAudioProcessingObject,
                                 reinterpret_cast<void**>(&apo));
    check(SUCCEEDED(hr) && apo != nullptr, "APO instance created");
    factory->Release();
    if (apo == nullptr) return 2;

    IAudioProcessingObjectRT* rt = nullptr;
    hr = apo->QueryInterface(slotar_apo::kIidIAudioProcessingObjectRT,
                             reinterpret_cast<void**>(&rt));
    check(SUCCEEDED(hr) && rt != nullptr, "APORuntime interface available");
    IAudioProcessingObjectConfiguration* config = nullptr;
    hr = apo->QueryInterface(slotar_apo::kIidIAudioProcessingObjectConfiguration,
                             reinterpret_cast<void**>(&config));
    check(SUCCEEDED(hr) && config != nullptr, "configuration interface available");
    IAudioSystemEffects* effects = nullptr;
    hr = apo->QueryInterface(slotar_apo::kIidIAudioSystemEffects,
                             reinterpret_cast<void**>(&effects));
    check(SUCCEEDED(hr) && effects != nullptr, "system effects interface available");
    if (effects != nullptr) effects->Release();
    if (rt == nullptr || config == nullptr) return 2;

    APO_REG_PROPERTIES* props = nullptr;
    hr = apo->GetRegistrationProperties(&props);
    check(SUCCEEDED(hr) && props != nullptr, "registration properties returned");
    if (props != nullptr) {
        check(props->Flags == 15, "registration flags = 15");
        check(props->u32MinInputConnections == 1 && props->u32MaxInputConnections == 1,
              "input connections = 1");
        check(props->u32MinOutputConnections == 1 && props->u32MaxOutputConnections == 1,
              "output connections = 1");
        check(props->iidAPOInterfaceList[0] == slotar_apo::kIidIAudioProcessingObject,
              "APO interface IID");
        CoTaskMemFree(props);
    }

    FakeMediaType* media = new FakeMediaType();
    const wchar_t* guidText = L"{d5c58bbd-bee8-4dd7-b18f-2ea223c511249}";
    const wchar_t* endpointGuid = L"{d5c58bbd-bee8-4dd7-b18f-2ea23c511249}";
    (void)guidText;
    volatile LONG fakeOwnerCount = 0;
    FakePropertyStore* store = new FakePropertyStore(endpointGuid, &fakeOwnerCount);
    APOInitSystemEffects init{};
    init.APOInit.cbSize = sizeof(APOInitSystemEffects);
    init.APOInit.clsid = slotar_apo::kSlotarApoClsid;
    init.pAPOEndpointProperties = store;
    hr = apo->Initialize(sizeof(init), reinterpret_cast<BYTE*>(&init));
    check(SUCCEEDED(hr), "Initialize accepts APOInitSystemEffects");

    const std::string mappingName =
        slotar::make_device_mapping_name("{d5c58bbd-bee8-4dd7-b18f-2ea23c511249}");
    slotar::SharedAudioBuffer buffer;
    check(buffer.create(mappingName, 48000, 1, 4096), "shared buffer created");
    std::vector<float> sound(128, 0.2f);
    check(buffer.write_frames(sound.data(), 128) == 128, "sound frames written");

    APO_CONNECTION_DESCRIPTOR inDesc{};
    APO_CONNECTION_DESCRIPTOR outDesc{};
    inDesc.Type = APO_CONNECTION_BUFFER_TYPE_ALLOCATED;
    inDesc.u32MaxFrameCount = 256;
    inDesc.pFormat = media;
    inDesc.u32Signature = 0x41434453;
    outDesc = inDesc;
    APO_CONNECTION_DESCRIPTOR* inPtr = &inDesc;
    APO_CONNECTION_DESCRIPTOR* outPtr = &outDesc;
    hr = config->LockForProcess(1, &inPtr, 1, &outPtr);
    check(SUCCEEDED(hr), "LockForProcess succeeds");

    const UINT32 frames = 128;
    std::vector<float> voice(frames * 2, 0.1f);
    std::vector<float> output(frames * 2, 0.0f);
    APO_CONNECTION_PROPERTY input{};
    APO_CONNECTION_PROPERTY out{};
    input.pBuffer = reinterpret_cast<UINT_PTR>(voice.data());
    input.u32ValidFrameCount = frames;
    input.u32BufferFlags = BUFFER_VALID;
    input.u32Signature = 0x41435053;
    out.pBuffer = reinterpret_cast<UINT_PTR>(output.data());
    out.u32ValidFrameCount = frames;
    out.u32BufferFlags = BUFFER_INVALID;
    out.u32Signature = 0x41435053;
    APO_CONNECTION_PROPERTY* inputPtr = &input;
    APO_CONNECTION_PROPERTY* outputPtr = &out;
    rt->APOProcess(1, &inputPtr, 1, &outputPtr);
    check(out.u32BufferFlags == BUFFER_VALID, "mixed output is valid");
    check(out.u32ValidFrameCount == frames, "mixed output frame count");
    bool mixed = true;
    for (UINT32 i = 0; i < frames * 2; ++i) {
        if (!approx(output[i], 0.3f)) mixed = false;
    }
    check(mixed, "voice 0.1 + mono sound 0.2 on both stereo channels");

    for (float& value : output) value = 0.0f;
    buffer.set_volume(0.5f);
    check(buffer.write_frames(sound.data(), 128) == 128, "second sound block written");
    rt->APOProcess(1, &inputPtr, 1, &outputPtr);
    check(approx(output[0], 0.2f) && approx(output[1], 0.2f), "volume 0.5 applied");

    buffer.set_volume(1.0f);
    buffer.set_bypass(true);
    check(buffer.write_frames(sound.data(), 128) == 128, "bypass block written");
    rt->APOProcess(1, &inputPtr, 1, &outputPtr);
    check(approx(output[0], 0.1f) && approx(output[127 * 2], 0.1f), "bypass passes voice only");

    buffer.set_bypass(false);
    check(buffer.write_frames(sound.data(), 64) == 64, "silent injection block written");
    std::vector<float> silentOutput(64 * 2, 0.5f);
    APO_CONNECTION_PROPERTY silentInput{};
    silentInput.pBuffer = 0;
    silentInput.u32ValidFrameCount = 64;
    silentInput.u32BufferFlags = BUFFER_SILENT;
    APO_CONNECTION_PROPERTY silentOut{};
    silentOut.pBuffer = reinterpret_cast<UINT_PTR>(silentOutput.data());
    silentOut.u32ValidFrameCount = 64;
    silentOut.u32BufferFlags = BUFFER_INVALID;
    APO_CONNECTION_PROPERTY* silentInPtr = &silentInput;
    APO_CONNECTION_PROPERTY* silentOutPtr = &silentOut;
    rt->APOProcess(1, &silentInPtr, 1, &silentOutPtr);
    check(silentOut.u32BufferFlags == BUFFER_VALID, "silent microphone buffer receives sound");
    check(approx(silentOutput[0], 0.2f) && approx(silentOutput[63 * 2 + 1], 0.2f),
          "silent microphone injection values");

    hr = config->UnlockForProcess();
    check(SUCCEEDED(hr), "UnlockForProcess succeeds");

    buffer.close_handle();
    store->Release();
    media->Release();
    config->Release();
    rt->Release();
    apo->Release();
    FreeLibrary(module);
    if (failures == 0) {
        std::printf("APO selftest: all passed\n");
        return 0;
    }
    std::printf("APO selftest: %d failure(s)\n", failures);
    return 1;
}
