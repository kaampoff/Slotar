cmake_minimum_required(VERSION 3.16)
project(SlotarPcmRing LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(SlotarPcmRing SHARED SlotarPcmRing.cpp)
target_compile_definitions(SlotarPcmRing PRIVATE UNICODE _UNICODE)
if(MSVC)
    target_compile_options(SlotarPcmRing PRIVATE /W4 /permissive-)
else()
    target_compile_options(SlotarPcmRing PRIVATE -Wall -Wextra -Wpedantic)
endif()
