"""Линейный ресемплер, приведение каналов и санитизация PCM float32."""
from __future__ import annotations

import math
from array import array
from typing import Iterable


def sanitize_samples(samples: Iterable[float]) -> array:
    result = array("f")
    for value in samples:
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = 0.0
        if not math.isfinite(number):
            number = 0.0
        elif number > 1.0:
            number = 1.0
        elif number < -1.0:
            number = -1.0
        result.append(number)
    return result


def resample_linear(
    samples: Iterable[float],
    channels: int,
    source_rate: int,
    target_rate: int,
) -> array:
    data = samples if isinstance(samples, array) and samples.typecode == "f" else array("f", samples)
    channels = int(channels)
    source_rate = int(source_rate)
    target_rate = int(target_rate)
    if channels <= 0:
        raise ValueError("Число каналов должно быть положительным")
    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("Частоты дискретизации должны быть положительными")
    if len(data) % channels != 0:
        raise ValueError("Число сэмплов не кратно числу каналов")
    source_frames = len(data) // channels
    if source_frames == 0:
        return array("f")
    if source_rate == target_rate:
        return array("f", data)
    target_frames = max(1, int(round(source_frames * target_rate / source_rate)))
    output = array("f", [0.0]) * (target_frames * channels)
    ratio = source_rate / target_rate
    max_index = source_frames - 1
    for out_frame in range(target_frames):
        position = out_frame * ratio
        if position >= max_index:
            left = max_index
            right = max_index
            frac = 0.0
        else:
            left = int(position)
            right = left + 1
            frac = position - left
        left_base = left * channels
        right_base = right * channels
        out_base = out_frame * channels
        for channel in range(channels):
            a = data[left_base + channel]
            b = data[right_base + channel]
            value = a + (b - a) * frac
            if not math.isfinite(value):
                value = 0.0
            output[out_base + channel] = value
    return output


def convert_channels(samples: Iterable[float], source_channels: int, target_channels: int) -> array:
    data = samples if isinstance(samples, array) and samples.typecode == "f" else array("f", samples)
    source_channels = int(source_channels)
    target_channels = int(target_channels)
    if source_channels <= 0 or target_channels <= 0:
        raise ValueError("Число каналов должно быть положительным")
    if source_channels == target_channels:
        return array("f", data)
    if len(data) % source_channels != 0:
        raise ValueError("Число сэмплов не кратно числу каналов")
    frames = len(data) // source_channels
    output = array("f", [0.0]) * (frames * target_channels)
    if source_channels == 1:
        for frame in range(frames):
            value = data[frame]
            base = frame * target_channels
            for channel in range(target_channels):
                output[base + channel] = value
        return output
    if target_channels == 1:
        for frame in range(frames):
            base = frame * source_channels
            total = 0.0
            for channel in range(source_channels):
                total += data[base + channel]
            output[frame] = total / source_channels
        return output
    raise ValueError(
        f"Преобразование {source_channels} каналов в {target_channels} не поддерживается"
    )


def fit_audio(
    samples: Iterable[float],
    source_rate: int,
    source_channels: int,
    target_rate: int,
    target_channels: int,
) -> array:
    converted = convert_channels(samples, source_channels, target_channels)
    return resample_linear(converted, target_channels, source_rate, target_rate)
