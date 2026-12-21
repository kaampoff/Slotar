"""Аудиомодули встроенного саундпада Slotar: загружаются по требованию."""
from __future__ import annotations

import importlib
from typing import Any

_EXPORTS: dict[str, str] = {
    "AudioDeviceInfo": "audio.audio_devices",
    "AudioEndpointInfo": "audio.audio_devices",
    "CableStatus": "audio.audio_devices",
    "cable_status": "audio.audio_devices",
    "default_headphones": "audio.audio_devices",
    "default_microphone": "audio.audio_devices",
    "list_headphones": "audio.audio_devices",
    "list_physical_microphones": "audio.audio_devices",
    "DefaultMicrophoneError": "audio.default_microphone",
    "DefaultMicrophoneRouter": "audio.default_microphone",
    "SoundpadAudioError": "audio.soundpad_mixer",
    "SoundpadMixer": "audio.soundpad_mixer",
    "load_sound_file": "audio.soundpad_mixer",
    "mix_microphone": "audio.soundpad_mixer",
    "SoundpadAudioService": "audio.soundpad_service",
    "SoundpadServiceError": "audio.soundpad_service",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module_name), name)
    globals()[name] = value
    return value
