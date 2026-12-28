"""Всплывающее окно выбора раздела для кнопки + в полосе вкладок."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.pages.main_menu_page import SectionCard
from ui.widgets import fade_in_overlay


class SectionPickerOverlay(QWidget):
    section_chosen = Signal(str)
    closed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("SectionPickerOverlay")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.StrongFocus)
        self._cards: list[SectionCard] = []
        self.hide()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setAlignment(Qt.AlignCenter)
        self._panel = QFrame(self)
        self._panel.setObjectName("QuickSettingsPanel")
        self._panel.setProperty("_qss_dynamic", True)
        self._panel.setFixedWidth(760)
        root.addWidget(self._panel, 0, Qt.AlignCenter)

        layout = QVBoxLayout(self._panel)
        layout.setContentsMargins(22, 18, 22, 22)
        layout.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel("Открыть раздел", self._panel)
        title.setStyleSheet("font-size: 19px; font-weight: 800;")
        header.addWidget(title)
        header.addStretch(1)
        close_btn = QPushButton("×", self._panel)
        close_btn.setObjectName("Ghost")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(32, 32)
        close_btn.setStyleSheet("font-size: 18px; font-weight: 600;")
        close_btn.setToolTip("Закрыть")
        close_btn.clicked.connect(self.close_overlay)
        header.addWidget(close_btn)
        layout.addLayout(header)

        self._scroll = QScrollArea(self._panel)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        host = QWidget()
        host.setObjectName("Transparent")
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 6, 4)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(16)
        self._scroll.setWidget(host)
        layout.addWidget(self._scroll)

        defs = [
            ("applications", "Приложения", "apps", "accent"),
            ("autoclicker", "Автокликер", "clock", "accent_2"),
            ("soundpad", "Саундпад", "headphone", "accent"),
            ("slx", "SlX", "video", "success"),
            ("presets", "Пресеты", "bolt", "accent_2"),
            ("hub", "ХАБ", "library", "warning"),
            ("monitoring", "Мониторинг", "cpu", "success"),
            ("customization", "Кастомизация", "palette", "danger"),
            ("internet", "Интернет", "globe", "muted"),
            ("settings", "Настройки", "settings", "muted"),
        ]
        for index, (key, card_title, icon_name, accent_key) in enumerate(defs):
            card = SectionCard(key, card_title, icon_name, accent_key, host)
            card.setMinimumSize(190, 190)
            card.clicked.connect(self._choose)
            grid.addWidget(card, index // 3, index % 3)
            grid.setColumnStretch(index % 3, 1)
            self._cards.append(card)

    def _choose(self, key: str) -> None:
        self.hide()
        self.section_chosen.emit(key)

    def apply_theme(self, theme: dict[str, Any]) -> None:
        for card in self._cards:
            card.apply_theme(theme)

    def open_overlay(self, theme: dict[str, Any]) -> None:
        self.apply_theme(theme)
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)
        QTimer.singleShot(0, self._center_panel)
        fade_in_overlay(self)

    def _center_panel(self) -> None:
        width = self.width()
        height = self.height()
        max_panel_height = max(220, height - 24)
        self._panel.setFixedWidth(min(800, max(320, width - 40)))
        content = self._scroll.widget()
        max_scroll_height = max(160, max_panel_height - 110)
        if content is not None:
            self._scroll.setFixedHeight(min(content.sizeHint().height(), max_scroll_height))
        self._panel.adjustSize()
        panel_width = self._panel.width()
        panel_height = min(self._panel.height(), max_panel_height)
        self._panel.move(max(0, (width - panel_width) // 2), max(0, (height - panel_height) // 2))

    def close_overlay(self) -> None:
        self.hide()
        self.closed.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._center_panel()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 150))
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if not self._panel.geometry().contains(event.position().toPoint()):
            self.close_overlay()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.close_overlay()
            event.accept()
            return
        super().keyPressEvent(event)
