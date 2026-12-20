cmake_minimum_required(VERSION 3.16)
project(SlotarAudioEngine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(SlotarAudioEngine STATIC
    src/SharedAudioBuffer.cpp
    src/AudioMixer.cpp
)
target_include_directories(SlotarAudioEngine PUBLIC include)

if (MSVC)
    target_compile_options(SlotarAudioEngine PRIVATE /W4 /permissive-)
else()
    target_compile_options(SlotarAudioEngine PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(slotar_engine_tests tests/test_engine.cpp)
target_link_libraries(slotar_engine_tests PRIVATE SlotarAudioEngine)

add_executable(slotar_shm_tool tools/slotar_shm_tool.cpp)
target_link_libraries(slotar_shm_tool PRIVATE SlotarAudioEngine)

enable_testing()
add_test(NAME slotar_engine_tests COMMAND slotar_engine_tests)
