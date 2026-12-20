"""Фоновое воспроизведение PCM в кольцевой буфер без GUI-потока."""
from __future__ import annotations

import threading
import time
from array import array
from typing import Any, Callable


class PlaybackController:
    """Пишет межканальные PCM-кадры в bridge.write с темпом реального времени."""

    def __init__(
        self,
        bridge: Any,
        chunk_frames: int = 512,
        realtime: bool = True,
        clock: Callable[[], float] = time.perf_counter,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.bridge = bridge
        self.chunk_frames = max(32, int(chunk_frames))
        self.realtime = bool(realtime)
        self._clock = clock
        self._sleep = sleeper
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._samples: array = array("f")
        self._rate = 48000
        self._channels = 1
        self._total_frames = 0
        self._lock = threading.Lock()
        self.frames_written = 0
        self.finished = False

    def start(self, samples: array, sample_rate: int, channels: int) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Воспроизведение уже запущено")
            self._samples = samples if isinstance(samples, array) and samples.typecode == "f" else array("f", samples)
            self._rate = max(1, int(sample_rate))
            self._channels = max(1, int(channels))
            if len(self._samples) % self._channels != 0:
                raise ValueError("Число сэмплов не кратно числу каналов")
            self._total_frames = len(self._samples) // self._channels
            self._stop_event.clear()
            self.frames_written = 0
            self.finished = False
            self._thread = threading.Thread(target=self._run, name="slotar-audio-playback", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        channels = self._channels
        total = self._total_frames
        position = 0
        deadline = self._clock()
        try:
            while position < total:
                if self._stop_event.is_set():
                    return
                frames = min(self.chunk_frames, total - position)
                if self.realtime:
                    wait = deadline - self._clock()
                    if wait > 0:
                        if self._stop_event.wait(wait):
                            return
                start_sample = position * channels
                end_sample = (position + frames) * channels
                chunk = self._samples[start_sample:end_sample]
                written = self.bridge.write(chunk)
                try:
                    written = int(written)
                except (TypeError, ValueError):
                    written = 0
                written = max(0, min(written, frames))
                if written == 0:
                    if self._stop_event.is_set():
                        return
                    self._sleep(0.002)
                    continue
                position += written
                self.frames_written = position
                if self.realtime:
                    deadline += written / float(self._rate)
                    now = self._clock()
                    if deadline < now:
                        deadline = now
        finally:
            self.finished = True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def join(self, timeout: float | None = None) -> None:
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)

    def is_playing(self) -> bool:
        with self._lock:
            thread = self._thread
        return thread is not None and thread.is_alive()
