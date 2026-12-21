"""Двухпоточный аудиодвижок встроенного саундпада Slotar."""
from __future__ import annotations

import atexit
import threading
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from audio.audio_devices import (
    BLOCKSIZE,
    CHANNELS,
    SAMPLE_RATE,
    AudioDeviceInfo,
    CableStatus,
    cable_status,
    list_headphones,
    list_physical_microphones,
)
from audio.default_microphone import DefaultMicrophoneError, DefaultMicrophoneRouter
from audio.soundpad_mixer import (
    MAX_GAIN_DB,
    PeakLimiter,
    SoundpadAudioError,
    SoundpadMixer,
    db_to_gain,
    load_sound_file,
    mix_microphone_raw,
)

try:
    import sounddevice as sd
    from sounddevice import PortAudioError
except Exception:  # pragma: no cover
    sd = None  # type: ignore[assignment]

    class PortAudioError(Exception):  # type: ignore[no-redef]
        pass


class SoundpadServiceError(RuntimeError):
    pass


class SoundpadAudioService:
    """Поток 1: физический микрофон + саундпад -> CABLE Input. Поток 2: саундпад -> наушники."""

    def __init__(
        self,
        *,
        logger: Any = None,
        mixer: SoundpadMixer | None = None,
        router: DefaultMicrophoneRouter | None = None,
        sd_module: Any = None,
        device_provider: Any = None,
        loader: Callable[[str], np.ndarray] = load_sound_file,
    ) -> None:
        self.logger = logger
        self.mixer = mixer or SoundpadMixer()
        self._router = router or DefaultMicrophoneRouter(logger=logger)
        self._sd = sd_module if sd_module is not None else sd
        self._devices = device_provider
        self._loader = loader
        self._lock = threading.RLock()
        self._sounds: dict[str, np.ndarray] = {}
        self._mic_stream: Any = None
        self._headphone_stream: Any = None
        self._mic_device: AudioDeviceInfo | None = None
        self._headphone_device: AudioDeviceInfo | None = None
        self._current_duration_seconds = 0.0
        self._mic_enabled = False
        self._sound_to_mic = True
        self._sound_to_headphones = True
        self._mic_volume = 1.0
        self._self_volume = 0.8
        self._max_gain = db_to_gain(MAX_GAIN_DB) + 0.5
        self._closed = False
        self._mic_error_logged = False
        self._headphone_error_logged = False
        self._mic_limiter = PeakLimiter()
        self._headphone_limiter = PeakLimiter()
        atexit.register(self.shutdown)

    def _log(self, level: str, message: str, *args: Any) -> None:
        if self.logger is None:
            return
        try:
            getattr(self.logger, level)(message, *args)
        except Exception:
            pass

    def _devices_module(self) -> Any:
        if self._devices is not None:
            return self._devices
        from audio import audio_devices

        return audio_devices

    def list_microphones(self) -> list[AudioDeviceInfo]:
        return list(self._devices_module().list_physical_microphones())

    def list_headphones(self) -> list[AudioDeviceInfo]:
        return list(self._devices_module().list_headphones())

    def cable_status(self) -> CableStatus:
        return self._devices_module().cable_status()

    @property
    def microphone_enabled(self) -> bool:
        with self._lock:
            return self._mic_enabled

    @property
    def mic_volume(self) -> float:
        with self._lock:
            return self._mic_volume

    @property
    def self_volume(self) -> float:
        with self._lock:
            return self._self_volume

    @property
    def microphone_device(self) -> AudioDeviceInfo | None:
        with self._lock:
            return self._mic_device

    @property
    def headphone_device(self) -> AudioDeviceInfo | None:
        with self._lock:
            return self._headphone_device

    def set_microphone_device(self, device: AudioDeviceInfo | None) -> None:
        restart = False
        old_stream = None
        with self._lock:
            changed = (
                (device.index if device is not None else None)
                != (self._mic_device.index if self._mic_device is not None else None)
            )
            self._mic_device = device
            restart = bool(changed and self._mic_enabled)
            if restart:
                old_stream = self._mic_stream
                self._mic_stream = None
        if old_stream is not None:
            self._stop_stream(old_stream, "Поток микрофона")
            self.mixer.set_stream_active("mic", False)
        if restart:
            with self._lock:
                self._start_mic_stream_locked()

    def set_headphone_device(self, device: AudioDeviceInfo | None) -> None:
        restart = False
        old_stream = None
        with self._lock:
            changed = (
                (device.index if device is not None else None)
                != (self._headphone_device.index if self._headphone_device is not None else None)
            )
            self._headphone_device = device
            restart = bool(changed and self._headphone_stream is not None)
            if restart:
                old_stream = self._headphone_stream
                self._headphone_stream = None
        if old_stream is not None:
            self._stop_stream(old_stream, "Поток наушников")
            self.mixer.set_stream_active("headphones", False)
        if restart:
            with self._lock:
                self._start_headphone_stream_locked()

    @property
    def sound_to_mic(self) -> bool:
        with self._lock:
            return bool(self._sound_to_mic)

    @property
    def sound_to_headphones(self) -> bool:
        with self._lock:
            return bool(self._sound_to_headphones)

    def set_sound_to_mic(self, enabled: bool) -> None:
        with self._lock:
            self._sound_to_mic = bool(enabled)

    def set_sound_to_headphones(self, enabled: bool) -> None:
        with self._lock:
            self._sound_to_headphones = bool(enabled)

    def set_mic_volume(self, value: float) -> None:
        with self._lock:
            self._mic_volume = max(0.0, min(self._max_gain, float(value)))

    def set_self_volume(self, value: float) -> None:
        with self._lock:
            self._self_volume = max(0.0, min(self._max_gain, float(value)))

    def preload_sound(self, sound_id: str, path: str) -> np.ndarray:
        samples = self._loader(path)
        with self._lock:
            self._sounds[str(sound_id)] = samples
        return samples

    def remove_sound(self, sound_id: str) -> None:
        with self._lock:
            self._sounds.pop(str(sound_id), None)

    def sync_sounds(self, sounds: list[dict[str, Any]]) -> None:
        """Загружает все звуки из настроек и убирает удалённые из памяти."""
        wanted: set[str] = set()
        for item in sounds or []:
            sound_id = str(item.get("id") or "")
            path = str(item.get("path") or "")
            if not sound_id or not path:
                continue
            wanted.add(sound_id)
            with self._lock:
                already = sound_id in self._sounds
            if already:
                continue
            if not Path(path).is_file():
                self._log("warning", "Файл звука не найден: %s", path)
                continue
            try:
                self.preload_sound(sound_id, path)
            except Exception as exc:
                self._log("warning", "Не удалось загрузить звук %s: %s", path, exc)
        with self._lock:
            stale = [key for key in self._sounds if key not in wanted]
            for key in stale:
                self._sounds.pop(key, None)

    def refresh_devices(self) -> None:
        """Устройства читаются динамически; сбрасываем кэш, если потоки ещё не запущены."""
        with self._lock:
            if self._mic_stream is None:
                self._mic_device = None
            if self._headphone_stream is None:
                self._headphone_device = None

    def play_sound(self, sound_id: str, path: str | None = None) -> None:
        key = str(sound_id)
        with self._lock:
            samples = self._sounds.get(key)
            if samples is None:
                if not path:
                    raise SoundpadServiceError(f"Звук не загружен: {key}")
                samples = self._loader(path)
                self._sounds[key] = samples
            self._ensure_output_stream_locked()
            if self._mic_enabled:
                self._ensure_mic_stream_locked()
            self.mixer.set_paused(False)
            self._current_duration_seconds = float(samples.shape[0]) / float(SAMPLE_RATE)
            self.mixer.play(key, samples)

    def stop_all(self) -> None:
        self.mixer.stop_all()
        with self._lock:
            self._current_duration_seconds = 0.0

    @property
    def is_playing(self) -> bool:
        return self.mixer.is_playing() and not self.mixer.is_paused()

    @property
    def is_paused(self) -> bool:
        return self.mixer.is_paused()

    def active_sound_id(self) -> str:
        try:
            active = self.mixer.active_sound_ids()
        except Exception:
            return ""
        return str(active[0]) if active else ""

    @property
    def duration_seconds(self) -> float:
        active = self.mixer.duration_seconds()
        if active > 0.0:
            return active
        with self._lock:
            return float(self._current_duration_seconds)

    @property
    def position_seconds(self) -> float:
        return self.mixer.position_seconds()

    def seek_ratio(self, ratio: float) -> bool:
        return self.mixer.seek_ratio(ratio)

    def seek_seconds(self, seconds: float) -> bool:
        duration = self.duration_seconds
        if duration <= 0.0:
            return False
        return self.mixer.seek_ratio(float(seconds) / duration)

    def set_paused(self, paused: bool) -> bool:
        return self.mixer.set_paused(bool(paused))

    def toggle_pause(self) -> bool:
        return self.mixer.toggle_pause()

    def _ensure_output_stream_locked(self) -> None:
        if self._headphone_stream is not None:
            return
        if self._headphone_device is None:
            devices = self.list_headphones()
            self._headphone_device = devices[0] if devices else None
        if self._headphone_device is None:
            raise SoundpadServiceError("Не найдено устройство для прослушивания (наушники/динамики)")
        self._start_headphone_stream_locked()

    def _ensure_mic_stream_locked(self) -> None:
        if self._mic_stream is not None:
            return
        self._start_mic_stream_locked()

    def _start_headphone_stream_locked(self) -> None:
        if self._sd is None:
            raise SoundpadServiceError("Модуль sounddevice недоступен")
        device = self._headphone_device
        if device is None:
            raise SoundpadServiceError("Не выбраны наушники для прослушивания")
        try:
            stream = self._sd.OutputStream(
                device=device.index,
                channels=CHANNELS,
                samplerate=SAMPLE_RATE,
                blocksize=BLOCKSIZE,
                dtype="float32",
                callback=self._headphones_callback,
            )
            stream.start()
        except Exception as exc:
            raise SoundpadServiceError(
                f"Не удалось открыть устройство прослушивания «{device.name}»: {exc}"
            ) from exc
        self._headphone_stream = stream
        self._headphone_limiter.reset()
        self.mixer.set_stream_active("headphones", True)
        self._headphone_error_logged = False
        self._log("info", "Поток наушников запущен: %s", device.name)

    def _stop_stream(self, stream: Any, label: str) -> None:
        """Останавливает поток без удержания блокировки сервиса (иначе возможна взаимоблокировка)."""
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass
        self._log("info", "%s остановлен", label)

    def _start_mic_stream_locked(self) -> None:
        if self._sd is None:
            raise SoundpadServiceError("Модуль sounddevice недоступен")
        mic = self._mic_device
        if mic is None:
            raise SoundpadServiceError("Не выбран физический микрофон")
        status = self.cable_status()
        if status.input_device_index is None:
            raise SoundpadServiceError(
                "CABLE Input не найден. Установите VB-Audio Virtual Cable и обновите устройства."
            )
        try:
            info = self._sd.query_devices(mic.index)
            max_input = int(info.get("max_input_channels", 1) or 1)
        except Exception:
            max_input = 1
        input_channels = 2 if max_input >= 2 else 1
        try:
            stream = self._sd.Stream(
                device=(mic.index, status.input_device_index),
                samplerate=SAMPLE_RATE,
                blocksize=BLOCKSIZE,
                dtype="float32",
                channels=(input_channels, CHANNELS),
                callback=self._mic_callback,
            )
            stream.start()
        except Exception as exc:
            raise SoundpadServiceError(
                f"Не удалось запустить поток микрофона «{mic.name}» -> CABLE Input: {exc}"
            ) from exc
        self._mic_stream = stream
        self._mic_limiter.reset()
        self.mixer.set_stream_active("mic", True)
        self._mic_error_logged = False
        self._log(
            "info",
            "Поток микрофона запущен: %s -> CABLE Input",
            mic.name,
        )

    def _mic_callback(self, indata: Any, outdata: Any, frames: int, time_info: Any, status: Any) -> None:
        try:
            mic_volume = float(self._mic_volume)
            sound_to_mic = bool(self._sound_to_mic)
            microphone = np.asarray(indata, dtype=np.float32)
            if microphone.ndim == 1:
                microphone = microphone.reshape(-1, 1)
            if microphone.shape[0] < frames:
                padded = np.zeros((frames, microphone.shape[1]), dtype=np.float32)
                padded[: microphone.shape[0]] = microphone
                microphone = padded
            elif microphone.shape[0] > frames:
                microphone = microphone[:frames]
            sound = self.mixer.render_sound("mic", frames)
            voice = (microphone if microphone.shape[1] >= 2 else np.repeat(microphone, 2, axis=1))[
                :, :2
            ]
            gain = mic_volume if sound_to_mic else 0.0
            outdata[:] = self._mic_limiter.process(mix_microphone_raw(voice, sound, gain))
        except Exception as exc:
            try:
                outdata.fill(0)
            except Exception:
                pass
            if not self._mic_error_logged:
                self._mic_error_logged = True
                self._log("warning", "Ошибка потока микрофона саундпада: %s", exc)

    def _headphones_callback(
        self, outdata: Any, frames: int, time_info: Any, status: Any
    ) -> None:
        try:
            volume = float(self._self_volume)
            enabled = bool(self._sound_to_headphones)
            sound = self.mixer.render_sound("headphones", frames)
            if enabled:
                output = self._headphone_limiter.process(sound * max(0.0, volume))
            else:
                output = np.zeros((max(0, int(frames)), 2), dtype=np.float32)
            outdata[:] = output
        except Exception as exc:
            try:
                outdata.fill(0)
            except Exception:
                pass
            if not self._headphone_error_logged:
                self._headphone_error_logged = True
                self._log("warning", "Ошибка потока наушников саундпада: %s", exc)

    def set_microphone_enabled(self, enabled: bool) -> bool:
        with self._lock:
            if self._closed:
                raise SoundpadServiceError("Аудиодвижок саундпада уже остановлен")
            enabled = bool(enabled)
            if enabled == self._mic_enabled:
                return self._mic_enabled
            if enabled:
                if self._mic_device is None:
                    devices = self.list_microphones()
                    self._mic_device = devices[0] if devices else None
                if self._mic_device is None:
                    raise SoundpadServiceError("Не найден физический микрофон")
                status = self.cable_status()
                if not status.input_present or not status.output_present:
                    raise SoundpadServiceError(
                        "Виртуальный кабель не готов: не найдены CABLE Input/CABLE Output. "
                        "Установите VB-Audio Virtual Cable."
                    )
                try:
                    self._router.activate(
                        status.output_endpoint_id or None,
                        fallback_original_id=self._mic_device.endpoint_id or "",
                    )
                except DefaultMicrophoneError as exc:
                    raise SoundpadServiceError(str(exc)) from exc
                try:
                    self._start_mic_stream_locked()
                except Exception:
                    try:
                        self._router.restore()
                    except Exception:
                        pass
                    raise
                self._mic_enabled = True
                return True
            self._mic_enabled = False
            old_stream = self._mic_stream
            self._mic_stream = None
        self._stop_stream(old_stream, "Поток микрофона")
        self.mixer.set_stream_active("mic", False)
        self._mic_limiter.reset()
        try:
            self._router.restore()
        except Exception:
            pass
        return False

    def shutdown(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._mic_enabled = False
            mic_stream = self._mic_stream
            headphone_stream = self._headphone_stream
            self._mic_stream = None
            self._headphone_stream = None
        self.mixer.set_stream_active("mic", False)
        self.mixer.set_stream_active("headphones", False)
        self._stop_stream(mic_stream, "Поток микрофона")
        self._stop_stream(headphone_stream, "Поток наушников")
        self.mixer.stop_all()
        try:
            self._router.shutdown()
        except Exception:
            pass
        try:
            atexit.unregister(self.shutdown)
        except Exception:
            pass
        self._log("info", "Аудиодвижок саундпада остановлен")
