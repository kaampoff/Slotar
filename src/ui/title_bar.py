"""Строка заголовка безрамного окна Slotar: центр SLOTAR, кнопка назад и управление окном."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QWidget

from ui.icons import IconButton


class AppTitleBar(QFrame):
    minimize_requested = Signal()
    maximize_requested = Signal()
    close_requested = Signal()
    update_clicked = Signal()
    settings_clicked = Signal()
    home_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setProperty("_qss_dynamic", True)
        self.setFixedHeight(44)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._theme: dict[str, Any] = {}
        self._update_version = ""

        layout = QGridLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(0)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 0)
        layout.setColumnStretch(2, 1)

        left = QWidget(self)
        left.setObjectName("Transparent")
        left_layout = QHBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        self._back_btn = QPushButton("← Главная", left)
        self._back_btn.setObjectName("TitleBarBack")
        self._back_btn.setCursor(Qt.PointingHandCursor)
        self._back_btn.setToolTip("Вернуться на главный экран")
        self._back_btn.setVisible(False)
        self._back_btn.clicked.connect(self.home_requested.emit)
        left_layout.addWidget(self._back_btn, 0, Qt.AlignLeft | Qt.AlignVCenter)
        left_layout.addStretch(1)
        layout.addWidget(left, 0, 0, Qt.AlignVCenter)

        self._brand = QLabel("SLOTAR", self)
        self._brand.setObjectName("Brand")
        self._brand.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._brand, 0, 1, Qt.AlignVCenter)

        right = QWidget(self)
        right.setObjectName("Transparent")
        right_layout = QHBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        right_layout.addStretch(1)

        self._settings_btn = IconButton("settings", "muted", 32, 16, "Настройки", right, "WinBtn")
        self._settings_btn.clicked.connect(self.settings_clicked.emit)
        self._min_btn = IconButton("minimize", "muted", 32, 14, "Свернуть", right, "WinBtn")
        self._max_btn = IconButton("maximize", "muted", 32, 14, "Развернуть", right, "WinBtn")
        self._close_btn = IconButton("close", "muted", 32, 14, "Закрыть (свернуть в трей)", right, "WinClose")
        self._min_btn.clicked.connect(self.minimize_requested.emit)
        self._max_btn.clicked.connect(self.maximize_requested.emit)
        self._close_btn.clicked.connect(self.close_requested.emit)
        right_layout.addWidget(self._settings_btn)
        right_layout.addWidget(self._min_btn)
        right_layout.addWidget(self._max_btn)
        right_layout.addWidget(self._close_btn)
        layout.addWidget(right, 0, 2, Qt.AlignVCenter)

        for child in self.findChildren(QWidget):
            if not isinstance(child, (IconButton, QPushButton)):
                child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_back_visible(self, visible: bool) -> None:
        self._back_btn.setVisible(bool(visible))

    def set_maximized(self, maximized: bool) -> None:
        self._max_btn.set_glyph("restore" if maximized else "maximize")
        self._max_btn.setToolTip("Восстановить" if maximized else "Развернуть")

    def set_update_available(self, version: str) -> None:
        self._update_version = str(version or "")

    def apply_theme(self, theme: dict[str, Any]) -> None:
        self._theme = theme
        self._settings_btn.apply_theme(theme)
        self._min_btn.apply_theme(theme)
        self._max_btn.apply_theme(theme)
        self._close_btn.apply_theme(theme)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            window = self.window()
            handle = window.windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.maximize_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
