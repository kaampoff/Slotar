"""Тесты независимого аудиодвижка: декодер, ресемплер, воспроизведение, диагностика."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
import wave
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio.decoder import DecodeError, decode_audio  # noqa: E402
from audio.diagnostics import read_diagnostics  # noqa: E402
from audio.engine import AudioEngine  # noqa: E402
from audio.resampler import convert_channels, resample_linear, sanitize_samples  # noqa: E402
from audio.shared_memory import SharedAudioBuffer  # noqa: E402


class FakeBridge:
    sample_rate = 16000
    channels = 2
    capacity_frames = 4096

    def __init__(self):
        self.data = array("f")
        self.enabled = True
        self.bypass = False
        self.volume = 1.0

    def write(self, samples):
        self.data.extend(samples)
        return len(samples) // self.channels

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)

    def set_bypass(self, bypass):
        self.bypass = bool(bypass)

    def set_volume(self, volume):
        self.volume = float(volume)

    def stats(self):
        return {
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "capacity_frames": self.capacity_frames,
            "buffered_frames": len(self.data) // max(1, self.channels),
            "overruns": 0,
            "underruns": 0,
            "frames_written": len(self.data) // max(1, self.channels),
            "frames_read": 0,
            "producer_alive": True,
            "enabled": self.enabled,
            "volume": self.volume,
        }


class DecoderResamplerTests(unittest.TestCase):
    def test_wav_decode_and_engine_playback(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "tone.wav"
            frames = 800
            pcm = array("h")
            for index in range(frames):
                # 16-bit mono sine-like ramp to keep the test deterministic.
                value = int(16384 * ((index % 40) / 40.0 * 2.0 - 1.0))
                pcm.append(value)
            with wave.open(str(wav_path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(pcm.tobytes())
            decoded = decode_audio(wav_path)
            self.assertEqual(decoded.sample_rate, 16000)
            self.assertEqual(decoded.channels, 1)
            self.assertEqual(decoded.frames, frames)
            self.assertAlmostEqual(decoded.samples[0], pcm[0] / 32768.0, places=5)

            bridge = FakeBridge()
            engine = AudioEngine(bridge, realtime=False, chunk_frames=128)
            prepared = engine.play_file(wav_path, wait=True)
            self.assertEqual(prepared.sample_rate, 16000)
            self.assertEqual(prepared.channels, 2)
            self.assertEqual(prepared.frames, frames)
            self.assertEqual(len(bridge.data), frames * 2)
            # Mono WAV is duplicated into both channels.
            self.assertAlmostEqual(bridge.data[0], bridge.data[1], places=5)

            with tempfile.TemporaryDirectory() as tmp2:
                bad = Path(tmp2) / "missing.wav"
                with self.assertRaises(DecodeError):
                    decode_audio(bad)

    def test_resample_and_channels(self):
        mono = array("f", [0.0, 1.0, 0.0, -1.0])
        same = resample_linear(mono, 1, 8000, 8000)
        self.assertEqual(list(same), list(mono))
        self.assertIsNot(same, mono)
        down = resample_linear(mono, 1, 8000, 4000)
        self.assertEqual(len(down), 2)
        self.assertAlmostEqual(down[0], 0.0, places=5)
        self.assertAlmostEqual(down[1], 0.0, places=5)
        up = resample_linear(mono, 1, 4000, 8000)
        self.assertEqual(len(up), 8)
        stereo = convert_channels(array("f", [0.25, -0.25]), 1, 2)
        self.assertEqual(list(stereo), [0.25, 0.25, -0.25, -0.25])
        mono_back = convert_channels(stereo, 2, 1)
        self.assertEqual(list(mono_back), [0.25, -0.25])
        with self.assertRaises(ValueError):
            convert_channels(array("f", [0.1, 0.2, 0.3]), 3, 2)

    def test_sanitize_samples(self):
        cleaned = sanitize_samples([0.5, float("nan"), float("inf"), -2.0, 2.0, "bad"])
        self.assertEqual(list(cleaned), [0.5, 0.0, 0.0, -1.0, 1.0, 0.0])


class SharedMemoryEngineTests(unittest.TestCase):
    def test_engine_writes_resampled_frames_to_shared_memory(self):
        name = f"Local\\SlotarAudioEngineTest_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        buffer = SharedAudioBuffer.create(name, 16000, 1, 2048)
        try:
            engine = AudioEngine(buffer, realtime=False, chunk_frames=64)
            source = array("f", [0.1] * 800)
            prepared = engine.play_samples(source, 32000, 1, wait=True)
            self.assertEqual(prepared.sample_rate, 16000)
            self.assertEqual(prepared.frames, 400)
            diagnostics = read_diagnostics(buffer)
            self.assertEqual(diagnostics.frames_written, 400)
            self.assertEqual(diagnostics.buffered_frames, 400)
            self.assertAlmostEqual(diagnostics.buffered_ms, 25.0, places=2)
            self.assertTrue(diagnostics.producer_alive)

            got, data = buffer.read_frames(400)
            self.assertEqual(got, 400)
            self.assertAlmostEqual(data[0], 0.1, places=5)
            self.assertAlmostEqual(data[-1], 0.1, places=5)

            engine.stop()
            self.assertFalse(engine.is_playing())
            self.assertFalse(bool(buffer.header.enabled))
        finally:
            buffer.close()

    def test_cross_language_tool_if_available(self):
        tool = os.environ.get("SLOTAR_SHM_TOOL", "")
        if not tool or not Path(tool).exists():
            self.skipTest("C++ slotar_shm_tool не собран")
        name = f"Local\\SlotarAudioCross_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        with SharedAudioBuffer.create(name, 48000, 2, 1024) as producer:
            self.assertEqual(producer.write(array("f", [0.25, -0.5, 0.75, 1.0])), 2)
            result = subprocess.run(
                [tool, "consumer", name, "2", "3"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["got"], 2)
            self.assertEqual(payload["samples"][:4], [0.25, -0.5, 0.75, 1.0])
            self.assertEqual(payload["samples"][4:], [0.0, 0.0])


if __name__ == "__main__":
    unittest.main()
