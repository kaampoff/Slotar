#include "vst24_minimal.h"

#include <windows.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <mutex>
#include <new>
#include <thread>

namespace {

constexpr wchar_t kMappingName[] = L"Local\\SlotarSoundpadPCM";
constexpr std::size_t kMappingBytes = 768008;
constexpr std::size_t kHeaderBytes = 8;
constexpr std::uint32_t kRingFrames = 192000;
constexpr double kSoundpadRate = 48000.0;
constexpr std::uint32_t kRetryIntervalMs = 500;

struct PluginState {
    AEffect effect{};
    audioMasterCallback host = nullptr;
    std::atomic<unsigned long long> process_calls{0};
    std::atomic<float> sample_rate{48000.0f};
    std::atomic<float> gain{1.0f};
    VstInt32 block_size = 0;
    bool opened = false;
    bool active = false;

    std::atomic<void*> view{nullptr};
    std::mutex lifecycle_mutex;
    std::mutex wait_mutex;
    std::condition_variable wait_cv;
    bool stop_requested = false;
    std::thread worker;
    HANDLE mapping_handle = nullptr;

    std::atomic<unsigned long long> frames_mixed{0};
    std::atomic<unsigned long long> frames_bypass{0};
    std::atomic<unsigned long long> mapping_retries{0};
    std::atomic<unsigned long long> overruns{0};
    std::atomic<std::uint32_t> last_available{0};

