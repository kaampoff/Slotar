"""SlX — снимки экрана, редактор и запись экрана внутри Slotar."""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter

try:
    from PIL import Image, ImageFilter
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageFilter = None  # type: ignore[assignment]


class SlxError(RuntimeError):
    pass


_SAVE_DIR: str = ""


def default_slx_dir() -> Path:
    return Path.home() / "Documents" / "SlX"


def set_save_directory(path: str | Path | None) -> None:
    """Запоминает выбранную пользователем папку для снимков и записей."""
    global _SAVE_DIR
    text = str(path or "").strip()
    if text:
        text = os.path.expandvars(os.path.expanduser(text))
    _SAVE_DIR = text


def configured_save_directory() -> str:
    return _SAVE_DIR


def slx_dir() -> Path:
    """Папка SlX для снимков и записей: SLOTAR_SLX_DIR → выбранная папка → Documents\\SlX."""
    override = os.environ.get("SLOTAR_SLX_DIR", "").strip()
    if override:
        base = Path(os.path.expandvars(os.path.expanduser(override)))
    elif _SAVE_DIR:
        base = Path(_SAVE_DIR)
    else:
        base = default_slx_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base


def virtual_geometry() -> QRect:
    app = QGuiApplication.instance()
    rect = QRect()
    if app is None:
        return rect
    for screen in app.screens():
        rect = rect.united(screen.geometry())
    return rect


