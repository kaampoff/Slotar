#include "SharedAudioBuffer.h"

#include <windows.h>

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <iomanip>
#include <sstream>

namespace slotar {

namespace {

std::wstring to_wide(const std::string& text) {
    if (text.empty()) return std::wstring();
    int size = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), static_cast<int>(text.size()), nullptr, 0);
    std::wstring result(static_cast<size_t>(size), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), static_cast<int>(text.size()), result.data(), size);
    return result;
}

void write_u32(std::atomic<uint32_t>& field, uint32_t value) {
    field.store(value, std::memory_order_release);
}

}  // namespace

std::string make_device_mapping_name(const std::string& deviceId) {
    uint64_t hash = 1469598103934665603ull;
    for (unsigned char ch : deviceId) {
        hash ^= static_cast<uint64_t>(ch);
        hash *= 1099511628211ull;
    }
    std::ostringstream out;
    out << "Local\\SlotarAudio_" << std::hex << std::setw(16) << std::setfill('0') << hash;
    return out.str();
}

SharedAudioBuffer::~SharedAudioBuffer() {
    close_handle();
}

bool SharedAudioBuffer::create(const std::string& mappingName,
                               uint32_t sampleRate,
                               uint32_t channels,
                               uint32_t capacityFrames) {
    close_handle();
    if (mappingName.empty() || sampleRate < 8000 || sampleRate > 384000 ||
        channels < 1 || channels > kMaxChannels ||
        capacityFrames < kMinCapacityFrames || capacityFrames > kMaxCapacityFrames) {
        return false;
    }
    const size_t bytes = mapping_size_bytes(capacityFrames, channels);
    const std::wstring wideName = to_wide(mappingName);
    HANDLE handle = CreateFileMappingW(
        INVALID_HANDLE_VALUE,
        nullptr,  // default security descriptor: current user ACL
        PAGE_READWRITE,
        static_cast<DWORD>(bytes >> 32),
        static_cast<DWORD>(bytes & 0xFFFFFFFFu),
        wideName.c_str());
    if (handle == nullptr) {
        return false;
    }
    void* view = MapViewOfFile(handle, FILE_MAP_ALL_ACCESS, 0, 0, bytes);
    if (view == nullptr) {
        CloseHandle(handle);
        return false;
    }
    mappingHandle_ = handle;
    header_ = static_cast<SharedAudioHeader*>(view);
    samples_ = reinterpret_cast<float*>(static_cast<std::uint8_t*>(view) + samples_offset_bytes());
    mappedBytes_ = bytes;
    producer_ = true;

    std::memset(view, 0, bytes);
    header_->magic = kAudioProtocolMagic;
    header_->version = kAudioProtocolVersion;
    header_->sampleRate = sampleRate;
    header_->channels = channels;
    header_->capacityFrames = capacityFrames;
    header_->reserved0 = 0;
    header_->reserved1 = 0;
    header_->writeFrame.store(0, std::memory_order_relaxed);
    header_->readFrame.store(0, std::memory_order_relaxed);
    header_->enabled.store(1u, std::memory_order_relaxed);
    header_->producerAlive.store(1u, std::memory_order_release);
    header_->generation.store(1u, std::memory_order_relaxed);
    header_->flags.store(0u, std::memory_order_relaxed);
    header_->volume.store(1.0f, std::memory_order_relaxed);
    header_->overruns.store(0, std::memory_order_relaxed);
    header_->underruns.store(0, std::memory_order_relaxed);
    header_->framesWritten.store(0, std::memory_order_relaxed);
    header_->framesRead.store(0, std::memory_order_relaxed);
    return true;
}

bool SharedAudioBuffer::open_existing(const std::string& mappingName) {
    close_handle();
    if (mappingName.empty()) return false;
    const std::wstring wideName = to_wide(mappingName);
    HANDLE handle = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, wideName.c_str());
    if (handle == nullptr) {
        return false;
    }
    void* view = MapViewOfFile(handle, FILE_MAP_ALL_ACCESS, 0, 0, 0);
    if (view == nullptr) {
        CloseHandle(handle);
        return false;
    }
    auto* header = static_cast<SharedAudioHeader*>(view);
    if (header->magic != kAudioProtocolMagic || header->version != kAudioProtocolVersion ||
        header->channels < 1 || header->channels > kMaxChannels ||
        header->capacityFrames < kMinCapacityFrames || header->capacityFrames > kMaxCapacityFrames ||
        header->sampleRate < 8000 || header->sampleRate > 384000) {
        UnmapViewOfFile(view);
        CloseHandle(handle);
        return false;
    }
    mappingHandle_ = handle;
    header_ = header;
    samples_ = reinterpret_cast<float*>(static_cast<std::uint8_t*>(view) + samples_offset_bytes());
    mappedBytes_ = mapping_size_bytes(header->capacityFrames, header->channels);
    producer_ = false;
    return true;
}

void SharedAudioBuffer::close_handle() {
    if (header_ != nullptr && producer_) {
        header_->producerAlive.store(0u, std::memory_order_release);
    }
    if (header_ != nullptr) {
        UnmapViewOfFile(header_);
    }
    if (mappingHandle_ != nullptr) {
        CloseHandle(static_cast<HANDLE>(mappingHandle_));
    }
    mappingHandle_ = nullptr;
    header_ = nullptr;
    samples_ = nullptr;
    mappedBytes_ = 0;
    producer_ = false;
}

