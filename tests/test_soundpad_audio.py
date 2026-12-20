"""Тесты встроенного саундпада: микшер, сервис, устройства, возврат микрофона и VB-Cable."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SLOTAR_DATA_DIR", tempfile.mkdtemp(prefix="slotar-soundpad-audio-"))

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np


class MixerTests(unittest.TestCase):
    def test_load_sound_file_resamples_and_converts_to_stereo_float32(self):
        import soundfile as sf

        from audio.soundpad_mixer import load_sound_file

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mono_44100.wav"
            tone = (np.sin(np.linspace(0, 40, 4410)) * 0.5).astype(np.float32)
            sf.write(str(path), tone, 44100)
            loaded = load_sound_file(path)
            self.assertEqual(loaded.dtype, np.float32)
            self.assertEqual(loaded.ndim, 2)
            self.assertEqual(loaded.shape[1], 2)
            self.assertEqual(loaded.shape[0], 4800)
            self.assertAlmostEqual(float(loaded[0, 0]), float(loaded[0, 1]), places=5)
            self.assertLessEqual(float(np.max(np.abs(loaded))), 1.0)

    def test_load_sound_file_missing_and_corrupt(self):
        from audio.soundpad_mixer import SoundpadAudioError, load_sound_file

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SoundpadAudioError):
                load_sound_file(Path(tmp) / "missing.mp3")
            broken = Path(tmp) / "broken.wav"
            broken.write_bytes(b"not audio")
            with self.assertRaises(SoundpadAudioError):
                load_sound_file(broken)

    def test_mixer_exclusive_playback_replaces_previous_sound(self):
        from audio.soundpad_mixer import SoundpadMixer

        mixer = SoundpadMixer()
        mixer.set_stream_active("mic", True)
        mixer.set_stream_active("headphones", True)
        a = np.full((4, 2), 0.25, dtype=np.float32)
        b = np.full((4, 2), 0.5, dtype=np.float32)
        mixer.play("a", a)
        self.assertEqual(mixer.active_sound_ids(), ["a"])
        mixer.play("b", b)
        self.assertEqual(mixer.active_sound_ids(), ["b"])
        block = mixer.render_sound("mic", 2)
        np.testing.assert_allclose(block, np.full((2, 2), 0.5, dtype=np.float32))
        block2 = mixer.render_sound("headphones", 2)
        np.testing.assert_allclose(block2, np.full((2, 2), 0.5, dtype=np.float32))
        mixer.render_sound("mic", 2)
        mixer.render_sound("headphones", 2)
        self.assertFalse(mixer.is_playing())
        mixer.play("a", a)
        mixer.stop_all()
        self.assertFalse(mixer.is_playing())
        self.assertFalse(mixer.is_paused())

    def test_seek_sets_position_for_all_active_streams(self):
        from audio.soundpad_mixer import SAMPLE_RATE, SoundpadMixer

        mixer = SoundpadMixer()
        mixer.set_stream_active("mic", True)
        mixer.set_stream_active("headphones", True)
        samples = np.arange(16, dtype=np.float32).reshape(8, 2)
        mixer.play("a", samples)
        mixer.render_sound("mic", 2)
        mixer.render_sound("headphones", 2)
        self.assertAlmostEqual(mixer.position_seconds(), 2 / SAMPLE_RATE)
        self.assertAlmostEqual(mixer.duration_seconds(), 8 / SAMPLE_RATE)
        self.assertTrue(mixer.seek_ratio(0.5))
        self.assertAlmostEqual(mixer.position_seconds(), 4 / SAMPLE_RATE)
        mic_block = mixer.render_sound("mic", 2)
        hp_block = mixer.render_sound("headphones", 2)
        np.testing.assert_allclose(mic_block, samples[4:6])
        np.testing.assert_allclose(hp_block, samples[4:6])
        self.assertTrue(mixer.seek_ratio(1.0))
        mixer.render_sound("mic", 2)
        mixer.render_sound("headphones", 2)
        self.assertFalse(mixer.is_playing())
        self.assertFalse(mixer.seek_ratio(0.5))

    def test_seek_activates_new_stream_at_current_position(self):
        from audio.soundpad_mixer import SoundpadMixer

        mixer = SoundpadMixer()
        mixer.set_stream_active("headphones", True)
        samples = np.arange(16, dtype=np.float32).reshape(8, 2)
        mixer.play("a", samples)
        mixer.render_sound("headphones", 3)
        mixer.set_stream_active("mic", True)
        mic_block = mixer.render_sound("mic", 2)
        np.testing.assert_allclose(mic_block, samples[3:5])

    def test_db_helpers_and_old_percent_conversion(self):
        from audio.soundpad_mixer import (
            MAX_GAIN_DB,
            MIN_GAIN_DB,
            clamp_db,
            db_to_gain,
            format_db,
            gain_to_db,
            nearest_db_preset,
            percent_to_db,
        )

        self.assertAlmostEqual(db_to_gain(0), 1.0)
        self.assertAlmostEqual(db_to_gain(6), 1.995262, places=5)
        self.assertAlmostEqual(db_to_gain(-6), 0.501187, places=5)
        self.assertAlmostEqual(gain_to_db(2.0), 6.0206, places=3)
        self.assertEqual(percent_to_db(100), 0)
        self.assertEqual(percent_to_db(50), -6)
        self.assertEqual(percent_to_db(5), -26)
        self.assertEqual(percent_to_db(0), MIN_GAIN_DB)
        self.assertEqual(percent_to_db(1000), 20)
        self.assertEqual(percent_to_db(10000), 40)
        self.assertEqual(percent_to_db(20000), MAX_GAIN_DB)
        self.assertEqual(MAX_GAIN_DB, 42)
        self.assertEqual(clamp_db(99), MAX_GAIN_DB)
        self.assertEqual(clamp_db(-99), MIN_GAIN_DB)
        self.assertEqual(nearest_db_preset(5), 6)
        self.assertEqual(nearest_db_preset(-2), -3)
        self.assertEqual(nearest_db_preset(-26), -24)
        self.assertEqual(nearest_db_preset(28), 30)
        self.assertEqual(nearest_db_preset(100), MAX_GAIN_DB)
        self.assertEqual(format_db(6), "+6 дБ")
        self.assertEqual(format_db(0), "0 дБ")
        self.assertEqual(format_db(-3), "-3 дБ")

    def test_mixer_pause_keeps_position_and_resume_continues(self):
        from audio.soundpad_mixer import SoundpadMixer

        mixer = SoundpadMixer()
        mixer.set_stream_active("headphones", True)
        samples = np.arange(8, dtype=np.float32).reshape(4, 2)
        mixer.play("a", samples)
        self.assertTrue(mixer.toggle_pause())
        self.assertTrue(mixer.is_paused())
        paused_block = mixer.render_sound("headphones", 2)
        np.testing.assert_allclose(paused_block, np.zeros((2, 2), dtype=np.float32))
        self.assertFalse(mixer.toggle_pause())
        self.assertFalse(mixer.is_paused())
        first = mixer.render_sound("headphones", 2)
        np.testing.assert_allclose(first, samples[:2])
        second = mixer.render_sound("headphones", 2)
        np.testing.assert_allclose(second, samples[2:])
        self.assertFalse(mixer.is_playing())
        self.assertFalse(mixer.set_paused(True))

    def test_mix_microphone_soft_limits_and_headphones_only_soundpad(self):
        from audio.soundpad_mixer import SoundpadMixer, mix_microphone, soft_limit

        mic = np.full((4, 1), 0.8, dtype=np.float32)
        sound = np.full((4, 2), 0.5, dtype=np.float32)
        mixed = mix_microphone(mic, sound, 0.5)
        expected = float(soft_limit(np.array([1.05], dtype=np.float32))[0])
        np.testing.assert_allclose(mixed, np.full((4, 2), expected, dtype=np.float32), rtol=1e-5)
        self.assertLessEqual(float(np.max(np.abs(mixed))), 1.0)
        self.assertGreater(float(mixed[0, 0]), 0.95)
        mixed_quiet = mix_microphone(mic, sound, 0.1)
        np.testing.assert_allclose(mixed_quiet, np.full((4, 2), 0.85, dtype=np.float32), rtol=1e-6)
        out = SoundpadMixer.render_headphones(sound, 4, 0.8)
        np.testing.assert_allclose(out, np.full((4, 2), 0.4, dtype=np.float32), rtol=1e-6)
        limited = SoundpadMixer.render_headphones(sound * 3, 4, 1.0)
        expected_loud = float(soft_limit(np.array([1.5], dtype=np.float32))[0])
        np.testing.assert_allclose(
            limited, np.full((4, 2), expected_loud, dtype=np.float32), rtol=1e-5
        )
        self.assertLessEqual(float(np.max(np.abs(limited))), 1.0)
        loud_mic = mix_microphone(np.full((4, 1), 0.95, dtype=np.float32), sound, 20.0)
        self.assertTrue(np.all(np.isfinite(loud_mic)))
        self.assertLessEqual(float(np.max(np.abs(loud_mic))), 1.0)

    def test_gain_presets_include_quiet_negative_values(self):
        from audio.soundpad_mixer import GAIN_DB_PRESETS, MIN_GAIN_DB, nearest_db_preset

        self.assertEqual(MIN_GAIN_DB, -48)
        self.assertEqual(GAIN_DB_PRESETS[0], MIN_GAIN_DB)
        self.assertEqual(list(GAIN_DB_PRESETS), sorted(GAIN_DB_PRESETS))
        for db in (-48, -42, -36, -30, -24, -18, -15, -12, -9, -6, -3):
            self.assertIn(db, GAIN_DB_PRESETS)
        self.assertEqual(nearest_db_preset(-44), -42)
        self.assertEqual(nearest_db_preset(-34), -36)
        self.assertEqual(nearest_db_preset(-26), -24)

    def test_peak_limiter_keeps_waveform_and_ceiling(self):
        from audio.soundpad_mixer import PeakLimiter

        limiter = PeakLimiter(ceiling=0.97, release_ms=50.0)
        quiet = (np.sin(np.linspace(0.0, 4.0 * np.pi, 256)) * 0.2).astype(np.float32)
        quiet_stereo = np.repeat(quiet[:, None], 2, axis=1)
        passthrough = limiter.process(quiet_stereo)
        np.testing.assert_allclose(passthrough, quiet_stereo, atol=1e-7)
        self.assertEqual(limiter.gain, 1.0)

        loud = (np.sin(np.linspace(0.0, 4.0 * np.pi, 256)) * 2.0).astype(np.float32)
        loud_stereo = np.repeat(loud[:, None], 2, axis=1)
        limited = limiter.process(loud_stereo)
        self.assertLessEqual(float(np.max(np.abs(limited))), 0.97 + 1e-6)
        quiet_mask = np.abs(loud) <= 0.97
        self.assertTrue(np.any(quiet_mask))
        corr = float(np.corrcoef(loud.ravel(), limited[:, 0].ravel())[0, 1])
        self.assertGreater(corr, 0.95)

        for _ in range(80):
            limiter.process(np.zeros((256, 2), dtype=np.float32))
        self.assertGreater(limiter.gain, 0.999)

    def test_peak_limiter_release_restores_gain_gradually(self):
        from audio.soundpad_mixer import PeakLimiter

        limiter = PeakLimiter(ceiling=0.97, release_ms=50.0)
        limiter.process(np.full((8, 2), 3.0, dtype=np.float32))
        self.assertAlmostEqual(limiter.gain, 0.97 / 3.0, places=5)
        after = limiter.process(np.zeros((48, 2), dtype=np.float32))
        self.assertGreater(limiter.gain, 0.97 / 3.0)
        self.assertLess(limiter.gain, 1.0)
        np.testing.assert_allclose(after, np.zeros((48, 2), dtype=np.float32))


class AudioDeviceTests(unittest.TestCase):
    def test_list_filters_virtual_mapper_and_duplicates(self):
        import audio.audio_devices as dev

        class FakeSD:
            default = SimpleNamespace(device=(1, 4))

            @staticmethod
            def query_devices():
                return [
                    {"name": "Переназначение звуковых устройств (Primary Sound)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 0, "default_samplerate": 48000},
                    {"name": "Микрофон (2- Temple)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 0, "default_samplerate": 44100},
                    {"name": "Микрофон (2- Temple)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 1, "default_samplerate": 48000},
                    {"name": "CABLE Output (VB-Audio Virtual Cable)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 1, "default_samplerate": 48000},
                    {"name": "Наушники (2- Temple)", "max_input_channels": 0, "max_output_channels": 2, "hostapi": 1, "default_samplerate": 48000},
                ]

            @staticmethod
            def query_hostapis():
                return [{"name": "MME"}, {"name": "Windows WASAPI"}]

        with mock.patch.object(dev, "sd", FakeSD):
            with mock.patch.object(dev, "_active_endpoints", return_value=[dev.AudioEndpointInfo("ep-mic", "Микрофон (2- Temple)", "capture")]):
                with mock.patch.object(dev, "default_endpoint_id", return_value="ep-mic"):
                    mics = dev.list_physical_microphones()
                    headphones = dev.list_headphones()
        self.assertEqual([d.index for d in mics], [2])
        self.assertEqual(mics[0].endpoint_id, "ep-mic")
        self.assertTrue(mics[0].is_default)
        self.assertEqual([d.name for d in headphones], ["Наушники (2- Temple)"])

    def test_cable_input_prefers_wasapi_over_mme_and_directsound(self):
        import audio.audio_devices as dev

        class FakeSD:
            default = SimpleNamespace(device=(0, 5))

            @staticmethod
            def query_devices():
                return [
                    {"name": "Микрофон (2- Temple)", "max_input_channels": 2, "max_output_channels": 0, "hostapi": 2, "default_samplerate": 48000},
                    {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_input_channels": 0, "max_output_channels": 8, "hostapi": 0, "default_samplerate": 44100},
                    {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_input_channels": 0, "max_output_channels": 8, "hostapi": 1, "default_samplerate": 44100},
                    {"name": "CABLE Input (VB-Audio Virtual Cable)", "max_input_channels": 0, "max_output_channels": 2, "hostapi": 2, "default_samplerate": 48000},
                    {"name": "CABLE Input (VB-Audio Point)", "max_input_channels": 0, "max_output_channels": 8, "hostapi": 3, "default_samplerate": 44100},
                    {"name": "Наушники (2- Temple)", "max_input_channels": 0, "max_output_channels": 2, "hostapi": 2, "default_samplerate": 48000},
                ]

            @staticmethod
            def query_hostapis():
                return [
                    {"name": "MME"},
                    {"name": "Windows DirectSound"},
                    {"name": "Windows WASAPI"},
                    {"name": "Windows WDM-KS"},
                ]

        with mock.patch.object(dev, "sd", FakeSD):
            with mock.patch.object(dev, "list_headphones", return_value=[]):
                self.assertEqual(dev.find_sounddevice_index("cable input", "output"), 3)
            with mock.patch.object(dev, "_active_endpoints", return_value=[]):
                with mock.patch.object(dev, "default_endpoint_id", return_value=""):
                    headphones = dev.list_headphones()
        self.assertEqual([d.index for d in headphones], [5])

    def test_cable_status_uses_presence_fallbacks(self):
        import audio.audio_devices as dev

        with mock.patch.object(dev, "find_cable_input_device", return_value=(None, "")):
            with mock.patch.object(dev, "find_cable_output_device", return_value=(5, "ep-out")):
                with mock.patch.object(dev, "cable_input_present", return_value=True):
                    status = dev.cable_status()
        self.assertTrue(status.input_present)
        self.assertTrue(status.output_present)
        self.assertTrue(status.driver_ready)
        self.assertIsNone(status.input_device_index)
        self.assertEqual(status.output_device_index, 5)
        self.assertEqual(status.output_endpoint_id, "ep-out")


class DefaultMicrophoneRouterTests(unittest.TestCase):
    def test_activate_switches_and_restore_returns_original(self):
        from audio.default_microphone import DefaultMicrophoneRouter

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            current = {"id": "mic-original"}
            calls: list[str] = []

            def get_default():
                return current["id"]

            def set_default(value):
                calls.append(value)
                current["id"] = value

            router = DefaultMicrophoneRouter(
                state,
                get_default_fn=get_default,
                set_default_fn=set_default,
                find_cable_fn=lambda: "cable-out",
            )
            self.assertEqual(router.activate("cable-out", fallback_original_id="mic-original"), "mic-original")
            self.assertEqual(current["id"], "cable-out")
            self.assertEqual(calls, ["cable-out"])
            self.assertTrue(state.is_file())
            self.assertTrue(router.active)
            self.assertTrue(router.restore())
            self.assertEqual(current["id"], "mic-original")
            self.assertFalse(state.exists())
            self.assertFalse(router.active)
            router.shutdown()

    def test_activate_when_already_cable_uses_fallback_original(self):
        from audio.default_microphone import DefaultMicrophoneRouter

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            current = {"id": "cable-out"}
            calls: list[str] = []
            router = DefaultMicrophoneRouter(
                state,
                get_default_fn=lambda: current["id"],
                set_default_fn=lambda value: (calls.append(value), current.__setitem__("id", value)),
                find_cable_fn=lambda: "cable-out",
            )
            self.assertEqual(router.activate("cable-out", fallback_original_id="mic-dev"), "mic-dev")
            self.assertEqual(current["id"], "cable-out")
            self.assertEqual(calls, ["cable-out"])
            self.assertEqual(router.original_endpoint_id, "mic-dev")
            router.shutdown()
            self.assertEqual(current["id"], "mic-dev")

    def test_recover_after_crash_restores_saved_microphone(self):
        import json

        from audio.default_microphone import DefaultMicrophoneRouter

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            state.write_text(json.dumps({"original_id": "mic-original", "cable_id": "cable-out"}), encoding="utf-8")
            current = {"id": "cable-out"}
            calls: list[str] = []
            router = DefaultMicrophoneRouter(
                state,
                get_default_fn=lambda: current["id"],
                set_default_fn=lambda value: (calls.append(value), current.__setitem__("id", value)),
                find_cable_fn=lambda: "cable-out",
            )
            self.assertEqual(calls, ["mic-original"])
            self.assertEqual(current["id"], "mic-original")
            self.assertFalse(state.exists())
            router.shutdown()

    def test_activate_without_any_original_raises(self):
        from audio.default_microphone import DefaultMicrophoneError, DefaultMicrophoneRouter

        with tempfile.TemporaryDirectory() as tmp:
            router = DefaultMicrophoneRouter(
                Path(tmp) / "state.json",
                get_default_fn=lambda: "cable-out",
                set_default_fn=lambda value: None,
                find_cable_fn=lambda: "cable-out",
            )
            with self.assertRaises(DefaultMicrophoneError):
                router.activate("cable-out")
            router.shutdown()

    def test_activate_without_cable_raises(self):
        from audio.default_microphone import DefaultMicrophoneError, DefaultMicrophoneRouter

        with tempfile.TemporaryDirectory() as tmp:
            router = DefaultMicrophoneRouter(
                Path(tmp) / "state.json",
                get_default_fn=lambda: "mic",
                set_default_fn=lambda value: None,
                find_cable_fn=lambda: "",
            )
            with self.assertRaises(DefaultMicrophoneError):
                router.activate("")
            router.shutdown()


class FakeCableStatus:
    def __init__(self, ready=True):
        self.driver_ready = bool(ready)
        self.input_present = bool(ready)
        self.output_present = bool(ready)
        self.input_device_index = 30 if ready else None
        self.output_device_index = 31 if ready else None
        self.input_endpoint_id = "cable-in" if ready else ""
        self.output_endpoint_id = "cable-out" if ready else ""


class FakeStream:
    def __init__(self, kind, kwargs):
        self.kind = kind
        self.kwargs = kwargs
        self.callback = kwargs.get("callback")
        self.started = False
        self.stopped = False
        self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class FakeSD:
    def __init__(self):
        self.streams: list[FakeStream] = []

    def Stream(self, **kwargs):
        stream = FakeStream("duplex", kwargs)
        self.streams.append(stream)
        return stream

    def OutputStream(self, **kwargs):
        stream = FakeStream("output", kwargs)
        self.streams.append(stream)
        return stream

    @staticmethod
    def query_devices(index=None):
        if index is None:
            return []
        return {"max_input_channels": 2, "max_output_channels": 0}


class FakeRouter:
    def __init__(self):
        self.activated = []
        self.restored = 0
        self.shutdown_called = False

    def activate(self, cable_id=None, *, fallback_original_id=""):
        self.activated.append((cable_id, fallback_original_id))
        return fallback_original_id or "mic-original"

    def restore(self):
        self.restored += 1
        return True

    def shutdown(self):
        self.restored += 1
        self.shutdown_called = True


class FakeDeviceProvider:
    def __init__(self, ready=True):
        self.status = FakeCableStatus(ready)

    def list_physical_microphones(self):
        return [SimpleNamespace(index=1, name="Микрофон", endpoint_id="mic-1", is_default=True)]

    def list_headphones(self):
        return [SimpleNamespace(index=2, name="Наушники", endpoint_id="hp-1", is_default=True)]

    def cable_status(self):
        return self.status


class SoundpadAudioServiceTests(unittest.TestCase):
    def _make_service(self, loader=None, ready=True):
        from audio.soundpad_service import SoundpadAudioService

        sd = FakeSD()
        router = FakeRouter()
        provider = FakeDeviceProvider(ready)
        service = SoundpadAudioService(
            router=router,
            sd_module=sd,
            device_provider=provider,
            loader=loader or (lambda path: np.full((8, 2), 0.5, dtype=np.float32)),
        )
        self.addCleanup(service.shutdown)
        return service, sd, router, provider

    def test_two_streams_mix_and_restore_microphone(self):
        service, sd, router, _ = self._make_service()
        mic = SimpleNamespace(index=1, name="Микрофон", endpoint_id="mic-1")
        hp = SimpleNamespace(index=2, name="Наушники", endpoint_id="hp-1")
        service.set_microphone_device(mic)
        service.set_headphone_device(hp)
        service.set_mic_volume(0.5)
        service.set_self_volume(0.8)
        service.preload_sound("s1", "ignored")
        service.set_microphone_enabled(True)
        self.assertEqual(router.activated, [("cable-out", "mic-1")])
        self.assertEqual(len(sd.streams), 1)
        duplex = sd.streams[0]
        self.assertEqual(duplex.kind, "duplex")
        self.assertEqual(duplex.kwargs["device"], (1, 30))
        self.assertEqual(duplex.kwargs["channels"], (2, 2))
        self.assertEqual(duplex.kwargs["samplerate"], 48000)
        self.assertEqual(duplex.kwargs["blocksize"], 512)
        self.assertTrue(duplex.started)

        service.play_sound("s1")
        self.assertEqual(len(sd.streams), 2)
        output = sd.streams[1]
        self.assertEqual(output.kind, "output")
        self.assertEqual(output.kwargs["device"], 2)
        self.assertTrue(output.started)

        frames = 4
        from audio.soundpad_mixer import LIMITER_CEILING

        mic_out = np.zeros((frames, 2), dtype=np.float32)
        duplex.callback(np.full((frames, 2), 0.8, dtype=np.float32), mic_out, frames, None, None)
        np.testing.assert_allclose(
            mic_out, np.full((frames, 2), LIMITER_CEILING, dtype=np.float32), rtol=1e-5
        )

        hp_out = np.zeros((frames, 2), dtype=np.float32)
        output.callback(hp_out, frames, None, None)
        np.testing.assert_allclose(hp_out, np.full((frames, 2), 0.4, dtype=np.float32), rtol=1e-6)

        service.stop_all()
        self.assertFalse(service.mixer.is_playing())
        service.set_microphone_enabled(False)
        self.assertGreaterEqual(router.restored, 1)
        self.assertTrue(duplex.stopped and duplex.closed)
        out_after = np.zeros((frames, 2), dtype=np.float32)
        output.callback(out_after, frames, None, None)
        np.testing.assert_allclose(out_after, np.zeros((frames, 2), dtype=np.float32))
        service.shutdown()
        self.assertTrue(router.shutdown_called)
        self.assertTrue(output.stopped and output.closed)

    def test_service_duration_position_and_seek(self):
        from audio.soundpad_mixer import SAMPLE_RATE

        service, sd, _, _ = self._make_service(
            loader=lambda path: np.arange(16, dtype=np.float32).reshape(8, 2) / 100.0
        )
        service.set_headphone_device(SimpleNamespace(index=2, name="Наушники", endpoint_id="hp-1"))
        service.preload_sound("s1", "ignored")
        service.play_sound("s1")
        self.assertAlmostEqual(service.duration_seconds, 8 / SAMPLE_RATE)
        self.assertAlmostEqual(service.position_seconds, 0.0)
        self.assertTrue(service.seek_ratio(0.25))
        self.assertAlmostEqual(service.position_seconds, 2 / SAMPLE_RATE)
        self.assertTrue(service.seek_seconds(4 / SAMPLE_RATE))
        self.assertAlmostEqual(service.position_seconds, 4 / SAMPLE_RATE)
        self.assertFalse(service.seek_seconds(0.0) is None)
        service.stop_all()
        self.assertEqual(service.duration_seconds, 0.0)
        self.assertEqual(service.position_seconds, 0.0)

    def test_pause_stops_playback_without_losing_position(self):
        service, sd, _, _ = self._make_service(
            loader=lambda path: np.ones((4, 2), dtype=np.float32) * 0.25
        )
        service.set_headphone_device(SimpleNamespace(index=2, name="Наушники", endpoint_id="hp-1"))
        service.preload_sound("s1", "ignored")
        service.play_sound("s1")
        self.assertTrue(service.is_playing)
        self.assertTrue(service.toggle_pause())
        self.assertTrue(service.is_paused)
        self.assertFalse(service.is_playing)
        output = sd.streams[0]
        paused_block = np.ones((4, 2), dtype=np.float32)
        output.callback(paused_block, 4, None, None)
        np.testing.assert_allclose(paused_block, np.zeros((4, 2), dtype=np.float32))
        self.assertFalse(service.toggle_pause())
        self.assertFalse(service.is_paused)
        resumed_block = np.zeros((4, 2), dtype=np.float32)
        output.callback(resumed_block, 4, None, None)
        np.testing.assert_allclose(resumed_block, np.full((4, 2), 0.2, dtype=np.float32), rtol=1e-6)
        service.play_sound("s1")
        self.assertTrue(service.toggle_pause())
        service.stop_all()
        self.assertFalse(service.is_paused)
        self.assertFalse(service.is_playing)

    def test_output_flags_silence_headphones_or_mic_sound(self):
        service, sd, _, _ = self._make_service(
            loader=lambda path: np.full((4, 2), 0.5, dtype=np.float32)
        )
        mic = SimpleNamespace(index=1, name="Микрофон", endpoint_id="mic-1")
        hp = SimpleNamespace(index=2, name="Наушники", endpoint_id="hp-1")
        service.set_microphone_device(mic)
        service.set_headphone_device(hp)
        service.set_mic_volume(1.0)
        service.set_self_volume(1.0)
        service.preload_sound("s1", "ignored")
        service.set_microphone_enabled(True)
        service.play_sound("s1")
        duplex = sd.streams[0]
        output = sd.streams[1]

        service.set_sound_to_headphones(False)
        service.set_sound_to_mic(True)
        mic_out = np.zeros((4, 2), dtype=np.float32)
        duplex.callback(np.full((4, 2), 0.2, dtype=np.float32), mic_out, 4, None, None)
        np.testing.assert_allclose(mic_out, np.full((4, 2), 0.7, dtype=np.float32), rtol=1e-6)
        hp_out = np.ones((4, 2), dtype=np.float32)
        output.callback(hp_out, 4, None, None)
        np.testing.assert_allclose(hp_out, np.zeros((4, 2), dtype=np.float32))

        service.set_sound_to_headphones(True)
        service.set_sound_to_mic(False)
        service.play_sound("s1")
        mic_out = np.zeros((4, 2), dtype=np.float32)
        duplex.callback(np.full((4, 2), 0.2, dtype=np.float32), mic_out, 4, None, None)
        np.testing.assert_allclose(mic_out, np.full((4, 2), 0.2, dtype=np.float32), rtol=1e-6)
        hp_out = np.zeros((4, 2), dtype=np.float32)
        output.callback(hp_out, 4, None, None)
        np.testing.assert_allclose(hp_out, np.full((4, 2), 0.5, dtype=np.float32), rtol=1e-6)

    def test_global_hotkey_instances_get_unique_ids(self):
        from core.autoclicker import GlobalHotkey

        first = GlobalHotkey()
        second = GlobalHotkey()
        self.assertNotEqual(first._hotkey_id, second._hotkey_id)

    def test_callbacks_do_not_block_on_service_lock_and_shutdown_stops_outside_lock(self):
        import threading as _threading

        service, sd, _, _ = self._make_service(
            loader=lambda path: np.full((4, 2), 0.25, dtype=np.float32)
        )
        mic = SimpleNamespace(index=1, name="Микрофон", endpoint_id="mic-1")
        hp = SimpleNamespace(index=2, name="Наушники", endpoint_id="hp-1")
        service.set_microphone_device(mic)
        service.set_headphone_device(hp)
        service.preload_sound("s1", "ignored")
        service.set_microphone_enabled(True)
        service.play_sound("s1")
        duplex, output = sd.streams[0], sd.streams[1]

        service._lock.acquire()
        try:
            errors = []

            def run_mic():
                try:
                    duplex.callback(
                        np.zeros((4, 2), dtype=np.float32),
                        np.zeros((4, 2), dtype=np.float32),
                        4,
                        None,
                        None,
                    )
                except Exception as exc:
                    errors.append(exc)

            def run_hp():
                try:
                    output.callback(np.zeros((4, 2), dtype=np.float32), 4, None, None)
                except Exception as exc:
                    errors.append(exc)

            t1 = _threading.Thread(target=run_mic)
            t2 = _threading.Thread(target=run_hp)
            t1.start()
            t2.start()
            t1.join(0.5)
            t2.join(0.5)
            self.assertFalse(t1.is_alive(), "микрофонный callback заблокировался на блокировке сервиса")
            self.assertFalse(t2.is_alive(), "callback наушников заблокировался на блокировке сервиса")
            self.assertEqual(errors, [])
        finally:
            service._lock.release()

        lock_free = []
        original_stop_duplex = duplex.stop
        original_stop_output = output.stop

        def check_duplex_stop():
            acquired = service._lock.acquire(blocking=False)
            lock_free.append(bool(acquired))
            if acquired:
                service._lock.release()
            original_stop_duplex()

        def check_output_stop():
            acquired = service._lock.acquire(blocking=False)
            lock_free.append(bool(acquired))
            if acquired:
                service._lock.release()
            original_stop_output()

        duplex.stop = check_duplex_stop
        output.stop = check_output_stop
        service.shutdown()
        self.assertEqual(lock_free, [True, True])
        self.assertTrue(duplex.closed and output.closed)

    def test_enable_microphone_requires_cable(self):
        from audio.soundpad_service import SoundpadServiceError

        service, _, router, _ = self._make_service(ready=False)
        with self.assertRaises(SoundpadServiceError):
            service.set_microphone_enabled(True)
        self.assertEqual(router.activated, [])

    def test_enable_rolls_back_router_if_stream_fails(self):
        from audio.soundpad_service import SoundpadServiceError

        class BrokenSD(FakeSD):
            def Stream(self, **kwargs):
                raise RuntimeError("stream error")

        sd = BrokenSD()
        router = FakeRouter()
        from audio.soundpad_service import SoundpadAudioService

        service = SoundpadAudioService(sd_module=sd, router=router, device_provider=FakeDeviceProvider())
        self.addCleanup(service.shutdown)
        service.set_microphone_device(SimpleNamespace(index=1, name="Микрофон", endpoint_id="mic-1"))
        with self.assertRaises(SoundpadServiceError):
            service.set_microphone_enabled(True)
        self.assertEqual(len(router.activated), 1)
        self.assertEqual(router.restored, 1)
        self.assertFalse(service.microphone_enabled)

    def test_sync_sounds_preloads_existing_and_drops_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "a.wav"
            existing.write_bytes(b"x")
            loaded = []

            def loader(path):
                loaded.append(path)
                return np.ones((4, 2), dtype=np.float32) * 0.1

            service, _, _, _ = self._make_service(loader=loader)
            service._sounds["stale"] = np.zeros((2, 2), dtype=np.float32)
            service.sync_sounds(
                [
                    {"id": "a", "path": str(existing)},
                    {"id": "missing", "path": str(Path(tmp) / "missing.wav")},
                ]
            )
            self.assertEqual(set(service._sounds), {"a"})
            self.assertEqual(loaded, [str(existing)])
            service.sync_sounds([{"id": "a", "path": str(existing)}])
            self.assertEqual(len(loaded), 1)

    def test_refresh_devices_clears_idle_devices_only(self):
        service, _, _, _ = self._make_service()
        service.set_microphone_device(SimpleNamespace(index=1, name="Микрофон", endpoint_id="mic-1"))
        service.set_headphone_device(SimpleNamespace(index=2, name="Наушники", endpoint_id="hp-1"))
        service.refresh_devices()
        self.assertIsNone(service.microphone_device)
        self.assertIsNone(service.headphone_device)


class VBCableTests(unittest.TestCase):
    def test_vbcable_setup_path_prefers_x64(self):
        from core import vbcable

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "VBCABLE_Setup.exe").write_bytes(b"x")
            (folder / "VBCABLE_Setup_x64.exe").write_bytes(b"x")
            with mock.patch.object(vbcable, "vbcable_dir", return_value=folder):
                self.assertEqual(vbcable.vbcable_setup_path().name, "VBCABLE_Setup_x64.exe")

    def test_install_vbcable_runs_silent_setup(self):
        from core import vbcable

        with tempfile.TemporaryDirectory() as tmp:
            setup = Path(tmp) / "VBCABLE_Setup_x64.exe"
            setup.write_bytes(b"x")
            completed = SimpleNamespace(returncode=0)
            with mock.patch.object(vbcable, "vbcable_setup_path", return_value=setup):
                with mock.patch.object(vbcable.subprocess, "run", return_value=completed) as run:
                    with mock.patch.object(vbcable.time, "sleep"):
                        self.assertTrue(vbcable.install_vbcable())
            args, kwargs = run.call_args
            self.assertEqual(args[0], [str(setup), "-i", "-h"])
            self.assertEqual(kwargs["cwd"], str(setup.parent))
            self.assertTrue(kwargs["timeout"])
            self.assertEqual(kwargs["stdout"], vbcable.subprocess.DEVNULL)
            self.assertEqual(kwargs["stderr"], vbcable.subprocess.DEVNULL)

    def test_install_vbcable_handles_missing_and_failing_setup(self):
        from core import vbcable

        with mock.patch.object(vbcable, "vbcable_setup_path", return_value=None):
            self.assertFalse(vbcable.install_vbcable())
        with tempfile.TemporaryDirectory() as tmp:
            setup = Path(tmp) / "VBCABLE_Setup_x64.exe"
            setup.write_bytes(b"x")
            with mock.patch.object(vbcable, "vbcable_setup_path", return_value=setup):
                with mock.patch.object(vbcable.subprocess, "run", return_value=SimpleNamespace(returncode=2)):
                    self.assertFalse(vbcable.install_vbcable())
                with mock.patch.object(vbcable.subprocess, "run", side_effect=OSError("no")):
                    self.assertFalse(vbcable.install_vbcable())

    def test_ensure_vbcable_installs_only_when_missing(self):
        from core import vbcable

        with mock.patch.object(vbcable, "_cable_present", return_value=True):
            with mock.patch.object(vbcable, "install_vbcable") as install:
                self.assertTrue(vbcable.ensure_vbcable())
                install.assert_not_called()
        with mock.patch.object(vbcable, "_cable_present", side_effect=[False, False, True]):
            with mock.patch.object(vbcable, "install_vbcable") as install:
                with mock.patch.object(vbcable.time, "sleep"):
                    self.assertTrue(vbcable.ensure_vbcable())
                install.assert_called_once()
        with mock.patch.object(vbcable, "_cable_present", return_value=False):
            with mock.patch.object(vbcable, "install_vbcable") as install:
                self.assertFalse(vbcable.ensure_vbcable(install=False))
                install.assert_not_called()


class BuildVBCableTests(unittest.TestCase):
    def _zip_bytes(self, target: Path) -> None:
        with zipfile.ZipFile(target, "w") as zipped:
            zipped.writestr("VBCABLE_Driver_Pack43/VBCABLE_Setup_x64.exe", b"setup")
            zipped.writestr("VBCABLE_Driver_Pack43/vbaudio_cable64_win7.sys", b"driver")

    def test_archive_validation(self):
        import build

        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.zip"
            self._zip_bytes(good)
            self.assertTrue(build._archive_looks_valid(good))
            bad = Path(tmp) / "bad.zip"
            with zipfile.ZipFile(bad, "w") as zipped:
                zipped.writestr("readme.txt", b"x")
            self.assertFalse(build._archive_looks_valid(bad))
            not_zip = Path(tmp) / "x.zip"
            not_zip.write_bytes(b"broken")
            self.assertFalse(build._archive_looks_valid(not_zip))

    def test_prepare_vbcable_files_downloads_and_extracts(self):
        import build

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            dest = Path(tmp) / "native_vbcable"
            work.mkdir()

            def fake_curl(url, target):
                self._zip_bytes(target)
                return True

            with mock.patch.object(build, "VBCABLE_DIR", dest):
                with mock.patch.object(build, "BUILD_DIR", work):
                    with mock.patch.object(build, "_curl_download", side_effect=fake_curl):
                        with mock.patch.object(build, "_download_file") as http:
                            result = build.prepare_vbcable_files()
            self.assertEqual(result, dest)
            self.assertTrue((dest / "VBCABLE_Setup_x64.exe").is_file())
            self.assertTrue((dest / "vbaudio_cable64_win7.sys").is_file())
            http.assert_not_called()

    def test_prepare_vbcable_files_uses_http_when_curl_fails(self):
        import build

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            dest = Path(tmp) / "native_vbcable"
            work.mkdir()

            def fake_http(url, target):
                self._zip_bytes(target)
                return True

            with mock.patch.object(build, "VBCABLE_DIR", dest):
                with mock.patch.object(build, "BUILD_DIR", work):
                    with mock.patch.object(build, "_curl_download", return_value=False):
                        with mock.patch.object(build, "_download_file", side_effect=fake_http):
                            result = build.prepare_vbcable_files()
            self.assertEqual(result, dest)
            self.assertTrue((dest / "VBCABLE_Setup_x64.exe").is_file())

    def test_prepare_vbcable_files_raises_when_download_fails(self):
        import build

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            dest = Path(tmp) / "native_vbcable"
            work.mkdir()
            with mock.patch.object(build, "VBCABLE_DIR", dest):
                with mock.patch.object(build, "BUILD_DIR", work):
                    with mock.patch.object(build, "_curl_download", return_value=False):
                        with mock.patch.object(build, "_download_file", return_value=False):
                            with self.assertRaises(RuntimeError):
                                build.prepare_vbcable_files()


if __name__ == "__main__":
    unittest.main()
