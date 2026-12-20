"""Векторные иконки интерфейса на базе системного шрифта Segoe Fluent Icons / Segoe MDL2 Assets."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QToolButton, QWidget

from core.themes import resolve_colors

GLYPHS: dict[str, str] = {
    "home": "\uE80F",
    "scenarios": "\uE945",
    "library": "\uE8F1",
    "themes": "\uE790",
    "settings": "\uE713",
    "search": "\uE721",
    "add": "\uE710",
    "refresh": "\uE72C",
    "play": "\uE768",
    "stop": "\uE71A",
    "delete": "\uE74D",
    "edit": "\uE70F",
    "power": "\uE7E8",
    "bolt": "\uE945",
    "game": "\uE7FC",
    "work": "\uE821",
    "moon": "\uE708",
    "headphone": "\uE7F6",
    "star": "\uE734",
    "shield": "\uE83D",
    "chat": "\uE8BD",
    "code": "\uE943",
    "video": "\uE714",
    "reading": "\uE7BC",
    "globe": "\uE774",
    "clock": "\uE823",
    "folder": "\uE8B7",
    "save": "\uE74E",
    "cancel": "\uE711",
    "check": "\uE73E",
    "warning": "\uE7BA",
    "info": "\uE946",
    "download": "\uE896",
    "upload": "\uE898",
    "link": "\uE71B",
    "external": "\uE8A7",
    "chevron_down": "\uE70D",
    "chevron_right": "\uE76C",
    "more": "\uE712",
    "close": "\uE8BB",
    "minimize": "\uE921",
    "maximize": "\uE922",
    "restore": "\uE923",
    "cpu": "\uE950",
    "desktop": "\uE7F4",
    "apps": "\uE71D",
    "sync": "\uE895",
    "color": "\uE790",
    "history": "\uE81C",
    "keyboard": "\uE765",
    "filter": "\uE71C",
    "palette": "\uE790",
    "rocket": "\uE945",
    "tray": "\uE8FD",
}

SCENARIO_ICONS: list[tuple[str, str]] = [
    ("bolt", "Молния"),
    ("game", "Игры"),
    ("work", "Работа"),
    ("moon", "Ночь"),
    ("headphone", "Музыка"),
    ("star", "Избранное"),
    ("shield", "Защита"),
    ("chat", "Общение"),
    ("code", "Код"),
    ("video", "Видео"),
    ("reading", "Учёба"),
    ("globe", "Сеть"),
]

_icon_font_family = ""


def icon_font_family() -> str:
    global _icon_font_family
    if _icon_font_family:
        return _icon_font_family
    try:
        families = set(QFontDatabase.families())
    except Exception:
        families = set()
    if "Segoe Fluent Icons" in families:
        _icon_font_family = "Segoe Fluent Icons"
    elif "Segoe MDL2 Assets" in families:
        _icon_font_family = "Segoe MDL2 Assets"
    else:
        _icon_font_family = "Segoe UI Symbol"
    return _icon_font_family


def glyph_pixmap(name: str, color: str, size: int = 18, dpr: float = 2.0) -> QPixmap:
    char = GLYPHS.get(name) or GLYPHS.get("apps") or "?"
    px = max(8, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    font = QFont(icon_font_family())
    font.setPixelSize(max(6, int(round(size * 0.9))))
    painter.setFont(font)
    painter.setPen(QColor(color))
    # После setDevicePixelRatio координаты QPainter логические: рисуем в прямоугольнике size×size.
    painter.drawText(QRect(0, 0, int(round(size)), int(round(size))), int(Qt.AlignCenter), char)
    painter.end()
    return pm


_DISCORD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 127.14 96.36">'
    '<path fill="{color}" d="M107.7,8.07A105.15,105.15,0,0,0,81.47,0a72.06,72.06,0,0,0-3.36,6.83'
    'A97.68,97.68,0,0,0,49,6.83,72.37,72.37,0,0,0,45.64,0,105.89,105.89,0,0,0,19.39,8.09'
    'C2.79,32.65-1.71,56.6.54,80.21h0A105.73,105.73,0,0,0,32.71,96.36,77.7,77.7,0,0,0,39.6,85.25'
    'a68.42,68.42,0,0,1-10.85-5.18c.91-.66,1.8-1.34,2.66-2a75.57,75.57,0,0,0,64.32,0'
    'c.87.71,1.76,1.39,2.66,2a68.68,68.68,0,0,1-10.87,5.19,77,77,0,0,0,6.89,11.1'
    'A105.25,105.25,0,0,0,126.6,80.22h0C129.24,52.84,122.09,29.11,107.7,8.07Z'
    'M42.45,65.69C36.18,65.69,31,60,31,53s5-12.74,11.43-12.74S54,46,53.89,53,48.84,65.69,42.45,65.69Z'
    'm42.24,0C78.41,65.69,73.25,60,73.25,53s5-12.74,11.44-12.74S96.23,46,96.12,53,91.08,65.69,84.69,65.69Z"/>'
    "</svg>"
)


def discord_pixmap(color: str = "#ffffff", size: int = 24, dpr: float = 2.0) -> QPixmap:
    """Рисует логотип Discord заданного цвета (векторно, через QtSvg)."""
    px = max(8, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    try:
        from PySide6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(_DISCORD_SVG.format(color=color).encode("utf-8"))
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing, True)
        aspect = 127.14 / 96.36
        width = float(size)
        height = width / aspect
        if height > float(size):
            height = float(size)
            width = height * aspect
        renderer.render(
            painter,
            QRectF((float(size) - width) / 2.0, (float(size) - height) / 2.0, width, height),
        )
        painter.end()
        return pm
    except Exception:
        return glyph_pixmap("chat", color, size, dpr)


def tone_color(theme: dict[str, Any] | None, tone: str) -> str:
    if tone and (tone.startswith("#") or tone.startswith("rgb")):
        return tone
    colors = resolve_colors(theme or {})
    mapping = {
        "muted": colors.get("text_muted"),
        "dim": colors.get("text_dim"),
        "text": colors.get("text"),
        "accent": colors.get("accent"),
        "accent_text": colors.get("accent_text"),
        "success": colors.get("success"),
        "danger": colors.get("danger"),
        "warning": colors.get("warning"),
        "white": "#ffffff",
    }
    return mapping.get(tone, mapping["muted"]) or "#9aa0aa"


class Glyph(QLabel):
    """Иконка-глиф, которая перекрашивается при смене темы."""

    def __init__(self, name: str, tone: str = "muted", size: int = 18, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self._tone = tone
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._render("")

    def set_glyph(self, name: str) -> None:
        self._name = name
        self._render(self._last_color)

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self._render(self._last_color)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._render(tone_color(theme, self._tone))

    _last_color = ""

    def _render(self, color: str) -> None:
        if not color:
            color = self._default_color()
        self._last_color = color
        self.setPixmap(glyph_pixmap(self._name, color, self._size))

    @staticmethod
    def _default_color() -> str:
        return "#9aa0aa"


class IconButton(QToolButton):
    """Кнопка-иконка с автоматической перекраской под тему."""

    def __init__(
        self,
        icon_name: str,
        tone: str = "muted",
        size: int = 32,
        icon_size: int = 16,
        tooltip: str = "",
        parent: QWidget | None = None,
        object_name: str = "",
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._tone = tone
        self._icon_size = icon_size
        self._button_size = size
        self.setFixedSize(size, size)
        self.setIconSize(self._icon_size_px())
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        if tooltip:
            self.setToolTip(tooltip)
        if object_name:
            self.setObjectName(object_name)
        self._render("")

    def _icon_size_px(self):
        from PySide6.QtCore import QSize

        return QSize(self._icon_size, self._icon_size)

    def set_glyph(self, name: str) -> None:
        self._icon_name = name
        self._render(self._last_color)

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self._render(self._last_color)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._render(tone_color(theme, self._tone))

    _last_color = ""

    def _render(self, color: str) -> None:
        from PySide6.QtGui import QIcon

        if not color:
            color = "#9aa0aa"
        self._last_color = color
        self.setIcon(QIcon(glyph_pixmap(self._icon_name, color, self._icon_size)))
