"""Тесты PCM-writer саундпада в Local\\SlotarSoundpadPCM."""
from __future__ import annotations

import math
import sys
import tempfile
import time
import unittest
import wave
from array import array
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio.soundpad_pcm import (  # noqa: E402
    BUFFER_SECONDS,
    CAPACITY_FRAMES,
    CHANNELS,
    HEADER_BYTES,
    MAPPING_BYTES,
    MAPPING_NAME,
    SAMPLE_RATE,
    SoundpadPcmReader,
    SoundpadPcmWriter,
)


def make_tone(path: Path, seconds: float = 0.5, rate: int = 16000) -> None:
    frames = int(rate * seconds)
    pcm = array("h")
    for index in range(frames):
        value = 0.5 * math.sin(2.0 * math.pi * 440.0 * index / rate)
        pcm.append(int(value * 32767))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())


class SoundpadPcmTests(unittest.TestCase):
    def test_protocol_constants(self):
        self.assertEqual(MAPPING_NAME, r"Local\SlotarSoundpadPCM")
        self.assertEqual(SAMPLE_RATE, 48000)
        self.assertEqual(CHANNELS, 2)
        self.assertEqual(BUFFER_SECONDS, 4)
        self.assertEqual(CAPACITY_FRAMES, 48000 * 4)
        self.assertEqual(HEADER_BYTES, 8)
        self.assertEqual(MAPPING_BYTES, 8 + 48000 * 4 * 2 * 2)

    def test_mapping_created_with_page_readwrite(self):
        import audio.soundpad_pcm as soundpad_pcm

        calls: dict[str, object] = {}

        class FakeKernel:
            def CreateFileMappingW(self, file_handle, security, protect, high, low, name):
                calls["file_handle"] = file_handle
                calls["protect"] = protect
                calls["high"] = high
                calls["low"] = low
                calls["name"] = name
                return 123

            def MapViewOfFile(self, handle, access, offset_high, offset_low, size):
                calls["handle"] = handle
                calls["access"] = access
                calls["size"] = size
                return 456

            def UnmapViewOfFile(self, view):
                calls["unmap"] = view
                return 1

            def CloseHandle(self, handle):
                calls["close"] = handle
                return 1

        fake = FakeKernel()
        with mock.patch.object(soundpad_pcm, "_kernel32", return_value=fake):
            mapping = soundpad_pcm.SoundpadPcmMapping(create=True)
            try:
                self.assertEqual(calls["protect"], 0x04)
                self.assertEqual(calls["name"], MAPPING_NAME)
                self.assertEqual(calls["access"], 0xF001F)
                self.assertEqual(calls["size"], MAPPING_BYTES)
            finally:
                mapping.close()
        self.assertIn("unmap", calls)
        self.assertIn("close", calls)

    def test_writer_streams_resampled_stereo_pcm_to_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "tone.wav"
            make_tone(wav_path, seconds=0.6, rate=16000)
            writer = SoundpadPcmWriter()
            reader = SoundpadPcmReader()
            collected: list[int] = []
            try:
                writer.start_file(wav_path)
                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline and len(collected) < SAMPLE_RATE * 0.6 * 2:
                    samples = reader.read_frames(4096)
                    if samples:
                        collected.extend(samples)
                    time.sleep(0.005)
                frames = len(collected) // CHANNELS
                self.assertGreater(frames, 16000)
                peak = max(abs(value) for value in collected)
                self.assertGreater(peak, 10000)
                self.assertGreater(reader.mapping.load_write_pos(), 16000)
                writer.stop()
                time.sleep(0.05)
                reader.read_frames(1_000_000)
                write_pos = reader.mapping.load_write_pos()
                time.sleep(0.15)
                self.assertEqual(reader.mapping.load_write_pos(), write_pos)
            finally:
                writer.close()
                reader.close()

    def test_pause_stops_writing_until_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "tone.wav"
            make_tone(wav_path, seconds=0.8, rate=48000)
            writer = SoundpadPcmWriter()
            reader = SoundpadPcmReader()
            try:
                writer.start_file(wav_path)
                time.sleep(0.12)
                reader.read_frames(1_000_000)
                writer.pause()
                time.sleep(0.03)
                reader.read_frames(1_000_000)
                paused_pos = reader.mapping.load_write_pos()
                time.sleep(0.15)
                self.assertLessEqual(
                    (reader.mapping.load_write_pos() - paused_pos) & 0xFFFFFFFF,
                    2,
                )
                writer.resume()
                time.sleep(0.12)
                self.assertGreater(
                    (reader.mapping.load_write_pos() - paused_pos) & 0xFFFFFFFF,
                    1000,
                )
            finally:
                writer.close()
                reader.close()


if __name__ == "__main__":
    unittest.main()