    double resample_phase = 0.0;
    float last_processed_rate = 0.0f;
    bool had_nonzero_positions = false;
};

void copy_string(void* destination, const char* source, std::size_t max_length) {
    if (destination == nullptr || max_length == 0) return;
    char* out = static_cast<char*>(destination);
    std::size_t index = 0;
    if (source != nullptr) {
        while (source[index] != '\0' && index + 1 < max_length) {
            out[index] = source[index];
            ++index;
        }
    }
    out[index] = '\0';
}

bool append_log_file(const wchar_t* path, const char* message, DWORD bytes) {
    const HANDLE handle = CreateFileW(
        path,
        FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        nullptr,
        OPEN_ALWAYS,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (handle == INVALID_HANDLE_VALUE) return false;
    DWORD ignored = 0;
    WriteFile(handle, message, bytes, &ignored, nullptr);
    CloseHandle(handle);
    return true;
}

void log_line(const char* format, ...) {
    char message[512];
    va_list args;
    va_start(args, format);
    const int written = std::vsnprintf(message, sizeof(message), format, args);
    va_end(args);
    if (written <= 0) return;
    const DWORD bytes = static_cast<DWORD>(
        written < static_cast<int>(sizeof(message)) ? written : static_cast<int>(sizeof(message)) - 1);

    wchar_t program_data[MAX_PATH];
    DWORD program_data_length = GetEnvironmentVariableW(L"ProgramData", program_data, MAX_PATH);
    if (program_data_length == 0 || program_data_length >= MAX_PATH) {
        const wchar_t* fallback = L"C:\\ProgramData";
        program_data_length = static_cast<DWORD>(std::wcslen(fallback));
        std::wcsncpy(program_data, fallback, MAX_PATH - 1);
        program_data[MAX_PATH - 1] = L'\0';
    }
    const wchar_t* slotar_dir = L"\\Slotar";
    if (program_data_length + std::wcslen(slotar_dir) + 1 < MAX_PATH) {
        wchar_t dir_path[MAX_PATH];
        std::wcsncpy(dir_path, program_data, MAX_PATH - 1);
        dir_path[MAX_PATH - 1] = L'\0';
        std::wcsncat(dir_path, slotar_dir, MAX_PATH - std::wcslen(dir_path) - 1);
        const DWORD attributes = GetFileAttributesW(dir_path);
        if (attributes != INVALID_FILE_ATTRIBUTES &&
            (attributes & FILE_ATTRIBUTE_DIRECTORY) != 0) {
            const wchar_t* file_name = L"SlotarMicMixer_load.log";
            if (program_data_length + std::wcslen(slotar_dir) +
                    std::wcslen(file_name) + 2 < MAX_PATH) {
                wchar_t programdata_file[MAX_PATH];
                std::wcsncpy(programdata_file, dir_path, MAX_PATH - 1);
                programdata_file[MAX_PATH - 1] = L'\0';
                std::wcsncat(programdata_file, L"\\", MAX_PATH - std::wcslen(programdata_file) - 1);
                std::wcsncat(programdata_file, file_name, MAX_PATH - std::wcslen(programdata_file) - 1);
                if (append_log_file(programdata_file, message, bytes)) return;
            }
        }
    }

    wchar_t temp_path[MAX_PATH];
    const DWORD length = GetTempPathW(MAX_PATH, temp_path);
    if (length == 0 || length >= MAX_PATH) return;
    wchar_t file_path[MAX_PATH];
    std::wcsncpy(file_path, temp_path, MAX_PATH - 1);
    file_path[MAX_PATH - 1] = L'\0';
    const wchar_t* file_name = L"SlotarMicMixer_load.log";
    if (length + std::wcslen(file_name) + 1 >= MAX_PATH) return;
    std::wcsncat(file_path, file_name, MAX_PATH - std::wcslen(file_path) - 1);
    append_log_file(file_path, message, bytes);
}

std::uint32_t load_u32(const std::uint32_t* pointer) noexcept {
    std::atomic_ref<std::uint32_t> reference(*const_cast<std::uint32_t*>(pointer));
    return reference.load(std::memory_order_acquire);
}

bool cas_u32(std::uint32_t* pointer, std::uint32_t expected, std::uint32_t desired) noexcept {
    std::atomic_ref<std::uint32_t> reference(*pointer);
    return reference.compare_exchange_strong(
        expected, desired, std::memory_order_acq_rel, std::memory_order_acquire);
}

void worker_loop(PluginState* state) noexcept {
    for (;;) {
        {
            std::lock_guard<std::mutex> lock(state->wait_mutex);
            if (state->stop_requested) break;
        }
        if (state->view.load(std::memory_order_relaxed) == nullptr) {
            HANDLE handle = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, kMappingName);
            void* mapped = nullptr;
            if (handle != nullptr) {
                mapped = MapViewOfFile(handle, FILE_MAP_ALL_ACCESS, 0, 0, kMappingBytes);
                if (mapped == nullptr) {
                    CloseHandle(handle);
                    handle = nullptr;
                }
            }
            if (mapped != nullptr) {
                bool published = false;
                {
                    std::lock_guard<std::mutex> lock(state->wait_mutex);
                    if (!state->stop_requested &&
                        state->view.load(std::memory_order_relaxed) == nullptr) {
                        state->mapping_handle = handle;
                        state->view.store(mapped, std::memory_order_release);
                        published = true;
                    }
                }
                if (published) {
                    log_line("mapping opened\n");
                } else {
                    UnmapViewOfFile(mapped);
                    if (handle != nullptr) CloseHandle(handle);
                }
            } else {
                const unsigned long long retries =
                    state->mapping_retries.fetch_add(1, std::memory_order_relaxed) + 1;
                if (retries == 1 || retries % 20 == 0) {
                    log_line("mapping not available retry=%llu\n", retries);
                }
            }
        }
        std::unique_lock<std::mutex> lock(state->wait_mutex);
        if (state->stop_requested) break;
        if (state->view.load(std::memory_order_relaxed) != nullptr) {
            state->wait_cv.wait(lock, [state] { return state->stop_requested; });
            break;
        }
        state->wait_cv.wait_for(
            lock,
            std::chrono::milliseconds(kRetryIntervalMs),
            [state] { return state->stop_requested; });
    }
}

void start_worker(PluginState* state) noexcept {
    std::lock_guard<std::mutex> lock(state->lifecycle_mutex);
    if (state->worker.joinable()) return;
    {
        std::lock_guard<std::mutex> wait_lock(state->wait_mutex);
        state->stop_requested = false;
    }
    try {
        state->worker = std::thread(worker_loop, state);
    } catch (...) {
        log_line("worker start failed\n");
    }
}

void stop_worker(PluginState* state) noexcept {
    std::lock_guard<std::mutex> lock(state->lifecycle_mutex);
    void* first_view = nullptr;
    {
        std::lock_guard<std::mutex> wait_lock(state->wait_mutex);
        first_view = state->view.exchange(nullptr, std::memory_order_acq_rel);
        state->stop_requested = true;
    }
    state->wait_cv.notify_all();
    if (state->worker.joinable()) state->worker.join();
    void* late_view = state->view.exchange(nullptr, std::memory_order_acq_rel);
    if (first_view != nullptr) UnmapViewOfFile(first_view);
    if (late_view != nullptr) UnmapViewOfFile(late_view);
    if (state->mapping_handle != nullptr) {
        CloseHandle(state->mapping_handle);
        state->mapping_handle = nullptr;
    }
}

void copy_channel(float* output, const float* input, VstInt32 sampleFrames) noexcept {
    if (output == nullptr) return;
    const std::size_t bytes = static_cast<std::size_t>(sampleFrames) * sizeof(float);
    if (input == nullptr) {
        std::memset(output, 0, bytes);
        return;
    }
    if (input != output) {
        std::memcpy(output, input, bytes);
    }
}

void copy_channel_tail(
    float* output,
    const float* input,
    VstInt32 from,
    VstInt32 sampleFrames) noexcept {
    if (output == nullptr || from >= sampleFrames) return;
    if (input == output) return;
    if (input == nullptr) {
        for (VstInt32 i = from; i < sampleFrames; ++i) {
            output[i] = 0.0f;
        }
        return;
    }
    for (VstInt32 i = from; i < sampleFrames; ++i) {
        output[i] = input[i];
    }
}

void VSTCALLBACK process_replacing(
    AEffect* effect,
    float** inputs,
    float** outputs,
    VstInt32 sampleFrames) noexcept {
    if (effect == nullptr || effect->object == nullptr || inputs == nullptr ||
        outputs == nullptr || sampleFrames <= 0) {
        return;
    }
    PluginState* state = static_cast<PluginState*>(effect->object);
    state->process_calls.fetch_add(1, std::memory_order_relaxed);

    float* out_left = outputs[0];
    float* out_right = outputs[1];
    const float* in_left = inputs[0];
    const float* in_right = inputs[1];
    const bool mono = (in_right == nullptr) || (out_right == nullptr);

    auto bypass_all = [&]() noexcept {
        state->frames_bypass.fetch_add(
            static_cast<unsigned long long>(sampleFrames), std::memory_order_relaxed);
        copy_channel(out_left, in_left, sampleFrames);
        if (out_right != nullptr) copy_channel(out_right, in_right, sampleFrames);
    };

    void* view = state->view.load(std::memory_order_acquire);
    const float rate = state->sample_rate.load(std::memory_order_relaxed);
    const float gain = state->gain.load(std::memory_order_relaxed);
    if (view == nullptr || rate <= 0.0f || !std::isfinite(rate)) {
        state->last_available.store(0, std::memory_order_relaxed);
        bypass_all();
        return;
    }

    std::uint32_t* header = static_cast<std::uint32_t*>(view);
    const std::uint32_t write_pos = load_u32(header);
    const std::uint32_t read_pos = load_u32(header + 1);
    if (write_pos == 0 && read_pos == 0) {
        if (state->had_nonzero_positions) {
            state->resample_phase = 0.0;
            state->had_nonzero_positions = false;
        }
    } else {
        state->had_nonzero_positions = true;
    }

    if (state->last_processed_rate != rate) {
        state->last_processed_rate = rate;
        state->resample_phase = 0.0;
    }

    const std::uint32_t available = (write_pos - read_pos) & 0xFFFFFFFFu;
    state->last_available.store(available, std::memory_order_relaxed);

    if (available == 0) {
        bypass_all();
        return;
    }
    if (available > kRingFrames) {
        state->overruns.fetch_add(1, std::memory_order_relaxed);
        bypass_all();
        return;
    }

    const std::int16_t* samples = reinterpret_cast<const std::int16_t*>(
        static_cast<const unsigned char*>(view) + kHeaderBytes);

    auto mix_frame = [&](VstInt32 frame_index, float sp_left, float sp_right) noexcept {
        const float mic_left = in_left != nullptr ? in_left[frame_index] : 0.0f;
        float mixed_left = mic_left + sp_left * gain;
        if (mixed_left > 1.0f) mixed_left = 1.0f;
        if (mixed_left < -1.0f) mixed_left = -1.0f;
        if (out_left != nullptr) out_left[frame_index] = mixed_left;
        if (!mono) {
            const float mic_right = in_right != nullptr ? in_right[frame_index] : 0.0f;
            float mixed_right = mic_right + sp_right * gain;
            if (mixed_right > 1.0f) mixed_right = 1.0f;
            if (mixed_right < -1.0f) mixed_right = -1.0f;
            if (out_right != nullptr) out_right[frame_index] = mixed_right;
        }
    };

    std::uint32_t mixed_frames = 0;
    const bool same_rate = std::fabs(rate - 48000.0f) < 0.5f;
    if (same_rate) {
        const std::uint32_t frames_to_mix = std::min<std::uint32_t>(
            available, static_cast<std::uint32_t>(sampleFrames));
        for (std::uint32_t i = 0; i < frames_to_mix; ++i) {
            const std::uint32_t position = read_pos + i;
            const std::uint32_t index = position % kRingFrames;
            float sp_left = static_cast<float>(samples[index * 2]) / 32768.0f;
            const float sp_right = static_cast<float>(samples[index * 2 + 1]) / 32768.0f;
            if (mono) sp_left = 0.5f * (sp_left + sp_right);
            mix_frame(static_cast<VstInt32>(i), sp_left, sp_right);
        }
        mixed_frames = frames_to_mix;
        if (frames_to_mix > 0) {
            if (!cas_u32(header + 1, read_pos, read_pos + frames_to_mix)) {
                state->resample_phase = 0.0;
                state->had_nonzero_positions = false;
            }
        }
    } else {
        const double ratio = kSoundpadRate / static_cast<double>(rate);
        if (!(ratio > 0.0)) {
            bypass_all();
            return;
        }
        double phase = state->resample_phase;
        std::uint32_t consumed = 0;
        const std::uint32_t max_frames = static_cast<std::uint32_t>(sampleFrames);
        while (mixed_frames < max_frames && consumed < available) {
            const std::uint32_t position = read_pos + consumed;
            const std::uint32_t index0 = position % kRingFrames;
            float s0_left = static_cast<float>(samples[index0 * 2]) / 32768.0f;
            float s0_right = static_cast<float>(samples[index0 * 2 + 1]) / 32768.0f;
            float s1_left = s0_left;
            float s1_right = s0_right;
            if (consumed + 1 < available) {
                const std::uint32_t index1 = (position + 1) % kRingFrames;
                s1_left = static_cast<float>(samples[index1 * 2]) / 32768.0f;
                s1_right = static_cast<float>(samples[index1 * 2 + 1]) / 32768.0f;
            }
            const float fraction = static_cast<float>(phase);
            float sp_left = s0_left + (s1_left - s0_left) * fraction;
            const float sp_right = s0_right + (s1_right - s0_right) * fraction;
            if (mono) sp_left = 0.5f * (sp_left + sp_right);
            mix_frame(static_cast<VstInt32>(mixed_frames), sp_left, sp_right);
            ++mixed_frames;
            phase += ratio;
            if (phase >= 1.0) {
                const double whole = std::floor(phase);
                const std::uint32_t remaining = available - consumed;
                if (whole >= static_cast<double>(remaining)) {
                    consumed = available;
                    phase = 0.0;
                } else {
                    consumed += static_cast<std::uint32_t>(whole);
                    phase -= whole;
                }
            }
        }
        if (consumed > 0) {
            if (cas_u32(header + 1, read_pos, read_pos + consumed)) {
                state->resample_phase = phase;
            } else {
                state->resample_phase = 0.0;
                state->had_nonzero_positions = false;
            }
        } else {
            state->resample_phase = phase;
        }
    }

    const VstInt32 mixed_count = static_cast<VstInt32>(mixed_frames);
    state->frames_mixed.fetch_add(mixed_frames, std::memory_order_relaxed);
    state->frames_bypass.fetch_add(
        static_cast<unsigned long long>(sampleFrames - mixed_count),
        std::memory_order_relaxed);
    copy_channel_tail(out_left, in_left, mixed_count, sampleFrames);
    if (!mono) copy_channel_tail(out_right, in_right, mixed_count, sampleFrames);
    if (mono && out_right != nullptr) {
        std::memset(
            out_right, 0, static_cast<std::size_t>(sampleFrames) * sizeof(float));
    }
}

void VSTCALLBACK set_parameter(AEffect* effect, VstInt32 index, float parameter) noexcept {
    if (effect == nullptr || effect->object == nullptr || index != 0) return;
    PluginState* state = static_cast<PluginState*>(effect->object);
    float value = parameter;
    if (!std::isfinite(value) || value < 0.0f) value = 0.0f;
    if (value > 1.0f) value = 1.0f;
    state->gain.store(value, std::memory_order_relaxed);
}

float VSTCALLBACK get_parameter(AEffect* effect, VstInt32 index) noexcept {
    if (effect == nullptr || effect->object == nullptr || index != 0) return 0.0f;
    return static_cast<PluginState*>(effect->object)->gain.load(std::memory_order_relaxed);
}

VstIntPtr VSTCALLBACK dispatcher(
    AEffect* effect,
    VstInt32 opcode,
    VstInt32 index,
    VstIntPtr value,
    void* ptr,
    float opt) noexcept {
    PluginState* state =
        effect != nullptr ? static_cast<PluginState*>(effect->object) : nullptr;
    switch (opcode) {
        case effOpen:
            if (state != nullptr) {
                state->opened = true;
                log_line("effOpen\n");
                start_worker(state);
            }
            return 0;
        case effClose:
            if (state != nullptr) {
                stop_worker(state);
                log_line(
                    "effClose process_calls=%llu frames_mixed=%llu frames_bypass=%llu "
                    "mapping_retries=%llu overruns=%llu last_available=%u\n",
                    state->process_calls.load(std::memory_order_relaxed),
                    state->frames_mixed.load(std::memory_order_relaxed),
                    state->frames_bypass.load(std::memory_order_relaxed),
                    state->mapping_retries.load(std::memory_order_relaxed),
                    state->overruns.load(std::memory_order_relaxed),
                    state->last_available.load(std::memory_order_relaxed));
                effect->object = nullptr;
                delete state;
            }
            return 0;
        case effSetSampleRate:
            if (state != nullptr) {
                if (opt > 0.0f && std::isfinite(opt)) {
                    state->sample_rate.store(opt, std::memory_order_relaxed);
                }
                log_line("effSetSampleRate sample_rate=%.2f\n", static_cast<double>(opt));
            }
            return 0;
        case effSetBlockSize:
            if (state != nullptr) {
                state->block_size = static_cast<VstInt32>(value);
                log_line("effSetBlockSize block_size=%d\n", static_cast<int>(state->block_size));
            }
            return 0;
        case effMainsChanged:
            if (state != nullptr) {
                if (value != 0) {
                    state->active = true;
                    start_worker(state);
                    log_line(
                        "effMainsChanged active=1 process_calls=%llu frames_mixed=%llu "
                        "frames_bypass=%llu mapping_retries=%llu overruns=%llu last_available=%u\n",
                        state->process_calls.load(std::memory_order_relaxed),
                        state->frames_mixed.load(std::memory_order_relaxed),
                        state->frames_bypass.load(std::memory_order_relaxed),
                        state->mapping_retries.load(std::memory_order_relaxed),
                        state->overruns.load(std::memory_order_relaxed),
                        state->last_available.load(std::memory_order_relaxed));
                } else {
                    state->active = false;
                    stop_worker(state);
                    log_line(
                        "effMainsChanged active=0 process_calls=%llu frames_mixed=%llu "
                        "frames_bypass=%llu mapping_retries=%llu overruns=%llu last_available=%u\n",
                        state->process_calls.load(std::memory_order_relaxed),
                        state->frames_mixed.load(std::memory_order_relaxed),
                        state->frames_bypass.load(std::memory_order_relaxed),
                        state->mapping_retries.load(std::memory_order_relaxed),
                        state->overruns.load(std::memory_order_relaxed),
                        state->last_available.load(std::memory_order_relaxed));
                }
            }
            return 0;
        case effGetVendorString:
            copy_string(ptr, "Slotar", 64);
            return 0;
        case effGetProductString:
        case effGetEffectName:
            copy_string(ptr, "Slotar Mic Mixer", 64);
            return 0;
        case effGetVendorVersion:
            return 1000;
        case effGetPlugCategory:
            return kPlugCategEffect;
        case effGetProgramName:
        case effGetProgramNameIndexed:
            copy_string(ptr, "Default", 24);
            return 0;
        case effGetParamName:
            copy_string(ptr, index == 0 ? "Soundpad Level" : "", 64);
            return 0;
        case effGetParamDisplay:
            if (index == 0) {
                const float gain = state != nullptr
                    ? state->gain.load(std::memory_order_relaxed)
                    : 1.0f;
                char text[32];
                std::snprintf(text, sizeof(text), "%d", static_cast<int>(gain * 100.0f + 0.5f));
                copy_string(ptr, text, 64);
            } else {
                copy_string(ptr, "", 64);
            }
            return 0;
        case effGetParamLabel:
            copy_string(ptr, index == 0 ? "%" : "", 64);
            return 0;
        default:
            return 0;
    }
}

AEffect* create_effect(audioMasterCallback audioMaster) noexcept {
    PluginState* state = new (std::nothrow) PluginState();
    if (state == nullptr) return nullptr;
    state->host = audioMaster;
    AEffect& effect = state->effect;
    std::memset(&effect, 0, sizeof(effect));
    effect.magic = kEffectMagic;
    effect.dispatcher = &dispatcher;
    effect.setParameter = &set_parameter;
    effect.getParameter = &get_parameter;
    effect.numPrograms = 1;
    effect.numParams = 1;
    effect.numInputs = 2;
    effect.numOutputs = 2;
    effect.flags = effFlagsCanReplacing;
    effect.ioRatio = 1.0f;
    effect.object = state;
    effect.uniqueID = make_fourcc('S', 'l', 'M', 'x');
    effect.version = 1000;
    effect.processReplacing = &process_replacing;
    return &effect;
}

}  // namespace

extern "C" __declspec(dllexport) AEffect* VSTPluginMain(audioMasterCallback audioMaster) {
    return create_effect(audioMaster);
}
