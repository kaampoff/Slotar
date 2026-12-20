#include <windows.h>
#include <cstdint>

extern "C" __declspec(dllexport) std::uint32_t __stdcall slotar_interlocked_exchange32(
    volatile std::uint32_t* target, std::uint32_t value) {
    return static_cast<std::uint32_t>(
        InterlockedExchange(reinterpret_cast<volatile LONG*>(target), static_cast<LONG>(value)));
}

extern "C" __declspec(dllexport) std::uint32_t __stdcall slotar_interlocked_compare_exchange32(
    volatile std::uint32_t* target, std::uint32_t exchange, std::uint32_t comparand) {
    return static_cast<std::uint32_t>(InterlockedCompareExchange(
        reinterpret_cast<volatile LONG*>(target), static_cast<LONG>(exchange),
        static_cast<LONG>(comparand)));
}
