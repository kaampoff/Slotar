"""Маленькое окно быстрых настроек поверх интерфейса Slotar (без отдельного окна Windows)."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core import themes as theme_lib
from ui.display_controls import DisplaySettingsPanel
from ui.widgets import ToggleSwitch, fade_in_overlay, hline


class QuickSettingsOverlay(QWidget):
    closed = Signal()
    theme_selected = Signal(str)
    settings_changed = Signal()
    open_settings_requested = Signal()
    notify = Signal(str, str)

    def __init__(self, config: Any, theme_id: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("QuickOverlay")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.StrongFocus)
        self.config = config
        self._refreshing = False
        self._switches: dict[str, ToggleSwitch] = {}
        self.hide()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setAlignment(Qt.AlignCenter)
        self._panel = QFrame(self)
        self._panel.setObjectName("QuickSettingsPanel")
        self._panel.setProperty("_qss_dynamic", True)
        self._panel.setFixedWidth(500)
        root.addWidget(self._panel, 0, Qt.AlignCenter)

        layout = QVBoxLayout(self._panel)
        layout.setContentsMargins(22, 18, 22, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        title = QLabel("Настройки", self._panel)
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
        content = QWidget()
        content.setObjectName("Transparent")
        self._body_layout = QVBoxLayout(content)
        self._body_layout.setContentsMargins(0, 0, 6, 0)
        self._body_layout.setSpacing(12)
        self._scroll.setWidget(content)
        layout.addWidget(self._scroll)

        theme_row = QWidget(content)
        theme_row.setObjectName("Transparent")
        row_layout = QHBoxLayout(theme_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(12)
        theme_label = QLabel("Тема", theme_row)
        theme_label.setStyleSheet("font-weight: 600;")
        row_layout.addWidget(theme_label, 1)
        self._theme_combo = QComboBox(theme_row)
        self._theme_combo.setMinimumWidth(240)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        row_layout.addWidget(self._theme_combo, 0, Qt.AlignVCenter)
        self._body_layout.addWidget(theme_row)
        self._body_layout.addWidget(hline(content))

        self._display_panel = DisplaySettingsPanel(self.config, content, compact=True)
        self._display_panel.notify.connect(self.notify.emit)
        self._body_layout.addWidget(self._display_panel)
        self._body_layout.addWidget(hline(content))

        self._add_switch("Анимации и фон", "animation_enabled")
        self._add_switch("Снег", "animation_snow")
        self._add_switch("Гирлянда", "animation_garland")
        self._add_switch("Плавные переходы", "animation_transitions")

        self._body_layout.addWidget(hline(content))
        self._add_switch("Сворачивать в трей по крестику", "minimize_to_tray")
        self._add_switch("Мягкое закрытие приложений", "soft_close")
        self._add_switch("Проверять обновления при запуске", "check_updates")
        self._body_layout.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addStretch(1)
        all_btn = QPushButton("Все настройки", self._panel)
        all_btn.setObjectName("Secondary")
        all_btn.setCursor(Qt.PointingHandCursor)
        all_btn.clicked.connect(self._open_all)
        footer.addWidget(all_btn)
        done_btn = QPushButton("Готово", self._panel)
        done_btn.setObjectName("Primary")
        done_btn.setCursor(Qt.PointingHandCursor)
        done_btn.clicked.connect(self.close_overlay)
        footer.addWidget(done_btn)
        layout.addLayout(footer)

        self._reload_theme_combo(theme_id)
        self.refresh_from_config(theme_id)

    def _reload_theme_combo(self, current: str = "") -> None:
        current_id = current or str(self._theme_combo.currentData() or "")
        self._theme_combo.blockSignals(True)
        self._theme_combo.clear()
        for theme in theme_lib.all_themes():
            self._theme_combo.addItem(str(theme.get("name") or theme.get("id")), str(theme.get("id")))
        idx = self._theme_combo.findData(current_id)
        if idx < 0:
            idx = 0
        self._theme_combo.setCurrentIndex(idx)
        self._theme_combo.blockSignals(False)

    def _add_switch(self, title: str, key: str) -> None:
        row = QWidget(self._scroll.widget())
        row.setObjectName("Transparent")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 1, 0, 1)
        row_layout.setSpacing(12)
        label = QLabel(title, row)
        label.setStyleSheet("font-weight: 600;")
        label.setWordWrap(True)
        row_layout.addWidget(label, 1)
        switch = ToggleSwitch(row)
        switch.toggled.connect(lambda checked, k=key: self._on_switch(k, checked))
        row_layout.addWidget(switch, 0, Qt.AlignVCenter)
        self._switches[key] = switch
        self._body_layout.addWidget(row)

    def _on_switch(self, key: str, checked: bool) -> None:
        if self._refreshing:
            return
        self.config.update_settings(**{key: bool(checked)})
        self.settings_changed.emit()

    def _on_theme_changed(self) -> None:
        if self._refreshing:
            return
        theme_id = str(self._theme_combo.currentData() or "")
        if not theme_id:
            return
        self.config.set_setting("theme", theme_id)
        self.theme_selected.emit(theme_id)

    def refresh_from_config(self, theme_id: str = "") -> None:
        settings = self.config.settings()
        self._refreshing = True
        try:
            for key, switch in self._switches.items():
                switch.set_checked_silent(bool(settings.get(key, key not in ("animation_enabled", "animation_snow", "animation_garland", "animation_transitions"))))
            current = theme_id or str(settings.get("theme") or "")
            self._reload_theme_combo(current)
        finally:
            self._refreshing = False
        try:
            self._display_panel.reload_from_config()
        except Exception:
            pass

    def open_overlay(self, theme_id: str = "") -> None:
        self.refresh_from_config(theme_id)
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
        panel_width = min(540, max(360, width - 40))
        self._panel.setFixedWidth(panel_width)
        max_panel_height = max(220, height - 30)
        # header ~50, footer ~46, margins ~38
        max_scroll_height = max(140, max_panel_height - 134)
        content = self._scroll.widget()
        if content is not None:
            content_h = content.sizeHint().height()
            self._scroll.setFixedHeight(min(content_h, max_scroll_height))
        self._panel.adjustSize()
        panel_width = self._panel.width()
        panel_height = min(self._panel.height(), max_panel_height)
        self._panel.move(max(0, (width - panel_width) // 2), max(0, (height - panel_height) // 2))

    def close_overlay(self) -> None:
        self.hide()
        self.closed.emit()

    def _open_all(self) -> None:
        self.hide()
        self.open_settings_requested.emit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._center_panel()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 150))
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        panel_rect = self._panel.geometry()
        if not panel_rect.contains(event.position().toPoint()):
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
