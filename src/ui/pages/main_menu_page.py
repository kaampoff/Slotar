"""Стартовый экран Slotar: крупные карточки-разделы в стиле тёмного ХАБа."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from core.themes import resolve_colors
from ui.icons import glyph_pixmap
from ui.theme_manager import init_fonts


def _mix(first: QColor, second: QColor, amount: float) -> QColor:
    t = max(0.0, min(1.0, float(amount)))
    return QColor(
        int(first.red() + (second.red() - first.red()) * t),
        int(first.green() + (second.green() - first.green()) * t),
        int(first.blue() + (second.blue() - first.blue()) * t),
        int(first.alpha() + (second.alpha() - first.alpha()) * t),
    )


class SectionCard(QWidget):
    clicked = Signal(str)

    def __init__(
        self,
        key: str,
        title: str,
        icon_name: str,
        accent_key: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self._title = title
        self._icon = icon_name
        self._accent_key = accent_key
        self._theme: dict[str, Any] = {}
        self._hovered = False
        self.setObjectName("SectionCard")
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumSize(210, 230)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(330, 320)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        self.update()

    def _accent(self, colors: dict[str, str]) -> QColor:
        key = self._accent_key
        if key == "muted":
            return QColor(colors.get("text_muted", "#8e8e98"))
        return QColor(colors.get(key, colors.get("accent", "#ff2d62")))

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        colors = resolve_colors(self._theme or {})
        accent = self._accent(colors)
        panel = QColor(colors.get("panel", "#111114"))
        panel_alt = QColor(colors.get("panel_alt", "#18181c"))
        border = QColor(colors.get("border", "#232329"))
        text = QColor(colors.get("text", "#f4f4f6"))
        muted = QColor(colors.get("text_muted", "#8e8e98"))

        width = float(self.width())
        height = float(self.height())
        rect = QRectF(1.0, 1.0, width - 2.0, height - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 18.0, 18.0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        background = QLinearGradient(0.0, 0.0, 0.0, height)
        background.setColorAt(0.0, _mix(panel, accent, 0.15 if self._hovered else 0.08))
        background.setColorAt(0.58, panel)
        background.setColorAt(1.0, panel)
        painter.fillPath(path, background)

        center = QPointF(width / 2.0, height * 0.40)
        glow = QRadialGradient(center, max(width, height) * 0.62)
        glow_inner = QColor(accent)
        glow_inner.setAlpha(108 if self._hovered else 68)
        glow_outer = QColor(accent)
        glow_outer.setAlpha(0)
        glow.setColorAt(0.0, glow_inner)
        glow.setColorAt(1.0, glow_outer)
        painter.fillPath(path, glow)

        radius = min(44.0, width * 0.16)
        circle = QRectF(center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0)
        circle_fill = QColor(accent)
        circle_fill.setAlpha(44 if self._hovered else 34)
        circle_border = QColor(accent)
        circle_border.setAlpha(125 if self._hovered else 85)
        painter.setBrush(circle_fill)
        painter.setPen(QPen(circle_border, 1.0))
        painter.drawEllipse(circle)

        icon_size = radius * 0.86
        icon_color = _mix(accent, QColor("#ffffff"), 0.18 if self._hovered else 0.0)
        pixmap = glyph_pixmap(self._icon, icon_color.name(), int(round(icon_size)), dpr=2.0)
        painter.setPen(Qt.NoPen)
        painter.drawPixmap(
            QRectF(center.x() - icon_size / 2.0, center.y() - icon_size / 2.0, icon_size, icon_size),
            pixmap,
            QRectF(0.0, 0.0, float(pixmap.width()), float(pixmap.height())),
        )

        arrow_center = QPointF(width - 29.0, 29.0)
        arrow_radius = 13.0
        arrow_fill = QColor(panel_alt)
        arrow_border = QColor(accent if self._hovered else border)
        arrow_border.setAlpha(150 if self._hovered else 255)
        painter.setBrush(arrow_fill)
        painter.setPen(QPen(arrow_border, 1.0))
        painter.drawEllipse(arrow_center, arrow_radius, arrow_radius)
        arrow_color = accent.name() if self._hovered else muted.name()
        arrow_pixmap = glyph_pixmap("chevron_right", arrow_color, 12, dpr=2.0)
        painter.drawPixmap(
            QRectF(arrow_center.x() - 6.0, arrow_center.y() - 6.0, 12.0, 12.0),
            arrow_pixmap,
            QRectF(0.0, 0.0, float(arrow_pixmap.width()), float(arrow_pixmap.height())),
        )

        border_color = QColor(accent if self._hovered else border)
        if self._hovered:
            border_color.setAlpha(170)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border_color, 1.2))
        painter.drawPath(path)

        fonts = init_fonts()
        font = QFont(fonts.get("display") or fonts.get("text") or "Segoe UI")
        font.setBold(True)
        font.setPixelSize(20 if width >= 285.0 else 17)
        painter.setFont(font)
        painter.setPen(text)
        title_rect = QRectF(16.0, height - 58.0, width - 32.0, 34.0)
        painter.drawText(title_rect, int(Qt.AlignHCenter | Qt.AlignVCenter), self._title)
        painter.end()


class MainMenuPage(QWidget):
    navigate_requested = Signal(str)
    run_scenario_requested = Signal(str)
    stop_scenario_requested = Signal(str)
    toggle_app_requested = Signal(str)

    def __init__(self, config: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.config = config
        self._theme: dict[str, Any] = {}
        self._cards: list[SectionCard] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(scroll)

        host = QWidget()
        host.setObjectName("PageBody")
        scroll.setWidget(host)
        host_layout = QHBoxLayout(host)
        host_layout.setContentsMargins(44, 24, 44, 24)
        host_layout.setSpacing(0)

        container = QWidget(host)
        container.setObjectName("Transparent")
        container.setMaximumWidth(1060)
        container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        host_layout.addWidget(container, 1, Qt.AlignHCenter)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)

        header = QVBoxLayout()
        header.setSpacing(4)
        title = QLabel("Выбери раздел", container)
        title.setStyleSheet("font-size: 27px; font-weight: 800;")
        subtitle = QLabel("Запускай приложения, открывай пресеты и заходи в нужные разделы", container)
        subtitle.setObjectName("Small")
        header.addWidget(title)
        header.addWidget(subtitle)
        layout.addLayout(header)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(20)

        cards = [
            ("applications", "Приложения", "apps", "accent"),
            ("presets", "Пресеты", "bolt", "accent_2"),
            ("new", "Новинки", "star", "warning"),
            ("monitoring", "Мониторинг", "cpu", "success"),
            ("customization", "Кастомизация", "palette", "danger"),
            ("settings", "Настройки", "settings", "muted"),
        ]
        for index, (key, card_title, icon_name, accent_key) in enumerate(cards):
            card = SectionCard(key, card_title, icon_name, accent_key, container)
            card.clicked.connect(self.navigate_requested.emit)
            grid.addWidget(card, index // 3, index % 3)
            grid.setColumnStretch(index % 3, 1)
            if index % 3 == 0:
                grid.setRowStretch(index // 3, 1)
            self._cards.append(card)
        layout.addLayout(grid, 1)

    def refresh(self, *args: Any, **kwargs: Any) -> None:
        pass

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = dict(theme or {})
        for card in self._cards:
            card.apply_theme(self._theme)
