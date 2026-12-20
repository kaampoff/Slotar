"""Тесты разделяемой памяти и кольцевого буфера независимого аудиомодуля."""
from __future__ import annotations

import ctypes
import os
import sys
import unittest
import uuid
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio.shared_memory import (  # noqa: E402
    FLAG_BYPASS,
    HEADER_BYTES,
    MAGIC,
    VERSION,
    SharedAudioBuffer,
    SharedAudioHeader,
    SharedMemoryError,
    mapping_name,
    mapping_size_bytes,
)


def unique_name() -> str:
    return f"Local\\SlotarAudioPyTest_{os.getpid()}_{uuid.uuid4().hex[:8]}"


class SharedMemoryLayoutTests(unittest.TestCase):
    def test_header_layout(self):
        self.assertEqual(ctypes.sizeof(SharedAudioHeader), HEADER_BYTES)
        self.assertEqual(SharedAudioHeader.writeFrame.offset, 24)
        self.assertEqual(SharedAudioHeader.volume.offset, 48)
        self.assertEqual(SharedAudioHeader.overruns.offset, 56)
        self.assertEqual(SharedAudioHeader.framesRead.offset, 80)
        self.assertEqual(mapping_size_bytes(1024, 2), HEADER_BYTES + 1024 * 2 * 4)

    def test_mapping_name(self):
        first = mapping_name("device-a")
        second = mapping_name("device-a")
        other = mapping_name("device-b")
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertTrue(first.startswith("Local\\SlotarAudio_"))
        self.assertEqual(len(first), len("Local\\SlotarAudio_") + 16)
        global_name = mapping_name("device-a", global_namespace=True)
        self.assertTrue(global_name.startswith("Global\\SlotarAudio_"))
        self.assertEqual(global_name[len("Global\\") :], first[len("Local\\") :])


class SharedMemoryRingTests(unittest.TestCase):
    def test_winapi_backend_create_open_and_ring(self):
        if os.name != "nt":
            self.skipTest("Windows-only backend")
        name = unique_name()
        producer = SharedAudioBuffer.create(name, 16000, 2, 1024, force_winapi=True)
        consumer = SharedAudioBuffer.open_existing(name, 16000, 2, 1024, force_winapi=True)
        try:
            data = array("f", [0.5, -0.25] * 100)
            self.assertEqual(producer.write(data), 100)
            got, output = consumer.read_frames(100)
            self.assertEqual(got, 100)
            for index in range(200):
                self.assertAlmostEqual(output[index], data[index], places=5)
            producer.set_volume(0.25)
            self.assertAlmostEqual(consumer.header.volume, 0.25, places=5)
        finally:
            consumer.close()
            producer.close()

    def test_ring_buffer_wrap_overrun_underrun_and_control(self):
        name = unique_name()
        producer = SharedAudioBuffer.create(name, 48000, 2, 1024)
        consumer = SharedAudioBuffer.open_existing(name, 48000, 2, 1024)
        try:
            header = consumer.header
            self.assertEqual(header.magic, MAGIC)
            self.assertEqual(header.version, VERSION)
            self.assertEqual(header.channels, 2)
            self.assertEqual(header.capacityFrames, 1024)

            data = array("f", (float(i % 97) * 0.01 for i in range(1200 * 2)))
            self.assertEqual(producer.write(data[:1024 * 2]), 1024)
            self.assertEqual(producer.write(data[:100 * 2]), 0)
            self.assertEqual(consumer.stats()["overruns"], 100)

            got, output = consumer.read_frames(700)
            self.assertEqual(got, 700)
            self.assertEqual(len(output), 700 * 2)
            for i in range(700 * 2):
                self.assertAlmostEqual(output[i], data[i], places=5)

            got, remainder = consumer.read_frames(324)
            self.assertEqual(got, 324)
            for i in range(324 * 2):
                self.assertAlmostEqual(remainder[i], data[700 * 2 + i], places=5)

            self.assertEqual(producer.write(data[400 * 2:900 * 2]), 500)
            got, wrapped = consumer.read_frames(500)
            self.assertEqual(got, 500)
            for i in range(500 * 2):
                self.assertAlmostEqual(wrapped[i], data[400 * 2 + i], places=5)

            got, empty = consumer.read_frames(128)
            self.assertEqual(got, 0)
            self.assertEqual(len(empty), 128 * 2)
            self.assertTrue(all(value == 0.0 for value in empty))
            self.assertGreaterEqual(consumer.stats()["underruns"], 128)

            self.assertEqual(producer.write(array("f", [0.25] * 8)), 4)
            producer.set_enabled(False)
            got, silent = consumer.read_frames(4)
            self.assertEqual(got, 0)
            self.assertTrue(all(value == 0.0 for value in silent))
            producer.set_enabled(True)
            got, enabled = consumer.read_frames(4)
            self.assertEqual(got, 4)
            self.assertTrue(all(value == 0.25 for value in enabled))

            producer.set_volume(0.5)
            self.assertAlmostEqual(header.volume, 0.5, places=5)
            producer.set_volume(float("nan"))
            self.assertEqual(header.volume, 0.0)
            producer.set_volume(99.0)
            self.assertEqual(header.volume, 4.0)

            producer.set_bypass(True)
            self.assertEqual(header.flags & FLAG_BYPASS, FLAG_BYPASS)
            producer.set_bypass(False)
            self.assertEqual(header.flags & FLAG_BYPASS, 0)

            generation = header.generation
            producer.reset()
            self.assertEqual(header.generation, generation + 1)
            self.assertEqual(header.writeFrame, 0)
            self.assertEqual(header.readFrame, 0)
        finally:
            consumer.close()

    def test_producer_alive_cleared_on_close(self):
        name = unique_name()
        producer = SharedAudioBuffer.create(name, 44100, 1, 1024)
        consumer = SharedAudioBuffer.open_existing(name, 44100, 1, 1024)
        try:
            self.assertTrue(bool(consumer.header.producerAlive))
            producer.close()
            self.assertFalse(bool(consumer.header.producerAlive))
        finally:
            consumer.close()

    def test_invalid_format_and_wrong_existing_format(self):
        with self.assertRaises(ValueError):
            SharedAudioBuffer.create(unique_name(), 100, 2, 1024)
        with self.assertRaises(ValueError):
            SharedAudioBuffer.create(unique_name(), 48000, 0, 1024)
        name = unique_name()
        producer = SharedAudioBuffer.create(name, 48000, 2, 1024)
        try:
            with self.assertRaises(SharedMemoryError):
                SharedAudioBuffer.open_existing(name, 44100, 2, 1024)
        finally:
            producer.close()

    def test_context_manager(self):
        name = unique_name()
        with SharedAudioBuffer.create(name, 16000, 1, 1024) as buffer:
            self.assertTrue(buffer.stats()["producer_alive"])
            self.assertEqual(buffer.write(array("f", [0.1, 0.2])), 2)
        # After closing, the producer flag is cleared in the still-open view.
        with SharedAudioBuffer.open_existing(name, 16000, 1, 1024) as other:
            self.assertFalse(other.stats()["producer_alive"])


if __name__ == "__main__":
    unittest.main()
