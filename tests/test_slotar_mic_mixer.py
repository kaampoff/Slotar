"""Проверка VST 2.4 плагина SlotarMicMixer: bypass, mapping, микширование и ресемплинг."""
from __future__ import annotations

import ctypes
import math
import os
import tempfile
import threading
import time
import unittest
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DLL_PATH = ROOT / "src" / "resources" / "SlotarMicMixer.dll"

CAPACITY_FRAMES = 192000
HEADER_BYTES = 8
MAPPING_BYTES = 768008
MAPPING_NAME = r"Local\SlotarSoundpadPCM"

PAGE_READWRITE = 0x04
FILE_MAP_ALL_ACCESS = 0xF001F
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
KERNEL32.CreateFileMappingW.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPCWSTR,
]
KERNEL32.CreateFileMappingW.restype = ctypes.c_void_p
KERNEL32.MapViewOfFile.argtypes = [
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_size_t,
]
KERNEL32.MapViewOfFile.restype = ctypes.c_void_p
KERNEL32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
KERNEL32.UnmapViewOfFile.restype = wintypes.BOOL
KERNEL32.CloseHandle.argtypes = [ctypes.c_void_p]
KERNEL32.CloseHandle.restype = wintypes.BOOL


class AEffect(ctypes.Structure):
    _fields_ = [
        ("magic", ctypes.c_int32),
        ("dispatcher", ctypes.c_void_p),
        ("process", ctypes.c_void_p),
        ("setParameter", ctypes.c_void_p),
        ("getParameter", ctypes.c_void_p),
        ("numPrograms", ctypes.c_int32),
        ("numParams", ctypes.c_int32),
        ("numInputs", ctypes.c_int32),
        ("numOutputs", ctypes.c_int32),
        ("flags", ctypes.c_int32),
        ("resvd1", ctypes.c_ssize_t),
        ("resvd2", ctypes.c_ssize_t),
        ("initialDelay", ctypes.c_int32),
        ("realQualities", ctypes.c_int32),
        ("offQualities", ctypes.c_int32),
        ("ioRatio", ctypes.c_float),
        ("object", ctypes.c_void_p),
        ("user", ctypes.c_void_p),
        ("uniqueID", ctypes.c_int32),
        ("version", ctypes.c_int32),
        ("processReplacing", ctypes.c_void_p),
        ("processDoubleReplacing", ctypes.c_void_p),
        ("future", ctypes.c_char * 56),
    ]


DISPATCHER = ctypes.CFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.POINTER(AEffect),
    ctypes.c_int32,
    ctypes.c_int32,
    ctypes.c_ssize_t,
    ctypes.c_void_p,
    ctypes.c_float,
)
PROCESS_REPLACING = ctypes.CFUNCTYPE(
    None,
    ctypes.POINTER(AEffect),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
    ctypes.c_int32,
)
SET_PARAMETER = ctypes.CFUNCTYPE(None, ctypes.POINTER(AEffect), ctypes.c_int32, ctypes.c_float)
GET_PARAMETER = ctypes.CFUNCTYPE(ctypes.c_float, ctypes.POINTER(AEffect), ctypes.c_int32)


