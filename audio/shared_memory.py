"""Общий бинарный протокол с нативным аудиодвижком Slotar.

Модуль не связан с интерфейсом и существующим саундпадом версии 1.4.5.
Он реализует производителя PCM-потока в именованной разделяемой памяти Windows.
"""
from __future__ import annotations

import ctypes
import mmap
import os
from array import array
from typing import Any, Iterable

MAGIC = 0x534C5441
VERSION = 1
HEADER_BYTES = 128
MAX_CHANNELS = 8
SAMPLE_FLOAT_BYTES = 4

MIN_CAPACITY_FRAMES = 1024
MAX_CAPACITY_FRAMES = 1 << 20
DEFAULT_CAPACITY_FRAMES = 32768

FLAG_RESET = 1 << 0
FLAG_BYPASS = 1 << 1
FLAG_STOPPED = 1 << 2

LOCAL_PREFIX = "Local\\SlotarAudio_"
GLOBAL_PREFIX = "Global\\SlotarAudio_"


class SharedMemoryError(RuntimeError):
    """Ошибка разделяемой памяти или несовместимого формата."""


class SharedAudioHeader(ctypes.Structure):
    _fields_ = [
        ("magic", ctypes.c_uint32),
        ("version", ctypes.c_uint32),
        ("sampleRate", ctypes.c_uint32),
        ("channels", ctypes.c_uint32),
        ("capacityFrames", ctypes.c_uint32),
        ("reserved0", ctypes.c_uint32),
        ("writeFrame", ctypes.c_uint32),
        ("readFrame", ctypes.c_uint32),
        ("enabled", ctypes.c_uint32),
        ("producerAlive", ctypes.c_uint32),
        ("generation", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("volume", ctypes.c_float),
        ("reserved1", ctypes.c_uint32),
        ("overruns", ctypes.c_uint64),
        ("underruns", ctypes.c_uint64),
        ("framesWritten", ctypes.c_uint64),
        ("framesRead", ctypes.c_uint64),
        ("reserved2", ctypes.c_uint64 * 5),
    ]


if ctypes.sizeof(SharedAudioHeader) != HEADER_BYTES:
    raise SharedMemoryError(
        f"Размер заголовка SharedAudioHeader={ctypes.sizeof(SharedAudioHeader)}, ожидался {HEADER_BYTES}"
    )


def mapping_name(device_id: str, *, global_namespace: bool = False) -> str:
    """Детерминированное имя отображения для устройства (FNV-1a 64)."""
    value = 1469598103934665603
    for byte in str(device_id).encode("utf-8"):
        value ^= byte
        value = (value * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    prefix = GLOBAL_PREFIX if global_namespace else LOCAL_PREFIX
    return f"{prefix}{value:016x}"


def mapping_size_bytes(capacity_frames: int, channels: int) -> int:
    return HEADER_BYTES + int(capacity_frames) * int(channels) * SAMPLE_FLOAT_BYTES


def _validate_format(sample_rate: int, channels: int, capacity_frames: int) -> None:
    if not (8000 <= int(sample_rate) <= 384000):
        raise ValueError(f"Некорректная частота дискретизации: {sample_rate}")
    if not (1 <= int(channels) <= MAX_CHANNELS):
        raise ValueError(f"Некорректное число каналов: {channels}")
    if not (MIN_CAPACITY_FRAMES <= int(capacity_frames) <= MAX_CAPACITY_FRAMES):
        raise ValueError(f"Некорректная ёмкость кольцевого буфера: {capacity_frames}")


class SharedAudioBuffer:
    """Кольцевой SPSC-буфер в именованной разделяемой памяти Windows."""

    def __init__(
        self,
        name: str,
        sample_rate: int,
        channels: int,
        capacity_frames: int = DEFAULT_CAPACITY_FRAMES,
        *,
        create: bool = True,
        global_namespace: bool = False,
        force_winapi: bool = False,
    ) -> None:
        self.name = str(name)
        if not self.name:
            raise ValueError("Пустое имя общей памяти")
        if global_namespace and self.name.startswith(LOCAL_PREFIX):
            self.name = GLOBAL_PREFIX + self.name[len(LOCAL_PREFIX):]
        if create:
            _validate_format(sample_rate, channels, capacity_frames)
        self.sample_rate = int(sample_rate)
        self.channels = int(channels)
        self.capacity_frames = int(capacity_frames)
        self._total_bytes = mapping_size_bytes(self.capacity_frames, self.channels)
        self._producer = bool(create)
        self._closed = False
        self._mm = None
        self._view = None
        self._samples = None
        self._handle = None
        self._base_address = 0
        self._samples_address = 0
        self._use_winapi = os.name == "nt" and (
            force_winapi or self.name.lower().startswith("global\\")
        )
        if self._use_winapi:
            if create:
                self._create_winapi_mapping()
            else:
                self._open_winapi_mapping()
            self.header = SharedAudioHeader.from_address(self._base_address)
        else:
            try:
                self._mm = mmap.mmap(-1, self._total_bytes, tagname=self.name)
            except OSError as exc:
                raise SharedMemoryError(f"Не удалось открыть общую память {self.name}: {exc}") from exc
            self.header = SharedAudioHeader.from_buffer(self._mm)
            self._view = memoryview(self._mm)
            self._samples = self._view[HEADER_BYTES:].cast("f")
        if create:
            self._initialize_header()
        else:
            self._validate_existing_header()

    @staticmethod
    def _enable_global_privilege() -> None:
        if os.name != "nt":
            return
        try:
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            class LUID(ctypes.Structure):
                _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_long)]

            class LUID_AND_ATTRIBUTES(ctypes.Structure):
                _fields_ = [("Luid", LUID), ("Attributes", ctypes.c_uint32)]

            class TOKEN_PRIVILEGES(ctypes.Structure):
                _fields_ = [
                    ("PrivilegeCount", ctypes.c_uint32),
                    ("Privileges", LUID_AND_ATTRIBUTES * 1),
                ]

            kernel32.GetCurrentProcess.restype = ctypes.c_void_p
            advapi32.OpenProcessToken.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p),
            ]
            advapi32.OpenProcessToken.restype = ctypes.c_int
            advapi32.LookupPrivilegeValueW.argtypes = [
                ctypes.c_wchar_p,
                ctypes.c_wchar_p,
                ctypes.POINTER(LUID),
            ]
            advapi32.LookupPrivilegeValueW.restype = ctypes.c_int
            advapi32.AdjustTokenPrivileges.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.POINTER(TOKEN_PRIVILEGES),
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            advapi32.AdjustTokenPrivileges.restype = ctypes.c_int

            token = ctypes.c_void_p()
            if not advapi32.OpenProcessToken(
                kernel32.GetCurrentProcess(), 0x28, ctypes.byref(token)
            ):
                return
            try:
                luid = LUID()
                if not advapi32.LookupPrivilegeValueW(
                    None, "SeCreateGlobalPrivilege", ctypes.byref(luid)
                ):
                    return
                privileges = TOKEN_PRIVILEGES()
                privileges.PrivilegeCount = 1
                privileges.Privileges[0].Luid = luid
                privileges.Privileges[0].Attributes = 0x2
                advapi32.AdjustTokenPrivileges(token, 0, ctypes.byref(privileges), 0, None, None)
            finally:
                kernel32.CloseHandle(token)
        except Exception:
            return

    def _create_winapi_mapping(self) -> None:
        self._enable_global_privilege()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32.CreateFileMappingW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
        ]
        kernel32.CreateFileMappingW.restype = ctypes.c_void_p
        kernel32.MapViewOfFile.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_size_t,
        ]
        kernel32.MapViewOfFile.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p,
        ]
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = ctypes.c_int
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        class SECURITY_ATTRIBUTES(ctypes.Structure):
            _fields_ = [
                ("nLength", ctypes.c_uint32),
                ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", ctypes.c_int),
            ]

        sddl = "D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;LS)(A;;GA;;;AU)"
        descriptor = ctypes.c_void_p()
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        ):
            raise SharedMemoryError("Не удалось создать дескриптор безопасности общей памяти")
        security = SECURITY_ATTRIBUTES()
        security.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
        security.lpSecurityDescriptor = descriptor
        security.bInheritHandle = 0
        high = (self._total_bytes >> 32) & 0xFFFFFFFF
        low = self._total_bytes & 0xFFFFFFFF
        handle = None
        try:
            handle = kernel32.CreateFileMappingW(
                ctypes.c_void_p(-1),
                ctypes.byref(security),
                0x04,
                high,
                low,
                self.name,
            )
        finally:
            kernel32.LocalFree(descriptor)
        if not handle:
            error = ctypes.get_last_error()
            if error in (5, 1314):
                raise SharedMemoryError(
                    f"Не удалось создать общую память {self.name}: нужны права администратора"
                )
            raise SharedMemoryError(f"Не удалось создать общую память {self.name}: ошибка {error}")
        view = kernel32.MapViewOfFile(handle, 0xF001F, 0, 0, self._total_bytes)
        if not view:
            error = ctypes.get_last_error()
            kernel32.CloseHandle(handle)
            raise SharedMemoryError(f"Не удалось отобразить общую память {self.name}: ошибка {error}")
        self._handle = handle
        self._base_address = int(view)
        self._samples_address = self._base_address + HEADER_BYTES

    def _open_winapi_mapping(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.OpenFileMappingW.restype = ctypes.c_void_p
        kernel32.MapViewOfFile.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_size_t,
        ]
        kernel32.MapViewOfFile.restype = ctypes.c_void_p
        kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        kernel32.UnmapViewOfFile.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenFileMappingW(0xF001F, 0, self.name)
        if not handle:
            raise SharedMemoryError(f"Не удалось открыть общую память {self.name}")
        view = kernel32.MapViewOfFile(handle, 0xF001F, 0, 0, 0)
        if not view:
            kernel32.CloseHandle(handle)
            raise SharedMemoryError(f"Не удалось отобразить общую память {self.name}")
        header = SharedAudioHeader.from_address(int(view))
        if header.magic != MAGIC or header.version != VERSION:
            kernel32.UnmapViewOfFile(view)
            kernel32.CloseHandle(handle)
            raise SharedMemoryError("Неверный формат общей памяти Slotar")
        self._handle = handle
        self._base_address = int(view)
        self._samples_address = self._base_address + HEADER_BYTES
        self.header = header

    @classmethod
    def create(
        cls,
        name: str,
        sample_rate: int,
        channels: int,
        capacity_frames: int = DEFAULT_CAPACITY_FRAMES,
        *,
        global_namespace: bool = False,
        force_winapi: bool = False,
    ) -> "SharedAudioBuffer":
        return cls(
            name,
            sample_rate,
            channels,
            capacity_frames,
            create=True,
            global_namespace=global_namespace,
            force_winapi=force_winapi,
        )

    @classmethod
    def open_existing(
        cls,
        name: str,
        sample_rate: int,
        channels: int,
        capacity_frames: int = DEFAULT_CAPACITY_FRAMES,
        *,
        global_namespace: bool = False,
        force_winapi: bool = False,
    ) -> "SharedAudioBuffer":
        return cls(
            name,
            sample_rate,
            channels,
            capacity_frames,
            create=False,
            global_namespace=global_namespace,
            force_winapi=force_winapi,
        )

    def _initialize_header(self) -> None:
        h = self.header
        h.magic = MAGIC
        h.version = VERSION
        h.sampleRate = self.sample_rate
        h.channels = self.channels
        h.capacityFrames = self.capacity_frames
        h.reserved0 = 0
        h.reserved1 = 0
        h.writeFrame = 0
        h.readFrame = 0
        h.enabled = 1
        h.producerAlive = 1
        h.generation = 1
        h.flags = 0
        h.volume = 1.0
        h.overruns = 0
        h.underruns = 0
        h.framesWritten = 0
        h.framesRead = 0

    def _validate_existing_header(self) -> None:
        h = self.header
        if h.magic != MAGIC or h.version != VERSION:
            self.close()
            raise SharedMemoryError("Неверный формат общей памяти Slotar")
        if (
            int(h.sampleRate) != self.sample_rate
            or int(h.channels) != self.channels
            or int(h.capacityFrames) != self.capacity_frames
        ):
            expected = (h.sampleRate, h.channels, h.capacityFrames)
            self.close()
            raise SharedMemoryError(
                f"Формат общей памяти {expected} не совпадает с запрошенным "
                f"({self.sample_rate}, {self.channels}, {self.capacity_frames})"
            )

    def _ensure_open(self) -> None:
        if self._closed:
            raise SharedMemoryError("Общая память уже закрыта")

    def _write_samples(self, dst_index: int, samples: array, src_index: int, count: int) -> None:
        if count <= 0:
            return
        if self._use_winapi:
            src_address = samples.buffer_info()[0] + src_index * SAMPLE_FLOAT_BYTES
            ctypes.memmove(
                self._samples_address + dst_index * SAMPLE_FLOAT_BYTES,
                src_address,
                count * SAMPLE_FLOAT_BYTES,
            )
        else:
            self._samples[dst_index:dst_index + count] = samples[src_index:src_index + count]

    def _read_samples_into(self, output: array, dst_index: int, src_index: int, count: int) -> None:
        if count <= 0:
            return
        if self._use_winapi:
            dst_address = output.buffer_info()[0] + dst_index * SAMPLE_FLOAT_BYTES
            ctypes.memmove(
                dst_address,
                self._samples_address + src_index * SAMPLE_FLOAT_BYTES,
                count * SAMPLE_FLOAT_BYTES,
            )
        else:
            output[dst_index:dst_index + count] = array(
                "f", self._samples[src_index:src_index + count]
            )

    def write(self, interleaved: Iterable[float] | array) -> int:
        """Записать межканальные сэмплы float32. Возвращает число записанных кадров."""
        self._ensure_open()
        samples = interleaved if isinstance(interleaved, array) and interleaved.typecode == "f" else array("f", interleaved)
        if len(samples) % self.channels != 0:
            raise ValueError("Число сэмплов должно быть кратно числу каналов")
        frame_count = len(samples) // self.channels
        if frame_count == 0:
            return 0
        h = self.header
        capacity = self.capacity_frames
        channels = self.channels
        read_index = int(h.readFrame) & 0xFFFFFFFF
        write_index = int(h.writeFrame) & 0xFFFFFFFF
        used = (write_index - read_index) & 0xFFFFFFFF
        if used > capacity:
            used = capacity
        free = capacity - used
        count = min(frame_count, free)
        if count > 0:
            start = write_index % capacity
            first = min(count, capacity - start)
            src_pos = 0
            dst_pos = start * channels
            first_samples = first * channels
            self._write_samples(dst_pos, samples, src_pos, first_samples)
            if count > first:
                remaining_samples = (count - first) * channels
                self._write_samples(0, samples, first_samples, remaining_samples)
            h.writeFrame = (write_index + count) & 0xFFFFFFFF
            h.framesWritten = int(h.framesWritten) + count
        if count < frame_count:
            h.overruns = int(h.overruns) + (frame_count - count)
        return int(count)

    # Совместимое имя с C++ API.
    write_frames = write

    def read_frames(self, frame_count: int) -> tuple[int, array]:
        """Прочитать кадры. Возвращает (сколько прочитано, межканальный array('f'))."""
        self._ensure_open()
        frame_count = max(0, int(frame_count))
        total = frame_count * self.channels
        output = array("f", [0.0]) * total
        if frame_count == 0:
            return 0, output
        h = self.header
        if int(h.enabled) == 0:
            return 0, output
        capacity = self.capacity_frames
        channels = self.channels
        write_index = int(h.writeFrame) & 0xFFFFFFFF
        read_index = int(h.readFrame) & 0xFFFFFFFF
        available = (write_index - read_index) & 0xFFFFFFFF
        if available > capacity:
            available = capacity
        count = min(frame_count, available)
        if count > 0:
            start = read_index % capacity
            first = min(count, capacity - start)
            first_samples = first * channels
            self._read_samples_into(output, 0, start * channels, first_samples)
            if count > first:
                remaining = (count - first) * channels
                self._read_samples_into(output, first_samples, 0, remaining)
            h.readFrame = (read_index + count) & 0xFFFFFFFF
            h.framesRead = int(h.framesRead) + count
        if count < frame_count:
            h.underruns = int(h.underruns) + (frame_count - count)
        return int(count), output

    def set_enabled(self, enabled: bool) -> None:
        self._ensure_open()
        self.header.enabled = 1 if enabled else 0

    def set_bypass(self, bypass: bool) -> None:
        self._ensure_open()
        current = int(self.header.flags)
        self.header.flags = (current | FLAG_BYPASS) if bypass else (current & ~FLAG_BYPASS)

    def set_volume(self, volume: float) -> None:
        self._ensure_open()
        try:
            value = float(volume)
        except (TypeError, ValueError):
            value = 0.0
        if value != value or value < 0.0:
            value = 0.0
        if value > 4.0:
            value = 4.0
        self.header.volume = value

    def reset(self) -> None:
        self._ensure_open()
        h = self.header
        h.writeFrame = 0
        h.readFrame = 0
        h.generation = (int(h.generation) + 1) & 0xFFFFFFFF
        h.flags = int(h.flags) | FLAG_RESET

    def heartbeat(self, alive: bool = True) -> None:
        self._ensure_open()
        self.header.producerAlive = 1 if alive else 0

    def stats(self) -> dict[str, Any]:
        self._ensure_open()
        h = self.header
        return {
            "sample_rate": int(h.sampleRate),
            "channels": int(h.channels),
            "capacity_frames": int(h.capacityFrames),
            "write_frame": int(h.writeFrame),
            "read_frame": int(h.readFrame),
            "enabled": bool(int(h.enabled)),
            "producer_alive": bool(int(h.producerAlive)),
            "generation": int(h.generation),
            "flags": int(h.flags),
            "volume": float(h.volume),
            "overruns": int(h.overruns),
            "underruns": int(h.underruns),
            "frames_written": int(h.framesWritten),
            "frames_read": int(h.framesRead),
            "buffered_frames": ((int(h.writeFrame) - int(h.readFrame)) & 0xFFFFFFFF)
            if ((int(h.writeFrame) - int(h.readFrame)) & 0xFFFFFFFF) <= int(h.capacityFrames)
            else int(h.capacityFrames),
        }

    def close(self) -> None:
        if self._closed:
            return
        if self._producer:
            try:
                self.header.producerAlive = 0
            except Exception:
                pass
        self._closed = True
        if self._use_winapi:
            header = self.header
            self.header = None
            self._samples = None
            if self._handle:
                try:
                    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                    kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
                    kernel32.UnmapViewOfFile.restype = ctypes.c_int
                    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                    kernel32.CloseHandle.restype = ctypes.c_int
                    if self._base_address:
                        kernel32.UnmapViewOfFile(ctypes.c_void_p(self._base_address))
                    kernel32.CloseHandle(ctypes.c_void_p(self._handle))
                except Exception:
                    pass
            self._handle = None
            self._base_address = 0
            self._samples_address = 0
            del header
            return
        try:
            self._samples.release()
        except Exception:
            pass
        try:
            self._view.release()
        except Exception:
            pass
        try:
            ctypes.c_void_p.from_buffer(self._mm)
        except Exception:
            pass
        try:
            self._mm.close()
        except Exception:
            pass

    def __enter__(self) -> "SharedAudioBuffer":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
