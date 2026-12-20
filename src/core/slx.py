"""SlX — снимки экрана, редактор и запись экрана внутри Slotar."""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import time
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


def slx_dir() -> Path:
    """Папка SlX для снимков и записей (Documents\\SlX или SLOTAR_SLX_DIR)."""
    override = os.environ.get("SLOTAR_SLX_DIR", "").strip()
    base = Path(override) if override else (Path.home() / "Documents" / "SlX")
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


class ScreenRecorder:
    """Запись экрана в MP4 (H.264): кадры добавляет таймер вызывающей стороны."""

    def __init__(self, fps: float = 15.0) -> None:
        self.fps = max(1.0, min(60.0, float(fps)))
        self._writer: Any = None
        self._started = 0.0
        self._frames = 0
        self.path: Path | None = None

    @property
    def recording(self) -> bool:
        return self._writer is not None

    @property
    def frame_count(self) -> int:
        return self._frames

    def elapsed_seconds(self) -> float:
        return (time.perf_counter() - self._started) if self.recording else 0.0

    def start(self, directory: Path | None = None, fps: float | None = None) -> Path:
        if self._writer is not None:
            raise SlxError("Запись уже идёт")
        if fps is not None:
            self.fps = max(1.0, min(60.0, float(fps)))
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
        writer = FfmpegMp4Writer(target, width, height, self.fps)
        writer.open()
        self._writer = writer
        self._frames = 0
        self._started = time.perf_counter()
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
        self._writer = None
        if writer is None:
            return None
        return writer.close()