class SharedMapping:
    """Тестовая общая память Local\\SlotarSoundpadPCM."""

    def __init__(self) -> None:
        handle = KERNEL32.CreateFileMappingW(
            ctypes.c_void_p(INVALID_HANDLE_VALUE),
            None,
            PAGE_READWRITE,
            0,
            MAPPING_BYTES,
            MAPPING_NAME,
        )
        if not handle:
            raise OSError(ctypes.get_last_error(), "CreateFileMappingW failed")
        view = KERNEL32.MapViewOfFile(handle, FILE_MAP_ALL_ACCESS, 0, 0, MAPPING_BYTES)
        if not view:
            error = ctypes.get_last_error()
            KERNEL32.CloseHandle(handle)
            raise OSError(error, "MapViewOfFile failed")
        self.handle = handle
        self.view = int(view)
        self.header = (ctypes.c_uint32 * 2).from_address(self.view)
        self.header[0] = 0
        self.header[1] = 0

    @property
    def write_pos(self) -> int:
        return int(self.header[0])

    @property
    def read_pos(self) -> int:
        return int(self.header[1])

    def set_positions(self, write_pos: int, read_pos: int) -> None:
        self.header[0] = int(write_pos) & 0xFFFFFFFF
        self.header[1] = int(read_pos) & 0xFFFFFFFF

    def write_frames(self, start_position: int, frames: list[tuple[int, int]]) -> None:
        base = self.view + HEADER_BYTES
        for offset, (left, right) in enumerate(frames):
            index = (start_position + offset) % CAPACITY_FRAMES
            pair = (ctypes.c_int16 * 2).from_address(base + index * 4)
            pair[0] = int(left)
            pair[1] = int(right)

    def close(self) -> None:
        if self.view:
            KERNEL32.UnmapViewOfFile(ctypes.c_void_p(self.view))
            self.view = 0
        if self.handle:
            KERNEL32.CloseHandle(self.handle)
            self.handle = None
        self.header = None


