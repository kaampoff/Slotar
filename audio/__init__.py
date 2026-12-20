"""Независимый аудиомодуль Slotar (без GUI и без установки APO)."""
from audio.decoder import AudioData, DecodeError, decode_audio
from audio.diagnostics import AudioDiagnostics, read_diagnostics
from audio.engine import AudioEngine, PreparedAudio
from audio.playback import PlaybackController
from audio.resampler import convert_channels, fit_audio, resample_linear, sanitize_samples
from audio.shared_memory import SharedAudioBuffer, SharedAudioHeader, SharedMemoryError, mapping_name

__all__ = [
    "AudioData",
    "AudioDiagnostics",
    "AudioEngine",
    "DecodeError",
    "PlaybackController",
    "PreparedAudio",
    "SharedAudioBuffer",
    "SharedAudioHeader",
    "SharedMemoryError",
    "convert_channels",
    "decode_audio",
    "fit_audio",
    "mapping_name",
    "read_diagnostics",
    "resample_linear",
    "sanitize_samples",
]
