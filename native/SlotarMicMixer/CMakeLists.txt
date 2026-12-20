cmake_minimum_required(VERSION 3.16)
project(SlotarMicMixer LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(SlotarMicMixer SHARED SlotarMicMixer.cpp)
target_compile_definitions(SlotarMicMixer PRIVATE UNICODE _UNICODE)
if(WIN32)
    target_link_libraries(SlotarMicMixer PRIVATE kernel32)
endif()
if(MSVC)
    target_compile_options(SlotarMicMixer PRIVATE /W4 /permissive- /EHsc)
else()
    target_compile_options(SlotarMicMixer PRIVATE -Wall -Wextra -Wpedantic)
endif()
set_target_properties(SlotarMicMixer PROPERTIES
    PREFIX ""
    OUTPUT_NAME "SlotarMicMixer"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/../../src/resources"
    RUNTIME_OUTPUT_DIRECTORY_DEBUG "${CMAKE_CURRENT_SOURCE_DIR}/../../src/resources"
    RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_CURRENT_SOURCE_DIR}/../../src/resources"
)
