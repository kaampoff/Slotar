cmake_minimum_required(VERSION 3.16)
project(SlotarAPO LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(SlotarAPO SHARED
    SlotarAPO.cpp
    ../SlotarAudioEngine/src/SharedAudioBuffer.cpp
)
target_include_directories(SlotarAPO PRIVATE
    .
    ../SlotarAudioEngine/include
)
target_link_libraries(SlotarAPO PRIVATE ole32 advapi32)
target_compile_definitions(SlotarAPO PRIVATE UNICODE _UNICODE)
if(MSVC)
    target_compile_options(SlotarAPO PRIVATE /W4 /permissive-)
else()
    target_compile_options(SlotarAPO PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(slotar_apo_selftest
    tests/test_apo.cpp
    ../SlotarAudioEngine/src/SharedAudioBuffer.cpp
)
target_include_directories(slotar_apo_selftest PRIVATE
    .
    ../SlotarAudioEngine/include
)
target_link_libraries(slotar_apo_selftest PRIVATE ole32 advapi32)
