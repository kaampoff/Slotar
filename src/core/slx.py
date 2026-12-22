"""SlX — снимки экрана и инструменты выделения внутри Slotar."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter

Image = None
ImageFilter = None


def _pil_modules() -> tuple[Any, Any]:
    global Image, ImageFilter
    if Image is None or ImageFilter is None:
        try:
            from PIL import Image as _Image, ImageFilter as _ImageFilter
        except Exception:  # pragma: no cover
            return None, None
        Image = _Image
        ImageFilter = _ImageFilter
    return Image, ImageFilter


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
    """Снимок только основного монитора (без второго экрана)."""
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    if screen is None:
        raise SlxError("Не удалось получить основной экран")
    geometry = screen.geometry()
    if geometry.width() <= 0 or geometry.height() <= 0:
        raise SlxError("Не удалось получить размер экрана")
    pixmap = screen.grabWindow(0)
    if pixmap.isNull():
        raise SlxError("Не удалось сделать снимок экрана")
    pixmap = pixmap.scaled(geometry.width(), geometry.height(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32)
    image.setDevicePixelRatio(1.0)
    return image


def month_folder_name(moment: datetime | None = None) -> str:
    """Имя подпапки для снимков в формате YYYY-MM."""
    return (moment or datetime.now()).strftime("%Y-%m")


def save_image(image: QImage, directory: Path | None = None, prefix: str = "SlX", extension: str = "png") -> Path:
    base = Path(directory) if directory else slx_dir()
    now = datetime.now()
    folder = base / month_folder_name(now)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y-%m-%d_%H-%M-%S")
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
        entries = list(folder.rglob("*"))
    except OSError:
        return []
    for entry in entries:
        try:
            if entry.is_file() and entry.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp"):
                items.append(entry)
        except OSError:
            continue
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0
    items.sort(key=_mtime, reverse=True)
    return items[: max(1, int(limit))]


# ---------------------------------------------------------------------------
# Редактирование изображений (PIL): размытие и пикселизация
# ---------------------------------------------------------------------------
def qimage_to_pil(image: QImage) -> Any:
    _pil_modules()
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
