"""Двухпоточный микшер саундпада: полифония, ресемплинг и защита от клиппинга."""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 48000
CHANNELS = 2
BLOCKSIZE = 512
MIN_GAIN_DB = -48
MAX_GAIN_DB = 42
GAIN_DB_PRESETS = (-48, -42, -36, -30, -24, -18, -15, -12, -9, -6, -3, 0, 3, 6, 9, 12, 18, 24, 30, 36, 42)
SOFT_LIMIT_THRESHOLD = 0.85
LIMITER_CEILING = 0.97
LIMITER_RELEASE_MS = 120.0


def db_to_gain(db: float) -> float:
    """Переводит децибелы в линейный коэффициент усиления."""
    return float(10.0 ** (float(db) / 20.0))


def gain_to_db(gain: float) -> float:
    value = max(float(gain), 1e-6)
    return 20.0 * math.log10(value)


def percent_to_db(percent: float) -> int:
    """Переводит старую настройку 0..100% в целые децибелы."""
    value = max(0.0, float(percent))
    if value <= 0.0:
        return MIN_GAIN_DB
    db = gain_to_db(value / 100.0)
    return max(MIN_GAIN_DB, min(MAX_GAIN_DB, int(round(db))))


def clamp_db(db: float) -> int:
    return max(MIN_GAIN_DB, min(MAX_GAIN_DB, int(round(float(db)))))


def nearest_db_preset(db: float) -> int:
    """Подбирает ближайшее популярное значение громкости из списка пресетов."""
    value = float(db)
    return min(GAIN_DB_PRESETS, key=lambda item: (abs(item - value), abs(item)))


def format_db(db: float) -> str:
    value = clamp_db(db)
    if value > 0:
        return f"+{value} дБ"
    return f"{value} дБ"


def soft_limit(samples: np.ndarray, threshold: float = SOFT_LIMIT_THRESHOLD) -> np.ndarray:
    """Мягко ограничивает пики выше порога, чтобы громкий звук не трещал и не пропадал."""
    array = np.asarray(samples, dtype=np.float32)
    magnitude = np.abs(array)
    over = magnitude > threshold
    if np.any(over):
        result = array.copy()
        span = max(1e-6, 1.0 - threshold)
        limited = threshold + span * np.tanh((magnitude[over] - threshold) / span)
        result[over] = np.sign(array[over]) * limited.astype(np.float32)
        return result
    return array.copy()


class PeakLimiter:
    """Пиковый лимитер без искажения формы волны.

    В отличие от мягкого ограничения (soft_limit), он не сжимает пики по нелинейной
    кривой, а плавно снижает усиление всего сигнала и восстанавливает его после пика.
    Звук не «корёжится» даже на громких значениях в дБ. Срабатывание мгновенное,
    восстановление — экспоненциальное, поэтому задержки и лишних буферов нет.
    """

    def __init__(
        self,
        ceiling: float = LIMITER_CEILING,
        release_ms: float = LIMITER_RELEASE_MS,
        sample_rate: int = SAMPLE_RATE,
    ) -> None:
        self.ceiling = float(ceiling)
        release_samples = max(1.0, float(release_ms) * float(sample_rate) / 1000.0)
        self._release = math.exp(-1.0 / release_samples)
        self._gain = 1.0

    @property
    def gain(self) -> float:
        return self._gain

    def reset(self) -> None:
        self._gain = 1.0

    def process(self, samples: np.ndarray) -> np.ndarray:
        array = np.asarray(samples, dtype=np.float32)
        if array.ndim == 1:
            array = array.reshape(-1, 1)
        if array.shape[0] <= 0:
            return np.ascontiguousarray(array, dtype=np.float32)
        peaks = np.max(np.abs(array), axis=1).tolist()
        gains: list[float] = [1.0] * len(peaks)
        gain = self._gain
        release = self._release
        ceiling = self.ceiling
        for index, peak in enumerate(peaks):
            target = 1.0 if peak <= ceiling else ceiling / peak
            if target < gain:
                gain = target
            else:
                gain = target + (gain - target) * release
            gains[index] = gain
        self._gain = gain
        output = array * np.asarray(gains, dtype=np.float32)[:, None]
        return np.ascontiguousarray(output, dtype=np.float32)


class SoundpadAudioError(RuntimeError):
    pass


