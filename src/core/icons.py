"""Иконки приложения и извлечение иконок из exe/lnk-файлов."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFileInfo, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap

from core.paths import resource

try:
    from PySide6.QtGui import QFileIconProvider
except ImportError:  # pragma: no cover
    from PySide6.QtWidgets import QFileIconProvider  # type: ignore

_ICON_CACHE: dict[tuple[str, int], QIcon] = {}
_FALLBACK_COLORS = [
    ("#ff5a45", "#ff9f43"),
    ("#4f8cff", "#7c5cff"),
    ("#16c79a", "#57d68d"),
    ("#ff6b9d", "#ffb86b"),
    ("#8b5cf6", "#38bdf8"),
    ("#f59e0b", "#ef4444"),
]


def app_icon_path() -> Path:
    return resource("app.ico")


def app_icon() -> QIcon:
    cached = _ICON_CACHE.get(("__app__", 0))
    if cached is not None:
        return cached
    icon = QIcon()
    ico = resource("app.ico")
    png = resource("app.png")
    if ico.exists():
        icon = QIcon(str(ico))
    if icon.isNull() and png.exists():
        icon = QIcon(str(png))
    if icon.isNull():
        icon = QIcon(fallback_pixmap("S", 64, 0))
    _ICON_CACHE[("__app__", 0)] = icon
    return icon


def fallback_pixmap(text: str, size: int = 48, variant: int = 0) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    c1, c2 = _FALLBACK_COLORS[variant % len(_FALLBACK_COLORS)]
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    rect = pm.rect().adjusted(1, 1, -1, -1)
    radius = size * 0.28
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(c1))
    grad.setColorAt(1.0, QColor(c2))
    painter.fillPath(path, grad)
    letter = (text or "?").strip()[:1].upper() or "?"
    font = QFont("Segoe UI", int(size * 0.42))
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(pm.rect(), Qt.AlignCenter, letter)
    painter.end()
    return pm


def fallback_icon(text: str, size: int = 48, variant: int = 0) -> QIcon:
    return QIcon(fallback_pixmap(text, size, variant))


def file_icon(path_str: str, size: int = 48) -> QIcon:
    raw = str(path_str or "").strip().strip('"')
    key = (raw.lower(), size)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    icon = QIcon()
    if raw:
        path = Path(raw)
        if path.exists():
            try:
                provider = QFileIconProvider()
                icon = provider.icon(QFileInfo(str(path)))
            except Exception:
                icon = QIcon()
    if icon.isNull():
        return icon
    _ICON_CACHE[key] = icon
    return icon


def app_pixmap(path_str: str, name: str, size: int = 48) -> QPixmap:
    icon = file_icon(path_str, size)
    if not icon.isNull():
        pm = icon.pixmap(QSize(size, size))
        if not pm.isNull():
            return pm
    variant = sum(ord(ch) for ch in (name or path_str or "?")) % len(_FALLBACK_COLORS)
    return fallback_pixmap(name or Path(path_str or "?").stem or "?", size, variant)


def clear_icon_cache() -> None:
    _ICON_CACHE.clear()
