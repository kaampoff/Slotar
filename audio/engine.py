"""Независимый аудиодвижок Slotar: декодирование, ресемплинг, запись в Shared Memory.

Не подключён к интерфейсу и существующему саундпаду 1.4.5. Может использоваться
с нативным C++ потребителем SlotarAudioEngine или с тестовым буфером.
"""
from __future__ import annotations

import threading
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from audio.decoder import AudioData, decode_audio
from audio.diagnostics import AudioDiagnostics, read_diagnostics
from audio.playback import PlaybackController
from audio.resampler import fit_audio, sanitize_samples


@dataclass(frozen=True)
class PreparedAudio:
    samples: array
    sample_rate: int
    channels: int
    source_path: str = ""

    @property
    def frames(self) -> int:
        return len(self.samples) // max(1, self.channels)


class AudioEngine:
    def __init__(
        self,
        bridge: Any,
        decoder: Callable[[str | Path], AudioData] = decode_audio,
        *,
        realtime: bool = True,
        chunk_frames: int = 512,
    ) -> None:
        self.bridge = bridge
        self.decoder = decoder
        self.realtime = bool(realtime)
        self.chunk_frames = int(chunk_frames)
        self._controller: PlaybackController | None = None
        self._lock = threading.Lock()
        self._current: PreparedAudio | None = None

    @property
    def target_rate(self) -> int:
        return int(getattr(self.bridge, "sample_rate"))

    @property
    def target_channels(self) -> int:
        return int(getattr(self.bridge, "channels"))

    def prepare_file(self, path: str | Path) -> PreparedAudio:
        data = self.decoder(path)
        return self.prepare_samples(
            data.samples,
            data.sample_rate,
            data.channels,
            source_path=str(path),
        )

    def prepare_samples(
        self,
        samples: array,
        sample_rate: int,
        channels: int,
        *,
        source_path: str = "",
    ) -> PreparedAudio:
        clean = sanitize_samples(samples)
        fitted = fit_audio(
            clean,
            sample_rate,
            channels,
            self.target_rate,
            self.target_channels,
        )
        return PreparedAudio(
            samples=fitted,
            sample_rate=self.target_rate,
            channels=self.target_channels,
            source_path=source_path,
        )

    def play_prepared(self, prepared: PreparedAudio, *, wait: bool = False) -> None:
        with self._lock:
            if self._controller is not None:
                self._controller.stop()
            self._controller = None
            if hasattr(self.bridge, "set_bypass"):
                self.bridge.set_bypass(False)
            if hasattr(self.bridge, "set_enabled"):
                self.bridge.set_enabled(True)
            controller = PlaybackController(
                self.bridge,
                chunk_frames=self.chunk_frames,
                realtime=self.realtime,
            )
            self._controller = controller
            self._current = prepared
            controller.start(prepared.samples, prepared.sample_rate, prepared.channels)
        if wait:
            controller.join()

    def play_file(self, path: str | Path, *, wait: bool = False) -> PreparedAudio:
        prepared = self.prepare_file(path)
        self.play_prepared(prepared, wait=wait)
        return prepared

    def play_samples(
        self,
        samples: array,
        sample_rate: int,
        channels: int,
        *,
        wait: bool = False,
    ) -> PreparedAudio:
        prepared = self.prepare_samples(samples, sample_rate, channels)
        self.play_prepared(prepared, wait=wait)
        return prepared

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            controller = self._controller
            self._controller = None
            self._current = None
        if controller is not None:
            controller.stop(timeout=timeout)
        if hasattr(self.bridge, "set_enabled"):
            self.bridge.set_enabled(False)

    def is_playing(self) -> bool:
        with self._lock:
            controller = self._controller
        return bool(controller is not None and controller.is_playing())

    def set_volume(self, volume: float) -> None:
        if hasattr(self.bridge, "set_volume"):
            self.bridge.set_volume(volume)

    def diagnostics(self) -> AudioDiagnostics:
        return read_diagnostics(self.bridge)