def load_sound_file(
    path: str | Path,
    *,
    target_rate: int = SAMPLE_RATE,
    target_channels: int = CHANNELS,
) -> np.ndarray:
    """Декодирует MP3/WAV/OGG/FLAC в float32 stereo 48000 Гц."""
    file_path = Path(path)
    if not file_path.is_file():
        raise SoundpadAudioError(f"Файл звука не найден: {file_path}")
    try:
        import soundfile as sf
    except Exception as exc:
        raise SoundpadAudioError("Библиотека soundfile недоступна") from exc
    try:
        data, sample_rate = sf.read(str(file_path), dtype="float32", always_2d=True)
    except Exception as exc:
        raise SoundpadAudioError(f"Не удалось декодировать {file_path.name}: {exc}") from exc
    array = np.asarray(data, dtype=np.float32)
    if array.ndim == 1:
        array = array.reshape(-1, 1)
    if array.size == 0 or array.shape[0] == 0:
        return np.zeros((0, target_channels), dtype=np.float32)
    array = np.nan_to_num(array, nan=0.0, posinf=0.0, neginf=0.0)
    if array.shape[1] == 1 and target_channels == 2:
        array = np.repeat(array, 2, axis=1)
    elif array.shape[1] > target_channels:
        array = array[:, :target_channels]
    elif array.shape[1] < target_channels:
        pad = np.repeat(array[:, -1:], target_channels - array.shape[1], axis=1)
        array = np.concatenate([array, pad], axis=1)
    if int(sample_rate) <= 0 or int(target_rate) <= 0:
        raise SoundpadAudioError("Некорректная частота дискретизации аудиофайла")
    if int(sample_rate) != int(target_rate):
        source_frames = array.shape[0]
        target_frames = max(1, int(round(source_frames * float(target_rate) / float(sample_rate))))
        old_x = np.arange(source_frames, dtype=np.float64)
        new_x = np.arange(target_frames, dtype=np.float64) * float(sample_rate) / float(target_rate)
        channels: list[np.ndarray] = []
        for channel in range(target_channels):
            resampled = np.interp(new_x, old_x, array[:, channel].astype(np.float64))
            channels.append(resampled.astype(np.float32))
        array = np.stack(channels, axis=1).astype(np.float32)
    return np.ascontiguousarray(array, dtype=np.float32)


def mix_microphone_raw(
    microphone: np.ndarray,
    soundpad: np.ndarray,
    mic_volume: float,
) -> np.ndarray:
    """Суммирует голос микрофона и звук саундпада с заданным усилением без ограничения."""
    mic = np.asarray(microphone, dtype=np.float32)
    sound = np.asarray(soundpad, dtype=np.float32)
    if mic.ndim == 1:
        mic = mic.reshape(-1, 1)
    if sound.ndim == 1:
        sound = sound.reshape(-1, 1)
    if mic.shape[1] == 1:
        mic = np.repeat(mic, 2, axis=1)
    elif mic.shape[1] > 2:
        mic = mic[:, :2]
    if sound.shape[1] == 1:
        sound = np.repeat(sound, 2, axis=1)
    elif sound.shape[1] > 2:
        sound = sound[:, :2]
    frames = mic.shape[0]
    if sound.shape[0] < frames:
        padded = np.zeros((frames, 2), dtype=np.float32)
        padded[: sound.shape[0]] = sound
        sound = padded
    elif sound.shape[0] > frames:
        sound = sound[:frames]
    gain = max(0.0, float(mic_volume))
    mixed = mic + sound * gain
    return np.ascontiguousarray(mixed, dtype=np.float32)


def mix_microphone(
    microphone: np.ndarray,
    soundpad: np.ndarray,
    mic_volume: float,
) -> np.ndarray:
    return soft_limit(mix_microphone_raw(microphone, soundpad, mic_volume))


@dataclass
class ActiveSound:
    sound_id: str
    samples: np.ndarray
    positions: dict[str, int] = field(default_factory=dict)


