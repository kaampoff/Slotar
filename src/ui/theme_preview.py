"""Живой предпросмотр темы: плоский макет главного экрана Slotar в цветах выбранной темы."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.i18n import tr
from core.themes import mix, resolve_colors
from ui.theme_manager import init_fonts


class ThemePreview(QWidget):
    WIDTH = 340.0
    HEIGHT = 252.0

    def __init__(self, theme: dict[str, Any] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme or {}
        self.setMinimumSize(260, 190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(int(self.WIDTH), int(self.HEIGHT))

    def set_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme or {}
        self.update()

    def apply_theme(self, theme: dict[str, Any]) -> None:
        # Предпросмотр показывает собственную тему и не перекрашивается темой приложения.
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._theme or not self._theme.get("colors"):
            return
        theme = self._theme
        c = resolve_colors(theme)
        radius = float(theme.get("radius", 18)) * 0.8
        fonts = init_fonts()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)
        scale = min(self.width() / self.WIDTH, self.height() / self.HEIGHT)
        painter.translate((self.width() - self.WIDTH * scale) / 2.0, (self.height() - self.HEIGHT * scale) / 2.0)
        painter.scale(scale, scale)

        def font(size: float, weight: int = 400, display: bool = False) -> QFont:
            f = QFont(fonts["display"] if display else fonts["text"])
            f.setPixelSize(max(1, int(round(size))))
            f.setWeight(QFont.Weight(weight))
            return f

        def rect(x: float, y: float, w: float, h: float, fill: str, border: str | None = None, r: float = 0.0, width: float = 1.0) -> None:
            painter.setBrush(QColor(fill))
            painter.setPen(QPen(QColor(border), width) if border else Qt.NoPen)
            if r > 0:
                painter.drawRoundedRect(QRectF(x, y, w, h), r, r)
            else:
                painter.drawRect(QRectF(x, y, w, h))

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, self.WIDTH, self.HEIGHT), radius, radius)
        painter.setClipPath(clip)

        # Фон и верхняя панель.
        painter.fillRect(QRectF(0, 0, self.WIDTH, self.HEIGHT), QColor(c["bg"]))
        painter.fillRect(QRectF(0, 0, self.WIDTH, 28), QColor(c["bg_soft"]))
        painter.setPen(QPen(QColor(c["border"]), 1))
        painter.drawLine(0, 28, int(self.WIDTH), 28)
        rect(10, 7, 14, 14, c["accent"], r=4)
        painter.setFont(font(6.5, 800, display=True))
        painter.setPen(QColor(c["accent_text"]))
        painter.drawText(QRectF(10, 7, 14, 14), int(Qt.AlignCenter), "S")
        brand_font = font(9, 800, display=True)
        brand_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.6)
        painter.setFont(brand_font)
        painter.setPen(QColor(c["text"]))
        painter.drawText(QRectF(30, 0, 100, 28), int(Qt.AlignVCenter | Qt.AlignLeft), "SLOTAR")

        # Боковая панель.
        painter.fillRect(QRectF(0, 28, 78, self.HEIGHT - 28), QColor(c["bg_soft"]))
        painter.setPen(QPen(QColor(c["border"]), 1))
        painter.drawLine(78, 28, 78, int(self.HEIGHT))
        for index, label in enumerate(("Главная", "Сценарии", "Библиотека", "Темы")):
            y = 40 + index * 26
            active = index == 0
            if active:
                rect(6, y, 66, 22, mix(c["panel"], c["accent"], 0.24), r=7)
                rect(6, y + 5, 2.5, 12, c["accent"], r=1.2)
            painter.setFont(font(8.2, 700 if active else 500))
            painter.setPen(QColor(c["text"] if active else c["text_muted"]))
            painter.drawText(QRectF(15, y, 58, 22), int(Qt.AlignVCenter | Qt.AlignLeft), tr(label))

        # Контент.
        x0, cw = 90.0, 236.0
        painter.setFont(font(15, 700, display=True))
        painter.setPen(QColor(c["text"]))
        painter.drawText(QRectF(x0, 38, 130, 24), int(Qt.AlignVCenter | Qt.AlignLeft), tr("Главная"))
        button = QRectF(x0 + cw - 72, 40, 72, 22)
        rect(button.x(), button.y(), button.width(), button.height(), c["accent"], r=7)
        painter.setFont(font(8, 700))
        painter.setPen(QColor(c["accent_text"]))
        painter.drawText(button, int(Qt.AlignCenter), tr("Добавить"))

        # Поиск.
        rect(x0, 70, cw, 22, c["panel"], c["border"], 7)
        painter.setFont(font(8, 500))
        painter.setPen(QColor(c["text_dim"]))
        painter.drawText(QRectF(x0 + 10, 70, cw - 16, 22), int(Qt.AlignVCenter | Qt.AlignLeft), tr("Поиск приложений…"))

        # Две плитки: включённая и выключенная.
        tiles = [
            ("S", "Steam", tr("Работает · 00:42:18"), True, tr("Выключить")),
            ("D", "Discord", tr("Выключено"), False, tr("Включить")),
        ]
        for index, (letter, name, status, on, action) in enumerate(tiles):
            y = 102 + index * 70
            rect(x0, y, cw, 62, c["panel"], c["accent"] if on else c["border"], 10, 1.2 if on else 1.0)
            rect(x0 + 10, y + 9, 26, 26, c["accent"] if on else c["panel_alt"], r=7)
            painter.setFont(font(8.5, 800))
            painter.setPen(QColor(c["accent_text"] if on else c["text_muted"]))
            painter.drawText(QRectF(x0 + 10, y + 9, 26, 26), int(Qt.AlignCenter), letter)
            painter.setFont(font(10, 700))
            painter.setPen(QColor(c["text"]))
            painter.drawText(QRectF(x0 + 44, y + 8, cw - 98, 18), int(Qt.AlignVCenter | Qt.AlignLeft), name)
            painter.setFont(font(7.8, 600 if on else 500))
            painter.setPen(QColor(c["accent"] if on else c["text_muted"]))
            painter.drawText(QRectF(x0 + 44, y + 25, cw - 96, 16), int(Qt.AlignVCenter | Qt.AlignLeft), status)
            painter.setFont(font(7.8, 600))
            painter.setPen(QColor(c["text"]))
            painter.drawText(QRectF(x0 + 12, y + 41, 100, 14), int(Qt.AlignVCenter | Qt.AlignLeft), action)
            sx, sy, sw = x0 + cw - 38, y + 37, 26.0
            rect(sx, sy, sw, 14, c["accent"] if on else c["panel_alt"], None if on else c["border_strong"], 7)
            knob_x = sx + sw - 13 if on else sx + 1
            painter.setPen(QPen(QColor(0, 0, 0, 36), 0.8))
            painter.setBrush(QColor("#ffffff"))
            painter.drawEllipse(QRectF(knob_x, sy + 1, 12, 12))

        painter.setClipping(False)
        painter.setPen(QPen(QColor(c["border_strong"]), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(0.5, 0.5, self.WIDTH - 1, self.HEIGHT - 1), radius, radius)
        painter.end()
