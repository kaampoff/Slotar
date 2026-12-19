"""Строка заголовка безрамного окна Slotar."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from core.icons import app_icon
from core.themes import resolve_colors
from core.version import __version__
from ui.icons import IconButton, glyph_pixmap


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

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 10, 0)
        layout.setSpacing(9)

        self._back_btn = QPushButton("← Главная", self)
        self._back_btn.setObjectName("TitleBarBack")
        self._back_btn.setCursor(Qt.PointingHandCursor)
        self._back_btn.setToolTip("Вернуться на главный экран")
        self._back_btn.setVisible(False)
        self._back_btn.clicked.connect(self.home_requested.emit)
        layout.addWidget(self._back_btn)

        logo = QLabel(self)
        logo.setFixedSize(26, 26)
        logo.setPixmap(app_icon().pixmap(24, 24))
        logo.setAlignment(Qt.AlignCenter)
        layout.addWidget(logo)

        brand = QLabel("SLOTAR", self)
        brand.setObjectName("Brand")
        layout.addWidget(brand)

        ver = QLabel(f"v{__version__}", self)
        ver.setObjectName("VerPill")
        layout.addWidget(ver)

        self._update_btn = QPushButton("", self)
        self._update_btn.setObjectName("Chip")
        self._update_btn.setCursor(Qt.PointingHandCursor)
        self._update_btn.setVisible(False)
        self._update_btn.setToolTip("Открыть настройки обновления")
        self._update_btn.clicked.connect(self.update_clicked.emit)
        layout.addWidget(self._update_btn)

        layout.addStretch(1)

        self._settings_btn = IconButton("settings", "muted", 32, 16, "Настройки (Ctrl+,)", self, "WinBtn")
        self._settings_btn.clicked.connect(self.settings_clicked.emit)
        layout.addWidget(self._settings_btn)
        self._min_btn = IconButton("minimize", "muted", 32, 14, "Свернуть", self, "WinBtn")
        self._max_btn = IconButton("maximize", "muted", 32, 14, "Развернуть", self, "WinBtn")
        self._close_btn = IconButton("close", "muted", 32, 14, "Закрыть (свернуть в трей)", self, "WinClose")
        self._min_btn.clicked.connect(self.minimize_requested.emit)
        self._max_btn.clicked.connect(self.maximize_requested.emit)
        self._close_btn.clicked.connect(self.close_requested.emit)
        layout.addWidget(self._min_btn)
        layout.addWidget(self._max_btn)
        layout.addWidget(self._close_btn)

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
        if self._update_version:
            self._update_btn.setText(f"Обновление {self._update_version}")
            self._update_btn.setVisible(True)
        else:
            self._update_btn.setVisible(False)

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