class SoundpadMixer:
    """Полифонический микшер: отдельные позиции для потока микрофона и наушников."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._active: list[ActiveSound] = []
        self._active_streams: set[str] = set()
        self._paused = False

    def set_stream_active(self, stream: str, active: bool) -> None:
        name = str(stream)
        with self._lock:
            if active:
                self._active_streams.add(name)
                for track in self._active:
                    if name not in track.positions:
                        track.positions[name] = self._track_position_locked(track)
            else:
                self._active_streams.discard(name)
                self._prune_locked()

    def play(self, sound_id: str, samples: Any) -> None:
        array = np.asarray(samples, dtype=np.float32)
        if array.ndim == 1:
            array = array.reshape(-1, 1)
        if array.shape[1] == 1:
            array = np.repeat(array, 2, axis=1)
        elif array.shape[1] > 2:
            array = array[:, :2]
        array = np.ascontiguousarray(np.nan_to_num(array, nan=0.0, posinf=0.0, neginf=0.0), dtype=np.float32)
        with self._lock:
            if array.shape[0] <= 0:
                return
            self._active.clear()
            self._paused = False
            track = ActiveSound(
                sound_id=str(sound_id),
                samples=array,
                positions={stream: 0 for stream in self._active_streams},
            )
            self._active.append(track)

    def stop_all(self) -> None:
        with self._lock:
            self._active.clear()
            self._paused = False

    def is_playing(self) -> bool:
        with self._lock:
            return bool(self._active)

    def is_paused(self) -> bool:
        with self._lock:
            return bool(self._paused)

    def set_paused(self, paused: bool) -> bool:
        with self._lock:
            self._paused = bool(paused) and bool(self._active)
            return self._paused

    def toggle_pause(self) -> bool:
        with self._lock:
            if not self._active:
                self._paused = False
                return False
            self._paused = not self._paused
            return self._paused

    def _track_position_locked(self, track: ActiveSound) -> int:
        positions = [
            int(track.positions[name])
            for name in self._active_streams
            if name in track.positions
        ]
        if positions:
            return min(positions)
        if track.positions:
            return min(int(value) for value in track.positions.values())
        return 0

    def duration_seconds(self) -> float:
        with self._lock:
            if not self._active:
                return 0.0
            return float(self._active[0].samples.shape[0]) / float(SAMPLE_RATE)

    def position_seconds(self) -> float:
        with self._lock:
            if not self._active:
                return 0.0
            track = self._active[0]
            length = int(track.samples.shape[0])
            return float(min(length, max(0, self._track_position_locked(track)))) / float(SAMPLE_RATE)

    def seek_ratio(self, ratio: float) -> bool:
        value = max(0.0, min(1.0, float(ratio)))
        with self._lock:
            if not self._active:
                return False
            track = self._active[0]
            length = int(track.samples.shape[0])
            target = max(0, min(length, int(round(value * length))))
            streams = set(track.positions.keys()) | set(self._active_streams)
            for name in streams:
                track.positions[name] = target
            return True

    def active_sound_ids(self) -> list[str]:
        with self._lock:
            return [track.sound_id for track in self._active]

    def _prune_locked(self) -> None:
        streams = self._active_streams
        keep: list[ActiveSound] = []
        for track in self._active:
            length = int(track.samples.shape[0])
            if streams:
                finished = all(track.positions.get(name, length) >= length for name in streams)
            else:
                finished = any(value >= length for value in track.positions.values()) or not track.positions
            if not finished:
                keep.append(track)
        self._active = keep

    def render_sound(self, stream: str, frames: int) -> np.ndarray:
        count = max(0, int(frames))
        mix = np.zeros((count, 2), dtype=np.float32)
        if count <= 0:
            return mix
        name = str(stream)
        with self._lock:
            if self._paused:
                return mix
            for track in list(self._active):
                length = int(track.samples.shape[0])
                position = int(track.positions.get(name, 0))
                if position < length:
                    amount = min(count, length - position)
                    mix[:amount] += track.samples[position : position + amount]
                    track.positions[name] = position + amount
            self._prune_locked()
        return mix

    @staticmethod
    def render_headphones(soundpad: np.ndarray, frames: int, volume: float) -> np.ndarray:
        count = max(0, int(frames))
        output = np.zeros((count, 2), dtype=np.float32)
        if count <= 0:
            return output
        sound = np.asarray(soundpad, dtype=np.float32)
        if sound.ndim == 1:
            sound = sound.reshape(-1, 1)
        if sound.shape[1] == 1:
            sound = np.repeat(sound, 2, axis=1)
        elif sound.shape[1] > 2:
            sound = sound[:, :2]
        amount = min(count, sound.shape[0])
        if amount > 0:
            output[:amount] = sound[:amount] * max(0.0, float(volume))
        return np.ascontiguousarray(soft_limit(output), dtype=np.float32)
