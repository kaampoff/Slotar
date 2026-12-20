"""Тесты анализа совместной передачи для проверки APO через микрофон."""
from __future__ import annotations

import math
import sys
import tempfile
import unittest
from array import array
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio.decoder import decode_audio  # noqa: E402
from tools.verify_combined_microphone import analyze_tone, write_tone_wav  # noqa: E402


class VerifyMicrophoneTests(unittest.TestCase):
    def test_analyze_tone_detects_sine_and_silence(self):
        rate = 48000
        tone = array("f", (0.35 * math.sin(2.0 * math.pi * 1000.0 * i / rate) for i in range(rate)))
        metrics = analyze_tone(tone, rate, 1000.0)
        self.assertAlmostEqual(metrics["tone_amplitude"], 0.35, places=3)
        self.assertGreater(metrics["tone_ratio"], 0.95)
        silent = analyze_tone(array("f", [0.0] * rate), rate, 1000.0)
        self.assertEqual(silent["tone_amplitude"], 0.0)
        self.assertEqual(silent["tone_ratio"], 0.0)

    def test_write_tone_wav_decodes_with_audio_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tone.wav"
            write_tone_wav(path, sample_rate=16000, seconds=0.25, tone_hz=800.0, amplitude=0.2)
            data = decode_audio(path)
            self.assertEqual(data.sample_rate, 16000)
            self.assertEqual(data.channels, 1)
            self.assertAlmostEqual(data.frames, 4000, delta=2)
            self.assertGreater(max(abs(value) for value in data.samples), 0.15)


if __name__ == "__main__":
    unittest.main()
