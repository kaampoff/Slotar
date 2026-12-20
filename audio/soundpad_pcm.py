"""PCM-writer саундпада в Local\\SlotarSoundpadPCM (48 кГц, 16 бит, stereo).

Формат общей памяти:
  offset 0: uint32 write_pos (монотонные кадры)
  offset 4: uint32 read_pos  (монотонные кадры)
  offset 8: int16 samples[...] (interleaved stereo, кольцевой буфер на 4 секунды)

Позиции обновляются через InterlockedExchange/InterlockedCompareExchange.
Writer-поток не использует блокировок вокруг данных.
"""
from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from array import array
from ctypes import wintypes
from pathlib import Path
from typing import Any, Iterable, Callable

from audio.decoder import decode_audio
from audio.resampler import fit_audio

SAMPLE_RATE = 48000
CHANNELS = 2
SAMPLE_BYTES = 2
BUFFER_SECONDS = 4
CAPACITY_FRAMES = SAMPLE_RATE * BUFFER_SECONDS
HEADER_BYTES = 8
MAPPING_NAME = r"Local\SlotarSoundpadPCM"
MAPPING_BYTES = HEADER_BYTES + CAPACITY_FRAMES * CHANNELS * SAMPLE_BYTES

_PAGE_READWRITE = 0x04
_FILE_MAP_ALL_ACCESS = 0xF001F
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def _kernel32() -> Any:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileMappingW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPCWSTR,
    ]
    kernel32.CreateFileMappingW.restype = ctypes.c_void_p
    kernel32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenFileMappingW.restype = ctypes.c_void_p
    kernel32.MapViewOfFile.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_size_t,
    ]
    kernel32.MapViewOfFile.restype = ctypes.c_void_p
    kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    kernel32.UnmapViewOfFile.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def _load_atomics() -> tuple[Callable[[int, int], int] | None, Callable[[int, int, int], int] | None]:
    candidates: list[Path] = []
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidates.append(Path(base) / "resources" / "SlotarPcmRing.dll")
    root = Path(__file__).resolve().parents[1]
    candidates.extend(
        [
            root / "src" / "resources" / "SlotarPcmRing.dll",
            root / "native" / "SlotarPcmRing" / "build" / "SlotarPcmRing.dll",
        ]
    )
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            library = ctypes.WinDLL(str(candidate), use_last_error=True)
            exchange = library.slotar_interlocked_exchange32
            exchange.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            exchange.restype = ctypes.c_uint32
            compare_exchange = library.slotar_interlocked_compare_exchange32
            compare_exchange.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
            compare_exchange.restype = ctypes.c_uint32
        except (OSError, AttributeError):
            continue

        def _exchange(address: int, value: int, fn: Any = exchange) -> int:
            return int(fn(ctypes.c_void_p(address), int(value) & 0xFFFFFFFF))

        def _compare_exchange(address: int, exchange_value: int, comparand: int, fn: Any = compare_exchange) -> int:
            return int(
                fn(
                    ctypes.c_void_p(address),
                    int(exchange_value) & 0xFFFFFFFF,
                    int(comparand) & 0xFFFFFFFF,
                )
            )

        return _exchange, _compare_exchange
    return None, None


_ATOMIC_EXCHANGE, _ATOMIC_CAS = _load_atomics()


