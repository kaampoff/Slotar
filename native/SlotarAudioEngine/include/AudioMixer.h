#pragma once

#include <cstdint>
#include <vector>

#include "SharedAudioBuffer.h"

namespace slotar {

// Mixes an external mono/stereo sound stream into the microphone signal.
// The class never allocates in mix_active/process_once: scratch memory is
// reserved in prepare().
class AudioMixer {
public:
    void prepare(uint32_t maxFrames, uint32_t channels);
    void set_volume(float volume);
    void set_bypass(bool bypass);
    void reset_state();

    // Pure mixing kernel for already-consumed sound frames. `sound` may be null.
    // `out` may alias `microphone`.
    void mix_active(const float* microphone,
                    const float* sound,
                    float* output,
                    uint32_t frameCount,
                    uint32_t channels);

    // Copies microphone to output without modifications. Used when no sound is
    // playing (transparent bypass) or when the shared buffer is unavailable.
    static void copy_transparent(const float* microphone,
                                 float* output,
                                 uint32_t frameCount,
                                 uint32_t channels);

    // Convenience one-shot block processor: reads sound from `soundBuffer`,
    // mixes it with microphone and writes output. No dynamic allocations.
    void process_once(SharedAudioBuffer& soundBuffer,
                      const float* microphone,
                      float* output,
                      uint32_t frameCount);

    float current_volume() const noexcept { return currentVolume_; }
    bool bypass() const noexcept { return bypass_; }

private:
    static float sanitize(float value) noexcept;
    static float soft_limit(float value) noexcept;

    std::vector<float> scratch_;
    uint32_t maxFrames_ = 0;
    uint32_t channels_ = 0;
    float targetVolume_ = 1.0f;
    float currentVolume_ = 1.0f;
    bool bypass_ = false;
};

}  // namespace slotar
