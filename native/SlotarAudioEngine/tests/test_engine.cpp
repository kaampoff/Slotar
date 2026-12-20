#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

#include <windows.h>

#include "AudioMixer.h"
#include "SharedAudioBuffer.h"

using slotar::AudioMixer;
using slotar::SharedAudioBuffer;
using slotar::SharedAudioHeader;

namespace {

int failures = 0;

void check(bool condition, const char* what) {
    if (!condition) {
        ++failures;
        std::cerr << "FAIL: " << what << "\n";
    }
}

bool approx_equal(float a, float b, float eps = 1e-5f) {
    return std::fabs(a - b) <= eps;
}

std::string unique_name(const char* suffix) {
    static int counter = 0;
    return std::string("Local\\SlotarEngineTest_") + std::to_string(GetCurrentProcessId()) + "_" +
           std::to_string(++counter) + "_" + suffix;
}

void test_layout() {
    check(sizeof(SharedAudioHeader) == 128, "header size is 128");
    check(slotar::samples_offset_bytes() == 128, "samples offset is 128");
    check(slotar::mapping_size_bytes(1024, 2) == 128 + 1024 * 2 * 4, "mapping size");
    const std::string a = slotar::make_device_mapping_name("device-a");
    const std::string b = slotar::make_device_mapping_name("device-a");
    const std::string c = slotar::make_device_mapping_name("device-b");
    check(a == b, "mapping name deterministic");
    check(a != c, "mapping name differs by device");
    check(a.rfind("Local\\SlotarAudio_", 0) == 0, "mapping name uses Local namespace");
}

void test_ring_and_shared_memory() {
    const std::string name = unique_name("ring");
    SharedAudioBuffer producer;
    check(producer.create(name, 48000, 2, 1024), "create shared buffer");
    check(producer.valid(), "producer valid");
    SharedAudioBuffer consumer;
    check(consumer.open_existing(name), "open shared buffer");
    check(consumer.sample_rate() == 48000 && consumer.channels() == 2 && consumer.capacity_frames() == 1024,
          "metadata roundtrip");

    std::vector<float> input(1200 * 2);
    for (size_t i = 0; i < input.size(); ++i) input[i] = static_cast<float>(i % 97) * 0.01f;
    check(producer.write_frames(input.data(), 1024) == 1024, "fill whole ring");
    check(producer.write_frames(input.data(), 100) == 0, "overrun rejected");
    check(producer.header()->overruns.load() == 100, "overrun counter");

    std::vector<float> output(700 * 2, 0.0f);
    check(consumer.read_frames(output.data(), 700) == 700, "read 700 frames");
    for (size_t i = 0; i < 700 * 2; ++i) {
        if (!approx_equal(output[i], input[i])) {
            check(false, "ring data matches after read");
            break;
        }
    }

    // Drain the remaining frames from the first block.
    std::vector<float> remainder(324 * 2, 0.0f);
    check(consumer.read_frames(remainder.data(), 324) == 324, "drain remaining frames");
    for (size_t i = 0; i < 324 * 2; ++i) {
        if (!approx_equal(remainder[i], input[700 * 2 + i])) {
            check(false, "remaining block matches");
            break;
        }
    }

    // Wrap around the end of the ring buffer.
    check(producer.write_frames(input.data() + 400 * 2, 500) == 500, "write wrapped block");
    std::vector<float> wrapOut(500 * 2, 0.0f);
    check(consumer.read_frames(wrapOut.data(), 500) == 500, "read wrapped block");
    for (size_t i = 0; i < 500 * 2; ++i) {
        if (!approx_equal(wrapOut[i], input[400 * 2 + i])) {
            check(false, "wrapped block matches");
            break;
        }
    }

    // Underrun fills missing frames with silence.
    std::vector<float> shortOut(128 * 2, 7.0f);
    check(consumer.read_frames(shortOut.data(), 128) == 0, "underrun returns 0");
    check(shortOut[0] == 0.0f && shortOut.back() == 0.0f, "underrun fills silence");
    check(consumer.header()->underruns.load() >= 128, "underrun counter");

    // Enabled flag.
    std::vector<float> four(4 * 2, 0.25f);
    check(producer.write_frames(four.data(), 4) == 4, "write 4 frames");
    producer.set_enabled(false);
    std::vector<float> off(4 * 2, 9.0f);
    check(consumer.read_frames(off.data(), 4) == 0, "disabled consumer reads 0");
    check(off[0] == 0.0f, "disabled consumer outputs silence");
    producer.set_enabled(true);
    check(consumer.read_frames(off.data(), 4) == 4, "re-enabled consumer reads frames");

    producer.set_volume(0.5f);
    check(approx_equal(consumer.header()->volume.load(), 0.5f), "volume shared");
    producer.set_bypass(true);
    check((consumer.header()->flags.load() & slotar::kFlagBypass) != 0u, "bypass flag set");
    producer.set_bypass(false);
    check((consumer.header()->flags.load() & slotar::kFlagBypass) == 0u, "bypass flag cleared");

    const uint32_t gen = producer.header()->generation.load();
    producer.reset();
    check(producer.header()->generation.load() == gen + 1, "generation increments on reset");
    check(producer.header()->writeFrame.load() == 0 && producer.header()->readFrame.load() == 0,
          "reset clears indices");

    SharedAudioHeader* rawHeader = producer.header();
    producer.close_handle();
    check(rawHeader != nullptr, "raw header pointer captured before close");
}

void test_mixer() {
    AudioMixer mixer;
    mixer.prepare(256, 2);
    mixer.set_volume(1.0f);
    mixer.reset_state();

    const float mic[] = {0.1f, 0.2f, 0.3f, 0.4f};
    const float sound[] = {0.2f, 0.1f, 0.0f, 0.25f};
    std::vector<float> out(4);
    mixer.mix_active(mic, sound, out.data(), 2, 2);
    check(approx_equal(out[0], 0.3f) && approx_equal(out[1], 0.3f) && approx_equal(out[2], 0.3f) && approx_equal(out[3], 0.65f),
          "simple mix");

    // Bypass is transparent.
    std::vector<float> bypassed(4);
    mixer.set_bypass(true);
    mixer.mix_active(mic, sound, bypassed.data(), 2, 2);
    for (int i = 0; i < 4; ++i) check(approx_equal(bypassed[i], mic[i]), "bypass copies mic");
    mixer.set_bypass(false);

    // NaN/Inf and clipping.
    const float badMic[] = {std::numeric_limits<float>::quiet_NaN(), 4.0f};
    const float badSound[] = {std::numeric_limits<float>::infinity(), 4.0f};
    std::vector<float> limited(2);
    mixer.reset_state();
    mixer.mix_active(badMic, badSound, limited.data(), 1, 2);
    check(std::isfinite(limited[0]) && std::isfinite(limited[1]), "non-finite sanitized");
    check(limited[1] <= 1.0f && limited[1] >= -1.0f, "limiter prevents clipping");

    // In-place processing works.
    std::vector<float> inplace = {0.2f, 0.3f};
    mixer.reset_state();
    mixer.mix_active(inplace.data(), sound, inplace.data(), 1, 2);
    check(approx_equal(inplace[0], 0.4f) && approx_equal(inplace[1], 0.4f), "in-place mix");

    // No sound / empty shared buffer is transparent.
    const std::string name = unique_name("mixer");
    SharedAudioBuffer producer;
    check(producer.create(name, 48000, 2, 1024), "create mixer buffer");
    SharedAudioBuffer consumer;
    check(consumer.open_existing(name), "open mixer buffer");
    mixer.prepare(64, 2);
    std::vector<float> micBlock(8);
    for (int i = 0; i < 8; ++i) micBlock[i] = 0.01f * static_cast<float>(i + 1);
    std::vector<float> result(8, 9.0f);
    mixer.process_once(consumer, micBlock.data(), result.data(), 4);
    for (int i = 0; i < 8; ++i) check(approx_equal(result[i], micBlock[i]), "empty sound bypasses transparently");

    // Sound from shared memory is mixed into microphone.
    const float effect[] = {0.5f, 0.5f, 0.5f, 0.5f};
    check(producer.write_frames(effect, 2) == 2, "write mixer sound");
    mixer.set_volume(1.0f);
    mixer.reset_state();
    mixer.process_once(consumer, micBlock.data(), result.data(), 4);
    check(approx_equal(result[0], micBlock[0] + 0.5f) && approx_equal(result[2], micBlock[2] + 0.5f),
          "shared sound mixed with mic");
    check(approx_equal(result[4], micBlock[4]), "unsounded tail remains untouched");
}

void test_single_consumer_isolation() {
    const std::string nameA = unique_name("A");
    const std::string nameB = unique_name("B");
    SharedAudioBuffer pA, pB, cA, cB;
    check(pA.create(nameA, 48000, 1, 1024) && pB.create(nameB, 44100, 2, 2048), "create two buffers");
    check(cA.open_existing(nameA) && cB.open_existing(nameB), "open two buffers");
    float sampleA = 0.25f, sampleB[2] = {0.5f, -0.5f};
    check(pA.write_frames(&sampleA, 1) == 1 && pB.write_frames(sampleB, 1) == 1, "write to both");
    float readA = 0.0f, readB[2] = {0, 0};
    check(cA.read_frames(&readA, 1) == 1 && cB.read_frames(readB, 1) == 1, "read from both");
    check(approx_equal(readA, 0.25f) && approx_equal(readB[0], 0.5f) && approx_equal(readB[1], -0.5f), "buffers are independent");
}

}  // namespace

int main() {
    test_layout();
    test_ring_and_shared_memory();
    test_mixer();
    test_single_consumer_isolation();
    if (failures == 0) {
        std::cout << "C++ engine tests: all passed\n";
        return 0;
    }
    std::cerr << "C++ engine tests: " << failures << " failure(s)\n";
    return 1;
}
