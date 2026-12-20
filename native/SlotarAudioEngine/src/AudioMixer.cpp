#include "AudioMixer.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace slotar {

namespace {
constexpr float kLimiterKnee = 0.90f;
constexpr float kVolumeSmoothing = 0.0025f;
}  // namespace

float AudioMixer::sanitize(float value) noexcept {
    if (!std::isfinite(value)) return 0.0f;
    if (value > 4.0f) return 4.0f;
    if (value < -4.0f) return -4.0f;
    return value;
}

float AudioMixer::soft_limit(float value) noexcept {
    if (value > 1.0f) return 1.0f;
    if (value < -1.0f) return -1.0f;
    const float magnitude = std::fabs(value);
    if (magnitude <= kLimiterKnee) return value;
    const float headroom = 1.0f - kLimiterKnee;
    const float compressed = kLimiterKnee + headroom * std::tanh((magnitude - kLimiterKnee) / headroom);
    return value < 0.0f ? -compressed : compressed;
}

void AudioMixer::prepare(uint32_t maxFrames, uint32_t channels) {
    maxFrames_ = std::min<uint32_t>(maxFrames, 1u << 16);
    channels_ = std::clamp<uint32_t>(channels, 1u, kMaxChannels);
    scratch_.assign(static_cast<size_t>(maxFrames_) * channels_, 0.0f);
}

void AudioMixer::set_volume(float volume) {
    if (!std::isfinite(volume)) volume = 0.0f;
    targetVolume_ = std::clamp(volume, 0.0f, 4.0f);
}

void AudioMixer::set_bypass(bool bypass) {
    bypass_ = bypass;
}

void AudioMixer::reset_state() {
    currentVolume_ = targetVolume_;
}

void AudioMixer::copy_transparent(const float* microphone,
                                  float* output,
                                  uint32_t frameCount,
                                  uint32_t channels) {
    if (output == nullptr) return;
    const size_t total = static_cast<size_t>(frameCount) * channels;
    if (microphone != nullptr) {
        if (microphone != output && total > 0) {
            std::memcpy(output, microphone, total * sizeof(float));
        }
    } else if (total > 0) {
        std::memset(output, 0, total * sizeof(float));
    }
}

void AudioMixer::mix_active(const float* microphone,
                            const float* sound,
                            float* output,
                            uint32_t frameCount,
                            uint32_t channels) {
    if (output == nullptr) return;
    channels = std::clamp<uint32_t>(channels, 1u, kMaxChannels);
    if (sound == nullptr || bypass_) {
        copy_transparent(microphone, output, frameCount, channels);
        return;
    }
    for (uint32_t frame = 0; frame < frameCount; ++frame) {
        currentVolume_ += (targetVolume_ - currentVolume_) * kVolumeSmoothing;
        const float volume = std::clamp(currentVolume_, 0.0f, 4.0f);
        for (uint32_t channel = 0; channel < channels; ++channel) {
            const size_t index = static_cast<size_t>(frame) * channels + channel;
            const float voice = microphone ? sanitize(microphone[index]) : 0.0f;
            const float effect = sanitize(sound[index]) * volume;
            output[index] = soft_limit(voice + effect);
        }
    }
}

void AudioMixer::process_once(SharedAudioBuffer& soundBuffer,
                              const float* microphone,
                              float* output,
                              uint32_t frameCount) {
    if (output == nullptr || frameCount == 0) return;
    const uint32_t channels = soundBuffer.channels();
    if (channels < 1 || channels > kMaxChannels || frameCount > maxFrames_ ||
        channels != channels_ || scratch_.size() < static_cast<size_t>(frameCount) * channels) {
        copy_transparent(microphone, output, frameCount, channels > 0 ? channels : 1);
        return;
    }
    const bool bypassFlag = bypass_ ||
                            ((soundBuffer.header()->flags.load(std::memory_order_acquire) & kFlagBypass) != 0u) ||
                            (soundBuffer.header()->enabled.load(std::memory_order_acquire) == 0u);
    if (bypassFlag) {
        copy_transparent(microphone, output, frameCount, channels);
        return;
    }
    const uint32_t got = soundBuffer.read_frames(scratch_.data(), frameCount);
    if (got == 0) {
        copy_transparent(microphone, output, frameCount, channels);
        return;
    }
    mix_active(microphone, scratch_.data(), output, got, channels);
    if (got < frameCount) {
        const size_t offset = static_cast<size_t>(got) * channels;
        copy_transparent(microphone ? microphone + offset : nullptr,
                         output + offset,
                         frameCount - got,
                         channels);
    }
}

}  // namespace slotar
