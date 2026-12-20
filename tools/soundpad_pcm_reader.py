"""Консольная читалка Local\\SlotarSoundpadPCM для проверки потока PCM из саундпада.

Запуск во время воспроизведения звука в Slotar:
    python tools/soundpad_pcm_reader.py --seconds 10
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio.soundpad_pcm import (  # noqa: E402
    CAPACITY_FRAMES,
    CHANNELS,
    MAPPING_NAME,
    SAMPLE_RATE,
    SoundpadPcmReader,
)


def _window_stats(samples: list[int]) -> tuple[float, float]:
    if not samples:
        return 0.0, 0.0
    peak = 0
    total = 0
    for value in samples:
        absolute = abs(int(value))
        if absolute > peak:
            peak = absolute
        total += int(value) * int(value)
    rms = (total / len(samples)) ** 0.5 / 32768.0
    return rms, peak / 32768.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Чтение PCM саундпада Slotar из общей памяти")
    parser.add_argument("--seconds", type=float, default=10.0, help="0 = читать до Ctrl+C")
    parser.add_argument("--interval", type=float, default=0.25, help="Интервал вывода статистики")
    parser.add_argument("--max-frames", type=int, default=8192)
    args = parser.parse_args(argv)
    try:
        reader = SoundpadPcmReader()
    except Exception as exc:
        print(f"Не удалось открыть {MAPPING_NAME}: {exc}", file=sys.stderr)
        return 1
    print(
        f"Читаю {MAPPING_NAME}: {SAMPLE_RATE} Гц, {CHANNELS} канала, int16, "
        f"кольцо {CAPACITY_FRAMES} кадров ({CAPACITY_FRAMES // SAMPLE_RATE} с)"
    )
    total_frames = 0
    window: list[int] = []
    started = time.monotonic()
    last_print = started
    try:
        while args.seconds <= 0 or time.monotonic() - started < args.seconds:
            samples = reader.read_frames(max(1, args.max_frames))
            if samples:
                total_frames += len(samples) // CHANNELS
                window.extend(samples)
                if len(window) > 65536:
                    del window[: len(window) - 65536]
            now = time.monotonic()
            if now - last_print >= max(0.05, args.interval):
                rms, peak = _window_stats(window)
                mapping = reader.mapping
                print(
                    f"frames={total_frames} rms={rms:.4f} peak={peak:.4f} "
                    f"write_pos={mapping.load_write_pos()} read_pos={mapping.load_read_pos()}"
                )
                window = []
                last_print = now
            time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    finally:
        reader.close()
    if total_frames <= 0:
        print("Сэмплы не поступали: саундпад не писал PCM или общая память пуста.")
        return 2
    print(f"Итого прочитано кадров: {total_frames}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
