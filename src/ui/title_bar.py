"""Строка заголовка безрамного окна Slotar: центр SLOTAR, кнопка назад, перетаскивание и снеп к верху."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication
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
        self._drag_active = False
        self._drag_offset = QPoint()

        layout = QGridLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(0)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 0)
        layout.setColumnStretch(2, 1)
        layout.setColumnMinimumWidth(0, 170)
        layout.setColumnMinimumWidth(2, 170)

        self._back_btn = QPushButton("← Главная", self)
        self._back_btn.setObjectName("TitleBarBack")
        self._back_btn.setCursor(Qt.PointingHandCursor)
        self._back_btn.setToolTip("Вернуться на главный экран")
        self._back_btn.setVisible(False)
        self._back_btn.clicked.connect(self.home_requested.emit)
        layout.addWidget(self._back_btn, 0, 0, Qt.AlignLeft | Qt.AlignVCenter)

        self._brand = QLabel("SLOTAR", self)
        self._brand.setObjectName("Brand")
        self._brand.setAlignment(Qt.AlignCenter)
        self._brand.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._brand, 0, 1, Qt.AlignCenter)

        right_layout = QHBoxLayout()
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        right_layout.addStretch(1)

        self._settings_btn = IconButton("settings", "muted", 32, 16, "Настройки", self, "WinBtn")
        self._settings_btn.clicked.connect(self.settings_clicked.emit)
        self._min_btn = IconButton("minimize", "muted", 32, 14, "Свернуть", self, "WinBtn")
        self._max_btn = IconButton("maximize", "muted", 32, 14, "Развернуть", self, "WinBtn")
        self._close_btn = IconButton("close", "muted", 32, 14, "Закрыть (свернуть в трей)", self, "WinClose")
        self._min_btn.clicked.connect(self.minimize_requested.emit)
        self._max_btn.clicked.connect(self.maximize_requested.emit)
        self._close_btn.clicked.connect(self.close_requested.emit)
        right_layout.addWidget(self._settings_btn)
        right_layout.addWidget(self._min_btn)
        right_layout.addWidget(self._max_btn)
        right_layout.addWidget(self._close_btn)
        layout.addLayout(right_layout, 0, 2, Qt.AlignRight | Qt.AlignVCenter)

    def set_back_visible(self, visible: bool) -> None:
        self._back_btn.setVisible(bool(visible))

    def set_compact(self, compact: bool) -> None:
        self.setFixedHeight(36 if compact else 44)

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
            global_pos = event.globalPosition().toPoint()
            if window.isMaximized():
                ratio = (global_pos.x() - window.frameGeometry().left()) / max(1, window.width())
                screen = QGuiApplication.screenAt(global_pos) or window.screen()
                avail = screen.availableGeometry()
                window.showNormal()
                restored_w = int(window.normalGeometry().width() or min(1320, int(avail.width() * 0.72)))
                restored_h = int(window.normalGeometry().height() or min(840, int(avail.height() * 0.78)))
                restored_w = max(900, min(restored_w, avail.width() - 80))
                restored_h = max(620, min(restored_h, avail.height() - 80))
                window.resize(restored_w, restored_h)
                new_x = global_pos.x() - int(ratio * restored_w)
                new_y = avail.top() + 12
                new_x = max(avail.left() - 40, min(new_x, avail.right() - restored_w + 40))
                window.move(new_x, new_y)
            self._drag_offset = global_pos - window.frameGeometry().topLeft()
            self._drag_active = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_active and (event.buttons() & Qt.LeftButton):
            window = self.window()
            global_pos = event.globalPosition().toPoint()
            screen = QGuiApplication.screenAt(global_pos) or window.screen()
            if screen is not None:
                avail = screen.availableGeometry()
                if global_pos.y() <= avail.top() + 4:
                    self._drag_active = False
                    window.showMaximized()
                    event.accept()
                    return
            window.move(global_pos - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_active = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_active = False
            self.maximize_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