class MixerPlugin:
    """Обёртка над экземпляром плагина SlotarMicMixer."""

    def __init__(self, temp_dir: str) -> None:
        self._env_backup = {}
        for key in ("TEMP", "TMP", "ProgramData"):
            self._env_backup[key] = os.environ.get(key)
            os.environ[key] = temp_dir
        self.dll = ctypes.WinDLL(str(DLL_PATH))
        self.dll.VSTPluginMain.argtypes = [ctypes.c_void_p]
        self.dll.VSTPluginMain.restype = ctypes.POINTER(AEffect)
        self.effect = self.dll.VSTPluginMain(None)
        if not self.effect:
            self._restore_env()
            raise RuntimeError("VSTPluginMain returned null")
        self.dispatcher = DISPATCHER(self.effect.contents.dispatcher)
        self.process = PROCESS_REPLACING(self.effect.contents.processReplacing)
        assert self.effect.contents.setParameter
        assert self.effect.contents.getParameter
        self.set_parameter = SET_PARAMETER(self.effect.contents.setParameter)
        self.get_parameter = GET_PARAMETER(self.effect.contents.getParameter)

    def open(self, sample_rate: float = 48000.0, block_size: int = 480) -> None:
        self.dispatcher(self.effect, 0, 0, 0, None, 0.0)  # effOpen
        self.dispatcher(self.effect, 10, 0, 0, None, sample_rate)  # effSetSampleRate
        self.dispatcher(self.effect, 11, 0, block_size, None, 0.0)  # effSetBlockSize
        self.dispatcher(self.effect, 12, 0, 1, None, 0.0)  # effMainsChanged on

    def mains(self, active: bool) -> None:
        self.dispatcher(self.effect, 12, 0, 1 if active else 0, None, 0.0)

    def close(self) -> None:
        if self.effect is not None:
            self.dispatcher(self.effect, 1, 0, 0, None, 0.0)  # effClose
            self.effect = None
        self._restore_env()

    def _restore_env(self) -> None:
        for key, value in self._env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def run_block(
    plugin: MixerPlugin,
    mic_left: list[float],
    mic_right: list[float] | None,
    *,
    null_in_right: bool = False,
    null_out_right: bool = False,
) -> tuple[list[float], list[float] | None]:
    count = len(mic_left)
    in_left = (ctypes.c_float * count)(*mic_left)
    in_right = (
        (ctypes.c_float * count)(*mic_right)
        if mic_right is not None and not null_in_right
        else None
    )
    out_left = (ctypes.c_float * count)()
    out_right = (ctypes.c_float * count)()
    null_ptr = ctypes.POINTER(ctypes.c_float)()
    inputs = (ctypes.POINTER(ctypes.c_float) * 2)(
        ctypes.cast(in_left, ctypes.POINTER(ctypes.c_float)),
        null_ptr
        if in_right is None
        else ctypes.cast(in_right, ctypes.POINTER(ctypes.c_float)),
    )
    outputs = (ctypes.POINTER(ctypes.c_float) * 2)(
        ctypes.cast(out_left, ctypes.POINTER(ctypes.c_float)),
        null_ptr
        if null_out_right
        else ctypes.cast(out_right, ctypes.POINTER(ctypes.c_float)),
    )
    plugin.process(
        plugin.effect,
        ctypes.cast(inputs, ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
        ctypes.cast(outputs, ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
        count,
    )
    return list(out_left), None if null_out_right else list(out_right)


def param_text(plugin: MixerPlugin, opcode: int, index: int = 0) -> str:
    buffer = ctypes.create_string_buffer(64)
    plugin.dispatcher(plugin.effect, opcode, index, 0, buffer, 0.0)
    return buffer.value.decode("utf-8")


def read_log(log_path: Path) -> str:
    try:
        return log_path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def wait_for_log(log_path: Path, text: str, timeout: float = 4.0) -> str:
    deadline = time.monotonic() + timeout
    content = ""
    while time.monotonic() < deadline:
        content = read_log(log_path)
        if text in content:
            return content
        time.sleep(0.02)
    raise AssertionError(f"В логе {log_path} не появилось {text!r}. Содержимое:\n{content}")


def clamp(value: float) -> float:
    return max(-1.0, min(1.0, value))


class SlotarMicMixerTests(unittest.TestCase):
    def test_dll_exists_with_vstpluginmain_export(self):
        self.assertTrue(DLL_PATH.is_file(), f"Нет DLL: {DLL_PATH}")
        with tempfile.TemporaryDirectory() as tmp:
            plugin = MixerPlugin(tmp)
            try:
                effect = plugin.effect
                self.assertEqual(ctypes.sizeof(AEffect), 192)
                self.assertEqual(effect.contents.magic, 0x56737450)
                self.assertEqual(effect.contents.numPrograms, 1)
                self.assertEqual(effect.contents.numParams, 1)
                self.assertEqual(effect.contents.numInputs, 2)
                self.assertEqual(effect.contents.numOutputs, 2)
                self.assertEqual(effect.contents.flags & 16, 16)
                self.assertTrue(effect.contents.dispatcher)
                self.assertTrue(effect.contents.setParameter)
                self.assertTrue(effect.contents.getParameter)
                self.assertTrue(effect.contents.processReplacing)
            finally:
                plugin.close()

    def test_bypass_dispatch_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            plugin = MixerPlugin(tmp)
            try:
                plugin.open(sample_rate=48000.0, block_size=480)
                vendor = ctypes.create_string_buffer(64)
                product = ctypes.create_string_buffer(64)
                plugin.dispatcher(plugin.effect, 47, 0, 0, vendor, 0.0)
                plugin.dispatcher(plugin.effect, 48, 0, 0, product, 0.0)
                self.assertEqual(vendor.value, b"Slotar")
                self.assertEqual(product.value, b"Slotar Mic Mixer")
                self.assertEqual(plugin.dispatcher(plugin.effect, 49, 0, 0, None, 0.0), 1000)
                self.assertEqual(plugin.dispatcher(plugin.effect, 35, 0, 0, None, 0.0), 1)

                out_left, out_right = run_block(
                    plugin, [0.1, -0.2, 0.3, -0.4], [0.5, -0.6, 0.7, -0.8]
                )
                for actual, expected in zip(out_left, [0.1, -0.2, 0.3, -0.4]):
                    self.assertAlmostEqual(actual, expected, places=6)
                assert out_right is not None
                for actual, expected in zip(out_right, [0.5, -0.6, 0.7, -0.8]):
                    self.assertAlmostEqual(actual, expected, places=6)

                # In-place: одинаковые буферы входа и выхода.
                left_in = (ctypes.c_float * 4)(0.1, -0.2, 0.3, -0.4)
                right_in = (ctypes.c_float * 4)(0.5, -0.6, 0.7, -0.8)
                buffers = (ctypes.POINTER(ctypes.c_float) * 2)(left_in, right_in)
                plugin.process(
                    plugin.effect,
                    ctypes.cast(buffers, ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
                    ctypes.cast(buffers, ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
                    4,
                )
                for actual, expected in zip(list(left_in), [0.1, -0.2, 0.3, -0.4]):
                    self.assertAlmostEqual(actual, expected, places=6)

                # Один канал / пустой второй указатель.
                out_left, out_right = run_block(
                    plugin, [0.1, -0.2, 0.3, -0.4], None, null_in_right=True
                )
                for actual, expected in zip(out_left, [0.1, -0.2, 0.3, -0.4]):
                    self.assertAlmostEqual(actual, expected, places=6)
                assert out_right is not None
                self.assertEqual(out_right, [0.0, 0.0, 0.0, 0.0])

                before_close = read_log(log_path)
                self.assertIn("effOpen", before_close)
                self.assertIn("effSetSampleRate", before_close)
                self.assertIn("effMainsChanged active=1 process_calls=0", before_close)
                self.assertNotIn("effClose process_calls", before_close)
            finally:
                plugin.close()
            after_close = read_log(log_path)
            self.assertIn("effClose process_calls=3", after_close)

    def test_bypass_when_mapping_available_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                mapping.set_positions(0, 0)
                plugin.open()
                wait_for_log(log_path, "mapping opened")
                out_left, out_right = run_block(plugin, [0.1, -0.2, 0.3], [0.4, -0.5, 0.6])
                for actual, expected in zip(out_left, [0.1, -0.2, 0.3]):
                    self.assertAlmostEqual(actual, expected, places=6)
                assert out_right is not None
                for actual, expected in zip(out_right, [0.4, -0.5, 0.6]):
                    self.assertAlmostEqual(actual, expected, places=6)
                self.assertEqual(mapping.read_pos, 0)
            finally:
                plugin.close()
                log_content = read_log(log_path)
                mapping.close()
            self.assertIn("frames_mixed=0", log_content)

    def test_parameter_metadata_default_and_gain(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                mapping.write_frames(0, [(16384, -16384), (32767, -32768)])
                mapping.set_positions(2, 0)
                plugin.open()
                wait_for_log(log_path, "mapping opened")

                self.assertEqual(param_text(plugin, 8), "Soundpad Level")
                self.assertEqual(param_text(plugin, 7), "100")
                self.assertEqual(param_text(plugin, 6), "%")
                self.assertEqual(param_text(plugin, 8, 1), "")
                self.assertAlmostEqual(plugin.get_parameter(plugin.effect, 0), 1.0, places=6)

                plugin.set_parameter(plugin.effect, 0, 0.25)
                self.assertAlmostEqual(plugin.get_parameter(plugin.effect, 0), 0.25, places=6)
                self.assertEqual(param_text(plugin, 7), "25")
                plugin.set_parameter(plugin.effect, 0, 2.0)
                self.assertAlmostEqual(plugin.get_parameter(plugin.effect, 0), 1.0, places=6)
                plugin.set_parameter(plugin.effect, 0, -1.0)
                self.assertAlmostEqual(plugin.get_parameter(plugin.effect, 0), 0.0, places=6)
                plugin.set_parameter(plugin.effect, 0, 0.25)

                out_left, out_right = run_block(
                    plugin, [0.1, 0.2], [-0.1, -0.2]
                )
                expected_left = [0.1 + 0.5 * 0.25, 0.2 + (32767.0 / 32768.0) * 0.25]
                expected_right = [-0.1 - 0.5 * 0.25, -0.2 + (-1.0) * 0.25]
                for actual, expected in zip(out_left, expected_left):
                    self.assertAlmostEqual(actual, expected, places=5)
                assert out_right is not None
                for actual, expected in zip(out_right, expected_right):
                    self.assertAlmostEqual(actual, expected, places=5)
                self.assertEqual(mapping.read_pos, 2)
            finally:
                plugin.close()
                mapping.close()

    def test_stereo_mix_formula_and_clipping(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                frames = [(16384, -16384), (32767, -32768), (10000, 20000), (0, 0)]
                mapping.write_frames(0, frames)
                mapping.set_positions(4, 0)
                plugin.open()
                wait_for_log(log_path, "mapping opened")

                mic_left = [0.1, 0.9, -0.9, 0.25]
                mic_right = [-0.2, -0.5, 0.8, -0.25]
                out_left, out_right = run_block(plugin, mic_left, mic_right)
                expected_left = [
                    clamp(mic_left[i] + frames[i][0] / 32768.0) for i in range(4)
                ]
                expected_right = [
                    clamp(mic_right[i] + frames[i][1] / 32768.0) for i in range(4)
                ]
                for actual, expected in zip(out_left, expected_left):
                    self.assertAlmostEqual(actual, expected, places=5)
                assert out_right is not None
                for actual, expected in zip(out_right, expected_right):
                    self.assertAlmostEqual(actual, expected, places=5)
                self.assertEqual(out_left[1], 1.0)
                self.assertEqual(out_right[1], -1.0)
                self.assertEqual(out_right[2], 1.0)
                self.assertEqual(mapping.read_pos, 4)
            finally:
                plugin.close()
                mapping.close()

    def test_mono_downmix_both_directions(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                # L=0.5, R=0.0 -> моно 0.25; L=-1.0, R=0.0 -> моно -0.5.
                mapping.write_frames(0, [(16384, 0), (-32768, 0)])
                mapping.set_positions(2, 0)
                plugin.open()
                wait_for_log(log_path, "mapping opened")

                out_left, out_right = run_block(
                    plugin, [0.1, 0.2], None, null_in_right=True
                )
                for actual, expected in zip(out_left, [0.35, -0.3]):
                    self.assertAlmostEqual(actual, expected, places=5)
                assert out_right is not None
                self.assertEqual(out_right, [0.0, 0.0])
                self.assertEqual(mapping.read_pos, 2)

                mapping.set_positions(2, 0)
                out_left, out_right = run_block(
                    plugin, [0.2, 0.3], [1.0, 2.0], null_out_right=True
                )
                for actual, expected in zip(out_left, [0.45, -0.2]):
                    self.assertAlmostEqual(actual, expected, places=5)
                self.assertIsNone(out_right)
                self.assertEqual(mapping.read_pos, 2)
            finally:
                plugin.close()
                mapping.close()

    def test_ring_wrap_and_partial_consumption(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                start = CAPACITY_FRAMES - 2
                wrapped = [(1000, 0), (2000, 0), (3000, 0), (4000, 0), (5000, 0), (6000, 0)]
                mapping.write_frames(start, wrapped)
                mapping.set_positions(start + 6, start)
                plugin.open()
                wait_for_log(log_path, "mapping opened")

                out_left, out_right = run_block(plugin, [0.0] * 6, [0.0] * 6)
                for actual, (left, _) in zip(out_left, wrapped):
                    self.assertAlmostEqual(actual, left / 32768.0, places=5)
                assert out_right is not None
                self.assertEqual(out_right, [0.0] * 6)
                self.assertEqual(mapping.read_pos, start + 6)

                # Доступно 3 кадра из 5: последние 2 кадра идут чистым bypass.
                mapping.write_frames(start + 6, [(8192, 0), (16384, 0), (24576, 0)])
                mapping.set_positions(start + 9, start + 6)
                mic_left = [0.1, 0.2, 0.3, 0.4, 0.5]
                out_left, _ = run_block(plugin, mic_left, [0.0] * 5)
                expected = [
                    clamp(0.1 + 8192 / 32768.0),
                    clamp(0.2 + 16384 / 32768.0),
                    clamp(0.3 + 24576 / 32768.0),
                    0.4,
                    0.5,
                ]
                for actual, wanted in zip(out_left, expected):
                    self.assertAlmostEqual(actual, wanted, places=5)
                self.assertEqual(mapping.read_pos, start + 9)
            finally:
                plugin.close()
                mapping.close()

    def test_resampling_44100_to_48000(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                source = [
                    (((i * 700) % 24000) - 12000, 12000 - ((i * 500) % 20000))
                    for i in range(64)
                ]
                mapping.write_frames(0, source)
                mapping.set_positions(64, 0)
                plugin.open(sample_rate=44100.0)
                wait_for_log(log_path, "mapping opened")

                output_count = 10
                out_left, out_right = run_block(
                    plugin, [0.0] * output_count, [0.0] * output_count
                )
                ratio = 48000.0 / 44100.0
                phase = 0.0
                consumed = 0
                expected_left = []
                expected_right = []
                for _ in range(output_count):
                    l0 = source[consumed][0] / 32768.0
                    r0 = source[consumed][1] / 32768.0
                    l1 = source[consumed + 1][0] / 32768.0
                    r1 = source[consumed + 1][1] / 32768.0
                    fraction = float(phase)
                    expected_left.append(l0 + (l1 - l0) * fraction)
                    expected_right.append(r0 + (r1 - r0) * fraction)
                    phase += ratio
                    if phase >= 1.0:
                        whole = math.floor(phase)
                        remaining = 64 - consumed
                        if whole >= remaining:
                            consumed = 64
                            phase = 0.0
                        else:
                            consumed += int(whole)
                            phase -= whole
                for actual, expected in zip(out_left, expected_left):
                    self.assertAlmostEqual(actual, expected, places=4)
                assert out_right is not None
                for actual, expected in zip(out_right, expected_right):
                    self.assertAlmostEqual(actual, expected, places=4)
                self.assertEqual(consumed, 10)
                self.assertEqual(mapping.read_pos, consumed)
            finally:
                plugin.close()
                mapping.close()

    def test_resampler_phase_resets_on_writer_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                source = [((i * 1000) % 30000) - 15000 for i in range(64)]
                frames = [(value, 0) for value in source]
                mapping.write_frames(0, frames)
                mapping.set_positions(64, 0)
                plugin.open(sample_rate=44100.0)
                wait_for_log(log_path, "mapping opened")

                run_block(plugin, [0.0] * 6, [0.0] * 6)
                self.assertEqual(mapping.read_pos, 6)

                # Writer сбросил позиции в 0: плагин должен сбросить фазу ресемплера.
                mapping.set_positions(0, 0)
                out_left, _ = run_block(plugin, [0.1], [0.0])
                self.assertAlmostEqual(out_left[0], 0.1, places=6)
                self.assertEqual(mapping.read_pos, 0)

                mapping.write_frames(0, [(0, 0), (32767, 0)])
                mapping.set_positions(2, 0)
                out_left, _ = run_block(plugin, [0.0], [0.0])
                self.assertAlmostEqual(out_left[0], 0.0, places=5)
                self.assertEqual(mapping.read_pos, 1)
            finally:
                plugin.close()
                mapping.close()

    def test_mapping_opened_after_plugin_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            plugin = MixerPlugin(tmp)
            mapping = None
            try:
                plugin.open()
                wait_for_log(log_path, "mapping not available retry=1", timeout=2.0)
                mapping = SharedMapping()
                mapping.write_frames(0, [(16384, 0)])
                mapping.set_positions(1, 0)
                wait_for_log(log_path, "mapping opened", timeout=3.0)
                out_left, _ = run_block(plugin, [0.1], [0.0])
                self.assertAlmostEqual(out_left[0], 0.6, places=5)
                self.assertEqual(mapping.read_pos, 1)
            finally:
                plugin.close()
                if mapping is not None:
                    mapping.close()

    def test_mains_off_unmaps_and_restart_reopens(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                mapping.write_frames(0, [(16384, 0)])
                mapping.set_positions(1, 0)
                plugin.open()
                wait_for_log(log_path, "mapping opened")
                out_left, _ = run_block(plugin, [0.1], [0.0])
                self.assertAlmostEqual(out_left[0], 0.6, places=5)

                plugin.mains(False)
                self.assertIn("effMainsChanged active=0", read_log(log_path))

                mapping.write_frames(0, [(-16384, 0)])
                mapping.set_positions(1, 0)
                plugin.mains(True)
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if read_log(log_path).count("mapping opened") >= 2:
                        break
                    time.sleep(0.02)
                self.assertGreaterEqual(read_log(log_path).count("mapping opened"), 2)
                out_left, _ = run_block(plugin, [0.1], [0.0])
                self.assertAlmostEqual(out_left[0], 0.1 - 0.5, places=5)
            finally:
                plugin.close()
                mapping.close()

    def test_log_uses_programdata_slotar_when_directory_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            slotar_log_dir = Path(tmp) / "Slotar"
            slotar_log_dir.mkdir()
            plugin = MixerPlugin(tmp)
            try:
                plugin.open()
                plugin.mains(False)
                plugin.close()
            finally:
                plugin.close()
            log_path = slotar_log_dir / "SlotarMicMixer_load.log"
            self.assertTrue(log_path.is_file())
            content = log_path.read_text(encoding="utf-8", errors="replace")
            self.assertIn("effOpen", content)
            self.assertIn("process_calls=", content)

    def test_writer_reset_race_cas_keeps_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "SlotarMicMixer_load.log"
            mapping = SharedMapping()
            plugin = MixerPlugin(tmp)
            try:
                start_read = 1000
                mapping.write_frames(start_read, [(16384, 0)])
                mapping.set_positions(start_read + CAPACITY_FRAMES, start_read)
                plugin.open(sample_rate=48000000.0)
                wait_for_log(log_path, "mapping opened")

                count = 2_000_000
                buffer_left = (ctypes.c_float * count)()
                buffer_right = (ctypes.c_float * count)()
                buffers = (ctypes.POINTER(ctypes.c_float) * 2)(
                    ctypes.cast(buffer_left, ctypes.POINTER(ctypes.c_float)),
                    ctypes.cast(buffer_right, ctypes.POINTER(ctypes.c_float)),
                )
                process_finished = threading.Event()
                reset_done = threading.Event()
                reset_while_running = {"value": False}

                def reset_writer() -> None:
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        if buffer_left[0] != 0.0:
                            if not process_finished.is_set():
                                reset_while_running["value"] = True
                            mapping.set_positions(0, 0)
                            reset_done.set()
                            return
                        time.sleep(0.0001)

                reset_thread = threading.Thread(target=reset_writer, daemon=True)
                reset_thread.start()
                started = time.monotonic()
                plugin.process(
                    plugin.effect,
                    ctypes.cast(buffers, ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
                    ctypes.cast(buffers, ctypes.POINTER(ctypes.POINTER(ctypes.c_float))),
                    count,
                )
                elapsed = time.monotonic() - started
                process_finished.set()
                reset_thread.join(timeout=3.0)
                self.assertTrue(reset_done.is_set(), f"reset thread did not run, elapsed={elapsed}")
                self.assertTrue(
                    reset_while_running["value"],
                    f"reset did not happen during processReplacing, elapsed={elapsed}",
                )
                self.assertEqual(mapping.read_pos, 0)
                self.assertEqual(mapping.write_pos, 0)
            finally:
                plugin.close()
                mapping.close()


if __name__ == "__main__":
    unittest.main()
