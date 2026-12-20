"""Аудиомодуль встроенного саундпада Slotar: VB-Cable, два потока и микшер."""
from audio.audio_devices import (
    AudioDeviceInfo,
    AudioEndpointInfo,
    CableStatus,
    cable_status,
    default_headphones,
    default_microphone,
    list_headphones,
    list_physical_microphones,
)
from audio.default_microphone import DefaultMicrophoneError, DefaultMicrophoneRouter
from audio.soundpad_mixer import SoundpadAudioError, SoundpadMixer, load_sound_file, mix_microphone
from audio.soundpad_service import SoundpadAudioService, SoundpadServiceError

__all__ = [
    "AudioDeviceInfo",
    "AudioEndpointInfo",
    "CableStatus",
    "DefaultMicrophoneError",
    "DefaultMicrophoneRouter",
    "SoundpadAudioError",
    "SoundpadAudioService",
    "SoundpadMixer",
    "SoundpadServiceError",
    "cable_status",
    "default_headphones",
    "default_microphone",
    "list_headphones",
    "list_physical_microphones",
    "load_sound_file",
    "mix_microphone",
]