class SoundpadPcmMapping:
    """Отображение Local\\SlotarSoundpadPCM с атомарными позициями."""

    def __init__(self, *, create: bool) -> None:
        self._kernel32 = _kernel32()
        self._base = 0
        self._handle: Any = None
        self._closed = False
        if create:
            handle = self._kernel32.CreateFileMappingW(
                _INVALID_HANDLE_VALUE,
                None,
                _PAGE_READWRITE,
                0,
                MAPPING_BYTES,
                MAPPING_NAME,
            )
            if not handle:
                error = ctypes.get_last_error()
                raise OSError(error, f"Не удалось создать {MAPPING_NAME}: ошибка {error}")
        else:
            handle = self._kernel32.OpenFileMappingW(_FILE_MAP_ALL_ACCESS, 0, MAPPING_NAME)
            if not handle:
                error = ctypes.get_last_error()
                raise FileNotFoundError(error, f"Общая память {MAPPING_NAME} не найдена")
        view = self._kernel32.MapViewOfFile(handle, _FILE_MAP_ALL_ACCESS, 0, 0, MAPPING_BYTES)
        if not view:
            error = ctypes.get_last_error()
            self._kernel32.CloseHandle(handle)
            raise OSError(error, f"Не удалось отобразить {MAPPING_NAME}: ошибка {error}")
        self._handle = handle
        self._base = int(view)
        self._write_ptr = ctypes.cast(self._base, ctypes.POINTER(ctypes.c_uint32))
        self._read_ptr = ctypes.cast(self._base + 4, ctypes.POINTER(ctypes.c_uint32))
        self._samples_address = self._base + HEADER_BYTES

    @property
    def samples_address(self) -> int:
        return self._samples_address

    def _load_u32(self, address: int, pointer: Any) -> int:
        if _ATOMIC_CAS is not None:
            return _ATOMIC_CAS(address, 0, 0)
        return int(pointer[0])

    def _store_u32(self, address: int, pointer: Any, value: int) -> int:
        if _ATOMIC_EXCHANGE is not None:
            return _ATOMIC_EXCHANGE(address, value)
        old = int(pointer[0])
        pointer[0] = int(value) & 0xFFFFFFFF
        return old

    def load_write_pos(self) -> int:
        return self._load_u32(self._base, self._write_ptr)

    def load_read_pos(self) -> int:
        return self._load_u32(self._base + 4, self._read_ptr)

    def store_write_pos(self, value: int) -> int:
        return self._store_u32(self._base, self._write_ptr, value)

    def store_read_pos(self, value: int) -> int:
        return self._store_u32(self._base + 4, self._read_ptr, value)

    def reset_positions(self) -> None:
        self.store_write_pos(0)
        self.store_read_pos(0)

    def write_ring(self, pcm: array, start_frame: int, frame_count: int) -> int:
        read_pos = self.load_read_pos()
        write_pos = self.load_write_pos()
        used = (write_pos - read_pos) & 0xFFFFFFFF
        if used > CAPACITY_FRAMES:
            used = CAPACITY_FRAMES
        free_frames = CAPACITY_FRAMES - used
        count = min(int(frame_count), free_frames)
        if count <= 0:
            return 0
        source_address = pcm.buffer_info()[0] + start_frame * CHANNELS * SAMPLE_BYTES
        ring_start = write_pos % CAPACITY_FRAMES
        first = min(count, CAPACITY_FRAMES - ring_start)
        ctypes.memmove(
            self._samples_address + ring_start * CHANNELS * SAMPLE_BYTES,
            source_address,
            first * CHANNELS * SAMPLE_BYTES,
        )
        if count > first:
            ctypes.memmove(
                self._samples_address,
                source_address + first * CHANNELS * SAMPLE_BYTES,
                (count - first) * CHANNELS * SAMPLE_BYTES,
            )
        self.store_write_pos((write_pos + count) & 0xFFFFFFFF)
        return count

    def read_ring(self, max_frames: int) -> array:
        write_pos = self.load_write_pos()
        read_pos = self.load_read_pos()
        available = (write_pos - read_pos) & 0xFFFFFFFF
        if available > CAPACITY_FRAMES:
            available = CAPACITY_FRAMES
        count = min(int(max_frames), available)
        output = array("h", [0]) * (count * CHANNELS)
        if count <= 0:
            return output
        ring_start = read_pos % CAPACITY_FRAMES
        first = min(count, CAPACITY_FRAMES - ring_start)
        output_address = output.buffer_info()[0]
        ctypes.memmove(
            output_address,
            self._samples_address + ring_start * CHANNELS * SAMPLE_BYTES,
            first * CHANNELS * SAMPLE_BYTES,
        )
        if count > first:
            ctypes.memmove(
                output_address + first * CHANNELS * SAMPLE_BYTES,
                self._samples_address,
                (count - first) * CHANNELS * SAMPLE_BYTES,
            )
        self.store_read_pos((read_pos + count) & 0xFFFFFFFF)
        return output

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._handle:
            if self._base:
                self._kernel32.UnmapViewOfFile(ctypes.c_void_p(self._base))
            self._kernel32.CloseHandle(ctypes.c_void_p(self._handle))
        self._base = 0
        self._handle = None
        self._samples_address = 0


def _float_to_int16(samples: Iterable[float]) -> array:
    pcm = array("h")
    append = pcm.append
    for raw in samples:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 0.0
        if not math.isfinite(value):
            value = 0.0
        elif value > 1.0:
            value = 1.0
        elif value < -1.0:
            value = -1.0
        append(int(round(value * 32767.0)))
    return pcm


class SoundpadPcmWriter:
    def __init__(self, mapping: SoundpadPcmMapping | None = None) -> None:
        self._mapping = mapping or SoundpadPcmMapping(create=True)
        self._thread: threading.Thread | None = None
        self._stop_requested = False
        self._paused = False
        self._pcm = array("h")
        self._total_frames = 0
        self.last_error: Exception | None = None

    @property
    def mapping(self) -> SoundpadPcmMapping:
        return self._mapping

    def prepare_file(self, path: str | Path) -> array:
        data = decode_audio(path)
        fitted = fit_audio(
            data.samples,
            data.sample_rate,
            data.channels,
            SAMPLE_RATE,
            CHANNELS,
        )
        return _float_to_int16(fitted)

    def start_file(self, path: str | Path) -> array:
        pcm = self.prepare_file(path)
        self.start_pcm(pcm)
        return pcm

    def start_pcm(self, pcm: array) -> None:
        self.stop()
        if pcm.typecode != "h":
            pcm = array("h", pcm)
        self._pcm = pcm
        self._total_frames = len(pcm) // CHANNELS
        self._mapping.reset_positions()
        self._stop_requested = False
        self._paused = False
        self.last_error = None
        self._thread = threading.Thread(
            target=self._run,
            name="slotar-soundpad-pcm",
            daemon=True,
        )
        self._thread.start()

    def _run(self) -> None:
        try:
            mapping = self._mapping
            pcm = self._pcm
            total_frames = self._total_frames
            position = 0
            clock = time.perf_counter
            deadline = clock()
            while position < total_frames and not self._stop_requested:
                if self._paused:
                    time.sleep(0.005)
                    deadline = clock()
                    continue
                now = clock()
                if now < deadline:
                    time.sleep(min(deadline - now, 0.005))
                    continue
                chunk = min(480, total_frames - position)
                written = mapping.write_ring(pcm, position, chunk)
                if written > 0:
                    position += written
                    deadline += written / float(SAMPLE_RATE)
                else:
                    time.sleep(0.002)
                    deadline = max(deadline, clock())
        except Exception as exc:
            self.last_error = exc

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def stop(self, timeout: float = 1.0) -> None:
        self._stop_requested = True
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None

    def close(self) -> None:
        self.stop()
        self._mapping.close()

    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())


class SoundpadPcmReader:
    def __init__(self) -> None:
        self._mapping = SoundpadPcmMapping(create=False)

    @property
    def mapping(self) -> SoundpadPcmMapping:
        return self._mapping

    def read_frames(self, max_frames: int = 4096) -> array:
        return self._mapping.read_ring(max_frames)

    def close(self) -> None:
        self._mapping.close()
