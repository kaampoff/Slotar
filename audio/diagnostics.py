"""Диагностика независимого аудиодвижка Slotar (без GUI)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AudioDiagnostics:
    sample_rate: int
    channels: int
    capacity_frames: int
    buffered_frames: int
    overruns: int
    underruns: int
    frames_written: int
    frames_read: int
    producer_alive: bool
    enabled: bool
    volume: float

    @property
    def buffered_ms(self) -> float:
        if self.sample_rate <= 0:
            return 0.0
        return self.buffered_frames * 1000.0 / self.sample_rate

    def as_dict(self) -> dict[str, Any]:
        return {
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "capacity_frames": self.capacity_frames,
            "buffered_frames": self.buffered_frames,
            "buffered_ms": round(self.buffered_ms, 3),
            "overruns": self.overruns,
            "underruns": self.underruns,
            "frames_written": self.frames_written,
            "frames_read": self.frames_read,
            "producer_alive": self.producer_alive,
            "enabled": self.enabled,
            "volume": self.volume,
        }


def read_diagnostics(buffer: Any) -> AudioDiagnostics:
    stats = buffer.stats()
    return AudioDiagnostics(
        sample_rate=int(stats.get("sample_rate") or 0),
        channels=int(stats.get("channels") or 0),
        capacity_frames=int(stats.get("capacity_frames") or 0),
        buffered_frames=int(stats.get("buffered_frames") or 0),
        overruns=int(stats.get("overruns") or 0),
        underruns=int(stats.get("underruns") or 0),
        frames_written=int(stats.get("frames_written") or 0),
        frames_read=int(stats.get("frames_read") or 0),
        producer_alive=bool(stats.get("producer_alive")),
        enabled=bool(stats.get("enabled")),
        volume=float(stats.get("volume") or 0.0),
    )
