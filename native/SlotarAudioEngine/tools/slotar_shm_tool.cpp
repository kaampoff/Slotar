#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

#include "SharedAudioBuffer.h"

using slotar::SharedAudioBuffer;

int main(int argc, char** argv) {
    if (argc < 2) {
        std::cerr << "usage: slotar_shm_tool <producer|consumer> ...\n";
        return 2;
    }
    const std::string command = argv[1];
    if (command == "producer" && argc >= 7) {
        const std::string name = argv[2];
        const uint32_t sampleRate = static_cast<uint32_t>(std::strtoul(argv[3], nullptr, 10));
        const uint32_t channels = static_cast<uint32_t>(std::strtoul(argv[4], nullptr, 10));
        const uint32_t frames = static_cast<uint32_t>(std::strtoul(argv[5], nullptr, 10));
        const uint32_t holdMs = static_cast<uint32_t>(std::strtoul(argv[6], nullptr, 10));
        SharedAudioBuffer buffer;
        if (!buffer.create(name, sampleRate, channels, 4096)) {
            std::cerr << "create failed\n";
            return 1;
        }
        std::vector<float> data(static_cast<size_t>(frames) * channels);
        for (uint32_t frame = 0; frame < frames; ++frame) {
            for (uint32_t channel = 0; channel < channels; ++channel) {
                data[static_cast<size_t>(frame) * channels + channel] =
                    static_cast<float>(frame * 0.25f + channel * 0.5f + 1.0f);
            }
        }
        const uint32_t written = buffer.write_frames(data.data(), frames);
        std::cout << "{\"written\":" << written << ",\"sampleRate\":" << sampleRate
                  << ",\"channels\":" << channels << "}\n";
        std::this_thread::sleep_for(std::chrono::milliseconds(holdMs));
        buffer.close_handle();
        return 0;
    }
    if (command == "consumer" && argc >= 5) {
        const std::string name = argv[2];
        const uint32_t channels = static_cast<uint32_t>(std::strtoul(argv[3], nullptr, 10));
        const uint32_t frames = static_cast<uint32_t>(std::strtoul(argv[4], nullptr, 10));
        SharedAudioBuffer buffer;
        if (!buffer.open_existing(name)) {
            std::cerr << "open failed\n";
            return 1;
        }
        std::vector<float> data(static_cast<size_t>(frames) * channels, 0.0f);
        const uint32_t got = buffer.read_frames(data.data(), frames);
        std::cout << std::setprecision(7);
        std::cout << "{\"got\":" << got << ",\"sampleRate\":" << buffer.sample_rate()
                  << ",\"channels\":" << buffer.channels() << ",\"samples\":[";
        for (size_t i = 0; i < data.size(); ++i) {
            if (i) std::cout << ",";
            std::cout << data[i];
        }
        std::cout << "]}\n";
        return 0;
    }
    std::cerr << "invalid arguments\n";
    return 2;
}
