#include "SlotarAPOInterfaces.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <cwchar>
#include <new>
#include <string>
#include <vector>

#include <objbase.h>
#include <winreg.h>

namespace slotar_apo {

namespace {

const IID kIidIClassFactory = {0x00000001, 0x0000, 0x0000,
                               {0xc0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46}};
const PROPERTYKEY kEndpointGuidKey = {
    {0x1da5d803, 0xd492, 0x4edd, {0x8c, 0x23, 0xe0, 0xc0, 0xff, 0xee, 0x7f, 0x0e}}, 4};

std::string wide_to_utf8(const wchar_t* text) {
    if (text == nullptr || *text == L'\0') return std::string();
    const int size = WideCharToMultiByte(CP_UTF8, 0, text, -1, nullptr, 0, nullptr, nullptr);
    if (size <= 1) return std::string();
    std::string result(static_cast<size_t>(size - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text, -1, result.data(), size - 1, nullptr, nullptr);
    return result;
}

std::string normalize_endpoint_id(std::string id) {
    for (char& ch : id) {
        if (ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
    }
    if (!id.empty() && id.front() != '{') id.insert(id.begin(), '{');
    if (!id.empty() && id.back() != '}') id.push_back('}');
    return id;
}

void copy_wstring(wchar_t* destination, const wchar_t* source, size_t count) {
    if (destination == nullptr || count == 0) return;
    wcsncpy(destination, source, count - 1);
    destination[count - 1] = L'\0';
}

LONG set_reg_string(HKEY key, const wchar_t* name, const wchar_t* value) {
    if (key == nullptr || value == nullptr) return ERROR_INVALID_PARAMETER;
    const DWORD bytes = static_cast<DWORD>((wcslen(value) + 1) * sizeof(wchar_t));
    return RegSetValueExW(key, name, 0, REG_SZ, reinterpret_cast<const BYTE*>(value), bytes);
}

LONG set_reg_dword(HKEY key, const wchar_t* name, DWORD value) {
    return RegSetValueExW(key, name, 0, REG_DWORD, reinterpret_cast<const BYTE*>(&value),
                          sizeof(value));
}

std::wstring guid_to_string(const GUID& guid) {
    wchar_t* buffer = nullptr;
    if (FAILED(StringFromCLSID(guid, &buffer)) || buffer == nullptr) return std::wstring();
    std::wstring result(buffer);
    CoTaskMemFree(buffer);
    return result;
}

}  // namespace

SlotarApo::SlotarApo()
    : refCount_(1),
      endpoint_properties_(nullptr),
      sample_rate_(0),
      channels_(0),
      max_frames_(0),
      locked_(false),
      buffer_available_(false) {}

SlotarApo::~SlotarApo() {
    UnlockForProcess();
    if (endpoint_properties_ != nullptr) {
        endpoint_properties_->Release();
        endpoint_properties_ = nullptr;
    }
}

HRESULT STDMETHODCALLTYPE SlotarApo::QueryInterface(REFIID riid, void** ppvObject) {
    if (ppvObject == nullptr) return E_POINTER;
    *ppvObject = nullptr;
    if (IsEqualGUID(riid, IID_IUnknown) || IsEqualGUID(riid, kIidIAudioProcessingObject)) {
        *ppvObject = static_cast<IAudioProcessingObject*>(this);
    } else if (IsEqualGUID(riid, kIidIAudioProcessingObjectRT)) {
        *ppvObject = static_cast<IAudioProcessingObjectRT*>(this);
    } else if (IsEqualGUID(riid, kIidIAudioProcessingObjectConfiguration)) {
        *ppvObject = static_cast<IAudioProcessingObjectConfiguration*>(this);
    } else if (IsEqualGUID(riid, kIidIAudioSystemEffects)) {
        *ppvObject = static_cast<IAudioSystemEffects*>(this);
    } else {
        return E_NOINTERFACE;
    }
    AddRef();
    return S_OK;
}

ULONG STDMETHODCALLTYPE SlotarApo::AddRef() {
    return static_cast<ULONG>(InterlockedIncrement(&refCount_));
}

ULONG STDMETHODCALLTYPE SlotarApo::Release() {
    const LONG count = InterlockedDecrement(&refCount_);
    if (count == 0) {
        delete this;
        return 0;
    }
    return static_cast<ULONG>(count);
}

HRESULT STDMETHODCALLTYPE SlotarApo::Reset() {
    return S_OK;
}

HRESULT STDMETHODCALLTYPE SlotarApo::GetLatency(HNSTIME* pTime) {
    if (pTime == nullptr) return E_POINTER;
    *pTime = 0;
    return S_OK;
}

HRESULT STDMETHODCALLTYPE SlotarApo::GetRegistrationProperties(APO_REG_PROPERTIES** ppRegProps) {
    if (ppRegProps == nullptr) return E_POINTER;
    *ppRegProps = nullptr;
    auto* props = static_cast<APO_REG_PROPERTIES*>(CoTaskMemAlloc(sizeof(APO_REG_PROPERTIES)));
    if (props == nullptr) return E_OUTOFMEMORY;
    std::memset(props, 0, sizeof(APO_REG_PROPERTIES));
    props->clsid = kSlotarApoClsid;
    props->Flags = static_cast<APO_FLAG>(APO_FLAG_INPLACE | APO_FLAG_SAMPLESPERFRAME_MUST_MATCH |
                                         APO_FLAG_FRAMESPERSECOND_MUST_MATCH |
                                         APO_FLAG_BITSPERSAMPLE_MUST_MATCH);
    copy_wstring(props->szFriendlyName, L"Slotar Microphone APO", 256);
    copy_wstring(props->szCopyrightInfo, L"Slotar", 256);
    props->u32MajorVersion = 1;
    props->u32MinorVersion = 0;
    props->u32MinInputConnections = 1;
    props->u32MaxInputConnections = 1;
    props->u32MinOutputConnections = 1;
    props->u32MaxOutputConnections = 1;
    props->u32MaxInstances = 0xFFFFFFFFu;
    props->u32NumAPOInterfaces = 1;
    props->iidAPOInterfaceList[0] = kIidIAudioProcessingObject;
    *ppRegProps = props;
    return S_OK;
}

void SlotarApo::read_endpoint_id(IPropertyStore* store) {
    endpoint_id_.clear();
    mapping_name_.clear();
    if (store == nullptr) return;
    PROPVARIANT value;
    PropVariantInit(&value);
    if (SUCCEEDED(store->GetValue(kEndpointGuidKey, &value))) {
        if (value.vt == VT_LPWSTR && value.pwszVal != nullptr) {
            endpoint_id_ = normalize_endpoint_id(wide_to_utf8(value.pwszVal));
        } else if (value.vt == VT_BSTR && value.bstrVal != nullptr) {
            endpoint_id_ = normalize_endpoint_id(wide_to_utf8(value.bstrVal));
        }
    }
    PropVariantClear(&value);
    if (!endpoint_id_.empty()) {
        mapping_name_ = slotar::make_device_mapping_name(endpoint_id_);
    }
}

HRESULT STDMETHODCALLTYPE SlotarApo::Initialize(UINT32 cbDataSize, BYTE* pbyData) {
    if (pbyData == nullptr) return E_INVALIDARG;
    if (cbDataSize < sizeof(APOInitBaseStruct)) return E_INVALIDARG;
    const auto* init = reinterpret_cast<const APOInitSystemEffects*>(pbyData);
    if (endpoint_properties_ != nullptr) {
        endpoint_properties_->Release();
        endpoint_properties_ = nullptr;
    }
    if (cbDataSize >= sizeof(APOInitSystemEffects) && init->pAPOEndpointProperties != nullptr) {
        endpoint_properties_ = init->pAPOEndpointProperties;
        endpoint_properties_->AddRef();
        read_endpoint_id(endpoint_properties_);
    }
    return S_OK;
}

bool SlotarApo::is_float_format(const WAVEFORMATEX* format) {
    if (format == nullptr) return false;
    if (format->wBitsPerSample != 32) return false;
    if (format->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) return true;
    return format->wFormatTag == WAVE_FORMAT_EXTENSIBLE && format->cbSize >= 22;
}

HRESULT STDMETHODCALLTYPE SlotarApo::IsInputFormatSupported(IAudioMediaType* pOppositeFormat,
                                                             IAudioMediaType* pRequestedInputFormat,
                                                             IAudioMediaType** ppSupportedInputFormat) {
    (void)pOppositeFormat;
    if (ppSupportedInputFormat != nullptr) *ppSupportedInputFormat = nullptr;
    if (pRequestedInputFormat == nullptr) return E_POINTER;
    const WAVEFORMATEX* format = pRequestedInputFormat->GetAudioFormat();
    if (!is_float_format(format)) return S_FALSE;
    if (ppSupportedInputFormat != nullptr) {
        pRequestedInputFormat->AddRef();
        *ppSupportedInputFormat = pRequestedInputFormat;
    }
    return S_OK;
}

HRESULT STDMETHODCALLTYPE SlotarApo::IsOutputFormatSupported(IAudioMediaType* pOppositeFormat,
                                                              IAudioMediaType* pRequestedOutputFormat,
                                                              IAudioMediaType** ppSupportedOutputFormat) {
    (void)pOppositeFormat;
    if (ppSupportedOutputFormat != nullptr) *ppSupportedOutputFormat = nullptr;
    if (pRequestedOutputFormat == nullptr) return E_POINTER;
    const WAVEFORMATEX* format = pRequestedOutputFormat->GetAudioFormat();
    if (!is_float_format(format)) return S_FALSE;
    if (ppSupportedOutputFormat != nullptr) {
        pRequestedOutputFormat->AddRef();
        *ppSupportedOutputFormat = pRequestedOutputFormat;
    }
    return S_OK;
}

HRESULT STDMETHODCALLTYPE SlotarApo::GetInputChannelCount(UINT32* pu32ChannelCount) {
    if (pu32ChannelCount == nullptr) return E_POINTER;
    *pu32ChannelCount = locked_ && channels_ > 0 ? channels_ : 1u;
    return S_OK;
}

HRESULT STDMETHODCALLTYPE SlotarApo::LockForProcess(UINT32 u32NumInputConnections,
                                                      APO_CONNECTION_DESCRIPTOR** ppInputConnections,
                                                      UINT32 u32NumOutputConnections,
                                                      APO_CONNECTION_DESCRIPTOR** ppOutputConnections) {
    if (u32NumInputConnections != 1 || u32NumOutputConnections != 1) return E_INVALIDARG;
    if (ppInputConnections == nullptr || ppOutputConnections == nullptr ||
        ppInputConnections[0] == nullptr || ppOutputConnections[0] == nullptr) {
        return E_POINTER;
    }
    const WAVEFORMATEX* in_format =
        ppInputConnections[0]->pFormat != nullptr ? ppInputConnections[0]->pFormat->GetAudioFormat()
                                                  : nullptr;
    const WAVEFORMATEX* out_format =
        ppOutputConnections[0]->pFormat != nullptr ? ppOutputConnections[0]->pFormat->GetAudioFormat()
                                                   : nullptr;
    if (!is_float_format(in_format) || !is_float_format(out_format)) return E_INVALIDARG;
    if (in_format->nChannels == 0 || in_format->nChannels > 8 || out_format->nChannels == 0 ||
        out_format->nChannels > 8 || in_format->nChannels != out_format->nChannels) {
        return E_INVALIDARG;
    }
    close_buffer();
    channels_ = out_format->nChannels;
    sample_rate_ = out_format->nSamplesPerSec;
    max_frames_ = std::min<UINT32>(ppOutputConnections[0]->u32MaxFrameCount, 1u << 16);
    if (max_frames_ == 0) max_frames_ = 1024;
    locked_ = true;
    if (!mapping_name_.empty()) {
        bool opened = shared_buffer_.open_existing(mapping_name_);
        if (!opened && mapping_name_.rfind("Local\\", 0) == 0) {
            std::string global_name = mapping_name_;
            global_name.replace(0, 6, "Global\\");
            opened = shared_buffer_.open_existing(global_name);
        }
        if (opened) {
            const UINT32 shared_channels = shared_buffer_.channels();
            if (shared_channels >= 1 && shared_channels <= slotar::kMaxChannels) {
                sound_scratch_.assign(static_cast<size_t>(max_frames_) * shared_channels, 0.0f);
                buffer_available_ = true;
            } else {
                shared_buffer_.close_handle();
                buffer_available_ = false;
            }
        }
    }
    return S_OK;
}

void SlotarApo::close_buffer() {
    shared_buffer_.close_handle();
    buffer_available_ = false;
    sound_scratch_.clear();
}

HRESULT STDMETHODCALLTYPE SlotarApo::UnlockForProcess() {
    close_buffer();
    locked_ = false;
    return S_OK;
}

UINT32 STDMETHODCALLTYPE SlotarApo::CalcInputFrames(UINT32 u32OutputFrameCount) {
    return u32OutputFrameCount;
}

UINT32 STDMETHODCALLTYPE SlotarApo::CalcOutputFrames(UINT32 u32InputFrameCount) {
    return u32InputFrameCount;
}

float SlotarApo::sanitize(float value) {
    if (!std::isfinite(value)) return 0.0f;
    if (value > 4.0f) return 4.0f;
    if (value < -4.0f) return -4.0f;
    return value;
}

float SlotarApo::soft_limit(float value) {
    if (value > 1.0f) return 1.0f;
    if (value < -1.0f) return -1.0f;
    const float magnitude = std::fabs(value);
    const float knee = 0.90f;
    if (magnitude <= knee) return value;
    const float headroom = 1.0f - knee;
    const float compressed = knee + headroom * std::tanh((magnitude - knee) / headroom);
    return value < 0.0f ? -compressed : compressed;
}

void STDMETHODCALLTYPE SlotarApo::APOProcess(UINT32 u32NumInputConnections,
                                              APO_CONNECTION_PROPERTY** ppInputConnections,
                                              UINT32 u32NumOutputConnections,
                                              APO_CONNECTION_PROPERTY** ppOutputConnections) {
    if (u32NumInputConnections != 1 || u32NumOutputConnections != 1 ||
        ppInputConnections == nullptr || ppOutputConnections == nullptr ||
        ppInputConnections[0] == nullptr || ppOutputConnections[0] == nullptr) {
        return;
    }
    APO_CONNECTION_PROPERTY* input = ppInputConnections[0];
    APO_CONNECTION_PROPERTY* output = ppOutputConnections[0];
    if (input->u32BufferFlags == BUFFER_INVALID) {
        output->u32BufferFlags = BUFFER_INVALID;
        output->u32ValidFrameCount = 0;
        return;
    }
    const UINT32 frames = input->u32ValidFrameCount;
    output->u32ValidFrameCount = frames;
    if (output->pBuffer == 0 || frames == 0) {
        output->u32BufferFlags = input->u32BufferFlags;
        return;
    }
    float* output_frames = reinterpret_cast<float*>(output->pBuffer);
    const bool input_silent = input->u32BufferFlags == BUFFER_SILENT;
    const float* input_frames =
        input_silent ? nullptr : reinterpret_cast<const float*>(input->pBuffer);
    if (!input_silent && input_frames == nullptr) {
        output->u32BufferFlags = BUFFER_SILENT;
        return;
    }
    const UINT32 channels = channels_ > 0 ? channels_ : 1u;
    bool can_mix = locked_ && buffer_available_ && shared_buffer_.valid() && frames <= max_frames_ &&
                   channels_ > 0 && channels_ <= slotar::kMaxChannels;
    UINT32 got = 0;
    float volume = 1.0f;
    UINT32 sound_channels = 0;
    if (can_mix) {
        slotar::SharedAudioHeader* header = shared_buffer_.header();
        if (header == nullptr) {
            can_mix = false;
        } else if (header->enabled.load(std::memory_order_acquire) == 0u ||
                   (header->flags.load(std::memory_order_acquire) & slotar::kFlagBypass) != 0u) {
            can_mix = false;
        } else {
            const UINT32 capacity = header->capacityFrames;
            const UINT32 write_index = header->writeFrame.load(std::memory_order_acquire);
            const UINT32 read_index = header->readFrame.load(std::memory_order_acquire);
            UINT32 available = write_index - read_index;
            if (available > capacity) available = capacity;
            sound_channels = header->channels;
            if (available > 0 && sound_channels >= 1 && sound_channels <= slotar::kMaxChannels &&
                sound_scratch_.size() >= static_cast<size_t>(frames) * sound_channels) {
                got = shared_buffer_.read_frames(sound_scratch_.data(), frames);
                volume = header->volume.load(std::memory_order_acquire);
                if (!std::isfinite(volume)) volume = 0.0f;
                volume = std::clamp(volume, 0.0f, 4.0f);
            }
        }
    }
    if (got == 0) {
        if (input_silent) {
            output->u32BufferFlags = BUFFER_SILENT;
        } else {
            if (output_frames != input_frames) {
                std::memcpy(output_frames, input_frames,
                            static_cast<size_t>(frames) * channels * sizeof(float));
            }
            output->u32BufferFlags = BUFFER_VALID;
        }
        return;
    }
    const float* sound = sound_scratch_.data();
    for (UINT32 frame = 0; frame < frames; ++frame) {
        const size_t out_base = static_cast<size_t>(frame) * channels;
        if (frame >= got) {
            if (input_silent) {
                for (UINT32 channel = 0; channel < channels; ++channel) {
                    output_frames[out_base + channel] = 0.0f;
                }
            } else if (output_frames != input_frames) {
                for (UINT32 channel = 0; channel < channels; ++channel) {
                    output_frames[out_base + channel] = input_frames[out_base + channel];
                }
            }
            continue;
        }
        const size_t sound_base = static_cast<size_t>(frame) * sound_channels;
        for (UINT32 channel = 0; channel < channels; ++channel) {
            const float voice = input_silent ? 0.0f : sanitize(input_frames[out_base + channel]);
            float effect = 0.0f;
            if (sound_channels == 1) {
                effect = sanitize(sound[sound_base]);
            } else if (channel < sound_channels) {
                effect = sanitize(sound[sound_base + channel]);
            }
            output_frames[out_base + channel] = soft_limit(voice + effect * volume);
        }
    }
    output->u32BufferFlags = BUFFER_VALID;
}

namespace {

class SlotarClassFactory final : public IClassFactory {
public:
    SlotarClassFactory() : refCount_(1) {}

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppv) override {
        if (ppv == nullptr) return E_POINTER;
        *ppv = nullptr;
        if (IsEqualGUID(riid, IID_IUnknown) || IsEqualGUID(riid, kIidIClassFactory)) {
            *ppv = static_cast<IClassFactory*>(this);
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
    HRESULT STDMETHODCALLTYPE CreateInstance(IUnknown* pUnkOuter, REFIID riid, void** ppv) override {
        if (ppv == nullptr) return E_POINTER;
        *ppv = nullptr;
        if (pUnkOuter != nullptr) return CLASS_E_NOAGGREGATION;
        auto* apo = new (std::nothrow) SlotarApo();
        if (apo == nullptr) return E_OUTOFMEMORY;
        const HRESULT hr = apo->QueryInterface(riid, ppv);
        apo->Release();
        return hr;
    }
    HRESULT STDMETHODCALLTYPE LockServer(BOOL lock) override {
        if (lock) {
            InterlockedIncrement(&lockCount_);
        } else {
            InterlockedDecrement(&lockCount_);
        }
        return S_OK;
    }

    static LONG lockCount_;

private:
    volatile LONG refCount_;
};

LONG SlotarClassFactory::lockCount_ = 0;
volatile LONG g_objectCount = 0;

}  // namespace

HRESULT register_com_server(const wchar_t* dll_path) {
    if (dll_path == nullptr || *dll_path == L'\0') return E_INVALIDARG;
    const std::wstring clsid = guid_to_string(kSlotarApoClsid);
    if (clsid.empty()) return E_FAIL;
    const std::wstring clsid_path = L"SOFTWARE\\Classes\\CLSID\\" + clsid;
    HKEY key = nullptr;
    LONG result = RegCreateKeyExW(HKEY_LOCAL_MACHINE, clsid_path.c_str(), 0, nullptr, 0,
                                  KEY_SET_VALUE | KEY_WOW64_64KEY, nullptr, &key, nullptr);
    if (result != ERROR_SUCCESS) return HRESULT_FROM_WIN32(result);
    set_reg_string(key, nullptr, L"Slotar Microphone APO");
    RegCloseKey(key);
    key = nullptr;
    const std::wstring inproc = clsid_path + L"\\InprocServer32";
    result = RegCreateKeyExW(HKEY_LOCAL_MACHINE, inproc.c_str(), 0, nullptr, 0,
                             KEY_SET_VALUE | KEY_WOW64_64KEY, nullptr, &key, nullptr);
    if (result != ERROR_SUCCESS) return HRESULT_FROM_WIN32(result);
    set_reg_string(key, nullptr, dll_path);
    set_reg_string(key, L"ThreadingModel", L"Both");
    RegCloseKey(key);
    key = nullptr;
    const std::wstring apo_path =
        L"SOFTWARE\\Classes\\AudioEngine\\AudioProcessingObjects\\" + clsid;
    result = RegCreateKeyExW(HKEY_LOCAL_MACHINE, apo_path.c_str(), 0, nullptr, 0,
                             KEY_SET_VALUE | KEY_WOW64_64KEY, nullptr, &key, nullptr);
    if (result != ERROR_SUCCESS) return HRESULT_FROM_WIN32(result);
    set_reg_dword(key, L"Flags", 15);
    set_reg_string(key, L"FriendlyName", L"Slotar Microphone APO");
    set_reg_string(key, L"Copyright", L"Slotar");
    set_reg_dword(key, L"MajorVersion", 1);
    set_reg_dword(key, L"MinorVersion", 0);
    set_reg_dword(key, L"MinInputConnections", 1);
    set_reg_dword(key, L"MaxInputConnections", 1);
    set_reg_dword(key, L"MinOutputConnections", 1);
    set_reg_dword(key, L"MaxOutputConnections", 1);
    set_reg_dword(key, L"MaxInstances", 0xFFFFFFFFu);
    set_reg_dword(key, L"NumAPOInterfaces", 1);
    set_reg_string(key, L"APOInterface0", L"{FD7F2B29-24D0-4B5C-B177-592C39F9CA10}");
    RegCloseKey(key);
    return S_OK;
}

HRESULT unregister_com_server() {
    const std::wstring clsid = guid_to_string(kSlotarApoClsid);
    if (clsid.empty()) return E_FAIL;
    const std::wstring inproc = L"SOFTWARE\\Classes\\CLSID\\" + clsid + L"\\InprocServer32";
    const std::wstring clsid_path = L"SOFTWARE\\Classes\\CLSID\\" + clsid;
    const std::wstring apo_path =
        L"SOFTWARE\\Classes\\AudioEngine\\AudioProcessingObjects\\" + clsid;
    RegDeleteKeyExW(HKEY_LOCAL_MACHINE, inproc.c_str(), KEY_WOW64_64KEY, 0);
    RegDeleteKeyExW(HKEY_LOCAL_MACHINE, clsid_path.c_str(), KEY_WOW64_64KEY, 0);
    RegDeleteKeyExW(HKEY_LOCAL_MACHINE, apo_path.c_str(), KEY_WOW64_64KEY, 0);
    return S_OK;
}

}  // namespace slotar_apo

extern "C" __declspec(dllexport) HRESULT STDAPICALLTYPE DllCanUnloadNow() {
    return S_OK;
}

extern "C" __declspec(dllexport) HRESULT STDAPICALLTYPE DllGetClassObject(REFCLSID rclsid,
                                                                           REFIID riid,
                                                                           void** ppv) {
    if (ppv == nullptr) return E_POINTER;
    *ppv = nullptr;
    if (!IsEqualGUID(rclsid, slotar_apo::kSlotarApoClsid)) return CLASS_E_CLASSNOTAVAILABLE;
    auto* factory = new (std::nothrow) slotar_apo::SlotarClassFactory();
    if (factory == nullptr) return E_OUTOFMEMORY;
    const HRESULT hr = factory->QueryInterface(riid, ppv);
    factory->Release();
    return hr;
}

extern "C" __declspec(dllexport) HRESULT STDAPICALLTYPE DllRegisterServer() {
    wchar_t path[MAX_PATH];
    const DWORD length = GetModuleFileNameW(nullptr, path, MAX_PATH);
    if (length == 0 || length >= MAX_PATH) return HRESULT_FROM_WIN32(GetLastError());
    return slotar_apo::register_com_server(path);
}

extern "C" __declspec(dllexport) HRESULT STDAPICALLTYPE DllUnregisterServer() {
    return slotar_apo::unregister_com_server();
}
