#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <string>

namespace slotar {

constexpr uint32_t kAudioProtocolMagic = 0x534C5441u;  // "SLTA"
constexpr uint32_t kAudioProtocolVersion = 1u;
constexpr uint32_t kAudioHeaderBytes = 128u;
constexpr uint32_t kMaxChannels = 8u;
constexpr uint32_t kMinCapacityFrames = 1024u;
constexpr uint32_t kMaxCapacityFrames = 1u << 20;

constexpr uint32_t kFlagReset = 1u << 0;
constexpr uint32_t kFlagBypass = 1u << 1;
constexpr uint32_t kFlagStopped = 1u << 2;

// Fixed binary protocol shared by Python (ctypes) and C++.
// All mutable indices are accessed with acquire/release operations.
struct alignas(64) SharedAudioHeader {
    uint32_t magic;          // offset 0
    uint32_t version;        // offset 4
    uint32_t sampleRate;     // offset 8
    uint32_t channels;       // offset 12
    uint32_t capacityFrames; // offset 16
    uint32_t reserved0;      // offset 20

    std::atomic<uint32_t> writeFrame;    // offset 24, monotonic frame index
    std::atomic<uint32_t> readFrame;     // offset 28, monotonic frame index
    std::atomic<uint32_t> enabled;       // offset 32
    std::atomic<uint32_t> producerAlive; // offset 36
    std::atomic<uint32_t> generation;    // offset 40
    std::atomic<uint32_t> flags;         // offset 44

    std::atomic<float> volume;           // offset 48
    uint32_t reserved1;                  // offset 52

    std::atomic<uint64_t> overruns;      // offset 56
    std::atomic<uint64_t> underruns;     // offset 64
    std::atomic<uint64_t> framesWritten; // offset 72
    std::atomic<uint64_t> framesRead;    // offset 80
    uint64_t reserved2[5];               // offset 88..127
};

static_assert(sizeof(SharedAudioHeader) == kAudioHeaderBytes, "shared header must stay 128 bytes");
static_assert(offsetof(SharedAudioHeader, writeFrame) == 24);
static_assert(offsetof(SharedAudioHeader, volume) == 48);
static_assert(offsetof(SharedAudioHeader, overruns) == 56);
static_assert(offsetof(SharedAudioHeader, framesRead) == 80);

constexpr size_t samples_offset_bytes() {
    return static_cast<size_t>(kAudioHeaderBytes);
}

inline size_t mapping_size_bytes(uint32_t capacityFrames, uint32_t channels) {
    return samples_offset_bytes() +
           static_cast<size_t>(capacityFrames) * static_cast<size_t>(channels) * sizeof(float);
}

// Stable FNV-1a 64-bit hash used to derive a per-device mapping name.
std::string make_device_mapping_name(const std::string& deviceId);

class SharedAudioBuffer {
public:
    SharedAudioBuffer() = default;
    ~SharedAudioBuffer();
    SharedAudioBuffer(const SharedAudioBuffer&) = delete;
    SharedAudioBuffer& operator=(const SharedAudioBuffer&) = delete;

    bool create(const std::string& mappingName,
                uint32_t sampleRate,
                uint32_t channels,
                uint32_t capacityFrames);
    bool open_existing(const std::string& mappingName);
    void close_handle();

    bool valid() const noexcept { return header_ != nullptr && samples_ != nullptr; }
    SharedAudioHeader* header() noexcept { return header_; }
    const SharedAudioHeader* header() const noexcept { return header_; }
    float* samples() noexcept { return samples_; }
    const float* samples() const noexcept { return samples_; }
    uint32_t sample_rate() const noexcept { return header_ ? header_->sampleRate : 0; }
    uint32_t channels() const noexcept { return header_ ? header_->channels : 0; }
    uint32_t capacity_frames() const noexcept { return header_ ? header_->capacityFrames : 0; }

    // Single-producer API.
    uint32_t write_frames(const float* interleaved, uint32_t frameCount);
    void set_enabled(bool enabled);
    void set_bypass(bool bypass);
    void set_volume(float volume);
    void reset();
    void heartbeat(bool alive = true);

    // Single-consumer API. Always writes frameCount * channels floats to output,
    // filling missing frames with silence. Returns the number of frames read.
    uint32_t read_frames(float* output, uint32_t frameCount);

private:
    void* mappingHandle_ = nullptr;
    SharedAudioHeader* header_ = nullptr;
    float* samples_ = nullptr;
    size_t mappedBytes_ = 0;
    bool producer_ = false;
};

}  // namespace slotar
