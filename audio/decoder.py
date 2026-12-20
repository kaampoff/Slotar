"""Декодирование аудиофайлов в PCM float32 без GUI и без внешних зависимостей для WAV."""
from __future__ import annotations

import wave
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = (".wav", ".mp3", ".flac", ".ogg", ".aac", ".m4a")


class DecodeError(RuntimeError):
    pass


@dataclass(frozen=True)
class AudioData:
    samples: array
    sample_rate: int
    channels: int

    @property
    def frames(self) -> int:
        return len(self.samples) // max(1, self.channels)


def _decode_wav(path: Path) -> AudioData:
    try:
        with wave.open(str(path), "rb") as wav:
            channels = wav.getnchannels()
            sample_rate = wav.getframerate()
            width = wav.getsampwidth()
            raw = wav.readframes(wav.getnframes())
    except wave.Error as exc:
        raise DecodeError(f"Не удалось прочитать WAV: {exc}") from exc
    if channels <= 0 or sample_rate <= 0:
        raise DecodeError("Некорректный формат WAV")
    samples = array("f")
    if width == 1:
        for value in raw:
            samples.append((value - 128) / 128.0)
    elif width == 2:
        count = len(raw) // 2
        for index in range(count):
            value = int.from_bytes(raw[index * 2:index * 2 + 2], "little", signed=True)
            samples.append(value / 32768.0)
    elif width == 3:
        count = len(raw) // 3
        for index in range(count):
            chunk = raw[index * 3:index * 3 + 3]
            value = int.from_bytes(chunk, "little", signed=False)
            if value & 0x800000:
                value -= 0x1000000
            samples.append(value / 8388608.0)
    elif width == 4:
        count = len(raw) // 4
        for index in range(count):
            value = int.from_bytes(raw[index * 4:index * 4 + 4], "little", signed=True)
            samples.append(value / 2147483648.0)
    else:
        raise DecodeError(f"Неподдерживаемая разрядность WAV: {width * 8} бит")
    if len(samples) % channels != 0:
        del samples[len(samples) - (len(samples) % channels):]
    return AudioData(samples=samples, sample_rate=int(sample_rate), channels=int(channels))


def _decode_with_qt(path: Path) -> AudioData:
    try:
        from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, QUrl
        from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat
    except Exception as exc:
        raise DecodeError(
            f"Формат {path.suffix.lower()} требует PySide6 QtMultimedia или нативный декодер"
        ) from exc
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    decoder = QAudioDecoder()
    requested = QAudioFormat()
    requested.setSampleFormat(QAudioFormat.SampleFormat.Float)
    decoder.setAudioFormat(requested)
    loop = QEventLoop()
    chunks: list[bytes] = []
    errors: list[str] = []

    def on_buffer() -> None:
        buffer = decoder.read()
        if buffer.isValid():
            chunks.append(bytes(buffer.constData()))

    def on_error(*_: Any) -> None:
        message = str(decoder.errorString() or "ошибка декодирования")
        errors.append(message)
        loop.quit()

    decoder.bufferReady.connect(on_buffer)
    decoder.finished.connect(loop.quit)
    decoder.errorOccurred.connect(on_error)
    decoder.setSource(QUrl.fromLocalFile(str(path)))
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(15000)
    decoder.start()
    loop.exec()
    timer.stop()
    if errors:
        raise DecodeError(errors[0])
    raw = b"".join(chunks)
    raw = raw[: len(raw) - (len(raw) % 4)]
    samples = array("f")
    samples.frombytes(raw)
    fmt = decoder.audioFormat()
    channels = int(fmt.channelCount())
    sample_rate = int(fmt.sampleRate())
    if channels <= 0 or sample_rate <= 0:
        raise DecodeError("Декодер не сообщил формат выходного потока")
    if len(samples) % channels != 0:
        del samples[len(samples) - (len(samples) % channels):]
    return AudioData(samples=samples, sample_rate=sample_rate, channels=channels)


def decode_audio(path: str | Path) -> AudioData:
    file_path = Path(path)
    if not file_path.exists():
        raise DecodeError(f"Файл не найден: {file_path}")
    suffix = file_path.suffix.lower()
    if suffix == ".wav":
        return _decode_wav(file_path)
    if suffix in SUPPORTED_EXTENSIONS:
        return _decode_with_qt(file_path)
    raise DecodeError(f"Неподдерживаемый формат аудио: {suffix or 'без расширения'}")
