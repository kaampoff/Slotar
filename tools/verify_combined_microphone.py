"""Проверка совместной передачи голоса и аудиофайла через физический микрофон.

Запускать после установки Slotar APO и перезапуска Windows Audio/ПК.
Скрипт не изменяет реестр и настройки устройств: он только создаёт общую
память для APO, воспроизводит тестовый WAV-файл и записывает микрофон.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
import wave
from array import array
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from audio.engine import AudioEngine  # noqa: E402
from audio.shared_memory import SharedAudioBuffer, mapping_name  # noqa: E402
from tools import apo_installer as installer  # noqa: E402


def analyze_tone(samples: array, sample_rate: int, tone_hz: float) -> dict[str, float]:
    count = len(samples)
    if count == 0 or sample_rate <= 0:
        return {"rms": 0.0, "tone_amplitude": 0.0, "tone_ratio": 0.0}
    window_sum = 0.0
    real = 0.0
    imag = 0.0
    energy = 0.0
    step = 2.0 * math.pi * tone_hz / sample_rate
    denominator = max(1, count - 1)
    for index, raw in enumerate(samples):
        value = float(raw)
        window = 0.5 - 0.5 * math.cos(2.0 * math.pi * index / denominator)
        window_sum += window
        energy += value * value
        windowed = value * window
        phase = step * index
        real += windowed * math.cos(phase)
        imag += windowed * math.sin(phase)
    rms = math.sqrt(energy / count)
    if window_sum <= 0.0:
        return {"rms": rms, "tone_amplitude": 0.0, "tone_ratio": 0.0}
    amplitude = 2.0 * math.sqrt(real * real + imag * imag) / window_sum
    ratio = (amplitude * amplitude / 2.0) / max(rms * rms, 1e-12)
    return {"rms": rms, "tone_amplitude": amplitude, "tone_ratio": ratio}


def write_tone_wav(path: Path, sample_rate: int = 48000, seconds: float = 10.0,
                   tone_hz: float = 1000.0, amplitude: float = 0.35) -> None:
    frames = int(sample_rate * seconds)
    pcm = array("h")
    for index in range(frames):
        value = amplitude * math.sin(2.0 * math.pi * tone_hz * index / sample_rate)
        pcm.append(max(-32768, min(32767, int(value * 32767))))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())


def find_qt_input(endpoint_id: str) -> Any:
    from PySide6.QtMultimedia import QMediaDevices

    needle = endpoint_id.strip("{}").lower()
    for device in QMediaDevices.audioInputs():
        device_id = bytes(device.id()).decode("utf-8", "ignore").lower()
        if needle in device_id:
            return device
    descriptions = [f"{device.description()} ({device.id()!r})" for device in QMediaDevices.audioInputs()]
    raise RuntimeError(
        f"QtMultimedia не нашёл микрофон {endpoint_id}. Доступные устройства: {descriptions}"
    )


def raw_to_mono(raw: bytes, sample_format: Any, channels: int) -> array:
    from PySide6.QtMultimedia import QAudioFormat

    channels = max(1, int(channels))
    if sample_format == QAudioFormat.SampleFormat.Float:
        values = array("f")
        usable = len(raw) - (len(raw) % 4)
        values.frombytes(raw[:usable])
        divisor = 1.0
    elif sample_format == QAudioFormat.SampleFormat.Int16:
        values = array("h")
        usable = len(raw) - (len(raw) % 2)
        values.frombytes(raw[:usable])
        divisor = 32768.0
    elif sample_format == QAudioFormat.SampleFormat.Int32:
        values = array("i")
        usable = len(raw) - (len(raw) % 4)
        values.frombytes(raw[:usable])
        divisor = 2147483648.0
    else:
        raise RuntimeError(f"Неподдерживаемый формат захвата Qt: {sample_format}")
    if channels == 1:
        return array("f", (float(value) / divisor for value in values))
    frames = len(values) // channels
    mono = array("f")
    for frame in range(frames):
        base = frame * channels
        total = 0.0
        for channel in range(channels):
            total += float(values[base + channel]) / divisor
        mono.append(total / channels)
    return mono


def record_microphone(qt_device: Any, seconds: float) -> tuple[array, int, Any]:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtMultimedia import QAudioFormat, QAudioSource

    app = QCoreApplication.instance() or QCoreApplication([])
    preferred = qt_device.preferredFormat()
    requested = QAudioFormat()
    requested.setSampleRate(48000)
    requested.setChannelCount(2)
    requested.setSampleFormat(QAudioFormat.SampleFormat.Float)
    if qt_device.isFormatSupported(requested):
        audio_format = requested
    else:
        audio_format = preferred
    source = QAudioSource(qt_device, audio_format)
    source.setBufferSize(int(audio_format.sampleRate() * audio_format.channelCount() * 2))
    device = source.start()
    if device is None:
        raise RuntimeError("Не удалось запустить захват микрофона")
    raw = bytearray()
    deadline = time.monotonic() + float(seconds)
    try:
        while time.monotonic() < deadline:
            app.processEvents()
            chunk = device.readAll()
            if chunk is not None and len(chunk) > 0:
                raw.extend(bytes(chunk))
            time.sleep(0.01)
        app.processEvents()
        chunk = device.readAll()
        if chunk is not None and len(chunk) > 0:
            raw.extend(bytes(chunk))
    finally:
        source.stop()
    mono = raw_to_mono(bytes(raw), audio_format.sampleFormat(), audio_format.channelCount())
    return mono, int(audio_format.sampleRate()), audio_format


def run_verification(device: installer.CaptureDevice, *, seconds: float, tone_hz: float) -> dict[str, Any]:
    backend = installer.WinRegistryBackend()
    status = installer.installation_status(backend)
    attached = [
        item
        for item in status["devices"]
        if item["endpoint_id"].strip("{}").lower() == device.endpoint_id.strip("{}").lower()
        and item["slotar_attached"]
    ]
    if not attached:
        raise RuntimeError(
            "Slotar APO не привязан к выбранному микрофону. Сначала установите APO и перезапустите Audiosrv/ПК."
        )
    if not installer._is_admin():
        raise RuntimeError(
            "Для проверки через audiodg нужны права администратора: без них нельзя создать Global mapping."
        )
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance() or QCoreApplication([])  # noqa: F841
    qt_device = find_qt_input(device.endpoint_id)
    audio_format = None
    with tempfile.TemporaryDirectory() as tmp:
        tone_path = Path(tmp) / "slotar-apo-tone.wav"
        write_tone_wav(tone_path, tone_hz=tone_hz)
        mapping = mapping_name(device.endpoint_id, global_namespace=True)
        buffer = SharedAudioBuffer.create(
            mapping, 48000, 1, 32768, global_namespace=True
        )
        try:
            engine = AudioEngine(buffer, realtime=True, chunk_frames=512)
            engine.play_file(tone_path)
            samples, sample_rate, audio_format = record_microphone(qt_device, seconds)
            engine.stop()
            stats = buffer.stats()
        finally:
            buffer.close()
    metrics = analyze_tone(samples, sample_rate, tone_hz)
    tone_detected = metrics["tone_amplitude"] >= 0.01
    voice_hint = metrics["rms"] > max(0.005, metrics["tone_amplitude"] * 0.5)
    result = {
        "device": {
            "endpoint_id": device.endpoint_id,
            "friendly_name": device.friendly_name,
            "description": device.description,
        },
        "qt_device": qt_device.description(),
        "audio_format": {
            "sample_rate": sample_rate,
            "channels": audio_format.channelCount() if audio_format is not None else 0,
            "sample_format": str(audio_format.sampleFormat()) if audio_format is not None else "",
        },
        "seconds": seconds,
        "tone_hz": tone_hz,
        "metrics": metrics,
        "buffer": stats,
        "audio_file_detected": bool(tone_detected),
        "apo_consumed_frames": int(stats.get("frames_read") or 0) > 0,
        "voice_present_hint": bool(voice_hint),
        "passed": bool(
            tone_detected
            and int(stats.get("frames_read") or 0) > 0
            and int(stats.get("frames_written") or 0) > 0
        ),
    }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Проверка совместной передачи голоса и аудиофайла через физический микрофон"
    )
    parser.add_argument("--device", help="Номер, endpoint GUID или часть имени микрофона")
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument("--tone-hz", type=float, default=1000.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("Проверка доступна только в Windows", file=sys.stderr)
        return 2
    try:
        backend = installer.WinRegistryBackend()
        devices = installer.detect_physical_microphones(backend)
        device = installer.resolve_device(devices, args.device)
        if not args.json:
            print(
                "Во время записи говорите в выбранный микрофон: проверяется одновременная "
                "передача голоса и тестового WAV-файла."
            )
        result = run_verification(device, seconds=args.seconds, tone_hz=args.tone_hz)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if result["passed"]:
                print("Проверка пройдена: APO читает буфер и тон аудиофайла присутствует в микрофоне.")
                print("Убедитесь сами по записи, что голос также слышен вместе с тоном.")
            else:
                print("Проверка не пройдена: APO не читает буфер или тон не обнаружен.")
        return 0 if result["passed"] else 1
    except Exception as exc:
        print(f"Ошибка проверки: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