uint32_t SharedAudioBuffer::write_frames(const float* interleaved, uint32_t frameCount) {
    if (!valid() || interleaved == nullptr || frameCount == 0) return 0;
    SharedAudioHeader& h = *header_;
    const uint32_t capacity = h.capacityFrames;
    const uint32_t channels = h.channels;
    const uint32_t readIndex = h.readFrame.load(std::memory_order_acquire);
    const uint32_t writeIndex = h.writeFrame.load(std::memory_order_relaxed);
    uint32_t used = writeIndex - readIndex;
    if (used > capacity) used = capacity;  // recover from a corrupted remote index
    const uint32_t freeFrames = capacity - used;
    const uint32_t count = std::min(frameCount, freeFrames);
    if (count > 0) {
        const uint32_t start = writeIndex % capacity;
        const uint32_t first = std::min(count, capacity - start);
        const size_t sampleOffset = static_cast<size_t>(start) * channels;
        const size_t sampleCount = static_cast<size_t>(count) * channels;
        const size_t firstSamples = static_cast<size_t>(first) * channels;
        std::memcpy(samples_ + sampleOffset, interleaved, firstSamples * sizeof(float));
        if (count > first) {
            const size_t remainingSamples = sampleCount - firstSamples;
            std::memcpy(samples_, interleaved + firstSamples, remainingSamples * sizeof(float));
        }
        h.writeFrame.store(writeIndex + count, std::memory_order_release);
        h.framesWritten.fetch_add(count, std::memory_order_relaxed);
    }
    if (count < frameCount) {
        h.overruns.fetch_add(static_cast<uint64_t>(frameCount - count), std::memory_order_relaxed);
    }
    return count;
}

uint32_t SharedAudioBuffer::read_frames(float* output, uint32_t frameCount) {
    if (output == nullptr || frameCount == 0) return 0;
    const uint32_t channels = header_ ? header_->channels : 0;
    const size_t totalSamples = static_cast<size_t>(frameCount) * channels;
    if (!valid() || channels == 0) {
        if (totalSamples) std::memset(output, 0, totalSamples * sizeof(float));
        return 0;
    }
    SharedAudioHeader& h = *header_;
    if (h.enabled.load(std::memory_order_acquire) == 0u) {
        std::memset(output, 0, totalSamples * sizeof(float));
        return 0;
    }
    const uint32_t capacity = h.capacityFrames;
    const uint32_t writeIndex = h.writeFrame.load(std::memory_order_acquire);
    const uint32_t readIndex = h.readFrame.load(std::memory_order_relaxed);
    uint32_t available = writeIndex - readIndex;
    if (available > capacity) available = capacity;
    const uint32_t count = std::min(frameCount, available);
    if (count > 0) {
        const uint32_t start = readIndex % capacity;
        const uint32_t first = std::min(count, capacity - start);
        const size_t sampleCount = static_cast<size_t>(count) * channels;
        const size_t firstSamples = static_cast<size_t>(first) * channels;
        std::memcpy(output, samples_ + static_cast<size_t>(start) * channels, firstSamples * sizeof(float));
        if (count > first) {
            std::memcpy(output + firstSamples, samples_, (sampleCount - firstSamples) * sizeof(float));
        }
        h.readFrame.store(readIndex + count, std::memory_order_release);
        h.framesRead.fetch_add(count, std::memory_order_relaxed);
    }
    if (count < frameCount) {
        const size_t offset = static_cast<size_t>(count) * channels;
        std::memset(output + offset, 0, (totalSamples - offset) * sizeof(float));
        h.underruns.fetch_add(static_cast<uint64_t>(frameCount - count), std::memory_order_relaxed);
    }
    return count;
}

void SharedAudioBuffer::set_enabled(bool enabled) {
    if (header_) write_u32(header_->enabled, enabled ? 1u : 0u);
}

void SharedAudioBuffer::set_bypass(bool bypass) {
    if (!header_) return;
    const uint32_t current = header_->flags.load(std::memory_order_relaxed);
    const uint32_t updated = bypass ? (current | kFlagBypass) : (current & ~kFlagBypass);
    header_->flags.store(updated, std::memory_order_release);
}

void SharedAudioBuffer::set_volume(float volume) {
    if (!header_) return;
    if (!(volume >= 0.0f)) volume = 0.0f;  // also catches NaN
    header_->volume.store(std::min(volume, 4.0f), std::memory_order_release);
}

void SharedAudioBuffer::reset() {
    if (!header_ || !producer_) return;
    header_->writeFrame.store(0u, std::memory_order_relaxed);
    header_->readFrame.store(0u, std::memory_order_relaxed);
    header_->generation.fetch_add(1u, std::memory_order_release);
    header_->flags.fetch_or(kFlagReset, std::memory_order_release);
}

void SharedAudioBuffer::heartbeat(bool alive) {
    if (!header_ || !producer_) return;
    header_->producerAlive.store(alive ? 1u : 0u, std::memory_order_release);
}

}  // namespace slotar