def capture_virtual_screen() -> tuple[QImage, QRect]:
    """Снимок всех мониторов: изображение в логических координатах виртуального стола."""
    app = QGuiApplication.instance()
    vg = virtual_geometry()
    if app is None or vg.width() <= 0 or vg.height() <= 0:
        raise SlxError("Не удалось получить размер экрана")
    image = QImage(vg.width(), vg.height(), QImage.Format_ARGB32)
    image.fill(Qt.black)
    painter = QPainter(image)
    for screen in app.screens():
        geometry = screen.geometry()
        pixmap = screen.grabWindow(0)
        if pixmap.isNull():
            continue
        pixmap = pixmap.scaled(geometry.width(), geometry.height(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        painter.drawPixmap(geometry.x() - vg.x(), geometry.y() - vg.y(), pixmap)
    painter.end()
    image.setDevicePixelRatio(1.0)
    return image, vg


def full_screen_copy() -> QImage:
    image, _ = capture_virtual_screen()
    return image


def save_image(image: QImage, directory: Path | None = None, prefix: str = "SlX", extension: str = "png") -> Path:
    folder = Path(directory) if directory else slx_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    target = folder / f"{prefix}_{stamp}.{extension}"
    counter = 2
    while target.exists():
        target = folder / f"{prefix}_{stamp}_{counter}.{extension}"
        counter += 1
    fmt = "PNG" if extension.lower() == "png" else "JPEG" if extension.lower() in ("jpg", "jpeg") else extension.upper()
    if not image.save(str(target), fmt):
        raise SlxError(f"Не удалось сохранить файл: {target}")
    return target


def list_recent_files(limit: int = 12) -> list[Path]:
    folder = slx_dir()
    items: list[Path] = []
    try:
        for entry in folder.iterdir():
            if entry.is_file() and entry.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".avi", ".mp4"):
                items.append(entry)
    except OSError:
        return []
    items.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
    return items[: max(1, int(limit))]


# ---------------------------------------------------------------------------
# Редактирование изображений (PIL): размытие и пикселизация
# ---------------------------------------------------------------------------
def qimage_to_pil(image: QImage) -> Any:
    if Image is None:
        raise SlxError("Библиотека Pillow недоступна")
    converted = image.convertToFormat(QImage.Format_RGBA8888)
    width, height = converted.width(), converted.height()
    ptr = converted.constBits()
    data = bytes(ptr[: width * height * 4])
    return Image.frombuffer("RGBA", (width, height), data, "raw", "RGBA", 0, 1).copy()


def pil_to_qimage(pil_image: Any) -> QImage:
    rgba = pil_image.convert("RGBA")
    data = rgba.tobytes()
    qimage = QImage(data, rgba.width, rgba.height, rgba.width * 4, QImage.Format_RGBA8888)
    return qimage.copy()


def _clip_rect(image: QImage, rect: QRect) -> QRect:
    return rect.normalized().intersected(QRect(0, 0, image.width(), image.height()))


def blur_region(image: QImage, rect: QRect, radius: float | None = None) -> QImage:
    """Размывает прямоугольную область изображения."""
    box = _clip_rect(image, rect)
    if box.width() < 2 or box.height() < 2:
        return image.copy()
    pil_image = qimage_to_pil(image)
    crop_box = (box.x(), box.y(), box.x() + box.width(), box.y() + box.height())
    strength = float(radius) if radius is not None else max(4.0, min(box.width(), box.height()) / 5.0)
    strength = max(2.5, min(strength, 60.0))
    region = pil_image.crop(crop_box).filter(ImageFilter.GaussianBlur(radius=strength))
    pil_image.paste(region, crop_box)
    return pil_to_qimage(pil_image)


def pixelate_region(image: QImage, rect: QRect, block: int | None = None) -> QImage:
    """Пикселизирует прямоугольную область изображения."""
    box = _clip_rect(image, rect)
    if box.width() < 2 or box.height() < 2:
        return image.copy()
    pil_image = qimage_to_pil(image)
    crop_box = (box.x(), box.y(), box.x() + box.width(), box.y() + box.height())
    size = int(block) if block else max(8, min(28, min(box.width(), box.height()) // 8))
    size = max(3, size)
    region = pil_image.crop(crop_box)
    small = region.resize((max(1, box.width() // size), max(1, box.height() // size)), Image.NEAREST)
    region = small.resize((box.width(), box.height()), Image.NEAREST)
    pil_image.paste(region, crop_box)
    return pil_to_qimage(pil_image)


# ---------------------------------------------------------------------------
# Запись экрана: MJPEG AVI (без внешних кодеков)
# ---------------------------------------------------------------------------
def _build_avi_header(width: int, height: int, fps: float) -> tuple[bytes, dict[str, int]]:
    offsets: dict[str, int] = {}
    buffer = bytearray()
    buffer += b"RIFF"
    offsets["riff_size"] = len(buffer)
    buffer += struct.pack("<I", 0)
    buffer += b"AVI "
    buffer += b"LIST"
    hdrl_size_pos = len(buffer)
    buffer += struct.pack("<I", 0)
    buffer += b"hdrl"
    buffer += b"avih"
    buffer += struct.pack("<I", 56)
    avih_pos = len(buffer)
    frame_us = int(1_000_000 / max(1.0, fps))
    max_bps = int(width * height * 3 * max(1.0, fps))
    buffer += struct.pack(
        "<14I",
        frame_us,
        max_bps,
        0,
        0x10,
        0,
        0,
        1,
        width * height * 3,
        width,
        height,
        0,
        0,
        0,
        0,
    )
    offsets["avih_frames_pos"] = avih_pos + 16
    buffer += b"LIST"
    strl_size_pos = len(buffer)
    buffer += struct.pack("<I", 0)
    buffer += b"strl"
    buffer += b"strh"
    buffer += struct.pack("<I", 56)
    strh_pos = len(buffer)
    buffer += struct.pack(
        "<4s4sIHHIIIIIIIIhhhh",
        b"vids",
        b"MJPG",
        0,
        0,
        0,
        0,
        1,
        int(round(max(1.0, fps))),
        0,
        0,
        width * height * 3,
        0,
        0,
        0,
        0,
        width,
        height,
    )
    offsets["strh_length_pos"] = strh_pos + 32
    buffer += b"strf"
    buffer += struct.pack("<I", 40)
    buffer += struct.pack(
        "<IiiHH4sIiiII",
        40,
        width,
        -height,
        1,
        24,
        b"MJPG",
        width * height * 3,
        0,
        0,
        0,
        0,
    )
    struct.pack_into("<I", buffer, strl_size_pos, len(buffer) - (strl_size_pos + 4))
    struct.pack_into("<I", buffer, hdrl_size_pos, len(buffer) - (hdrl_size_pos + 4))
    buffer += b"LIST"
    offsets["movi_size_pos"] = len(buffer)
    buffer += struct.pack("<I", 0)
    offsets["movi_fourcc_pos"] = len(buffer)
    buffer += b"movi"
    return bytes(buffer), offsets


def _encode_jpeg(image: QImage, quality: int = 82) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    ok = image.save(buffer, "JPEG", int(quality))
    buffer.close()
    if not ok:
        raise SlxError("Не удалось закодировать кадр записи")
    return bytes(data)


class MjpegAviWriter:
    """Минимальный AVI-контейнер с кодеком MJPEG (открывается проигрывателями Windows/VLC)."""

    def __init__(self, path: Path, width: int, height: int, fps: float = 15.0) -> None:
        if width <= 0 or height <= 0:
            raise SlxError("Некорректный размер кадра")
        self.path = Path(path)
        self.width = int(width) - (int(width) % 2)
        self.height = int(height) - (int(height) % 2)
        self.fps = max(1.0, float(fps))
        self._handle = None
        self._offsets: dict[str, int] = {}
        self._index: list[tuple[int, int]] = []
        self._frames = 0
        self._max_frame = 0

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        header, offsets = _build_avi_header(self.width, self.height, self.fps)
        self._offsets = offsets
        self._handle = open(self.path, "w+b")
        self._handle.write(header)

    def add_frame(self, image: QImage) -> None:
        if self._handle is None:
            raise SlxError("Запись не открыта")
        frame = image
        if frame.width() != self.width or frame.height() != self.height:
            frame = frame.scaled(self.width, self.height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        jpeg = _encode_jpeg(frame)
        chunk_start = self._handle.tell()
        size = len(jpeg)
        if size % 2:
            jpeg = jpeg + b"\x00"
        self._handle.write(b"00dc")
        self._handle.write(struct.pack("<I", size))
        self._handle.write(jpeg)
        relative = chunk_start - self._offsets["movi_fourcc_pos"]
        self._index.append((relative, size))
        self._frames += 1
        self._max_frame = max(self._max_frame, size)

    def close(self) -> Path:
        if self._handle is None:
            return self.path
        handle = self._handle
        self._handle = None
        movi_end = handle.tell()
        for offset, size in self._index:
            handle.write(b"00dc")
            handle.write(struct.pack("<III", 0x10, offset, size))
        handle.write(b"idx1")
        handle.write(struct.pack("<I", len(self._index) * 16))
        file_end = handle.tell()
        handle.seek(self._offsets["movi_size_pos"])
        handle.write(struct.pack("<I", movi_end - (self._offsets["movi_size_pos"] + 4)))
        handle.seek(self._offsets["avih_frames_pos"])
        handle.write(struct.pack("<I", self._frames))
        handle.seek(self._offsets["strh_length_pos"])
        handle.write(struct.pack("<I", self._frames))
        handle.seek(self._offsets["strh_length_pos"] + 4)
        handle.write(struct.pack("<I", self._max_frame or self.width * self.height * 3))
        handle.seek(self._offsets["riff_size"])
        handle.write(struct.pack("<I", file_end - 8))
        handle.close()
        return self.path


def ffmpeg_executable() -> Path | None:
    """Ищет ffmpeg: переменная окружения, встроенная папка native/ffmpeg, PATH, общие установки."""
    override = os.environ.get("SLOTAR_FFMPEG", "").strip()
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "native" / "ffmpeg" / "ffmpeg.exe")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend(
            [
                exe_dir / "native" / "ffmpeg" / "ffmpeg.exe",
                exe_dir / "_internal" / "native" / "ffmpeg" / "ffmpeg.exe",
            ]
        )
    candidates.append(Path(__file__).resolve().parents[2] / "native" / "ffmpeg" / "ffmpeg.exe")
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    found = shutil.which("ffmpeg")
    if found:
        return Path(found)
    fallbacks = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ShareX" / "ffmpeg.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ShareX" / "ffmpeg.exe",
    ]
    for candidate in fallbacks:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


class FfmpegMp4Writer:
    """Запись экрана в MP4 (H.264) через ffmpeg: кадры передаются в stdin как rawvideo BGRA."""

    def __init__(self, path: Path, width: int, height: int, fps: float = 15.0, ffmpeg: Path | None = None) -> None:
        if width <= 0 or height <= 0:
            raise SlxError("Некорректный размер кадра")
        self.path = Path(path)
        self.width = int(width) - (int(width) % 2)
        self.height = int(height) - (int(height) % 2)
        if self.width <= 0 or self.height <= 0:
            raise SlxError("Некорректный размер кадра")
        self.fps = max(1.0, float(fps))
        self.ffmpeg = ffmpeg or ffmpeg_executable()
        if self.ffmpeg is None:
            raise SlxError("ffmpeg не найден: установите Slotar заново или добавьте ffmpeg в PATH")
        self._process: subprocess.Popen[bytes] | None = None
        self._frames = 0

    def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        command = [
            str(self.ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgra",
            "-s",
            f"{self.width}x{self.height}",
            "-r",
            f"{self.fps:.2f}",
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(self.path),
        ]
        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:
            raise SlxError(f"Не удалось запустить ffmpeg: {exc}") from exc

    def add_frame(self, image: QImage) -> None:
        process = self._process
        if process is None or process.stdin is None:
            raise SlxError("Запись не открыта")
        frame = image
        if frame.width() != self.width or frame.height() != self.height:
            frame = frame.scaled(self.width, self.height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        frame = frame.convertToFormat(QImage.Format_ARGB32)
        byte_count = self.width * self.height * 4
        ptr = frame.constBits()
        data = bytes(ptr[:byte_count])
        if len(data) < byte_count:
            raise SlxError("Не удалось подготовить кадр записи")
        try:
            process.stdin.write(data)
            process.stdin.flush()
        except Exception as exc:
            raise SlxError(f"ffmpeg остановился во время записи: {exc}") from exc
        self._frames += 1

    def close(self) -> Path:
        process = self._process
        self._process = None
        if process is None:
            return self.path
        try:
            if process.stdin is not None:
                process.stdin.close()
        except Exception:
            pass
        try:
            returncode = process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
                process.wait(timeout=3)
            except Exception:
                pass
            returncode = -1
        if returncode != 0:
            raise SlxError(f"ffmpeg завершился с ошибкой (код {returncode})")
        if not self.path.exists() or self.path.stat().st_size == 0:
            raise SlxError("ffmpeg не создал файл записи")
        return self.path


AUDIO_SAMPLE_RATE = 48000
AUDIO_CHANNELS = 2
AUDIO_BLOCK_FRAMES = 4800


def _co_initialize_thread() -> bool:
    """Инициализирует COM (MTA) в рабочем потоке записи звука; True, если нужно CoUninitialize."""
    try:
        import ctypes

        hr = ctypes.windll.ole32.CoInitializeEx(None, 0x0)
        return hr in (0, 1)
    except Exception:
        return False


def _co_uninitialize_thread(initialized: bool) -> None:
    if not initialized:
        return
    try:
        import ctypes

        ctypes.windll.ole32.CoUninitialize()
    except Exception:
        pass


def _to_stereo_int16(data: Any) -> bytes:
    """Приводит массив float32/int16 к стерео PCM int16 48 кГц."""
    import numpy as np

    array = np.asarray(data)
    if array.size == 0:
        return b""
    if array.ndim == 1:
        array = array.reshape(-1, 1)
    if array.shape[1] == 1:
        array = np.repeat(array, 2, axis=1)
    elif array.shape[1] > 2:
        array = array[:, :2]
    if array.dtype != np.int16:
        array = np.clip(array.astype(np.float32) * 32767.0, -32768.0, 32767.0).astype(np.int16)
    return array.tobytes()


class ScreenAudioRecorder:
    """Захват системного звука (WASAPI loopback) и микрофона в два временных PCM-файла."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._handles: dict[str, Any] = {}
        self._threads: list[threading.Thread] = []
        self._system_ok = False
        self._mic_ok = False
        self._system_enabled = True
        self._mic_enabled = True
        self._folder: Path | None = None
        self._base_name = ""
        self._system_path: Path | None = None
        self._mic_path: Path | None = None
        self._started = False
        self._error = ""

    @property
    def system_available(self) -> bool:
        return self._system_ok

    @property
    def microphone_available(self) -> bool:
        return self._mic_ok

    @property
    def error(self) -> str:
        return self._error

    def set_system_enabled(self, enabled: bool) -> None:
        self._system_enabled = bool(enabled)

    def set_microphone_enabled(self, enabled: bool) -> None:
        self._mic_enabled = bool(enabled)

    def _write(self, key: str, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            handle = self._handles.get(key)
            if handle is not None:
                try:
                    handle.write(data)
                except Exception:
                    pass

    def start(
        self,
        folder: Path,
        base_name: str,
        *,
        system: bool = True,
        microphone: bool = True,
    ) -> None:
        if self._started:
            return
        self._started = True
        self._folder = Path(folder)
        self._folder.mkdir(parents=True, exist_ok=True)
        self._base_name = base_name
        self._system_enabled = bool(system)
        self._mic_enabled = bool(microphone)
        self._stop.clear()
        self._system_path = self._folder / f".{base_name}.system.pcm"
        self._mic_path = self._folder / f".{base_name}.mic.pcm"
        try:
            self._handles["system"] = open(self._system_path, "wb")
        except Exception as exc:
            self._error = f"system file: {exc}"
        try:
            self._handles["mic"] = open(self._mic_path, "wb")
        except Exception as exc:
            self._error = f"mic file: {exc}"
        system_thread = threading.Thread(target=self._run_system, name="SlxAudioSystem", daemon=True)
        mic_thread = threading.Thread(target=self._run_mic, name="SlxAudioMic", daemon=True)
        self._threads = [system_thread, mic_thread]
        system_thread.start()
        mic_thread.start()

    def _run_system(self) -> None:
        try:
            import numpy as np
            import soundcard as sc
        except Exception as exc:
            self._error = f"soundcard: {exc}"
            return
        com_initialized = _co_initialize_thread()
        try:
            speaker = sc.default_speaker()
            if speaker is None:
                self._error = "Нет устройства вывода звука"
                return
            loop = sc.get_microphone(id=str(speaker.id), include_loopback=True)
            with loop.recorder(
                samplerate=AUDIO_SAMPLE_RATE,
                channels=AUDIO_CHANNELS,
                blocksize=AUDIO_BLOCK_FRAMES,
            ) as recorder:
                self._system_ok = True
                zeros: bytes | None = None
                while not self._stop.is_set():
                    data = recorder.record(numframes=AUDIO_BLOCK_FRAMES)
                    if data is None or len(data) == 0:
                        continue
                    if self._system_enabled:
                        pcm = _to_stereo_int16(data)
                    else:
                        if zeros is None:
                            zeros = b"\x00" * (AUDIO_BLOCK_FRAMES * AUDIO_CHANNELS * 2)
                        pcm = zeros
                    self._write("system", pcm)
        except Exception as exc:
            self._system_ok = False
            self._error = f"system: {type(exc).__name__}: {exc}"
        finally:
            _co_uninitialize_thread(com_initialized)

    @staticmethod
    def _candidate_microphones(sc: Any) -> list[Any]:
        """Физические микрофоны (не виртуальный кабель), системный по умолчанию — первым."""
        try:
            from core.soundpad import is_virtual_audio_name
        except Exception:
            def is_virtual_audio_name(name: str) -> bool:
                lowered = str(name or "").lower()
                return any(marker in lowered for marker in ("cable", "virtual", "vb-audio", "soundpad", "voicemeeter"))
        microphones = []
        try:
            for item in sc.all_microphones(include_loopback=False):
                name = str(getattr(item, "name", "") or "")
                if "cable" in name.lower() or is_virtual_audio_name(name):
                    continue
                microphones.append(item)
        except Exception:
            return []
        if not microphones:
            return []
        preferred_name = ""
        try:
            from audio.audio_devices import default_microphone

            info = default_microphone()
            if info is not None:
                preferred_name = str(info.name or "")
        except Exception:
            preferred_name = ""

        def norm(value: str) -> str:
            return " ".join(str(value or "").lower().replace("ё", "е").split())

        if preferred_name:
            target = norm(preferred_name)
            preferred = [
                item
                for item in microphones
                if (
                    norm(getattr(item, "name", "")) == target
                    or target in norm(getattr(item, "name", ""))
                    or norm(getattr(item, "name", "")) in target
                )
            ]
            if preferred:
                rest = [item for item in microphones if item not in preferred]
                return preferred + rest
        return microphones

    def _run_mic(self) -> None:
        try:
            import soundcard as sc
        except Exception as exc:
            self._error = f"soundcard: {exc}"
            return
        com_initialized = _co_initialize_thread()
        try:
            candidates = self._candidate_microphones(sc)
            if not candidates:
                self._error = "Микрофон не найден"
                return
            zeros = b"\x00" * (AUDIO_BLOCK_FRAMES * AUDIO_CHANNELS * 2)
            last_error = ""
            for microphone in candidates:
                if self._stop.is_set():
                    break
                try:
                    with microphone.recorder(
                        samplerate=AUDIO_SAMPLE_RATE,
                        channels=1,
                        blocksize=AUDIO_BLOCK_FRAMES,
                    ) as recorder:
                        self._mic_ok = True
                        self._error = ""
                        while not self._stop.is_set():
                            data = recorder.record(numframes=AUDIO_BLOCK_FRAMES)
                            if data is None or len(data) == 0:
                                continue
                            if self._mic_enabled:
                                pcm = _to_stereo_int16(data)
                            else:
                                pcm = zeros if len(data) == AUDIO_BLOCK_FRAMES else b"\x00" * (len(data) * AUDIO_CHANNELS * 2)
                            self._write("mic", pcm)
                    if self._stop.is_set():
                        break
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    self._mic_ok = False
                    continue
            if not self._mic_ok and last_error:
                self._error = f"mic: {last_error}"
        except Exception as exc:
            self._error = f"mic: {type(exc).__name__}: {exc}"
            self._mic_ok = False
        finally:
            _co_uninitialize_thread(com_initialized)

    def stop(self) -> Path | None:
        if not self._started:
            return None
        self._stop.set()
        for thread in list(self._threads):
            try:
                thread.join(timeout=2.0)
            except Exception:
                pass
        self._threads = []
        with self._lock:
            for handle in self._handles.values():
                try:
                    handle.close()
                except Exception:
                    pass
            self._handles = {}
        if self._folder is None or not self._base_name:
            return None
        wav_path = self._folder / f".{self._base_name}.audio.wav"
        tracks = []
        for path in (self._system_path, self._mic_path):
            if path is not None and path.is_file():
                tracks.append(path)
        has_audio = _mix_pcm_tracks(tracks, wav_path)
        for path in tracks:
            try:
                path.unlink()
            except OSError:
                pass
        if not has_audio:
            try:
                wav_path.unlink()
            except OSError:
                pass
            return None
        return wav_path


def _mix_pcm_tracks(tracks: list[Path], wav_path: Path) -> bool:
    """Смешивает стерео PCM int16 дорожки в один WAV-файл."""
    try:
        import numpy as np
    except Exception:
        return False
    arrays: list[Any] = []
    for path in tracks:
        try:
            data = np.fromfile(str(path), dtype=np.int16)
        except Exception:
            continue
        if data.size == 0:
            continue
        usable = (data.size // AUDIO_CHANNELS) * AUDIO_CHANNELS
        if usable <= 0:
            continue
        arrays.append(data[:usable])
    if not arrays:
        return False
    max_len = max(len(item) for item in arrays)
    mixed = np.zeros(max_len, dtype=np.int32)
    for item in arrays:
        mixed[: len(item)] += item.astype(np.int32)
    result = np.clip(mixed, -32768, 32767).astype(np.int16)
    try:
        with wave.open(str(wav_path), "wb") as handle:
            handle.setnchannels(AUDIO_CHANNELS)
            handle.setsampwidth(2)
            handle.setframerate(AUDIO_SAMPLE_RATE)
            handle.writeframes(result.tobytes())
    except Exception:
        try:
            wav_path.unlink()
        except OSError:
            pass
        return False
    return True


def mux_audio_into_video(video_path: Path, audio_path: Path, output_path: Path, ffmpeg: Path | None = None) -> bool:
    """Добавляет аудиодорожку к готовому MP4 без перекодирования видео."""
    exe = ffmpeg or ffmpeg_executable()
    if exe is None:
        return False
    try:
        if output_path.exists():
            output_path.unlink()
    except OSError:
        pass
    command = [
        str(exe),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return False
    if result.returncode != 0:
        return False
    try:
        return output_path.is_file() and output_path.stat().st_size > 0
    except OSError:
        return False


class ScreenRecorder:
    """Запись экрана в MP4 (H.264) со звуком системы и микрофона: кадры добавляет таймер вызывающей стороны."""

    def __init__(self, fps: float = 15.0, audio: bool = True) -> None:
        self.fps = max(1.0, min(60.0, float(fps)))
        self.audio_enabled = bool(audio)
        self._writer: Any = None
        self._audio: ScreenAudioRecorder | None = None
        self._started = 0.0
        self._frames = 0
        self.path: Path | None = None
        self._final_path: Path | None = None
        self._video_temp: Path | None = None
        self._system_audio = True
        self._microphone = True

    @property
    def recording(self) -> bool:
        return self._writer is not None

    @property
    def frame_count(self) -> int:
        return self._frames

    @property
    def microphone_enabled(self) -> bool:
        return self._microphone

    @property
    def system_audio_enabled(self) -> bool:
        return self._system_audio

    def set_microphone_enabled(self, enabled: bool) -> None:
        self._microphone = bool(enabled)
        if self._audio is not None:
            self._audio.set_microphone_enabled(self._microphone)

    def set_system_audio_enabled(self, enabled: bool) -> None:
        self._system_audio = bool(enabled)
        if self._audio is not None:
            self._audio.set_system_enabled(self._system_audio)

    def elapsed_seconds(self) -> float:
        return (time.perf_counter() - self._started) if self.recording else 0.0

    def start(
        self,
        directory: Path | None = None,
        fps: float | None = None,
        *,
        system_audio: bool = True,
        microphone: bool = True,
        audio: bool | None = None,
    ) -> Path:
        if self._writer is not None:
            raise SlxError("Запись уже идёт")
        if fps is not None:
            self.fps = max(1.0, min(60.0, float(fps)))
        use_audio = self.audio_enabled if audio is None else bool(audio)
        self._system_audio = bool(system_audio)
        self._microphone = bool(microphone)
        folder = Path(directory) if directory else slx_dir()
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        target = folder / f"SlX_record_{stamp}.mp4"
        counter = 2
        while target.exists():
            target = folder / f"SlX_record_{stamp}_{counter}.mp4"
            counter += 1
        screen = QGuiApplication.primaryScreen()
        geometry = screen.geometry() if screen is not None else QRect(0, 0, 1920, 1080)
        width = max(2, geometry.width() - geometry.width() % 2)
        height = max(2, geometry.height() - geometry.height() % 2)
        if use_audio:
            video_target = folder / f"{target.stem}.video-tmp.mp4"
            while video_target.exists():
                video_target = folder / f"{target.stem}.video-tmp_{int(time.time())}.mp4"
        else:
            video_target = target
        writer = FfmpegMp4Writer(video_target, width, height, self.fps)
        writer.open()
        audio_recorder: ScreenAudioRecorder | None = None
        if use_audio:
            try:
                audio_recorder = ScreenAudioRecorder()
                audio_recorder.start(folder, target.stem, system=self._system_audio, microphone=self._microphone)
            except Exception:
                audio_recorder = None
        self._writer = writer
        self._audio = audio_recorder
        self._frames = 0
        self._started = time.perf_counter()
        self._final_path = target
        self._video_temp = video_target if use_audio else None
        self.path = target
        return target

    def capture_frame(self) -> None:
        if self._writer is None:
            return
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geometry = screen.geometry()
        pixmap = screen.grabWindow(0)
        if pixmap.isNull():
            return
        width = max(2, geometry.width() - geometry.width() % 2)
        height = max(2, geometry.height() - geometry.height() % 2)
        pixmap = pixmap.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self._writer.add_frame(pixmap.toImage())
        self._frames += 1

    def stop(self) -> Path | None:
        writer = self._writer
        audio = self._audio
        self._writer = None
        self._audio = None
        if writer is None:
            return None
        target = self._final_path or self.path
        video_temp = self._video_temp
        self._final_path = None
        self._video_temp = None
        video_error: Exception | None = None
        video_path: Path | None = None
        try:
            video_path = writer.close()
        except Exception as exc:
            video_error = exc
            video_path = getattr(writer, "path", None)
        wav_path: Path | None = None
        if audio is not None:
            try:
                wav_path = audio.stop()
            except Exception:
                wav_path = None
        if video_error is not None:
            for temp in (video_temp, wav_path):
                if temp is not None:
                    try:
                        temp.unlink()
                    except OSError:
                        pass
            raise video_error
        if video_path is None:
            return None
        if video_temp is None or target is None or video_path == target:
            return video_path
        muxed = False
        if wav_path is not None:
            muxed = mux_audio_into_video(video_path, wav_path, target)
        if not muxed:
            try:
                if target.exists():
                    target.unlink()
                video_path.replace(target)
            except OSError:
                try:
                    shutil.copyfile(video_path, target)
                except Exception:
                    pass
        for temp in (video_path, wav_path):
            if temp is not None and temp != target:
                try:
                    temp.unlink()
                except OSError:
                    pass
        return target
